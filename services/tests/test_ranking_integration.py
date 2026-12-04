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
