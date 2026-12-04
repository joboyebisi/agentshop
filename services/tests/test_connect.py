import base64
import hashlib
import hmac
import json
import urllib.parse

import pytest

from agentmesh_common import extract, sandbox
from agentmesh_common.directory import build_store_mcp
from agentmesh_common.ssrf import FetchResult
from conftest import FakeEvents, load_handler, make_store

merchant = load_handler("trust-verifier/oauth-handlers")
ingest = load_handler("ingestion/ingest-api")
agent = load_handler("trust-verifier/agent-manifest")
P = {"storeId": "st_test1"}


def ev(method, resource, body=None, path=None, sub=None, qs=None):
    e = {"httpMethod": method, "resource": resource, "pathParameters": path or {}, "queryStringParameters": qs,
         "body": json.dumps(body) if body is not None else None, "headers": {},
         "requestContext": {"domainName": "x.execute-api.us-east-1.amazonaws.com", "stage": "prod"}}
    if sub:
        e["requestContext"]["authorizer"] = {"claims": {"sub": sub}}
    return e


class Sfn:
    def __init__(self):
        self.started = []

    def start_execution(self, **kw):
        self.started.append(kw)


class Secrets:
    class exceptions:
        class ResourceExistsException(Exception):
            pass

    def __init__(self):
        self.s = {}

    def create_secret(self, Name, SecretString):
        self.s[Name] = SecretString

    def put_secret_value(self, SecretId, SecretString):
        self.s[SecretId] = SecretString

    def get_secret_value(self, SecretId):
        if SecretId not in self.s:
            raise KeyError(SecretId)
        return {"SecretString": self.s[SecretId]}


@pytest.fixture
def m(repo, signer):
    make_store(repo)
    st = type("S", (), {})()
    st.responses, st.calls, st.sfn, st.secrets = [], [], Sfn(), Secrets()

    def fetch(url, **kw):
        st.calls.append((url, kw))
        return st.responses.pop(0) if st.responses else FetchResult(404, {}, b"", url)

    merchant._state.clear()
    merchant._state.update(repo=repo, signer=signer, secrets=st.secrets, events=FakeEvents(), fetch=fetch, sfn=st.sfn, control=None, pay=None)
    return st


def call(method, resource, body=None, sub="user-1", qs=None, path=None):
    return merchant.lambda_handler(ev(method, resource, body, path=path if path is not None else P, sub=sub, qs=qs), None)


# ---------------- WooCommerce one-click ----------------
def test_woocommerce_one_click_flow(m, repo):
    r = call("POST", "/v1/stores/{storeId}/connect/woocommerce/start")
    url = json.loads(r["body"])["authUrl"]
    assert url.startswith("https://shop.example.com/wc-auth/v1/authorize?")
    q = dict(urllib.parse.parse_qsl(url.split("?", 1)[1]))
    assert q["scope"] == "read_write" and q["callback_url"].endswith("/v1/connectors/woocommerce/callback") and q["app_name"] == "AgentMesh"
    state = q["user_id"]
    # the merchant's own site posts keys back to our public callback
    keys = {"key_id": 1, "user_id": state, "consumer_key": "ck_abc", "consumer_secret": "cs_def", "key_permissions": "read_write"}
    m.responses.append(FetchResult(200, {}, b"[]", ""))
    r = call("POST", "/v1/connectors/woocommerce/callback", keys, sub=None, path={})
    assert r["statusCode"] == 200
    s = repo.get_store("st_test1")
    assert s["trustTier"] == "TIER_2_DOMAIN_VERIFIED" and s["ownerSub"] == "user-1" and s["fulfilmentConnector"] == "woocommerce"
    assert json.loads(m.secrets.s["/agentmesh/stores/st_test1/woocommerce"])["consumer_key"] == "ck_abc"
    assert json.loads(m.sfn.started[0]["input"])["useCredentials"] == "woocommerce"
    assert m.calls[-1][1]["headers"]["Authorization"] == "Basic " + base64.b64encode(b"ck_abc:cs_def").decode()
    # state is single use
    assert call("POST", "/v1/connectors/woocommerce/callback", keys, sub=None, path={})["statusCode"] == 400


def test_woocommerce_callback_rejects_forged_requests(m, repo):
    assert call("POST", "/v1/connectors/woocommerce/callback", {"user_id": "nope", "consumer_key": "ck_a", "consumer_secret": "cs_b",
                                                              "key_permissions": "read_write"}, sub=None, path={})["statusCode"] == 400
    state = dict(urllib.parse.parse_qsl(json.loads(call("POST", "/v1/stores/{storeId}/connect/woocommerce/start")["body"])["authUrl"].split("?", 1)[1]))["user_id"]
    m.responses.append(FetchResult(401, {}, b"", ""))  # keys do not work against the recorded origin
    r = call("POST", "/v1/connectors/woocommerce/callback", {"user_id": state, "consumer_key": "ck_a", "consumer_secret": "cs_b", "key_permissions": "read_write"}, sub=None, path={})
    assert r["statusCode"] == 422 and repo.get_store("st_test1")["trustTier"] == "TIER_1_UNCLAIMED" and not m.sfn.started
    assert call("POST", "/v1/stores/{storeId}/connect/woocommerce/start", sub=None)["statusCode"] == 401


def test_woocommerce_start_needs_https_and_blocks_taken_stores(m, repo):
    repo.update_store("st_test1", origin="http://shop.example.com")
    assert call("POST", "/v1/stores/{storeId}/connect/woocommerce/start")["statusCode"] == 422
    repo.update_store("st_test1", origin="https://shop.example.com", ownerSub="someone-else")
    assert call("POST", "/v1/stores/{storeId}/connect/woocommerce/start")["statusCode"] == 409


# ---------------- Shopify OAuth ----------------
def sign(params, secret="shh"):
    msg = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


def test_shopify_oauth_flow_and_hmac(m, repo):
    m.secrets.create_secret("/agentmesh/shopify-app", json.dumps({"client_id": "cid", "client_secret": "shh"}))
    r = call("POST", "/v1/stores/{storeId}/connect/shopify/start", {"shopDomain": "shop.myshopify.com"})
    q = dict(urllib.parse.parse_qsl(json.loads(r["body"])["authUrl"].split("?", 1)[1]))
    assert q["client_id"] == "cid" and "write_orders" in q["scope"]
    params = {"shop": "shop.myshopify.com", "code": "c1", "state": q["state"], "timestamp": "1"}
    bad = {**params, "hmac": "0" * 64}
    assert call("GET", "/v1/connectors/shopify/callback", sub=None, qs=bad, path={})["statusCode"] == 400
    good = {**params, "hmac": sign(params)}
    m.responses += [FetchResult(200, {}, b'{"access_token":"shpat_1"}', ""),
                    FetchResult(200, {}, json.dumps({"shop": {"domain": "shop.example.com", "myshopify_domain": "shop.myshopify.com"}}).encode(), "")]
    r = call("GET", "/v1/connectors/shopify/callback", sub=None, qs=good, path={})
    assert r["statusCode"] == 302 and r["headers"]["Location"].endswith("/dashboard/?id=st_test1&connected=shopify")
    assert repo.get_store("st_test1")["ownerSub"] == "user-1" and json.loads(m.sfn.started[0]["input"])["useCredentials"] == "shopify"
    assert json.loads(m.secrets.s["/agentmesh/stores/st_test1/shopify"])["access_token"] == "shpat_1"


def test_shopify_start_validates_shop_and_config(m):
    assert call("POST", "/v1/stores/{storeId}/connect/shopify/start", {"shopDomain": "evil.com"})["statusCode"] == 400
    assert call("POST", "/v1/stores/{storeId}/connect/shopify/start", {"shopDomain": "a.myshopify.com"})["statusCode"] == 503


# ---------------- authenticated imports ----------------
def test_woocommerce_v3_import_gets_real_stock_and_hides_drafts():
    items = [{"id": 5, "name": "Mug", "sku": "MUG-1", "price": "12.50", "status": "publish", "manage_stock": True, "stock_quantity": 7,
              "stock_status": "instock", "images": [{"src": "https://x/i.jpg"}], "permalink": "https://s.com/mug"},
             {"id": 6, "name": "Draft", "price": "1", "status": "draft"},
             {"id": 7, "name": "Gone", "price": "3", "status": "publish", "manage_stock": False, "stock_status": "outofstock"}]

    def f(url, **kw):
        assert kw["headers"]["Authorization"] == "Basic x"
        if "currencies" in url:
            return FetchResult(200, {}, b'{"code":"NGN"}', url)
        return FetchResult(200, {}, json.dumps(items).encode(), url)

    out = {p["sku"]: p for p in extract.extract_woocommerce_v3("https://s.com", "Basic x", f)}
    assert set(out) == {"MUG-1", "wc-7"} and out["MUG-1"]["stockCount"] == 7 and out["MUG-1"]["priceCurrency"] == "NGN"
    assert out["wc-7"]["inStock"] is False and out["MUG-1"]["sourceId"] == "5"


def test_shopify_admin_import_sums_tracked_inventory():
    items = [{"id": 1, "handle": "tee", "title": "Tee", "status": "active", "variants": [
        {"price": "20.00", "title": "S", "inventory_management": "shopify", "inventory_quantity": 3},
        {"price": "20.00", "title": "M", "inventory_management": "shopify", "inventory_quantity": 4}], "images": []}]

    def f(url, **kw):
        if "shop.json" in url:
            return FetchResult(200, {}, b'{"shop":{"currency":"GBP"}}', url)
        return FetchResult(200, {}, json.dumps({"products": items}).encode(), url)

    p = extract.extract_shopify_admin("s.myshopify.com", "https://s.com", "tok", "2025-07", f)[0]
    assert p["stockCount"] == 7 and p["priceCurrency"] == "GBP" and p["inStock"] is True


def test_blocked_credentials_raise_clearly():
    with pytest.raises(extract.SourceBlocked):
        extract.extract_woocommerce_v3("https://s.com", "Basic x", lambda u, **k: FetchResult(401 if "products" in u else 404, {}, b"", u))


# ---------------- sandbox ----------------
@pytest.fixture
def sbx(repo, signer, monkeypatch):
    store = make_store(repo)
    monkeypatch.setattr(ingest, "_repo", repo)
    monkeypatch.setattr(agent, "_repo", repo)
    monkeypatch.setattr(agent, "_signer", signer)
    return store


def rpc(token, method, params=None):
    e = ev("POST", "/v1/sandbox/{token}/mcp", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, path={"token": token})
    return json.loads(agent.lambda_handler(e, None)["body"])


def test_sandbox_is_issued_once_and_buys_with_test_money(repo, signer, sbx):
    r = ingest.lambda_handler(ev("POST", "/v1/stores/{storeId}/sandbox", {}, path=P)
                              | {"resource": "/v1/stores/{storeId}/sandbox"}, None)
    out = json.loads(r["body"])
    token = out["token"]
    assert r["statusCode"] == 200 and out["mcpUrl"].endswith(f"/v1/sandbox/{token}/mcp") and token.startswith("sbx_")
    assert json.loads(ingest.lambda_handler(ev("POST", "/v1/stores/{storeId}/sandbox", {}, path=P), None)["body"])["token"] == token
    assert {t["name"] for t in rpc(token, "tools/list")["result"]["tools"]} == {"search_catalog", "get_product", "negotiate_quote", "buy"}
    q = rpc(token, "tools/call", {"name": "negotiate_quote", "arguments": {"items": [{"sku": "MUG", "qty": 5}], "askPercent": 20}})["result"]["structuredContent"]
    res = rpc(token, "tools/call", {"name": "buy", "arguments": {"items": [{"sku": "MUG", "qty": 5}], "quoteToken": q["token"]}})["result"]["structuredContent"]
    assert res["status"] == "TEST_PAID" and res["total"] == "46.00" and res["saved"] == "4.00" and "No money moved" in res["note"]
    # nothing real changed
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 10 and repo.list_orders("st_test1") == []
    orders = json.loads(ingest.lambda_handler(ev("GET", "/v1/sandbox/{token}/orders", path={"token": token}), None)["body"])["orders"]
    assert [o["orderId"] for o in orders] == [res["orderId"]]


def test_sandbox_rejects_bad_tokens_forged_quotes_and_unready_stores(repo, signer, sbx):
    assert agent.lambda_handler(ev("POST", "/v1/sandbox/{token}/mcp", {}, path={"token": "sbx_nope"}), None)["statusCode"] == 404
    token = sandbox.get_or_create(repo, repo.get_store("st_test1"))
    bad = rpc(token, "tools/call", {"name": "buy", "arguments": {"items": [{"sku": "MUG", "qty": 1}], "quoteToken": "forged"}})["result"]
    assert bad["isError"] is True
    repo.update_store("st_test1", ingestionStatus="INGESTING")
    assert ingest.lambda_handler(ev("POST", "/v1/stores/{storeId}/sandbox", {}, path=P), None)["statusCode"] == 409
