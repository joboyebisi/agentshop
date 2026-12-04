"""Platform detection: WooCommerce | Shopify | generic HTML (AC-1.1). All fetches are SSRF-safe.

Every result carries human-readable `evidence`, so the merchant sees *why* we think their site runs on a platform
(for example a Shopify store on its own domain behind Cloudflare), instead of a bare label.
"""
import html
import json
import re
import time
from typing import Callable

from .ssrf import FetchResult, UnsafeUrlError, safe_fetch

Fetch = Callable[..., FetchResult]

WOO_HTML = re.compile(r"woocommerce|/wp-content/plugins/woocommerce|wc-block", re.I)
SHOPIFY_HTML = re.compile(r"cdn\.shopify\.com|Shopify\.theme|myshopify\.com", re.I)
MYSHOPIFY = re.compile(r"([a-z0-9][a-z0-9-]{0,60}\.myshopify\.com)", re.I)
OTHER = {  # builders we cannot read through an API; crawled as custom websites
    "Wix": re.compile(r"static\.wixstatic\.com|wix\.com/", re.I), "Squarespace": re.compile(r"squarespace\.com|static1\.squarespace", re.I),
    "BigCommerce": re.compile(r"bigcommerce\.com|cdn11\.bigcommerce", re.I), "Magento": re.compile(r"Magento_|mage/cookies|/static/version\d+/", re.I),
    "Webflow": re.compile(r"webflow\.com|wf-page", re.I), "Ecwid": re.compile(r"app\.ecwid\.com", re.I),
    "PrestaShop": re.compile(r"prestashop", re.I), "Squarespace Commerce": re.compile(r"Static\.SQUARESPACE_CONTEXT", re.I),
}


def _json(res: FetchResult):
    try:
        return json.loads(res.text)
    except Exception:
        return None


def detect_platform(origin: str, fetch: Fetch = safe_fetch, budget_s: float = 8.0) -> dict:
    """Returns {platform, confidence, signals, evidence, siteName, hostedOn?, cdn?, reachable}. Never raises on remote failure."""
    deadline = time.monotonic() + budget_s
    signals: list[str] = []
    evidence: list[str] = []

    def get(path: str, **kw) -> FetchResult | None:
        left = deadline - time.monotonic()
        if left <= 0.5:
            return None
        try:
            return fetch(origin + path, timeout=min(4.0, left), max_bytes=kw.pop("max_bytes", 300_000), **kw)
        except (UnsafeUrlError, OSError, TimeoutError):
            return None

    home = get("/", max_bytes=400_000)
    body = home.text if home and home.status == 200 else ""
    site_name = None
    m = re.search(r"<title[^>]*>([^<]{1,120})</title>", body, re.I)
    if m:
        site_name = re.sub(r"\s+", " ", html.unescape(m.group(1))).strip()
    cdn = None
    if home:
        server = (home.headers.get("server") or "").lower()
        cdn = "Cloudflare" if "cloudflare" in server else "Fastly" if home.headers.get("x-served-by") else None
    out = {"siteName": site_name, "reachable": bool(body), "cdn": cdn}

    r = get("/wp-json/wc/store/v1/products?per_page=1")
    d = _json(r) if r and r.status == 200 else None
    if isinstance(d, list):
        evidence.append("The WooCommerce Store API (/wp-json/wc/store/v1/products) answered with products")
        if re.search(r"/wp-content/", body):
            evidence.append("Pages load WordPress theme files (/wp-content/)")
        return {**out, "platform": "woocommerce", "confidence": 0.98, "signals": ["wc-store-api"], "evidence": evidence}

    r = get("/products.json?limit=1")
    d = _json(r) if r and r.status == 200 else None
    shop = (MYSHOPIFY.search(body).group(1).lower() if MYSHOPIFY.search(body) else None)
    if isinstance(d, dict) and "products" in d:
        evidence.append("/products.json returned Shopify's product feed, an endpoint only Shopify serves")
        if shop:
            evidence.append(f"The page names its Shopify shop: {shop}")
        n = len(re.findall(r"cdn\.shopify\.com", body))
        if n:
            evidence.append(f"The homepage loads {n} files from cdn.shopify.com")
        if cdn:
            evidence.append(f"It runs on its own domain behind {cdn}, so the address does not look like Shopify")
        return {**out, "platform": "shopify", "confidence": 0.98, "signals": ["products.json"], "evidence": evidence,
                "hostedOn": f"Shopify ({shop})" if shop else "Shopify"}

    if WOO_HTML.search(body):
        evidence.append("The homepage includes WooCommerce scripts, but its product API is not public")
        return {**out, "platform": "woocommerce", "confidence": 0.6, "signals": ["woo-html"], "evidence": evidence}
    if SHOPIFY_HTML.search(body):
        evidence.append("The homepage loads Shopify files, but its product feed is not public")
        return {**out, "platform": "shopify", "confidence": 0.6, "signals": ["shopify-html"], "evidence": evidence,
                "hostedOn": f"Shopify ({shop})" if shop else "Shopify"}
    builder = next((name for name, rx in OTHER.items() if rx.search(body)), None)
    if builder:
        evidence.append(f"The site looks like it is built with {builder}; I will read its product pages directly")
        signals.append(f"builder:{builder.lower()}")
    elif body:
        evidence.append("No store platform detected; I will read the product pages directly")
    return {**out, "platform": "html", "confidence": 0.9 if body else 0.3, "signals": signals or (["homepage-ok"] if body else ["unreachable"]),
            "evidence": evidence, **({"hostedOn": builder} if builder else {})}
