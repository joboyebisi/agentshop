import base64
import json

import pytest

from agentmesh_common import extract, x402
from agentmesh_common.directory import Directory, build_directory_mcp, build_store_mcp
from agentmesh_common.service import get_manifest
from agentmesh_common.signing import verify_document
from agentmesh_common.ssrf import FetchResult
from conftest import FakeEvents, load_handler, make_store

ingest = load_handler("ingestion/ingest-api")
prov = load_handler("ingestion/store-provisioner")
sync = load_handler("ingestion/delta-sync")
agent = load_handler("trust-verifier/agent-manifest")
merchant = load_handler("trust-verifier/oauth-handlers")
fiat = load_handler("payments-seller/fiat-handler")
sweeper = load_handler("payments-seller/order-sweeper")
pusher = load_handler("fulfilment-bridge/order-pusher")


def ev(method, resource, body=None, path=None, sub=None, qs=None, headers=None):
    e = {"httpMethod": method, "resource": resource, "pathParameters": path or {}, "queryStringParameters": qs,
         "body": json.dumps(body) if body is not None else None, "headers": headers or {},
         "requestContext": {"domainName": "x1.execute-api.us-east-1.amazonaws.com", "stage": "prod"}}
    if sub:
        e["requestContext"]["authorizer"] = {"claims": {"sub": sub}}
    return e


def jb(r):
    return json.loads(r["body"]) if r["body"] else None


# ---------------- ingest API ----------------
class FakeSfn:
    def __init__(self):
        self.started = []

    def start_execution(self, **kw):
        self.started.append(kw)


@pytest.fixture
def ing(repo, monkeypatch):
    sfn = FakeSfn()
    monkeypatch.setattr(ingest, "_repo", repo)
    monkeypatch.setattr(ingest, "_sfn", sfn)
    monkeypatch.setattr(ingest, "normalize_store_url", lambda u: "https://" + u.replace("https://", "").split("/")[0])
    monkeypatch.setattr(ingest, "detect_platform", lambda o: {"platform": "woocommerce", "confidence": .98, "signals": [], "siteName": "Acme | Home"})
    return sfn


def test_ingest_creates_store_starts_workflow_and_dedupes(repo, ing):
    r = ingest.lambda_handler(ev("POST", "/v1/stores/ingest", {"url": "https://www.acme.com", "email": "Boss@Acme.com"}), None)
    b = jb(r)
    assert r["statusCode"] == 202 and b["platform"] == "woocommerce" and b["ingestionStatus"] == "INGESTING"
    assert b["name"] == "Acme" and b["agentEndpoint"].startswith("https://x1.execute-api.us-east-1.amazonaws.com/prod/v1/agents/st_")
    assert len(ing.started) == 1 and json.loads(ing.started[0]["input"])["platform"] == "woocommerce"
    assert repo.get_store(b["storeId"])["merchantEmail"] == "boss@acme.com"
    r2 = ingest.lambda_handler(ev("POST", "/v1/stores/ingest", {"url": "https://www.acme.com"}), None)
    assert r2["statusCode"] == 200 and jb(r2)["storeId"] == b["storeId"] and jb(r2)["existing"] and len(ing.started) == 1


def test_ingest_failed_store_restarts(repo, ing):
    b = jb(ingest.lambda_handler(ev("POST", "/v1/stores/ingest", {"url": "https://acme.com"}), None))
    repo.update_store(b["storeId"], ingestionStatus="FAILED", ingestionError="boom")
    ingest.lambda_handler(ev("POST", "/v1/stores/ingest", {"url": "https://acme.com"}), None)
    assert len(ing.started) == 2 and repo.get_store(b["storeId"])["ingestionStatus"] == "INGESTING"


def test_ingest_validation(repo, ing, monkeypatch):
    for body in ({}, {"url": 5}, {"url": "https://a.com", "email": "nope"}):
        assert ingest.lambda_handler(ev("POST", "/v1/stores/ingest", body), None)["statusCode"] == 400
    monkeypatch.undo()
    monkeypatch.setattr(ingest, "_repo", repo)
    r = ingest.lambda_handler(ev("POST", "/v1/stores/ingest", {"url": "http://169.254.169.254/"}), None)
    assert r["statusCode"] == 400 and jb(r)["error"] == "invalid_url"
    assert ingest.lambda_handler({"httpMethod": "POST", "body": "{bad"}, None)["statusCode"] == 400


def test_ingest_status_endpoint(repo, ing):
    b = jb(ingest.lambda_handler(ev("POST", "/v1/stores/ingest", {"url": "https://acme.com"}), None))
    r = ingest.lambda_handler(ev("GET", "/v1/stores/{storeId}", path={"storeId": b["storeId"]}), None)
    assert r["statusCode"] == 200 and jb(r)["storeId"] == b["storeId"]
    assert ingest.lambda_handler(ev("GET", "/v1/stores/{storeId}", path={"storeId": "st_none"}), None)["statusCode"] == 404


# ---------------- provisioner ----------------
class FakeS3:
    def __init__(self, products):
        self.products = products

    def get_object(self, **kw):
        import io
        return {"Body": io.BytesIO(json.dumps(self.products).encode())}


def prod(sku, price="10.00", **kw):
    return {"sku": sku, "name": sku.title(), "description": "d", "variants": [{"price": price, "currency": "USD", "attributes": {}}],
            "images": [], "inStock": True, "stockCount": None, "priceMin": price, "priceCurrency": "USD",
            "contentHash": f"{sku}-{price}", **kw}


def test_provision_then_delta_sync_only_writes_changes(repo, signer):
    repo.put_store({"storeId": "st_p", "origin": "https://p.com", "domain": "p.com", "name": "P", "platform": "html", "slug": "p-1",
                    "apiBase": "https://api.test/prod", "trustTier": "TIER_1_UNCLAIMED", "ingestionStatus": "INGESTING", "createdAt": "2025-01-01"})
    ev1 = {"storeId": "st_p", "productsKey": "k"}
    out = prov.lambda_handler(ev1, None, repo=repo, s3=FakeS3([prod("a"), prod("b")]), signer=signer)
    assert sorted(out["changedSkus"]) == ["a", "b"] and repo.get_store("st_p")["ingestionStatus"] == "COMPLETE"
    assert repo.get_store("st_p")["GSI3PK"] == "STORES" and repo.get_store("st_p")["productCount"] == 2
    out = prov.lambda_handler(ev1, None, repo=repo, s3=FakeS3([prod("a", "12.00"), prod("c")]), signer=signer)
    assert sorted(out["changedSkus"]) == ["a", "c"] and out["removedSkus"] == ["b"]
    prods = {p["sku"]: p for p in repo.list_products("st_p")}
    assert prods["a"]["priceMin"] == "12.00" and prods["b"]["removed"] and prods["b"]["inStock"] is False
    out = prov.lambda_handler(ev1, None, repo=repo, s3=FakeS3([prod("a", "12.00"), prod("c")]), signer=signer)
    assert out["changedSkus"] == [] and out["removedSkus"] == []


def test_provision_failure_marks_store_failed(repo):
    repo.put_store({"storeId": "st_f", "origin": "https://f.com", "domain": "f.com", "ingestionStatus": "INGESTING"})
    prov.lambda_handler({"storeId": "st_f", "action": "fail", "error": {"Error": "NoProductsFound",
                        "Cause": json.dumps({"errorMessage": "No purchasable products were found"})}}, None, repo=repo)
    s = repo.get_store("st_f")
    assert s["ingestionStatus"] == "FAILED" and "No purchasable" in s["ingestionError"]


def test_failed_delta_sync_keeps_live_store_online(repo):
    make_store(repo, "st_live")
    prov.lambda_handler({"storeId": "st_live", "action": "fail", "deltaSync": True,
                         "error": {"Error": "NoProductsFound", "Cause": "site down"}}, None, repo=repo)
    s = repo.get_store("st_live")
    assert s["ingestionStatus"] == "COMPLETE" and s["lastSyncError"] == "site down"


def test_delta_sync_dispatches_only_complete_stores(repo):
    make_store(repo, "st_a")
    make_store(repo, "st_b", ingestionStatus="INGESTING")
    sfn = FakeSfn()
    out = sync.lambda_handler({}, None, repo=repo, sfn=sfn)
    assert out["started"] == 1 and json.loads(sfn.started[0]["input"])["deltaSync"] is True


# ---------------- manifest / trust ----------------
def test_manifest_is_signed_cached_and_resigned_on_trust_change(repo, signer):
    store = make_store(repo)
    m1 = get_manifest(repo, store, signer)
    assert verify_document(m1, signer.public_key_pem()) and m1["trustTier"] == "TIER_1_UNCLAIMED"
    assert get_manifest(repo, store, signer) == m1  # cached
    repo.update_store("st_test1", trustTier="TIER_2_DOMAIN_VERIFIED")
    m2 = get_manifest(repo, repo.get_store("st_test1"), signer)
    assert m2["trustTier"] == "TIER_2_DOMAIN_VERIFIED" and verify_document(m2, signer.public_key_pem())
    assert not verify_document({**m2, "trustTier": "TIER_1_UNCLAIMED"}, signer.public_key_pem())


@pytest.fixture
def ag(repo, signer, monkeypatch):
    monkeypatch.setattr(agent, "_repo", repo)
    monkeypatch.setattr(agent, "_signer", signer)
    make_store(repo)


P = {"storeId": "st_test1"}


def test_agent_api_manifest_catalog_quote_mcp(repo, signer, ag):
    r = agent.lambda_handler(ev("GET", "/v1/agents/{storeId}/.well-known/agent.json", path=P), None)
    assert r["statusCode"] == 200 and verify_document(jb(r), signer.public_key_pem())
    r = agent.lambda_handler(ev("GET", "/v1/agents/{storeId}/catalog", path=P, qs={"q": "mug"}), None)
    assert [p["sku"] for p in jb(r)["products"]] == ["MUG"]
    r = agent.lambda_handler(ev("GET", "/v1/agents/{storeId}/catalog/{sku}", path={**P, "sku": "NOPE"}), None)
    assert r["statusCode"] == 404
    r = agent.lambda_handler(ev("POST", "/v1/agents/{storeId}/quote", {"items": [{"sku": "MUG", "qty": 10}], "askPercent": 20}, path=P), None)
    q = jb(r)
    assert r["statusCode"] == 200 and q["quote"]["discountPercent"] == "12" and q["quote"]["discountedTotal"] == "88.00"
    assert verify_document(q["quote"], signer.public_key_pem())
    mcp = lambda m, p=None: jb(agent.lambda_handler(ev("POST", "/v1/agents/{storeId}/mcp", {"jsonrpc": "2.0", "id": 1, "method": m, "params": p or {}}, path=P), None))
    names = {t["name"] for t in mcp("tools/list")["result"]["tools"]}
    assert names == {"search_catalog", "get_product", "negotiate_quote", "create_checkout"}
    out = mcp("tools/call", {"name": "create_checkout", "arguments": {"items": [{"sku": "TEE", "qty": 2}]}})["result"]["structuredContent"]
    assert out["total"] == "50.00" and out["ordersEndpoint"].endswith("/v1/agents/st_test1/orders") and "x402" in out["paymentRails"]
    bad = mcp("tools/call", {"name": "get_product", "arguments": {"sku": "NOPE"}})["result"]
    assert bad["isError"] is True


def test_agent_api_requires_live_store(repo, ag):
    repo.update_store("st_test1", ingestionStatus="INGESTING")
    assert agent.lambda_handler(ev("GET", "/v1/agents/{storeId}/catalog", path=P), None)["statusCode"] == 409
    assert agent.lambda_handler(ev("GET", "/v1/agents/{storeId}/catalog", path={"storeId": "st_x"}), None)["statusCode"] == 404


# ---------------- merchant API ----------------
class FakeSecrets:
    class exceptions:
        class ResourceExistsException(Exception):
            pass

    def __init__(self):
        self.store = {}

    def create_secret(self, Name, SecretString):
        self.store[Name] = SecretString

    def put_secret_value(self, SecretId, SecretString):
        self.store[SecretId] = SecretString

    def get_secret_value(self, SecretId):
        return {"SecretString": self.store[SecretId]}


@pytest.fixture
def m(repo, signer):
    make_store(repo)
    log = []
    holder = type("H", (), {})()
    holder.responses, holder.fetched = [], log

    def fetch(url, **kw):
        log.append((url, kw))
        return holder.responses.pop(0) if holder.responses else FetchResult(404, {}, b"", url)

    merchant._state.clear()
    merchant._state.update(repo=repo, signer=signer, secrets=FakeSecrets(), events=FakeEvents(), fetch=fetch, control=None, pay=None)
    holder.state = merchant._state
    return holder


def mc(method, route, body=None, sub="user-1", path=None):
    return merchant.lambda_handler(ev(method, route, body, path={"storeId": "st_test1", **(path or {})}, sub=sub), None)


def test_merchant_requires_auth(m):
    assert merchant.lambda_handler(ev("POST", "/v1/stores/{storeId}/verify/dns/start", path=P), None)["statusCode"] == 401


def test_dns_verification_grants_tier2_and_flags_escrow(m, repo, signer):
    # an escrowed order exists before the claim
    repo.reserve_order({"orderId": "o1", "storeId": "st_test1", "status": "PENDING", "total": "10.00", "escrow": True, "items": []})
    repo.update_order("st_test1", "o1", status="SETTLED")
    r = mc("POST", "/v1/stores/{storeId}/verify/dns/start")
    rec = jb(r)
    assert rec["recordName"] == "_agentmesh-verify.shop.example.com" and rec["recordValue"].startswith("agentmesh-verify=")
    m.responses.append(FetchResult(200, {}, json.dumps({"Answer": [{"type": 16, "data": '"nothing"'}]}).encode(), ""))
    assert mc("POST", "/v1/stores/{storeId}/verify/dns")["statusCode"] == 422
    m.responses.append(FetchResult(200, {}, json.dumps({"Answer": [{"type": 16, "data": f'"{rec["recordValue"]}"'}]}).encode(), ""))
    r = mc("POST", "/v1/stores/{storeId}/verify/dns")
    assert r["statusCode"] == 200 and jb(r)["trustTier"] == "TIER_2_DOMAIN_VERIFIED"
    s = repo.get_store("st_test1")
    assert s["ownerSub"] == "user-1" and repo.get_order("st_test1", "o1")["payoutStatus"] == "PAYOUT_PENDING"
    assert verify_document(get_manifest(repo, s, signer), signer.public_key_pem())
    # someone else cannot take it over
    assert mc("POST", "/v1/stores/{storeId}/verify/dns/start", sub="attacker")["statusCode"] == 409
    assert mc("GET", "/v1/stores/{storeId}/settings", sub="attacker")["statusCode"] == 403


def test_dns_check_without_start_and_other_user_token(m):
    assert mc("POST", "/v1/stores/{storeId}/verify/dns")["statusCode"] == 409


def test_woocommerce_connect_validates_and_stores_secret(m, repo):
    assert mc("POST", "/v1/stores/{storeId}/connect/woocommerce", {"consumerKey": "x", "consumerSecret": "y"})["statusCode"] == 400
    m.responses.append(FetchResult(401, {}, b"", ""))
    assert mc("POST", "/v1/stores/{storeId}/connect/woocommerce", {"consumerKey": "ck_1", "consumerSecret": "cs_1"})["statusCode"] == 422
    m.responses.append(FetchResult(200, {}, b"[]", ""))
    r = mc("POST", "/v1/stores/{storeId}/connect/woocommerce", {"consumerKey": "ck_1", "consumerSecret": "cs_1"})
    assert r["statusCode"] == 200 and repo.get_store("st_test1")["trustTier"] == "TIER_2_DOMAIN_VERIFIED"
    assert json.loads(m.state["secrets"].store["/agentmesh/stores/st_test1/woocommerce"])["consumer_key"] == "ck_1"
    assert m.fetched[-1][1]["headers"]["Authorization"].startswith("Basic ")
    assert "ck_1" not in r["body"]


def test_shopify_connect_requires_matching_domain(m, repo):
    bad = {"shopDomain": "evil.myshopify.com", "accessToken": "shpat_x"}
    m.responses.append(FetchResult(200, {}, json.dumps({"shop": {"domain": "other.com", "myshopify_domain": "evil.myshopify.com"}}).encode(), ""))
    assert mc("POST", "/v1/stores/{storeId}/connect/shopify", bad)["statusCode"] == 422
    m.responses.append(FetchResult(200, {}, json.dumps({"shop": {"domain": "shop.example.com", "myshopify_domain": "evil.myshopify.com"}}).encode(), ""))
    assert mc("POST", "/v1/stores/{storeId}/connect/shopify", bad)["statusCode"] == 200
    assert mc("POST", "/v1/stores/{storeId}/connect/shopify", {"shopDomain": "a.evil.com", "accessToken": "x"})["statusCode"] == 400


def test_settings_validation(m, repo):
    repo.update_store("st_test1", ownerSub="user-1")
    assert mc("PUT", "/v1/stores/{storeId}/settings", {"maxDiscountPercent": 99})["statusCode"] == 400
    assert mc("PUT", "/v1/stores/{storeId}/settings", {"payoutWallet": "nope"})["statusCode"] == 400
    r = mc("PUT", "/v1/stores/{storeId}/settings", {"maxDiscountPercent": 5, "payoutWallet": "0x" + "b" * 40})
    assert r["statusCode"] == 200 and repo.get_store("st_test1")["maxDiscountPercent"] == "5"


def test_refund_flow_restocks_and_requires_confirmation(m, repo):
    repo.update_store("st_test1", ownerSub="user-1")
    repo.reserve_order({"orderId": "o2", "storeId": "st_test1", "status": "PENDING", "total": "20.00", "paymentRail": "x402",
                        "items": [{"sku": "MUG", "qty": 2, "tracksStock": True}]})
    repo.update_order("st_test1", "o2", status="SETTLED")
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 8
    r = mc("POST", "/v1/stores/{storeId}/orders/{orderId}/refund", {}, path={"orderId": "o2"})
    assert jb(r)["status"] == "REFUND_PENDING" and repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 10
    assert mc("POST", "/v1/stores/{storeId}/orders/{orderId}/refund", {}, path={"orderId": "o2"})["statusCode"] == 409
    r = mc("POST", "/v1/stores/{storeId}/orders/{orderId}/refund/confirm", {"reference": "0xrefund"}, path={"orderId": "o2"})
    assert jb(r)["status"] == "REFUNDED" and repo.get_order("st_test1", "o2")["refundRef"] == "0xrefund"
    assert m.state["events"].entries[0]["DetailType"] == "OrderRefunded"


# ---------------- fiat ----------------
class FakePay:
    def __init__(self):
        self.calls, self.approval, self.intent_status = [], "BUYER_APPROVAL_REQUIRED", "CREATED"

    def create_payment_intent(self, **kw):
        self.calls.append(("create", kw))
        return {"paymentIntent": {"paymentIntentId": "pi-123", "status": "CREATED"}}

    def create_buyer_approval_url(self, **kw):
        self.calls.append(("approval", kw))
        return {"buyerApprovalUrl": "https://bedrock-agentcore.us-east-1.amazonaws.com/payments/x", "expiresAt": "soon"}

    def get_payment_intent(self, **kw):
        return {"paymentIntent": {"buyerApprovalStatus": self.approval}}

    def initiate_payment_intent(self, **kw):
        self.calls.append(("initiate", kw))
        return {"partnerIntentData": {"clientSecret": "cs_x"}}

    def authorize_payment_intent(self, **kw):
        self.calls.append(("authorize", kw))
        return {"paymentIntent": {"status": self.intent_status}}

    def cancel_payment_intent(self, **kw):
        self.calls.append(("cancel", kw))
        return {}


@pytest.fixture
def fi(repo, signer):
    make_store(repo, trustTier="TIER_2_DOMAIN_VERIFIED", paymentConnectorId="conn-1", pspProvider="stripe")
    pay = FakePay()
    fiat._state.clear()
    fiat._state.update(repo=repo, signer=signer, pay=pay, events=FakeEvents())
    return pay


def fc(route, body=None, order=None):
    return fiat.lambda_handler(ev("POST", route, body, path={"storeId": "st_test1", **({"orderId": order} if order else {})}), None)


def test_fiat_full_instant_flow(fi, repo):
    r = fc("/v1/agents/{storeId}/checkout/fiat", {"items": [{"sku": "MUG", "qty": 2}], "buyerEmail": "b@x.com"})
    b = jb(r)
    assert r["statusCode"] == 201 and b["paymentIntentId"] == "pi-123" and b["total"] == "20.00"
    _, kw = fi.calls[0]
    assert kw["captureStrategy"] == "INSTANT" and kw["paymentConnectorId"] == "conn-1"
    assert kw["checkoutDetails"]["totalAmount"] == {"value": "20.00", "currency": "USD"}
    assert len(kw["clientToken"]) >= 33 and "_" not in kw["clientToken"]
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 8
    oid = b["orderId"]
    R = "/v1/agents/{storeId}/checkout/fiat/{orderId}/"
    assert fc(R + "approval", {}, oid)["statusCode"] == 200
    assert fc(R + "initiate", {}, oid)["statusCode"] == 409  # not approved yet
    fi.approval = "BUYER_APPROVAL_CONFIRMED"
    assert jb(fc(R + "initiate", {}, oid))["partnerIntentData"]["clientSecret"] == "cs_x"
    fi.intent_status = "CAPTURED"
    out = jb(fc(R + "authorize", {"partnerCallbackResult": "sess"}, oid))
    assert out["status"] == "SETTLED" and repo.get_order("st_test1", oid)["status"] == "SETTLED"
    assert "GSI4PK" not in repo.get_order("st_test1", oid)
    assert fiat._state["events"].entries[0]["DetailType"] == "OrderConfirmed"


def test_fiat_unavailable_until_psp_connected_and_cancel_restocks(fi, repo):
    repo.update_store("st_test1", paymentConnectorId=None)
    assert fc("/v1/agents/{storeId}/checkout/fiat", {"items": [{"sku": "MUG", "qty": 1}]})["statusCode"] == 409
    repo.update_store("st_test1", paymentConnectorId="conn-1")
    oid = jb(fc("/v1/agents/{storeId}/checkout/fiat", {"items": [{"sku": "MUG", "qty": 3}]}))["orderId"]
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 7
    assert jb(fc("/v1/agents/{storeId}/checkout/fiat/{orderId}/cancel", {}, oid))["status"] == "CANCELLED"
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 10


def test_fiat_future_authorizes_and_sweeper_releases_abandoned(fi, repo):
    oid = jb(fc("/v1/agents/{storeId}/checkout/fiat", {"items": [{"sku": "MUG", "qty": 1}], "captureStrategy": "FUTURE"}))["orderId"]
    fi.approval, fi.intent_status = "BUYER_APPROVAL_CONFIRMED", "AUTHORIZED"
    assert jb(fc("/v1/agents/{storeId}/checkout/fiat/{orderId}/authorize", {}, oid))["status"] == "AUTHORIZED"
    abandoned = jb(fc("/v1/agents/{storeId}/checkout/fiat", {"items": [{"sku": "MUG", "qty": 2}]}))["orderId"]
    repo.table.update_item(Key={"PK": "STORE#st_test1", "SK": f"ORDER#{abandoned}"}, UpdateExpression="SET GSI4SK = :t",
                           ExpressionAttributeValues={":t": "2000-01-01T00:00:00+00:00"})
    out = sweeper.lambda_handler({}, None, repo=repo, pay=fi)
    assert out["released"] == 1 and repo.get_order("st_test1", abandoned)["status"] == "CANCELLED"
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 9


# ---------------- fulfilment ----------------
class FakeSes:
    def __init__(self):
        self.sent = []

    def send_email(self, **kw):
        self.sent.append(kw)


def settled_order(repo, escrow=False):
    repo.reserve_order({"orderId": "o9", "storeId": "st_test1", "status": "PENDING", "total": "45.00", "originalTotal": "50.00",
                        "currency": "USD", "paymentRail": "x402", "escrow": escrow, "paymentRef": "0xtx",
                        "items": [{"sku": "MUG", "name": "Coffee Mug", "qty": 2, "unitPrice": "10.00", "currency": "USD"},
                                  {"sku": "TEE", "name": "Logo Tee", "qty": 1, "unitPrice": "30.00", "currency": "USD"}]})
    repo.update_order("st_test1", "o9", status="SETTLED")
    return {"detail": {"storeId": "st_test1", "orderId": "o9"}}


def test_pusher_sends_claim_email_for_unclaimed_store_once(repo):
    make_store(repo, merchantEmail="boss@shop.com")
    event, ses = settled_order(repo, escrow=True), FakeSes()
    assert pusher.lambda_handler(event, None, repo=repo, ses=ses)["status"] == "claim_email_sent"
    body = ses.sent[0]["Message"]["Body"]["Text"]["Data"]
    assert "https://app.agentmesh.test/claim/?token=" in body and ses.sent[0]["Destination"]["ToAddresses"] == ["boss@shop.com"]
    token = body.split("/claim/?token=")[1].split()[0]
    assert repo.table.get_item(Key={"PK": f"CLAIM#{token}", "SK": "META"})["Item"]["orderId"] == "o9"
    assert pusher.lambda_handler(event, None, repo=repo, ses=ses)["status"] == "already_processed"
    assert len(ses.sent) == 1


def test_pusher_pushes_to_woocommerce_with_discount_scaled_lines(repo):
    make_store(repo, trustTier="TIER_2_DOMAIN_VERIFIED", fulfilmentConnector="woocommerce")
    event = settled_order(repo)
    sm = FakeSecrets()
    sm.create_secret("/agentmesh/stores/st_test1/woocommerce", json.dumps({"consumer_key": "ck_1", "consumer_secret": "cs_1"}))
    sent = {}

    def fetch(url, **kw):
        sent.update(url=url, **kw)
        return FetchResult(201, {}, b'{"id": 777}', url)

    out = pusher.lambda_handler(event, None, repo=repo, sm=sm, fetch=fetch)
    assert out == {"status": "pushed", "nativeOrderId": "777"}
    payload = json.loads(sent["body"])
    assert payload["status"] == "processing" and payload["set_paid"] is True
    assert sum(float(i["total"]) for i in payload["line_items"]) == 45.0
    assert payload["line_items"][0]["product_id"] == 11 and "product_id" not in payload["line_items"][1]
    assert repo.get_order("st_test1", "o9")["nativeOrderId"] == "777"


def test_pusher_failure_raises_for_retry(repo):
    make_store(repo, trustTier="TIER_2_DOMAIN_VERIFIED", fulfilmentConnector="woocommerce")
    event = settled_order(repo)
    sm = FakeSecrets()
    sm.create_secret("/agentmesh/stores/st_test1/woocommerce", json.dumps({"consumer_key": "ck_1", "consumer_secret": "cs_1"}))
    with pytest.raises(pusher.PushFailed):
        pusher.lambda_handler(event, None, repo=repo, sm=sm, fetch=lambda u, **k: FetchResult(500, {}, b"", u))
    assert repo.get_order("st_test1", "o9")["fulfilmentStatus"] == "PUSH_FAILED"


# ---------------- directory ----------------
def test_directory_discovery_and_comparison_fallback(repo, signer):
    make_store(repo, "st_a", name="Mug World")
    make_store(repo, "st_b", name="Cup Co", trustTier="TIER_2_DOMAIN_VERIFIED")
    repo.put_products("st_b", [prod("MUG", "8.00", name="Coffee Mug", description="cheaper mug")])
    d = Directory(repo)
    stores = d.discover_stores("coffee mug")
    assert {s["storeId"] for s in stores} == {"st_a", "st_b"}
    offers = d.compare_products("coffee mug")
    assert offers[0]["storeId"] == "st_b" and offers[0]["price"] == "8.00" and offers[0]["trustTier"] == "TIER_2_DOMAIN_VERIFIED"
    m = build_directory_mcp(repo, signer, d)
    status, resp = m.handle(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "request_negotiation", "arguments": {"storeId": "st_a", "items": [{"sku": "MUG", "qty": 5}]}}}))
    assert resp["result"]["structuredContent"]["quote"]["discountPercent"] == "8"
    status, resp = m.handle(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "get_store_manifest", "arguments": {"storeId": "st_b"}}}))
    assert verify_document(resp["result"]["structuredContent"], signer.public_key_pem())
    status, resp = m.handle(json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
        "name": "get_store_manifest", "arguments": {"storeId": "nope"}}}))
    assert resp["result"]["isError"] is True


def test_directory_prefers_vector_hits_and_dedupes(repo):
    make_store(repo, "st_a")

    class Oss:
        def knn(self, vec, k=10, store_ids=None):
            return [{"storeId": "st_a", "sku": "MUG", "name": "Old", "priceMin": 10.0, "currency": "USD", "inStock": True, "score": .9, "embeddedAt": 1},
                    {"storeId": "st_a", "sku": "MUG", "name": "New", "priceMin": 9.0, "currency": "USD", "inStock": True, "score": .8, "embeddedAt": 2},
                    {"storeId": "gone", "sku": "X", "name": "X", "priceMin": 1.0, "currency": "USD", "inStock": True, "score": .7}]

    hits = Directory(repo, Oss(), lambda q: [0.0]).product_hits("mug")
    assert [(h["storeId"], h["name"]) for h in hits] == [("st_a", "New")]


# ---------------- extraction ----------------
def fake_fetch(routes):
    def f(url, **kw):
        for prefix, (status, body, ctype) in routes.items():
            if url.startswith(prefix):
                return FetchResult(status, {"content-type": ctype}, body.encode() if isinstance(body, str) else body, url)
        return FetchResult(404, {}, b"", url)
    return f


def test_extract_woocommerce_paginates_and_parses():
    items = [{"id": i, "name": f"P{i}", "sku": "", "prices": {"price": "1000", "currency_code": "USD", "currency_minor_unit": 2},
              "images": [], "is_in_stock": True} for i in range(1, 4)]
    f = fake_fetch({"https://w.com/wp-json/wc/store/v1/products?per_page=100&page=1": (200, json.dumps(items), "application/json")})
    out = extract.extract_woocommerce("https://w.com", f)
    assert [p["sku"] for p in out] == ["wc-1", "wc-2", "wc-3"] and out[0]["priceMin"] == "10.00" and out[0]["sourceId"] == "1"


def test_extract_backs_off_on_429_then_succeeds_and_reports_blocks():
    from agentmesh_common.extract import SourceBlocked
    calls, sleeps = [], []

    def f(url, **kw):
        if "products.json" not in url:
            return FetchResult(404, {}, b"", url)
        calls.append(url)
        if len(calls) == 1:
            return FetchResult(429, {"retry-after": "2"}, b"", url)
        return FetchResult(200, {}, json.dumps({"products": [{"handle": "tee", "title": "Tee", "variants": [{"price": "5.00", "available": True}], "images": []}]}).encode(), url)

    out = extract.extract_shopify("https://s.com", f, sleep=sleeps.append)
    assert len(out) == 1 and sleeps == [2.0]
    with pytest.raises(SourceBlocked) as e:
        extract.extract_shopify("https://s.com", lambda u, **k: FetchResult(403, {}, b"<html>Just a moment</html>", u), sleep=lambda s: None)
    assert e.value.status == 403


def test_html_crawl_respects_robots_txt():
    page = '<html><body><p>$9.99</p><button>Add to cart</button></body></html>'
    seen = []

    def f(url, **kw):
        seen.append(url)
        if url.endswith("/robots.txt"):
            return FetchResult(200, {}, b"User-agent: *\nDisallow: /product/private", url)
        if url.endswith("/sitemap.xml"):
            return FetchResult(200, {}, b"<loc>https://h.com/product/private</loc><loc>https://h.com/product/ok</loc>", url)
        return FetchResult(200, {"content-type": "text/html"}, page.encode(), url)

    extract.extract_html("https://h.com", f, lambda **kw: {"output": {"message": {"content": []}}}, "m")
    assert "https://h.com/product/ok" in seen and "https://h.com/product/private" not in seen


def test_extractor_lambda_reports_blocked_site_clearly(monkeypatch):
    ex = load_handler("ingestion/product-extractor")
    from agentmesh_common.extract import SourceBlocked

    def blocked(*a, **k):
        raise SourceBlocked(403)

    monkeypatch.setattr(ex, "extract_shopify", blocked)
    monkeypatch.setattr(ex, "extract_html", lambda *a, **k: [])
    monkeypatch.setattr(ex.boto3, "client", lambda *a, **k: type("C", (), {"converse": None})())
    with pytest.raises(ex.NoProductsFound) as e:
        ex.lambda_handler({"storeId": "st_x", "origin": "https://s.com", "platform": "shopify"}, None)
    assert "blocks automated access (HTTP 403)" in str(e.value) and "connect your store API key" in str(e.value)


def test_extract_html_uses_forced_tool_schema_and_sanitizes_output():
    page = '<html><head><title>x</title></head><body><h1>Blue Widget</h1><h1>Sale</h1><p>$19.99</p><button>Add to cart</button></body></html>'
    f = fake_fetch({"https://h.com/sitemap.xml": (200, "<urlset><loc>https://h.com/product/blue</loc><loc>https://evil.com/x</loc></urlset>", "text/xml"),
                    "https://h.com/product/blue": (200, page, "text/html")})
    calls = []

    def converse(**kw):
        calls.append(kw)
        return {"output": {"message": {"content": [{"toolUse": {"name": "record_products", "input": {"products": [
            {"name": "Blue Widget", "variants": [{"price": 19.99}], "images": ["javascript:x", "https://h.com/i.png"]},
            {"name": "No price", "variants": [{"price": "free"}]}]}}}]}}}

    out = extract.extract_html("https://h.com", f, converse, "model")
    assert len(out) == 1 and out[0]["priceMin"] == "19.99" and out[0]["images"] == ["https://h.com/i.png"]
    assert calls[0]["toolConfig"]["toolChoice"] == {"tool": {"name": "record_products"}}
    assert "untrusted" in calls[0]["system"][0]["text"] and "Blue Widget" in calls[0]["messages"][0]["content"][0]["text"]
