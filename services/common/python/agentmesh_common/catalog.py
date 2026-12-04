"""Catalogue normalisation: turns WooCommerce / Shopify / LLM output into one safe shape."""
import hashlib
import html
import re
import urllib.parse
from decimal import Decimal, InvalidOperation

from .signing import canonical_json

MAX_NAME, MAX_DESC, MAX_IMAGES, MAX_VARIANTS = 200, 2000, 10, 50
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def strip_html(s: str | None) -> str:
    return _WS.sub(" ", html.unescape(_TAG.sub(" ", s or ""))).strip()


def slugify(text: str, max_len: int = 48) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:max_len].strip("-")) or "store"


def clean_sku(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw)).strip("-")[:64]


def _gtin(v) -> str | None:
    """Valid GTIN-8/12/13/14 (digits only, GS1 check digit). Anything else is dropped rather than trusted."""
    d = re.sub(r"\D", "", str(v or ""))
    if len(d) not in (8, 12, 13, 14):
        return None
    body, check = d[:-1], int(d[-1])
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(body)))
    return d if (10 - total % 10) % 10 == check else None


def _price(v) -> Decimal | None:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    return d.quantize(Decimal("0.01")) if d >= 0 and d < Decimal("1000000") else None


def _images(urls) -> list[str]:
    out = []
    for u in urls or []:
        if isinstance(u, str) and urllib.parse.urlsplit(u).scheme in ("http", "https") and len(u) <= 2048:
            out.append(u)
    return out[:MAX_IMAGES]


def normalize_product(raw: dict) -> dict | None:
    """Validate and normalise a product. Returns None if unusable (no name or no valid price)."""
    name = strip_html(raw.get("name"))[:MAX_NAME]
    variants = []
    for v in (raw.get("variants") or [])[:MAX_VARIANTS]:
        p = _price(v.get("price"))
        if p is None:
            continue
        cur = str(v.get("currency") or "USD").upper()
        variants.append({"price": str(p), "currency": cur if re.fullmatch(r"[A-Z]{3}", cur) else "USD",
                         "attributes": {str(k)[:50]: str(val)[:100] for k, val in (v.get("attributes") or {}).items()
                                        if val is not None}})
    sku = clean_sku(raw.get("sku") or name)
    if not name or not variants or not sku:
        return None
    stock = raw.get("stockCount")
    stock = int(stock) if isinstance(stock, (int, float)) and not isinstance(stock, bool) and stock >= 0 else None
    prod = {
        "sku": sku, "name": name, "description": strip_html(raw.get("description"))[:MAX_DESC],
        "sourceId": str(raw["sourceId"])[:40] if raw.get("sourceId") is not None else None,
        "category": (strip_html(str(raw["category"]))[:80] or None) if raw.get("category") else None,
        "tags": [strip_html(str(t))[:40] for t in (raw.get("tags") or [])[:10] if str(t).strip()],
        "gtin": _gtin(raw.get("gtin")), "brand": (strip_html(str(raw["brand"]))[:80] or None) if raw.get("brand") else None,
        "variants": variants, "images": _images(raw.get("images")),
        "inStock": bool(raw.get("inStock", True)) and (stock is None or stock > 0),
        "stockCount": stock,
        "priceMin": str(min(Decimal(v["price"]) for v in variants)),
        "priceCurrency": variants[0]["currency"],
        "sourceUrl": raw.get("sourceUrl") if str(raw.get("sourceUrl", "")).startswith(("http://", "https://")) else None,
    }
    prod["contentHash"] = content_hash(prod)
    return prod


def content_hash(prod: dict) -> str:
    keys = ("name", "description", "variants", "images", "inStock", "stockCount", "gtin", "brand", "category")
    return hashlib.sha256(canonical_json({k: prod.get(k) for k in keys})).hexdigest()


def parse_woo_store_product(item: dict) -> dict | None:
    prices = item.get("prices") or {}
    minor = int(prices.get("currency_minor_unit", 2) or 0)
    try:
        price = Decimal(str(prices.get("price", "0"))) / (Decimal(10) ** minor)
    except InvalidOperation:
        return None
    attrs = {a.get("name", ""): ", ".join(t.get("name", "") for t in a.get("terms", []))
             for a in item.get("attributes", []) if a.get("name")}
    low = item.get("low_stock_remaining")
    return normalize_product({
        "sku": item.get("sku") or f"wc-{item.get('id')}", "name": item.get("name"),
        "description": item.get("description") or item.get("short_description"),
        "variants": [{"price": price, "currency": prices.get("currency_code", "USD"), "attributes": attrs}],
        "images": [i.get("src") for i in item.get("images", [])],
        "inStock": item.get("is_in_stock", True), "stockCount": low, "sourceUrl": item.get("permalink"),
        "sourceId": item.get("id"),
    })


def parse_shopify_product(item: dict, origin: str, currency: str = "USD") -> dict | None:
    variants = [{"price": v.get("price"), "currency": currency,
                 "attributes": {"title": v.get("title")} if v.get("title") not in (None, "Default Title") else {}}
                for v in item.get("variants", [])]
    return normalize_product({
        "sku": item.get("handle") or f"shopify-{item.get('id')}", "name": item.get("title"),
        "description": item.get("body_html"), "variants": variants,
        "images": [i.get("src") for i in item.get("images", [])],
        "inStock": any(v.get("available", True) for v in item.get("variants", [])),
        "gtin": next((v.get("barcode") for v in item.get("variants", []) if v.get("barcode")), None), "brand": item.get("vendor"),
        "category": item.get("product_type"), "tags": item.get("tags") if isinstance(item.get("tags"), list) else
        [t.strip() for t in str(item.get("tags") or "").split(",")],
        "sourceUrl": f"{origin}/products/{item.get('handle')}" if item.get("handle") else None,
    })


def embed_text(prod: dict) -> str:
    head = " ".join(x for x in (prod.get("brand"), prod.get("category")) if x)
    return f"{prod['name']}. {head}. {prod.get('description', '')[:500]}".replace(". .", ".").strip()


def parse_woo_v3_product(item: dict, currency: str = "USD", origin: str = "") -> dict | None:
    """WooCommerce REST v3 (authenticated): real stock quantities and visibility."""
    if item.get("status") not in (None, "publish") or item.get("catalog_visibility") == "hidden":
        return None
    price = item.get("price") or item.get("regular_price")
    stock_status = item.get("stock_status", "instock")
    stock = item.get("stock_quantity") if item.get("manage_stock") else None
    attrs = {a.get("name", ""): ", ".join(a.get("options", [])) for a in item.get("attributes", []) if a.get("name")}
    return normalize_product({
        "sku": item.get("sku") or f"wc-{item.get('id')}", "name": item.get("name"),
        "description": item.get("description") or item.get("short_description"),
        "variants": [{"price": price, "currency": currency, "attributes": attrs}],
        "images": [i.get("src") for i in item.get("images", [])], "stockCount": stock, "gtin": item.get("global_unique_id"),
        "brand": next((b.get("name") for b in item.get("brands", []) if b.get("name")), None),
        "inStock": stock_status != "outofstock", "sourceUrl": item.get("permalink"), "sourceId": item.get("id")})


def parse_shopify_admin_product(item: dict, origin: str, currency: str = "USD") -> dict | None:
    """Shopify Admin REST: variants carry inventory_quantity."""
    if item.get("status") not in (None, "active"):
        return None
    variants, stock, tracked = [], 0, False
    for v in item.get("variants", []):
        variants.append({"price": v.get("price"), "currency": currency,
                         "attributes": {"title": v.get("title")} if v.get("title") not in (None, "Default Title") else {}})
        if v.get("inventory_management") == "shopify" and v.get("inventory_quantity") is not None:
            tracked, stock = True, stock + max(0, int(v["inventory_quantity"]))
    return normalize_product({
        "sku": item.get("handle") or f"shopify-{item.get('id')}", "name": item.get("title"), "description": item.get("body_html"),
        "variants": variants, "images": [i.get("src") for i in item.get("images", [])], "brand": item.get("vendor"),
        "gtin": next((v.get("barcode") for v in item.get("variants", []) if v.get("barcode")), None),
        "stockCount": stock if tracked else None, "inStock": (stock > 0) if tracked else True,
        "sourceUrl": f"{origin}/products/{item.get('handle')}" if item.get("handle") else None, "sourceId": item.get("id")})