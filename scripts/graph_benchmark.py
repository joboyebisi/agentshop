#!/usr/bin/env python3
"""Measure the relate trust graph against the in-Python MeshRank on a synthetic marketplace.

Usage: python scripts/graph_benchmark.py [stores] [orders]      (defaults: 300 stores, 30000 orders)

Reports (1) agreement of authority scores, (2) build / open / query timings and snapshot size,
(3) what the graph answers that the Python path cannot: GTIN matching across differently named products,
refund rates, and the purchase chain that links an unverified store to the verified core.
"""
import os
import random
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "services/common/python"))
from agentmesh_common import graph as g  # noqa: E402
from agentmesh_common.ranking import TIER_2, authority_scores  # noqa: E402


def world(n_stores: int, n_orders: int, seed: int = 1):
    rnd = random.Random(seed)
    stores = {f"s{i}": {"storeId": f"s{i}", "name": f"Shop {i}", "domain": f"shop{i}.example", "payoutWallet": f"0x{i:040x}",
                        "trustTier": TIER_2 if i % 10 == 0 else "TIER_1_UNCLAIMED"} for i in range(n_stores)}
    ids, buyers = list(stores), [f"0xbuyer{j}" for j in range(max(50, n_orders // 12))]
    now = time.time()
    orders = []
    for k in range(n_orders):
        sid = rnd.choice(ids)
        orders.append({"orderId": f"o{k}", "storeId": sid, "payer": rnd.choice(buyers), "total": str(round(rnd.uniform(2, 300), 2)),
                       "currency": "USDC", "status": rnd.choices(["SETTLED", "REFUNDED", "PENDING"], [90, 6, 4])[0],
                       "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now - rnd.uniform(0, 200) * 86400))})
    # the same physical product sold under different names, so name matching cannot connect them
    names = ["Ceramic Coffee Mug 350ml", "Mug, ceramic (350 ml)", "Coffee mug - white", "MUG 350"]
    products = {sid: [{"sku": "MUG", "name": rnd.choice(names), "gtin": "0" + "4006381333931" if rnd.random() < 0.7 else None,
                       "priceMin": str(round(rnd.uniform(8, 15), 2)), "inStock": rnd.random() < 0.9}] for sid in ids}
    return stores, products, orders, now


def main() -> None:
    n_stores = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    n_orders = int(sys.argv[2]) if len(sys.argv) > 2 else 30000
    stores, products, orders, now = world(n_stores, n_orders)
    print(f"world: {n_stores} stores, {n_orders} orders, {sum(len(p) for p in products.values())} products\n")

    t = time.perf_counter()
    want = authority_scores(stores, orders, now)
    t_py = time.perf_counter() - t

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "trust.rl")
        t = time.perf_counter()
        counts = g.build_graph(path, stores, products, orders)
        t_build = time.perf_counter() - t
        size = os.path.getsize(path) / 1e6
        t = time.perf_counter()
        tg = g.TrustGraph(path)
        t_open = time.perf_counter() - t
        t = time.perf_counter()
        got = tg.authority(now)
        t_auth = time.perf_counter() - t

        worst = max(abs(got[s]["score"] - want[s]["score"]) for s in want)
        print("1. Agreement with the in-Python MeshRank")
        print(f"   max score difference across {len(want)} stores: {worst:.2e}  ({'identical' if worst < 1e-9 else 'DIFFERS'})\n")

        print("2. Cost")
        print(f"   python authority_scores              {t_py * 1000:9.0f} ms")
        print(f"   graph build (daily job, writes .rl)  {t_build * 1000:9.0f} ms   snapshot {size:.1f} MB")
        print(f"   graph open read-only (cold start)    {t_open * 1000:9.0f} ms")
        print(f"   graph authority (warm)               {t_auth * 1000:9.0f} ms\n")

        print("3. Questions only the graph answers (warm latency)")
        target = next(s for s in stores if stores[s]["trustTier"] != TIER_2)
        for label, fn in (("offers for one GTIN across all stores", lambda: tg.offers_by_gtin("4006381333931")),
                          ("full trust profile of one store", lambda: tg.store_profile(target)),
                          ("trust path to verified core", lambda: tg.trust_path(target))):
            t = time.perf_counter()
            res = fn()
            print(f"   {label:<40}{(time.perf_counter() - t) * 1000:8.1f} ms")
        offers = tg.offers_by_gtin("4006381333931")
        by_name = {}
        for sid, plist in products.items():
            for p in plist:
                by_name.setdefault(p["name"].lower(), set()).add(sid)
        truth = sum(1 for plist in products.values() if plist[0]["gtin"])
        in_graph = tg._q("MATCH (:Gtin {code: $c})<-[:HAS_GTIN]-(:Product)<-[:SELLS]-(s:Store) RETURN count(DISTINCT s) AS n", c="4006381333931")[0]["n"]
        best_name_group = max(len({sid for sid in v if products[sid][0]["gtin"]}) for v in by_name.values())
        print(f"\n   Same mug (one GTIN) is sold by {truth} stores under {len(by_name)} different names.")
        print(f"   Graph matches {in_graph}/{truth} by GTIN (a query returns the cheapest {len(offers)}; the cap is 50).")
        print(f"   Matching on product name connects at most {best_name_group}/{truth}.")
        prof = tg.store_profile(target)
        print(f"   {target}: {prof['distinctBuyers']} buyers, {prof['repeatBuyers']} repeat, refund rate {prof['refundRate']:.1%}, "
              f"trust path {prof['trustPath']['stores'] if prof['trustPath'] else 'none'}")
        tg.close()
    print(f"\nbuilt: {counts}")


if __name__ == "__main__":
    main()
