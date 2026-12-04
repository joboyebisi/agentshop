"""Twin, agent-activity metrics, notifications and one-click fixes (the merchant improvement loop)."""
import json
import time

import pytest

from agentmesh_common import detect, identity, improve, metrics, notify
from agentmesh_common.ssrf import FetchResult
from conftest import FakeEvents, load_handler, make_store

merchant = load_handler("trust-verifier/oauth-handlers")
DAY = 86400


class Ses:
    def __init__(self):
        self.sent = []

    def send_email(self, **kw):
        self.sent.append(kw)


class Secrets:
    def __init__(self, data):
        self.data = data

    def get_secret_value(self, SecretId):
        return {"SecretString": json.dumps(self.data[SecretId])}


class Bedrock:
    """Fake Converse: returns a tool call with one description per SKU it was given."""

    def __init__(self):
        self.calls = []

    def converse(self, **kw):
        self.calls.append(kw)
        text = kw["messages"][0]["content"][0]["text"]
        facts = json.loads(text.split("<merchant_data>")[1].split("</merchant_data>")[0])
        items = [{"sku": f["sku"], "description": f"{f['name']} in the {f.get('category') or 'general'} range, priced at {f['price']}. Listed by the shop."} for f in facts]
        return {"output": {"message": {"content": [{"toolUse": {"name": "record_descriptions", "input": {"items": items}}}]}}}


# ---------- metrics ----------
def test_metrics_counts_per_day_and_builds_funnel(repo):
    now = time.time()
    for kind, n in [("impressions", 10), ("searches", 5), ("quotes", 2), ("checkouts", 1), ("orders", 1), ("revenueCents", 2550)]:
        metrics.record(repo, "st_a", kind, n, ts=now)
    metrics.record(repo, "st_a", "impressions", 4, ts=now - 3 * DAY)
    metrics.record(repo, "st_a", "bogus", 5, ts=now)  # unknown kinds are ignored
    metrics.record(repo, "st_a", "searches", 0, ts=now)  # non-positive ignored
    s = metrics.series(repo, "st_a", 7, now=now)
    assert len(s["series"]) == 7 and s["series"][-1]["impressions"] == 10 and s["series"][-4]["impressions"] == 4
    assert s["totals"]["impressions"] == 14 and s["totals"]["revenue"] == 25.5
    f = {x["stage"]: x for x in s["funnel"]}
    assert f["impressions"]["rate"] is None and f["searches"]["rate"] == round(5 / 14, 3) and f["orders"]["rate"] == 1.0
    item = repo.table.get_item(Key={"PK": "STORE#st_a", "SK": f"METRIC#{s['series'][-1]['day']}"})["Item"]
    assert item["ttl"] > now + 300 * DAY  # expires through the table's TTL attribute


def test_metrics_never_raise_and_emit_emf(repo, capsys):
    class Broken:
        class table:
            @staticmethod
            def update_item(**_):
                raise RuntimeError("ddb down")

    metrics.record(Broken, "st_a", "orders")  # swallowed
    metrics.record(repo, "st_a", "orders")
    line = [ln for ln in capsys.readouterr().out.splitlines() if '"_aws"' in ln][-1]
    emf = json.loads(line)
    assert emf["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "AgentShop" and emf["Kind"] == "orders" and emf["AgentActivity"] == 1


# ---------- notifications ----------
def test_notify_feed_mark_read_and_email_only_for_action_kinds(repo, monkeypatch):
    monkeypatch.setenv("SES_FROM_EMAIL", "alerts@agentshop.test")
    store = make_store(repo, trustTier="TIER_2_DOMAIN_VERIFIED")
    identity.put_member(repo, store, "u-o", "o@shop.com", "owner", "u-o")
    identity.put_member(repo, store, "u-a", "a@shop.com", "admin", "u-o")
    identity.put_member(repo, store, "u-s", "s@shop.com", "staff", "u-o")
    ses = Ses()
    notify.notify(repo, store, "synced", "Catalogue refreshed", ses=ses)
    notify.notify(repo, store, "order", "New agent order", "2 items", "success", ses=ses)
    notify.notify(repo, store, "order", "Quiet order", ses=ses, email=False)
    assert len(ses.sent) == 1 and ses.sent[0]["Destination"]["ToAddresses"] == ["a@shop.com", "o@shop.com"]  # never staff
    items = notify.feed(repo, "st_test1")
    assert [i["title"] for i in items][0] == "Quiet order" and len(items) == 3 and not any(i["read"] for i in items)
    assert notify.mark_read(repo, "st_test1", [items[0]["id"], "does-not-exist"]) == 1
    assert [i["read"] for i in notify.feed(repo, "st_test1")] == [True, False, False]


def test_notify_without_ses_config_still_records(repo, monkeypatch):
    monkeypatch.delenv("SES_FROM_EMAIL", raising=False)
    store = make_store(repo)
    ses = Ses()
    notify.notify(repo, store, "order", "x", ses=ses)
    assert ses.sent == [] and len(notify.feed(repo, "st_test1")) == 1


# ---------- improvements ----------
def test_candidates_and_brand_preview_never_touch_gtin(repo):
    store = make_store(repo)
    products = repo.list_products("st_test1")
    assert {p["sku"] for p in improve.candidates("descriptions", products)} == {"MUG", "TEE", "CAP"}
    out = improve.preview(repo, store, "brand")
    assert out["status"] == "DRAFT" and {c["after"] for c in out["changes"]} == {"Example Shop"}
    assert all(c["field"] in ("brand", "description") for c in out["changes"])  # GTINs are never generated
    with pytest.raises(improve.ImproveError) as e:
        improve.candidates("gtin", products)
    assert e.value.code == "unknown_kind"


def test_description_preview_needs_model_and_uses_only_given_facts(repo):
    store = make_store(repo)
    with pytest.raises(improve.ImproveError) as e:
        improve.preview(repo, store, "descriptions", None)
    assert e.value.code == "model_unavailable"
    br = Bedrock()
    out = improve.preview(repo, store, "descriptions", br.converse, "model-x")
    assert len(out["changes"]) == 3 and all(len(c["after"]) >= 60 for c in out["changes"])
    call = br.calls[0]
    assert "Never invent" in call["system"][0]["text"] and call["toolConfig"]["toolChoice"]["tool"]["name"] == "record_descriptions"


def test_apply_pushes_to_woocommerce_and_updates_twin(repo):
    store = make_store(repo, fulfilmentConnector="woocommerce")
    draft = improve.preview(repo, store, "brand")
    sent = []

    def fetch(url, **kw):
        sent.append((url, kw))
        return FetchResult(200, {}, b"{}", url)

    out = improve.apply(repo, store, draft["improvementId"], {"consumer_key": "ck", "consumer_secret": "cs"}, fetch)
    # Only MUG has a sourceId, so it is pushed; the others are reported, not silently skipped.
    assert out["applied"] == 1 and out["failed"] == 2
    url, kw = sent[0]
    assert url == "https://shop.example.com/wp-json/wc/v3/products/11" and kw["method"] == "PUT"
    assert json.loads(kw["body"])["attributes"][0] == {"name": "Brand", "visible": True, "options": ["Example Shop"]}
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["brand"] == "Example Shop"
    with pytest.raises(improve.ImproveError) as e:
        improve.apply(repo, store, draft["improvementId"], {}, fetch)
    assert e.value.code == "already_applied"


def test_apply_pushes_to_shopify(repo):
    store = make_store(repo, fulfilmentConnector="shopify", platform="shopify")
    draft = improve.preview(repo, store, "descriptions", Bedrock().converse, "m")
    sent = []

    def fetch(url, **kw):
        sent.append((url, kw))
        return FetchResult(200, {}, b"{}", url)

    out = improve.apply(repo, store, draft["improvementId"], {"shop_domain": "x.myshopify.com", "access_token": "t"}, fetch, skus=["MUG"])
    assert out["applied"] == 1 and len(sent) == 1
    url, kw = sent[0]
    assert url == "https://x.myshopify.com/admin/api/2025-07/products/11.json" and kw["headers"]["X-Shopify-Access-Token"] == "t"
    assert json.loads(kw["body"])["product"]["body_html"].startswith("<p>Coffee Mug")


def test_apply_without_connector_is_refused(repo):
    store = make_store(repo)
    draft = improve.preview(repo, store, "brand")
    with pytest.raises(improve.ImproveError) as e:
        improve.apply(repo, store, draft["improvementId"], {}, lambda *a, **k: None)
    assert e.value.code == "not_connected"


# ---------- merchant API routes + RBAC ----------
def ev(method, resource, body=None, path=None, sub="u-owner", qs=None):
    claims = {"sub": sub, "email": f"{sub}@shop.com", "email_verified": "true"}
    return {"httpMethod": method, "resource": resource, "pathParameters": {"storeId": "st_test1", **(path or {})}, "queryStringParameters": qs,
            "body": json.dumps(body) if body is not None else None, "headers": {},
            "requestContext": {"domainName": "x.execute-api.eu-west-1.amazonaws.com", "stage": "prod", "authorizer": {"claims": claims}}}


def call(*a, **kw):
    r = merchant.lambda_handler(ev(*a, **kw), None)
    return r["statusCode"], json.loads(r["body"]) if r["body"] else None


@pytest.fixture
def api(repo, signer, monkeypatch):
    monkeypatch.setenv("EXTRACTION_MODEL_ID", "model-x")
    store = make_store(repo, trustTier="TIER_2_DOMAIN_VERIFIED", fulfilmentConnector="woocommerce",
                       detection={"hostedOn": "WordPress", "evidence": ["x"]}, readinessHistory=[{"at": "2025-01-01", "score": 40}])
    identity.put_member(repo, store, "u-owner", "u-owner@shop.com", "owner", "u-owner")
    identity.put_member(repo, store, "u-staff", "u-staff@shop.com", "staff", "u-owner")
    sent = []

    def fetch(url, **kw):
        sent.append(url)
        return FetchResult(200, {}, b"{}", url)

    merchant._state.clear()
    merchant._state.update(repo=repo, signer=signer, events=FakeEvents(), ses=Ses(), fetch=fetch, sfn=None, control=None, pay=None,
                           bedrock=Bedrock(), secrets=Secrets({"/agentmesh/stores/st_test1/woocommerce": {"consumer_key": "ck", "consumer_secret": "cs"}}))
    return sent


def test_routes_twin_metrics_notifications_for_staff(api, repo):
    metrics.record(repo, "st_test1", "impressions", 3)
    s, twin = call("GET", "/v1/stores/{storeId}/twin", sub="u-staff")
    assert s == 200 and twin["source"]["hostedOn"] == "WordPress" and twin["canApplyFixes"] is True and twin["readiness"]["history"][0]["score"] == 40
    s, m = call("GET", "/v1/stores/{storeId}/metrics", sub="u-staff", qs={"days": "7"})
    assert s == 200 and m["days"] == 7 and m["totals"]["impressions"] == 3
    notify.notify(repo, repo.get_store("st_test1"), "synced", "Refreshed")
    s, n = call("GET", "/v1/stores/{storeId}/notifications", sub="u-staff")
    assert s == 200 and n["unread"] == 1
    assert call("POST", "/v1/stores/{storeId}/notifications/read", {}, sub="u-staff")[1]["marked"] == 1
    assert call("GET", "/v1/stores/{storeId}/twin", sub="u-stranger")[0] == 403


def test_routes_preview_and_apply_need_admin(api, repo):
    assert call("POST", "/v1/stores/{storeId}/improvements/preview", {"kind": "brand"}, sub="u-staff")[0] == 403
    assert call("POST", "/v1/stores/{storeId}/improvements/preview", {"kind": "gtin"})[0] == 400
    s, draft = call("POST", "/v1/stores/{storeId}/improvements/preview", {"kind": "descriptions"})
    assert s == 201 and len(draft["changes"]) == 3
    path = {"improvementId": draft["improvementId"]}
    assert call("POST", "/v1/stores/{storeId}/improvements/{improvementId}/apply", {}, path=path, sub="u-staff")[0] == 403
    s, out = call("POST", "/v1/stores/{storeId}/improvements/{improvementId}/apply", {"skus": ["MUG"]}, path=path)
    assert s == 200 and out["applied"] == 1 and api == ["https://shop.example.com/wp-json/wc/v3/products/11"] and isinstance(out["readiness"], int)
    assert call("POST", "/v1/stores/{storeId}/improvements/{improvementId}/apply", {}, path=path)[0] == 409
    s, lst = call("GET", "/v1/stores/{storeId}/improvements", sub="u-staff")
    assert s == 200 and lst["improvements"][0]["status"] == "APPLIED"
    assert any(n["kind"] == "improvement_applied" for n in notify.feed(repo, "st_test1"))


# ---------- detection evidence ----------
def test_detect_explains_shopify_behind_cloudflare_on_own_domain():
    home = ('<html><title>Curiosity African Boutique</title><script src="https://cdn.shopify.com/s/a.js"></script>'
            '<script src="https://cdn.shopify.com/s/b.js"></script><script>Shopify.shop = "curiosity-african-crafts.myshopify.com";</script></html>')

    def fetch(url, **kw):
        if url.endswith("/products.json?limit=1"):
            return FetchResult(200, {}, b'{"products": [{"id": 1}]}', url)
        if url.endswith("/"):
            return FetchResult(200, {"server": "cloudflare"}, home.encode(), url)
        return FetchResult(404, {}, b"", url)

    r = detect.detect_platform("https://curiosityafricanboutique.com", fetch)
    assert r["platform"] == "shopify" and r["cdn"] == "Cloudflare"
    assert r["hostedOn"] == "Shopify (curiosity-african-crafts.myshopify.com)"
    joined = " ".join(r["evidence"])
    assert "/products.json" in joined and "cdn.shopify.com" in joined and "Cloudflare" in joined


def test_diff_rewrites_products_when_source_id_becomes_known():
    prov = load_handler("ingestion/store-provisioner")
    old = [{"sku": "A", "contentHash": "h", "sourceId": None}, {"sku": "B", "contentHash": "h", "sourceId": "9"}]
    new = [{"sku": "A", "contentHash": "h", "sourceId": "7"}, {"sku": "B", "contentHash": "h", "sourceId": "9"}]
    changed, removed = prov.diff(old, new)
    assert [p["sku"] for p in changed] == ["A"] and removed == []