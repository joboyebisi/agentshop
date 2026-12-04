import json
import time
from decimal import Decimal

import pytest

from agentmesh_common import catalog, negotiation as neg, ssrf, x402
from agentmesh_common.mcp import McpServer, ToolError
from agentmesh_common.signing import LocalSigner, canonical_json, sign_document, verify_document


# ---------- SSRF ----------
def res(ips):
    return lambda host, port: ips


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/", "http://[::1]/",
    "http://localhost/", "file:///etc/passwd", "ftp://example.com/", "https://user:pw@example.com/",
    "https://example.com:22/", "http://metadata.internal/", "http://[::ffff:127.0.0.1]/", "http://100.64.0.1/",
])
def test_ssrf_blocks(url):
    with pytest.raises(ssrf.UnsafeUrlError):
        ssrf.validate_public_url(url, res(["93.184.216.34"]))


def test_ssrf_blocks_hostname_resolving_private():
    with pytest.raises(ssrf.UnsafeUrlError):
        ssrf.validate_public_url("https://evil.example.com/", res(["93.184.216.34", "10.0.0.1"]))


def test_ssrf_allows_public_and_normalizes():
    assert ssrf.normalize_store_url("Shop.Example.com/path?x=1", res(["93.184.216.34"])) == "https://shop.example.com"


def test_safe_fetch_revalidates_redirects():
    calls = []

    def fake(t, method, headers, body, timeout, max_bytes):
        calls.append(t.url)
        return ssrf.FetchResult(302, {"location": "http://169.254.169.254/x"}, b"", t.url)

    with pytest.raises(ssrf.UnsafeUrlError):
        ssrf.safe_fetch("https://shop.example.com/", resolver=lambda h, p: ["93.184.216.34"] if "shop" in h else ["169.254.169.254"], _request=fake)
    assert calls == ["https://shop.example.com/"]


# ---------- signing ----------
def test_sign_verify_roundtrip_and_tamper():
    s = LocalSigner()
    doc = sign_document({"a": 1, "b": "x"}, s)
    assert verify_document(doc, s.public_key_pem())
    assert not verify_document({**doc, "a": 2}, s.public_key_pem())
    assert not verify_document(doc, LocalSigner().public_key_pem())
    assert canonical_json({"b": 1, "a": 2}) == b'{"a":2,"b":1}'


# ---------- x402 ----------
def test_usd_to_atomic():
    assert x402.usd_to_atomic("10.00") == "10000000"
    assert x402.usd_to_atomic(Decimal("0.01")) == "10000"
    with pytest.raises(x402.X402Error):
        x402.usd_to_atomic("0")


def test_x402_header_roundtrip_and_requirements_match():
    req = x402.build_requirements(network="eip155:84532", amount_atomic="10000", pay_to="0xabc")
    pr = x402.build_payment_required(resource_url="https://x/y", description="d", requirements=req)
    assert x402.b64_decode_json(x402.b64_encode_json(pr)) == pr
    assert x402.requirements_match({"accepted": req}, req)
    assert not x402.requirements_match({"accepted": {**req, "amount": "1"}}, req)
    with pytest.raises(x402.X402Error):
        x402.b64_decode_json("not base64!!")


def test_facilitator_client_paths():
    seen = []
    f = x402.FacilitatorClient("https://fac/", post=lambda u, b: seen.append((u, b)) or {"isValid": True})
    f.verify({"p": 1}, {"r": 1})
    f.settle({"p": 1}, {"r": 1})
    assert [u for u, _ in seen] == ["https://fac/verify", "https://fac/settle"]
    assert seen[0][1]["x402Version"] == 2


# ---------- negotiation ----------
CAT = {"A": {"priceMin": "10.00", "priceCurrency": "USD", "inStock": True, "stockCount": 100, "name": "A"},
       "B": {"priceMin": "20.00", "priceCurrency": "USD", "inStock": True, "stockCount": None, "name": "B"},
       "C": {"priceMin": "5.00", "priceCurrency": "USD", "inStock": True, "stockCount": 2, "name": "C"},
       "X": {"priceMin": "5.00", "priceCurrency": "USD", "inStock": False, "name": "X"}}


def test_price_lines_rejects_bad_carts():
    for items, code in [([], "invalid_cart"), ([{"sku": "A", "qty": 0}], "invalid_cart"),
                        ([{"sku": "A", "qty": True}], "invalid_cart"), ([{"sku": "Z", "qty": 1}], "unknown_sku"),
                        ([{"sku": "X", "qty": 1}], "out_of_stock"), ([{"sku": "C", "qty": 3}], "insufficient_stock"),
                        ([{"sku": "A", "qty": 1}, {"sku": "A", "qty": 1}], "invalid_cart")]:
        with pytest.raises(neg.QuoteError) as e:
            neg.price_lines(items, CAT)
        assert e.value.code == code


def test_negotiation_never_below_floor():
    lines = neg.price_lines([{"sku": "A", "qty": 20}, {"sku": "B", "qty": 5}, {"sku": "C", "qty": 1}], CAT)
    pol = neg.Policy(max_discount_percent=Decimal("10"))
    d = neg.evaluate(pol, lines, ask_percent=90)
    assert d.discount_percent == Decimal("10")
    assert d.discounted_total >= d.original_total * Decimal("0.90")


def test_negotiation_buyer_ask_below_eligible_and_min_order():
    lines = neg.price_lines([{"sku": "A", "qty": 5}], CAT)
    assert neg.evaluate(neg.Policy(), lines, ask_percent=3).discount_percent == Decimal("3")
    assert neg.evaluate(neg.Policy(), lines).discount_percent == Decimal("8")
    assert neg.evaluate(neg.Policy(min_order_value=Decimal("1000")), lines).discount_percent == 0
    assert neg.evaluate(neg.Policy(max_discount_percent=Decimal("0")), lines, ask_percent=50).discounted_total == Decimal("50.00")


def test_quote_sign_verify_expiry_and_store_binding():
    s = LocalSigner()
    lines = neg.price_lines([{"sku": "A", "qty": 3}], CAT)
    out = neg.issue_quote(store_id="s1", lines=lines, decision=neg.evaluate(neg.Policy(), lines), signer=s, now=1000)
    assert neg.verify_quote(out["token"], s, store_id="s1", now=1001)["discountPercent"] == "5"
    with pytest.raises(neg.QuoteError) as e:
        neg.verify_quote(out["token"], s, store_id="s1", now=1000 + 901)
    assert e.value.code == "quote_expired"
    with pytest.raises(neg.QuoteError):
        neg.verify_quote(out["token"], s, store_id="other", now=1001)
    forged = neg.decode_token(out["token"])
    forged["discountedTotal"] = "0.01"
    with pytest.raises(neg.QuoteError):
        neg.verify_quote(neg.encode_token(forged), s, store_id="s1", now=1001)
    with pytest.raises(neg.QuoteError):
        neg.verify_quote("garbage", s, store_id="s1")


# ---------- catalog ----------
def test_woo_parse_minor_units_and_sanitize():
    p = catalog.parse_woo_store_product({
        "id": 7, "name": "<b>Mug</b> &amp; Co", "description": "<p>Nice</p>", "sku": "",
        "prices": {"price": "1999", "currency_code": "EUR", "currency_minor_unit": 2},
        "images": [{"src": "https://x/i.png"}, {"src": "javascript:alert(1)"}], "is_in_stock": True})
    assert p["sku"] == "wc-7" and p["name"] == "Mug & Co" and p["priceMin"] == "19.99"
    assert p["priceCurrency"] == "EUR" and p["images"] == ["https://x/i.png"]


def test_normalize_rejects_unusable_and_hash_changes():
    assert catalog.normalize_product({"name": "x", "variants": [{"price": "abc"}]}) is None
    assert catalog.normalize_product({"name": "", "variants": [{"price": 1}]}) is None
    a = catalog.normalize_product({"name": "x", "variants": [{"price": 1}]})
    b = catalog.normalize_product({"name": "x", "variants": [{"price": 2}]})
    assert a["contentHash"] != b["contentHash"]
    out = catalog.normalize_product({"name": "x", "variants": [{"price": 1}], "stockCount": 0})
    assert out["inStock"] is False


def test_shopify_parse():
    p = catalog.parse_shopify_product({"handle": "tee", "title": "Tee", "body_html": "<p>d</p>", "images": [],
                                       "variants": [{"price": "25.00", "available": True, "title": "S"}]}, "https://s.com")
    assert p["sku"] == "tee" and p["priceMin"] == "25.00" and p["sourceUrl"] == "https://s.com/products/tee"


# ---------- MCP ----------
def test_mcp_flow():
    m = McpServer("t")

    @m.tool("echo", "echo", {"type": "object", "required": ["x"], "properties": {"x": {"type": "string"}}})
    def echo(a):
        if a["x"] == "bad":
            raise ToolError("nope")
        return {"x": a["x"]}

    def call(method, params=None, id_=1):
        s, b = m.handle(json.dumps({"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}))
        return s, b

    assert call("initialize", {"protocolVersion": "2025-06-18"})[1]["result"]["protocolVersion"] == "2025-06-18"
    assert call("tools/list")[1]["result"]["tools"][0]["name"] == "echo"
    assert call("tools/call", {"name": "echo", "arguments": {"x": "hi"}})[1]["result"]["structuredContent"] == {"x": "hi"}
    assert call("tools/call", {"name": "echo", "arguments": {"x": "bad"}})[1]["result"]["isError"] is True
    assert "error" in call("tools/call", {"name": "echo", "arguments": {}})[1]
    assert call("nope")[1]["error"]["code"] == -32601
    assert m.handle('{"jsonrpc":"2.0","method":"notifications/initialized"}') == (202, None)
    assert m.handle("{bad")[0] == 400
