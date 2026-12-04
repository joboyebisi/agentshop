import time
from datetime import datetime, timezone

import pytest

from agentmesh_common import catalog, ranking as rk

NOW = time.time()
ISO = datetime.fromtimestamp(NOW, timezone.utc).isoformat()


def prod(sku, **kw):
    base = {"sku": sku, "name": sku, "description": "x" * 100, "images": ["https://i/1.jpg"], "priceMin": "10.00", "priceCurrency": "USD",
            "stockCount": 5, "brand": "Acme", "gtin": "4006381333931", "variants": [{"attributes": {"size": "M"}}], "extractedBy": "json-ld"}
    return {**base, **kw}


def store(sid, tier="TIER_1_UNCLAIMED", **kw):
    return {"storeId": sid, "domain": f"{sid}.com", "platform": "html", "trustTier": tier, "lastSyncAt": ISO, **kw}


# ---------- GTIN ----------
def test_gtin_validation_uses_check_digit():
    assert catalog._gtin("4006381333931") == "4006381333931"
    assert catalog._gtin("4006381333932") is None      # wrong check digit
    assert catalog._gtin("123") is None and catalog._gtin(None) is None
    p = catalog.normalize_product({"name": "x", "variants": [{"price": 1}], "gtin": "036000291452", "brand": "Acme"})
    assert p["gtin"] == "036000291452" and p["brand"] == "Acme"


# ---------- readiness ----------
def test_readiness_perfect_vs_sloppy_with_ordered_recommendations():
    full = rk.readiness_report(store("a", "TIER_2_DOMAIN_VERIFIED", fulfilmentConnector="woocommerce", payoutWallet="0x1", paymentConnectorId="c"), [prod("p1"), prod("p2")])
    assert full["score"] == 100 and full["recommendations"] == []
    sloppy_products = [prod(f"p{i}", gtin=None, brand=None, images=[], description="short", stockCount=None, extractedBy="heuristic", variants=[]) for i in range(4)]
    bad = rk.readiness_report(store("b", platform="shopify"), sloppy_products)
    assert bad["score"] < 40
    recs = bad["recommendations"]
    assert recs[0]["id"] == "gtin" and recs[0]["gain"] == 14 and recs[0]["affected"] == 4 and "Barcode" in recs[0]["fix"]
    assert [r["gain"] for r in recs] == sorted((r["gain"] for r in recs), reverse=True)
    ids = {r["id"] for r in recs}
    assert {"verified", "structured", "images", "connected", "payout"} <= ids


def test_readiness_fix_text_is_platform_specific_and_partial_credit():
    r = rk.readiness_report(store("c", platform="html"), [prod("a"), prod("b", gtin=None)])
    g = next(f for f in r["factors"] if f["id"] == "gtin")
    assert g["earned"] == 7.0 and g["affected"] == 1 and "JSON-LD" in g["fix"]


def test_stale_catalogue_loses_freshness_points():
    old = datetime.fromtimestamp(NOW - 10 * 86400, timezone.utc).isoformat()
    f = next(x for x in rk.readiness_report(store("d", lastSyncAt=old), [prod("a")])["factors"] if x["id"] == "fresh")
    assert f["earned"] == 0.0


# ---------- authority ----------
def order(sid, buyer, amount="50.00", status="SETTLED", **kw):
    return {"storeId": sid, "payer": buyer, "total": amount, "currency": "USD", "status": status, "createdAt": ISO, **kw}


def test_pagerank_basics_and_seed_bias():
    r = rk.personalized_pagerank({("a", "b"): 1, ("b", "c"): 1, ("c", "d"): 1}, {"a": 1})
    assert abs(sum(r.values()) - 1) < 1e-6
    assert r["b"] > r["c"] > r["d"] and r["a"] > r["d"]  # trust fades with distance from the seed


def test_sybil_buyers_cannot_lift_a_spam_store():
    stores = {"good": store("good", "TIER_2_DOMAIN_VERIFIED"), "other": store("other", "TIER_2_DOMAIN_VERIFIED"), "spam": store("spam")}
    orders = [order("good", f"real{i}") for i in range(3)] + [order("other", "real0"), order("other", "real1")]
    orders += [order("spam", f"sybil{i}", "500.00") for i in range(200)]  # 200 fake agents, large fake orders
    a = rk.authority_scores(stores, orders)
    assert a["spam"]["score"] < 0.01 and a["good"]["score"] > 0.5
    assert a["spam"]["buyers"] == 200  # visible in the explanation, but worthless in the score


def test_real_buyers_shared_with_a_trusted_store_propagate_trust():
    stores = {"seed": store("seed", "TIER_2_DOMAIN_VERIFIED"), "new": store("new"), "lone": store("lone")}
    orders = [order("seed", f"b{i}") for i in range(5)] + [order("new", f"b{i}") for i in range(5)] + [order("lone", "stranger")]
    a = rk.authority_scores(stores, orders)
    assert a["new"]["score"] > 10 * a["lone"]["score"] and a["lone"]["score"] < 0.02


def test_self_purchases_dust_and_refunds_do_not_count():
    s = store("s", "TIER_2_DOMAIN_VERIFIED", payoutWallet="0xOWNER")
    g = rk.build_purchase_graph({"s": s}, [order("s", "0xowner"), order("s", "x", "2.00"), order("s", "y", buyerEmail="me@s.com"),
                                            order("s", "z", status="REFUNDED"), order("s", "w", currency="EUR")], NOW)
    assert g == {}
    g = rk.build_purchase_graph({"s": s}, [order("s", "k"), order("s", "k", status="REFUNDED"), order("s", "k", status="REFUNDED")], NOW)
    assert g[("B:k", "S:s")] == 0.0


def test_one_buyer_is_capped_and_old_orders_decay():
    s = {"s": store("s")}
    capped = rk.build_purchase_graph(s, [order("s", "k", "10000.00") for _ in range(50)], NOW)[("B:k", "S:s")]
    assert capped == 5.0
    old = datetime.fromtimestamp(NOW - 180 * 86400, timezone.utc).isoformat()
    fresh_w = rk.build_purchase_graph(s, [order("s", "k")], NOW)[("B:k", "S:s")]
    old_w = rk.build_purchase_graph(s, [order("s", "k", createdAt=old)], NOW)[("B:k", "S:s")]
    assert old_w == pytest.approx(fresh_w / 4, rel=1e-3)


def test_cold_start_without_orders_still_works():
    a = rk.authority_scores({"v": store("v", "TIER_2_DOMAIN_VERIFIED"), "u": store("u")}, [])
    assert a["v"]["score"] == 1.0 and a["u"]["score"] == 0.0 and "No verified purchases" in a["u"]["reasons"][0]


# ---------- final ranking ----------
def hit(sid, name="Mug", price=10.0, rel=1.0, in_stock=True, **sk):
    return rk.Hit(store(sid, **sk), "S", name, price, "USD", in_stock, rel)


def with_signals(h, ready, auth):
    h.store["readiness"], h.store["authority"] = {"score": ready}, {"score": auth, "reasons": ["trusted"]}
    return h


def test_explanation_adds_up_and_weights_sum_to_one():
    assert sum(rk.WEIGHTS.values()) == pytest.approx(1.0)
    out = rk.rank([with_signals(hit("a"), 80, 0.5)], NOW)[0]
    assert out["score"] == pytest.approx(sum(f["contribution"] for f in out["factors"]), abs=1e-3)
    assert {f["id"] for f in out["factors"]} == set(rk.WEIGHTS) and "Strongest signal" in out["why"]


def test_ready_trusted_store_beats_cheaper_sloppy_one_at_equal_relevance():
    good = with_signals(hit("good", price=12.0, tier="x"), 90, 0.9)
    cheap = with_signals(hit("cheap", price=8.0), 20, 0.0)
    ranked = rk.rank([cheap, good], NOW)
    assert [r["storeId"] for r in ranked] == ["good", "cheap"]


def test_relevance_still_dominates_and_out_of_stock_is_demoted():
    exact = with_signals(hit("exact", rel=1.0), 30, 0.0)
    vague = with_signals(hit("vague", rel=0.3), 100, 1.0)
    assert rk.rank([vague, exact], NOW)[0]["storeId"] == "exact"
    oos = with_signals(hit("oos", in_stock=False), 90, 0.9)
    ok = with_signals(hit("ok"), 90, 0.9)
    assert rk.rank([oos, ok], NOW)[0]["storeId"] == "ok"


def test_ranking_is_deterministic_and_empty_safe():
    hs = [with_signals(hit(f"s{i}", price=10 + i), 50, 0.2) for i in range(5)]
    assert rk.rank(hs, NOW) == rk.rank(list(reversed(hs)), NOW)
    assert rk.rank([], NOW) == []
