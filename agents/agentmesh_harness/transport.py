"""Transport abstraction so the same agents run against real HTTP or in-process handlers."""
import json
from dataclasses import dataclass, field
from typing import Protocol


class TransportError(Exception):
    """Network-level failure (timeout, connection reset). Safe to retry idempotent calls."""


@dataclass
class Response:
    status: int
    headers: dict = field(default_factory=dict)
    body: bytes = b""

    def json(self):
        return json.loads(self.body or b"null")

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class Transport(Protocol):
    def request(self, method: str, url: str, headers: dict | None = None, body: bytes | None = None) -> Response: ...


class HttpTransport:
    """Real HTTP using the SSRF-safe fetcher (buyer agents run in the cloud and follow store-supplied URLs)."""

    def __init__(self, timeout: float = 20.0, max_bytes: int = 2_000_000):
        self.timeout, self.max_bytes = timeout, max_bytes

    def request(self, method, url, headers=None, body=None) -> Response:
        from agentmesh_common.ssrf import UnsafeUrlError, safe_fetch

        try:
            r = safe_fetch(url, method=method, headers=headers, body=body, timeout=self.timeout, max_bytes=self.max_bytes)
        except UnsafeUrlError as e:
            raise TransportError(f"blocked URL: {e}")
        except (OSError, TimeoutError) as e:
            raise TransportError(str(e))
        return Response(r.status, r.headers, r.body)
