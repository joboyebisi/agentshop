"""Deterministic product extraction from traditional web pages (no LLM needed).

Order of trust: schema.org JSON-LD > microdata > OpenGraph product tags > conservative heuristic
(one <h1>, one clear price, an add-to-cart control). The LLM is only used for pages these cannot read.
"""
import json
import re
import urllib.parse
from html.parser import HTMLParser

from .catalog import normalize_product

_LD = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)
_PRICE = re.compile(r"(?:(?P<cur1>[$€£])\s?|(?P<cur2>USD|EUR|GBP|NGN|CAD|AUD)\s?)(?P<amt>\d{1,3}(?:[,\s]\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)", re.I)
_SYMBOL = {"$": "USD", "€": "EUR", "£": "GBP"}
_CART = re.compile(r"add[\s-]*to[\s-]*(cart|bag|basket)|buy\s*now|add_to_cart", re.I)


def _slug(url: str) -> str:
    """Last path segment without extension: /products/key-fob.html -> key-fob."""
    seg = urllib.parse.urlsplit(url).path.rstrip("/").split("/")[-1]
    return re.sub(r"\.(html?|php|aspx?)$", "", seg, flags=re.I)


def _flatten(node):
    if isinstance(node, list):
        for n in node:
            yield from _flatten(n)
    elif isinstance(node, dict):
        yield node
        for k in ("@graph", "itemListElement", "mainEntity", "item"):
            if k in node:
                yield from _flatten(node[k])


def _is_type(node: dict, name: str) -> bool:
    t = node.get("@type")
    return name in (t if isinstance(t, list) else [t])


def _first(v):
    return v[0] if isinstance(v, list) and v else v


def _offer(node: dict) -> dict:
    o = _first(node.get("offers")) or {}
    if isinstance(o, dict) and o.get("@type") == "AggregateOffer":
        return {"price": o.get("lowPrice") or o.get("price"), "priceCurrency": o.get("priceCurrency"),
                "availability": _first(o.get("offers", {})).get("availability") if isinstance(o.get("offers"), (list, dict)) and _first(o.get("offers")) else o.get("availability")}
    return o if isinstance(o, dict) else {}


def _images(v) -> list[str]:
    out = []
    for i in (v if isinstance(v, list) else [v]):
        i = i.get("url") if isinstance(i, dict) else i
        if isinstance(i, str):
            out.append(i)
    return out


def from_json_ld(html: str, url: str) -> list[dict]:
    out = []
    for blob in _LD.findall(html):
        try:
            data = json.loads(blob.strip())
        except ValueError:
            continue
        for node in _flatten(data):
            if not _is_type(node, "Product"):
                continue
            o = _offer(node)
            avail = str(o.get("availability", ""))
            p = normalize_product({
                "sku": node.get("sku") or node.get("productID") or node.get("mpn") or _slug(url),
                "name": node.get("name"), "description": node.get("description"),
                "variants": [{"price": o.get("price"), "currency": o.get("priceCurrency") or "USD"}],
                "images": [urllib.parse.urljoin(url, i) for i in _images(node.get("image"))],
                "gtin": next((node[k] for k in ("gtin", "gtin13", "gtin12", "gtin14", "gtin8") if node.get(k)), None),
                "brand": (node.get("brand") or {}).get("name") if isinstance(node.get("brand"), dict) else node.get("brand"),
                "inStock": "OutOfStock" not in avail and "SoldOut" not in avail, "sourceUrl": url})
            if p:
                out.append(p)
    return out


class _Micro(HTMLParser):
    """Minimal microdata reader for itemtype=schema.org/Product."""

    def __init__(self):
        super().__init__()
        self.depth, self.in_product, self.props, self._cur = 0, False, {}, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.depth += 1
        if "itemtype" in a and a["itemtype"].rstrip("/").endswith("schema.org/Product") and not self.in_product:
            self.in_product, self._pdepth = True, self.depth
        if self.in_product and "itemprop" in a:
            prop = a["itemprop"]
            val = a.get("content") or a.get("src") or a.get("href")
            if val is not None:
                self.props.setdefault(prop, val)
            else:
                self._cur = prop

    def handle_data(self, data):
        if self._cur and data.strip():
            self.props.setdefault(self._cur, data.strip())
            self._cur = None

    def handle_endtag(self, tag):
        if self.in_product and self.depth == self._pdepth:
            self.in_product = False
        self.depth -= 1


def from_microdata(html: str, url: str) -> list[dict]:
    m = _Micro()
    try:
        m.feed(html)
    except Exception:  # noqa: BLE001
        return []
    pr = m.props
    if not pr.get("name"):
        return []
    price = re.sub(r"[^\d.]", "", str(pr.get("price", "")))
    p = normalize_product({"sku": pr.get("sku") or _slug(url), "name": pr["name"], "description": pr.get("description"),
                           "variants": [{"price": price or None, "currency": pr.get("priceCurrency", "USD")}],
                           "images": [urllib.parse.urljoin(url, pr["image"])] if pr.get("image") else [],
                           "inStock": "OutOfStock" not in str(pr.get("availability", "")), "sourceUrl": url})
    return [p] if p else []


def _meta(html: str, prop: str) -> str | None:
    m = re.search(r'<meta[^>]+(?:property|name)=["\']%s["\'][^>]*content=["\']([^"\']*)["\']' % re.escape(prop), html, re.I) or \
        re.search(r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\']%s["\']' % re.escape(prop), html, re.I)
    return m.group(1) if m else None


def from_opengraph(html: str, url: str) -> list[dict]:
    if (_meta(html, "og:type") or "") != "product" and not _meta(html, "product:price:amount"):
        return []
    p = normalize_product({
        "sku": _slug(url), "name": _meta(html, "og:title"), "description": _meta(html, "og:description"),
        "variants": [{"price": _meta(html, "product:price:amount") or _meta(html, "og:price:amount"),
                      "currency": _meta(html, "product:price:currency") or _meta(html, "og:price:currency") or "USD"}],
        "images": [urllib.parse.urljoin(url, _meta(html, "og:image"))] if _meta(html, "og:image") else [], "sourceUrl": url})
    return [p] if p else []


def heuristic(html: str, url: str) -> list[dict]:
    """Single-product page with one h1, one distinct price and a cart control. Conservative on purpose."""
    if not _CART.search(html):
        return []
    h1 = re.findall(r"<h1[^>]*>(.*?)</h1>", html, re.S | re.I)
    if len(h1) != 1:
        return []
    body = re.sub(r"<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", body)
    prices = {(m.group("cur1") or m.group("cur2")).upper() + re.sub(r"[,\s]", "", m.group("amt")) for m in _PRICE.finditer(text)}
    if len(prices) == 0 or len(prices) > 3:  # none, or a listing page with many prices
        return []
    # prefer a price near the cart button / "price" label, else the first
    m = _PRICE.search(text)
    cur = m.group("cur1") or m.group("cur2")
    img = _meta(html, "og:image") or (re.search(r'<img[^>]+src=["\']([^"\']+)', body, re.I) or [None, None])[1]
    desc = _meta(html, "og:description") or _meta(html, "description") or (re.search(r"<p[^>]*>(.*?)</p>", body, re.S | re.I) or [None, ""])[1]
    p = normalize_product({"sku": _slug(url) or None, "name": h1[0],
                           "description": desc, "variants": [{"price": re.sub(r"[,\s]", "", m.group("amt")), "currency": _SYMBOL.get(cur, cur.upper())}],
                           "images": [urllib.parse.urljoin(url, img)] if img else [], "sourceUrl": url,
                           "inStock": not re.search(r"out[\s-]of[\s-]stock|sold[\s-]out", text, re.I)})
    return [p] if p else []


def extract_page(html: str, url: str) -> tuple[list[dict], str | None]:
    """Return (products, method). method is None when nothing deterministic could be read."""
    for name, fn in (("json-ld", from_json_ld), ("microdata", from_microdata), ("opengraph", from_opengraph), ("heuristic", heuristic)):
        found = fn(html, url)
        if found:
            return found, name
    return [], None
