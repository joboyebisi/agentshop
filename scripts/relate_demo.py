#!/usr/bin/env python3
"""Open the committed Relate store read-only and answer the questions AgentShop asks of it.

Usage: python scripts/relate_demo.py [path/to/store.rl]      (default: data/graph/agentshop-trust-demo.rl)
Needs only `pip install relate-db`; no AWS. The data is synthetic (see scripts/build_demo_graph.py).
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "services/common/python"))
from agentmesh_common import graph as g  # noqa: E402

path = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "data/graph/agentshop-trust-demo.rl")
t = time.perf_counter()
tg = g.TrustGraph(path)  # relate.connect(path, read_only=True): loaded once, writes refused
print(f"opened {Path(path).name} read-only in {(time.perf_counter() - t) * 1000:.0f} ms: {tg.stats()}\n")

NOW = 1_796_083_200.0  # 2026-12-01, the date the demo data was generated for
auth = tg.authority(NOW)
ranked = sorted(auth.items(), key=lambda kv: -kv[1]["score"])
print("1. Authority (TrustRank over purchases), top 5 and the wash-trading ring")
for sid, a in ranked[:5]:
    print(f"   {sid}  score {a['score']:.3f}  buyers {a['buyers']:>3}  {'verified' if a['seeded'] else 'unverified'}")
ring = [f"shop{i:02d}" for i in range(45, 50)]
print(f"   ring {ring[0]}..{ring[-1]}: scores {[auth[s]['score'] for s in ring]}  <- 300 large fake purchases, no path to the verified core")
print(f"   self-dealing shop20 / shop21: {auth['shop20']['score']:.3f} / {auth['shop21']['score']:.3f} (only their genuine buyers count; 15 purchases each by their own wallet are ignored)\n")

print("2. The same mug across stores, matched on GTIN not on name")
offers = tg.offers_by_gtin("4006381333931", 6)
for o in offers:
    print(f"   {o['storeId']}  {o['price']:>6.2f}  {'in stock' if o['inStock'] else 'out':<8} {'verified  ' if o['verified'] else 'unverified'}  sold as '{o['name']}'")
names = tg._q("MATCH (:Gtin {code: '4006381333931'})<-[:HAS_GTIN]-(p:Product) RETURN count(DISTINCT p.name) AS n")[0]["n"]
total = tg._q("MATCH (:Gtin {code: '4006381333931'})<-[:HAS_GTIN]-(:Product)<-[:SELLS]-(s:Store) RETURN count(DISTINCT s) AS n")[0]["n"]
print(f"   {total} stores sell it under {names} different names. Matching says nothing about trust: check verified/authority too\n")

target = next(sid for sid, a in ranked if not a["seeded"] and a["buyers"] > 5)
p = tg.store_profile(target)
print(f"3. Why should an agent trust {target}? (store_trust_profile)")
print(f"   {p['distinctBuyers']} buyers, {p['repeatBuyers']} repeat, refund rate {p['refundRate']:.1%}, volume ${p['countedVolumeUsd']:,.0f}")
print(f"   linked to a verified store through: {p['trustPath']['stores'] if p['trustPath'] else 'no path'}")
print(f"   buyers also shop at: {[s['storeId'] for s in p['alsoShoppedAt'][:3]]}")
tg.close()
