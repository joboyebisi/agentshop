import json

from agentmesh_common.directory import Directory, build_directory_mcp
from conftest import load_handler, make_store

refresh = load_handler("ranking/rank-refresh")
prov = load_handler("ingestion/store-provisioner")


def seed(repo):
    # same product, two stores: "pro" is verified and complete, "cheap" is unverified and sloppy but 20% cheaper
    make_store(repo, "pro", name="Pro Goods", trustTier="TIER_2_DOMAIN_VERIFIED", payoutWallet="0x" + "a" * 40, fulfilmentConnector="woocommerce")
    make_store(repo, "cheap", name="Cheap Goods")
    full = {"sku": "MUG", "name": "Coffee Mug", "description": "Ceramic coffee mug, 350ml, dishwasher safe, made in Portugal. " * 2, "variants": [{"attributes": {"size": "350ml"}}],
            "images": ["https://i/1.jpg"], "inStock": True, "stockCount": 20, "priceMin": "12.00", "priceCurrency": "USD", "contentHash": "p",
            "gtin": "4006381333931", "brand": "Acme", "extractedBy": "json-ld"}
    sloppy = {**full, "priceMin": "9.60", "gtin": None, "brand": None, "images": [], "description": "mug", "stockCount": None, "variants": [], "extractedBy": "heuristic", "contentHash": "c"}
    for sid in ("pro", "cheap"):  # drop make_store's default catalogue so each store has exactly one product
        repo.put_products(sid, [{**x, "removed": True} for x in repo.list_products(sid)])
    repo.put_products("pro", [full])
    repo.put_products("cheap", [sloppy])
    refresh.lambda_handler({}, None, repo=repo)


def test_refresh_writes_readiness_and_authority(repo):
    seed(repo)
    pro, cheap = repo.get_store("pro"), repo.get_store("cheap")
    assert pro["readiness"]["score"] > 85 > 40 > cheap["readiness"]["score"] - 1 or cheap["readiness"]["score"] < 50
    assert pro["authority"]["seeded"] is True and pro["authority"]["score"] == 1.0 and cheap["authority"]["score"] == 0.0
    top = cheap["readiness"]["recommendations"][0]
    assert top["id"] == "gtin" and top["gain"] == 14 and top["affected"] == 1


def test_best_orders_by_quality_and_price_sort_still_cheapest_first(repo):
    seed(repo)
    d = Directory(repo)
    best = d.compare_products("coffee mug")
    assert [o["storeId"] for o in best] == ["pro", "cheap"]
    assert {f["id"] for f in best[0]["ranking"]["factors"]} == {"relevance", "readiness", "authority", "availability", "price"}
    assert [o["storeId"] for o in d.compare_products("coffee mug", sort="price")] == ["cheap", "pro"]


def test_discover_stores_explains_itself_over_mcp(repo, signer):
    seed(repo)
    m = build_directory_mcp(repo, signer, Directory(repo))
    _, resp = m.handle(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "discover_stores", "arguments": {"query": "mug", "explain": True}}}))
    stores = resp["result"]["structuredContent"]["stores"]
    assert stores[0]["storeId"] == "pro" and stores[0]["agentReadiness"] > stores[1]["agentReadiness"]
    assert "Strongest signal" in stores[0]["ranking"]["why"] and len(stores[0]["ranking"]["factors"]) == 5
    _, resp = m.handle(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "discover_stores", "arguments": {"query": "mug"}}}))
    assert "factors" not in resp["result"]["structuredContent"]["stores"][0]["ranking"]


def test_real_purchases_by_shared_buyers_lift_a_new_store(repo):
    seed(repo)
    for i in range(4):
        for sid in ("pro", "cheap"):
            repo.reserve_order({"orderId": f"o{sid}{i}", "storeId": sid, "status": "SETTLED", "total": "40.00", "currency": "USD", "payer": f"0xb{i}", "items": []})
    refresh.lambda_handler({}, None, repo=repo)
    cheap = repo.get_store("cheap")["authority"]
    assert cheap["score"] > 0.3 and cheap["buyers"] == 4 and "distinct buyer" in cheap["reasons"][0]


def test_provisioner_publishes_readiness_to_the_merchant(repo, signer):
    from test_platform import FakeS3, prod  # reuse the fake S3 + product builder
    repo.put_store({"storeId": "st_r", "origin": "https://r.com", "domain": "r.com", "name": "R", "platform": "html", "slug": "r-1",
                    "apiBase": "https://api.test", "trustTier": "TIER_1_UNCLAIMED", "ingestionStatus": "INGESTING", "createdAt": "2025-01-01"})
    prov.lambda_handler({"storeId": "st_r", "productsKey": "k"}, None, repo=repo, s3=FakeS3([prod("a"), prod("b")]), signer=signer)
    r = repo.get_store("st_r")["readiness"]
    assert 0 < r["score"] < 100 and r["recommendations"] and all("fix" in x and "why" in x for x in r["recommendations"])


# ---- relate trust graph -------------------------------------------------------------------------------------------
import pytest  # noqa: E402

from agentmesh_common import graph as trust_graph  # noqa: E402

needs_relate = pytest.mark.skipif(not trust_graph.available(), reason="relate-db not installed")


def _buy(repo, n=4):
    for i in range(n):
        for sid in ("pro", "cheap"):
            repo.reserve_order({"orderId": f"o{sid}{i}", "storeId": sid, "status": "SETTLED", "total": "40.00", "currency": "USD", "payer": f"0xb{i}", "items": []})


@needs_relate
def test_refresh_uses_the_graph_and_gives_the_same_scores_as_the_python_path(repo, monkeypatch):
    seed(repo)
    _buy(repo)
    out = refresh.lambda_handler({}, None, repo=repo, now=1_900_000_000.0)
    via_graph = {sid: repo.get_store(sid)["authority"] for sid in ("pro", "cheap")}
    assert out["authoritySource"] == "graph"
    monkeypatch.setattr(trust_graph, "available", lambda: False)  # force the original in-Python calculation
    assert refresh.lambda_handler({}, None, repo=repo, now=1_900_000_000.0)["authoritySource"] == "python"
    via_python = {sid: repo.get_store(sid)["authority"] for sid in ("pro", "cheap")}
    for sid in via_graph:
        assert via_graph[sid]["score"] == pytest.approx(via_python[sid]["score"], abs=1e-9)
        assert via_graph[sid]["buyers"] == via_python[sid]["buyers"]
    assert any("shared buyer" in r for r in via_graph["cheap"]["reasons"])  # the graph adds checkable evidence


@needs_relate
def test_a_graph_failure_never_fails_the_refresh(repo, monkeypatch):
    seed(repo)
    monkeypatch.setattr(trust_graph, "build_graph", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    out = refresh.lambda_handler({}, None, repo=repo)
    assert out["authoritySource"] == "python" and repo.get_store("pro")["authority"]["seeded"] is True


def _call(m, name, args):
    _, resp = m.handle(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}))
    return resp["result"]


@needs_relate
def test_directory_trust_tools_answer_from_the_snapshot(repo, signer, tmp_path):
    seed(repo)
    _buy(repo)
    stores = {sid: repo.get_store(sid) for sid in ("pro", "cheap")}
    products = {sid: repo.list_products(sid) for sid in stores}
    orders = [o for sid in stores for o in repo.list_orders(sid, 100)]
    path = str(tmp_path / "t.rl")
    trust_graph.build_graph(path, stores, products, orders)
    tg = trust_graph.TrustGraph(path)
    m = build_directory_mcp(repo, signer, Directory(repo), lambda: tg)
    profile = _call(m, "store_trust_profile", {"storeId": "cheap"})["structuredContent"]
    assert profile["distinctBuyers"] == 4 and profile["refundRate"] == 0.0 and profile["trustPath"]["stores"] == ["pro", "cheap"]
    assert profile["alsoShoppedAt"][0]["storeId"] == "pro" and "0xb" not in json.dumps(profile)
    offers = _call(m, "find_same_product", {"gtin": "4006381333931"})["structuredContent"]["offers"]
    assert [o["storeId"] for o in offers] == ["pro"]  # only "pro" carries the GTIN; "cheap" has none, so name matching would mix them up
    assert _call(m, "store_trust_profile", {"storeId": "nope"})["isError"] is True


def test_trust_tools_say_so_when_there_is_no_snapshot(repo, signer):
    m = build_directory_mcp(repo, signer, Directory(repo), lambda: None)
    res = _call(m, "store_trust_profile", {"storeId": "x"})
    assert res["isError"] is True and "not ready" in res["content"][0]["text"]
    assert {"store_trust_profile", "find_same_product", "discover_stores"} <= {t["def"]["name"] for t in m._tools.values()}
