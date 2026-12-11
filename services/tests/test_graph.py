"""relate-backed trust graph: must agree with the in-Python MeshRank, never leak buyer identity, and refuse writes."""
import random
import time
from datetime import datetime, timezone

import pytest

relate = pytest.importorskip("relate")

from agentmesh_common import graph as g  # noqa: E402
from agentmesh_common.ranking import TIER_2, authority_scores  # noqa: E402

NOW = 1_800_000_000.0


def iso(days_ago: float) -> str:
    return datetime.fromtimestamp(NOW - days_ago * 86400, timezone.utc).isoformat()


def random_world(seed: int):
    rnd = random.Random(seed)
    n_stores = rnd.randint(2, 9)
    stores = {}
    for i in range(n_stores):
        sid = f"s{i}"
        stores[sid] = {"storeId": sid, "name": f"Shop {i}", "domain": f"shop{i}.example", "payoutWallet": f"0x{i:040x}",
                       "trustTier": TIER_2 if rnd.random() < 0.4 else "TIER_1_UNCLAIMED", "platform": "woocommerce"}
    buyers = [{"payer": f"0xbuyer{j}"} if rnd.random() < 0.6 else {"buyerEmail": f"B{j}@Mail.example"} for j in range(rnd.randint(1, 12))]
    orders = []
    for k in range(rnd.randint(0, 60)):
        st = rnd.choice(list(stores.values()))
        b = dict(rnd.choice(buyers))
        roll = rnd.random()
        if roll < 0.05:  # self purchase by wallet
            b = {"payer": st["payoutWallet"]}
        elif roll < 0.10:  # self purchase by the store's own email domain
            b = {"buyerEmail": f"owner@{st['domain']}"}
        orders.append({"orderId": f"o{k}", "storeId": st["storeId"], "total": str(round(rnd.choice([1, 4.99, 5, 12, 80, 400]) * rnd.random() + 1, 2)),
                       "currency": rnd.choice(["USD", "USDC", "USDC", "EUR"]),
                       "status": rnd.choice(["SETTLED"] * 6 + ["REFUNDED", "REFUND_PENDING", "PENDING"]),
                       "createdAt": iso(rnd.choice([0, 1, 30, 90, 400])) if rnd.random() > 0.05 else "not-a-date", **b})
    return stores, orders


def test_graph_authority_matches_python_reference_on_random_worlds(tmp_path):
    for seed in range(200):
        stores, orders = random_world(seed)
        path = str(tmp_path / f"w{seed}.rl")
        g.build_graph(path, stores, {}, orders)
        tg = g.TrustGraph(path)
        try:
            got, want = tg.authority(NOW), authority_scores(stores, orders, NOW)
        finally:
            tg.close()
        assert got.keys() == want.keys(), seed
        for sid in want:
            assert got[sid]["score"] == pytest.approx(want[sid]["score"], abs=1e-9), (seed, sid)
            assert got[sid]["seeded"] == want[sid]["seeded"] and got[sid]["buyers"] == want[sid]["buyers"], (seed, sid)


def _world(tmp_path):
    stores = {"v": {"storeId": "v", "name": "Verified", "domain": "v.example", "trustTier": TIER_2, "payoutWallet": "0xv"},
              "m": {"storeId": "m", "name": "Middle", "domain": "m.example", "trustTier": "TIER_1_UNCLAIMED"},
              "e": {"storeId": "e", "name": "Edge", "domain": "e.example", "trustTier": "TIER_1_UNCLAIMED"},
              "x": {"storeId": "x", "name": "Island", "domain": "x.example", "trustTier": "TIER_1_UNCLAIMED"}}
    o = lambda i, st, who, total="50", status="SETTLED": {"orderId": i, "storeId": st, "payer": who, "total": total, "currency": "USDC",
                                                        "status": status, "createdAt": iso(1)}
    orders = [o("1", "v", "0xa"), o("2", "m", "0xa"), o("3", "m", "0xb"), o("4", "e", "0xb"), o("5", "e", "0xb", status="REFUNDED"),
              o("6", "x", "0xc"), o("7", "x", "0xd", total="1")]
    products = {"v": [{"sku": "A", "name": "Mug", "gtin": "0123456789012", "priceMin": "12.50", "inStock": True}],
                "m": [{"sku": "B", "name": "Ceramic mug", "gtin": "123456789012", "priceMin": 9, "inStock": True}],
                "e": [{"sku": "C", "name": "Mug", "gtin": "0000123456789012", "priceMin": 8, "inStock": False}, {"sku": "D", "name": "Cup", "removed": True}]}
    path = str(tmp_path / "t.rl")
    counts = g.build_graph(path, stores, products, orders)
    return g.TrustGraph(path), counts


def test_trust_path_shows_how_an_unverified_store_is_reached_from_the_verified_core(tmp_path):
    tg, counts = _world(tmp_path)
    assert counts["orders"] == 7 and counts["products"] == 3
    assert tg.trust_path("m") == {"stores": ["v", "m"], "hops": 2}   # buyer 0xa shops at both
    assert tg.trust_path("e") == {"stores": ["v", "m", "e"], "hops": 4}
    assert tg.trust_path("x") is None  # dust-only and disconnected: no path from the trusted core


def test_store_profile_reports_refunds_repeat_buyers_and_co_shoppers(tmp_path):
    tg, _ = _world(tmp_path)
    e = tg.store_profile("e")
    assert e["orders"] == 2 and e["countedOrders"] == 1 and e["refunds"] == 1 and e["refundRate"] == 0.5
    assert e["alsoShoppedAt"] == [{"storeId": "m", "name": "Middle", "verified": False, "sharedBuyers": 1}]
    assert tg.store_profile("m")["distinctBuyers"] == 2 and tg.store_profile("nope") is None


def test_offers_match_on_gtin_despite_zero_padding_and_different_names(tmp_path):
    tg, _ = _world(tmp_path)
    offers = tg.offers_by_gtin("0123456789012")
    assert [(o["storeId"], o["price"], o["inStock"]) for o in offers] == [("m", 9.0, True), ("v", 12.5, True), ("e", 8.0, False)]
    assert tg.offers_by_gtin("garbage") == [] and tg.offers_by_gtin("99999999999999") == []


def test_graph_never_contains_buyer_identity(tmp_path):
    tg, _ = _world(tmp_path)
    ids = {r["id"] for r in tg._q("MATCH (b:Buyer) RETURN b.id AS id LIMIT 100")}
    assert ids and all(i.startswith("b_") and "0x" not in i and "@" not in i for i in ids)
    blob = open(tg.path, "rb").read() if not __import__("os").path.isdir(tg.path) else b""
    assert b"0xa" not in blob and b"mail.example" not in blob


def test_snapshot_is_read_only(tmp_path):
    tg, _ = _world(tmp_path)
    with pytest.raises(relate.Error):
        tg.conn.execute("CREATE (:Store {id: 'evil'})")
    assert tg.stats()["stores"] == 4


def test_snapshot_round_trip_through_s3_and_etag_cache(tmp_path):
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")
    with moto.mock_aws():
        s3 = boto3.client("s3", region_name="eu-west-1")
        s3.create_bucket(Bucket="graph-test-bucket", CreateBucketConfiguration={"LocationConstraint": "eu-west-1"})
        stores, orders = random_world(7)
        src = str(tmp_path / "src.rl")
        g.build_graph(src, stores, {}, orders)
        g.publish_snapshot(s3, "graph-test-bucket", src)
        cache = tmp_path / "cache"
        cache.mkdir()
        first = g.open_snapshot(s3, "graph-test-bucket", cache_dir=str(cache))
        assert first is not None and first.stats()["stores"] == len(stores)
        assert g.open_snapshot(s3, "graph-test-bucket", cache_dir=str(cache), previous=first) is first  # unchanged ETag: no download, same handle
        first.close()
        assert g.open_snapshot(s3, "missing-bucket", cache_dir=str(cache)) is None  # never raises


def test_open_snapshot_without_snapshot_returns_none(tmp_path):
    class NoS3:
        def head_object(self, **kw):
            raise RuntimeError("NoSuchKey")
    assert g.open_snapshot(NoS3(), "graph-test-bucket", cache_dir=str(tmp_path)) is None


def test_committed_demo_store_opens_read_only_and_ignores_the_wash_trading_ring():
    """data/graph/agentshop-trust-demo.rl is what the README and the Devpost entry point judges at."""
    import os
    from pathlib import Path
    store = Path(__file__).resolve().parents[2] / "data" / "graph" / "agentshop-trust-demo.rl"
    assert store.is_file(), "run scripts/build_demo_graph.py"
    assert sorted(p.name for p in store.parent.iterdir()) == sorted([store.name, "README.md"])  # single-file store: no WAL or sidecar files
    tg = g.TrustGraph(str(store))
    try:
        assert tg.stats() == {"stores": 50, "products": 186, "buyers": 372}
        auth = tg.authority(1_796_083_200.0)
        assert [auth[f"shop{i:02d}"]["score"] for i in range(45, 50)] == [0.0] * 5  # 300 large fake purchases earn nothing
        assert max(a["score"] for a in auth.values()) == 1.0 and all(auth[f"shop{i:02d}"]["seeded"] for i in range(12))
        assert len(tg.offers_by_gtin("4006381333931", 50)) == 28
        with pytest.raises(relate.Error):
            tg.conn.execute("CREATE (:Store {id: 'x'})")
    finally:
        tg.close()
    assert os.path.getsize(store) < 2_000_000


def _run_script(*args):
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    return subprocess.run([sys.executable, str(root / "scripts" / args[0]), *args[1:]], capture_output=True, text=True, timeout=120, cwd=root)


def test_judge_demo_script_runs_standalone_and_shows_the_headline_results():
    r = _run_script("relate_demo.py")
    assert r.returncode == 0, r.stderr
    assert "opened agentshop-trust-demo.rl read-only" in r.stdout
    assert "[0.0, 0.0, 0.0, 0.0, 0.0]" in r.stdout                      # the fake-buyer ring earns nothing
    assert "28 stores sell it under 4 different names" in r.stdout      # GTIN matching
    assert "linked to a verified store through" in r.stdout             # the trust path


def test_judge_query_script_explores_read_only_and_rejects_writes():
    r = _run_script("relate_query.py")
    assert r.returncode == 0, r.stderr
    assert "PURCHASED" in r.stdout and "purchases_outside_the_ring" in r.stdout
    ok = _run_script("relate_query.py", "MATCH (s:Store {verified: true}) RETURN count(s) AS verified")
    assert ok.returncode == 0 and "12" in ok.stdout
    bad = _run_script("relate_query.py", "CREATE (:Store {id: 'evil'})")
    assert bad.returncode == 1 and "error" in bad.stderr.lower()        # a judge cannot modify the committed store
    assert _run_script("relate_query.py", "--store", "nope.rl", "RETURN 1").returncode == 2
