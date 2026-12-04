"""SSRF-safe URL validation and fetching.

Merchants submit arbitrary URLs that our Lambdas then fetch, so every request must
(1) use http/https on standard ports, (2) resolve only to public IPs, (3) connect to
the *validated* IP (prevents DNS rebinding), and (4) re-validate every redirect hop.
"""
import http.client
import os
import re
import ipaddress
import socket
import ssl
import urllib.parse
from dataclasses import dataclass
from typing import Callable

ALLOWED_PORTS = {80, 443}
MAX_REDIRECTS = 3
DEFAULT_MAX_BYTES = 1_000_000
USER_AGENT = "AgentMesh-Crawler/1.0 (+https://agentmesh.io/bot)"
SENSITIVE_HEADERS = {"authorization", "x-shopify-access-token", "cookie"}


class UnsafeUrlError(ValueError):
    pass


def _dev_loopback() -> bool:
    """Local development only: lets tests/dev servers on 127.0.0.1 be fetched. Never honoured inside Lambda."""
    return os.environ.get("AGENTMESH_DEV_ALLOW_LOOPBACK") == "1" and not os.environ.get("AWS_LAMBDA_FUNCTION_NAME")


def _is_public(ip: ipaddress._BaseAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or (isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"))
    )


Resolver = Callable[[str, int], list[str]]


def default_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({i[4][0] for i in infos})


@dataclass(frozen=True)
class SafeTarget:
    url: str
    scheme: str
    host: str
    port: int
    ip: str
    path_qs: str


def validate_public_url(url: str, resolver: Resolver = default_resolver) -> SafeTarget:
    if not isinstance(url, str) or len(url) > 2048:
        raise UnsafeUrlError("URL missing or too long")
    p = urllib.parse.urlsplit(url.strip())
    if p.scheme not in ("http", "https"):
        raise UnsafeUrlError("Only http and https URLs are allowed")
    if p.username or p.password:
        raise UnsafeUrlError("Credentials in URL are not allowed")
    host = p.hostname
    if not host:
        raise UnsafeUrlError("URL has no host")
    try:
        port = p.port or (443 if p.scheme == "https" else 80)
    except ValueError:
        raise UnsafeUrlError("Invalid port")
    if port not in ALLOWED_PORTS and not (_dev_loopback() and host in ("127.0.0.1", "localhost")):
        raise UnsafeUrlError(f"Port {port} is not allowed")
    try:  # literal IP
        literal = ipaddress.ip_address(host)
        ips = [str(literal)]
        if _dev_loopback() and literal.is_loopback:
            return SafeTarget(url=url.strip(), scheme=p.scheme, host=host, port=port, ip=str(literal), path_qs=(p.path or "/") + (f"?{p.query}" if p.query else ""))
    except ValueError:
        if host.lower() in ("localhost",) or host.lower().endswith((".local", ".internal", ".localhost")):
            raise UnsafeUrlError("Host is not public")
        try:
            ips = resolver(host, port)
        except OSError:
            raise UnsafeUrlError("Host could not be resolved")
    if not ips:
        raise UnsafeUrlError("Host could not be resolved")
    for ip in ips:
        if not _is_public(ipaddress.ip_address(ip)):
            raise UnsafeUrlError("Host resolves to a non-public address")
    path_qs = (p.path or "/") + (f"?{p.query}" if p.query else "")
    return SafeTarget(url=url.strip(), scheme=p.scheme, host=host, port=port, ip=ips[0], path_qs=path_qs)


def normalize_store_url(url: str, resolver: Resolver = default_resolver) -> str:
    """Return canonical origin (scheme://host[:port]) for a merchant-supplied URL.

    Adds https:// if no scheme is given. Raises UnsafeUrlError if unsafe."""
    u = url.strip()
    if "://" not in u:
        u = "https://" + u
    t = validate_public_url(u, resolver)
    default_port = 443 if t.scheme == "https" else 80
    host = t.host.lower()
    return f"{t.scheme}://{host}" + ("" if t.port == default_port else f":{t.port}")


_LOCALE = re.compile(r"^/([a-z]{2}(?:-[a-z]{2,4})?)/?$", re.I)


def locale_prefix(url: str) -> str:
    """Market/locale path a merchant typed (e.g. /en-us). Shopify Markets and WPML sites price per prefix,
    so importing the bare domain would give the wrong prices. Returns "" or "/en-us"."""
    path = urllib.parse.urlsplit(url if "://" in url else "https://" + url).path
    m = _LOCALE.match(path)
    return "/" + m.group(1).lower() if m else ""


@dataclass
class FetchResult:
    status: int
    headers: dict
    body: bytes
    final_url: str

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, ip, port, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, ip, port, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _real_request(t: SafeTarget, method: str, headers: dict, body: bytes | None,
                  timeout: float, max_bytes: int) -> FetchResult:
    cls = _PinnedHTTPSConnection if t.scheme == "https" else _PinnedHTTPConnection
    conn = cls(t.host, t.ip, t.port, timeout)
    try:
        conn.request(method, t.path_qs, body=body, headers={"Host": t.host, **headers})
        resp = conn.getresponse()
        data = resp.read(max_bytes + 1)
        if len(data) > max_bytes:
            data = data[:max_bytes]
        return FetchResult(resp.status, {k.lower(): v for k, v in resp.getheaders()}, data, t.url)
    finally:
        conn.close()


def safe_fetch(
    url: str,
    *,
    method: str = "GET",
    headers: dict | None = None,
    body: bytes | None = None,
    timeout: float = 8.0,
    max_bytes: int = DEFAULT_MAX_BYTES,
    resolver: Resolver = default_resolver,
    _request: Callable[..., FetchResult] = _real_request,
) -> FetchResult:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "*/*", **(headers or {})}
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        t = validate_public_url(current, resolver)
        res = _request(t, method, hdrs, body, timeout, max_bytes)
        if res.status in (301, 302, 303, 307, 308) and res.headers.get("location"):
            nxt = urllib.parse.urljoin(current, res.headers["location"])
            if urllib.parse.urlsplit(nxt).netloc.lower() != urllib.parse.urlsplit(current).netloc.lower():
                hdrs = {k: v for k, v in hdrs.items() if k.lower() not in SENSITIVE_HEADERS}  # never leak creds cross-host
            current = nxt
            if res.status in (301, 302, 303):
                method, body = "GET", None
            continue
        res.final_url = current
        return res
    raise UnsafeUrlError("Too many redirects")
