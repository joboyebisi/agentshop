#!/usr/bin/env python3
"""Build the committed demo store: data/graph/agentshop-trust-demo.rl (a single-file relate store).

The data is SYNTHETIC and deterministic (seeded). It is not real merchant or buyer data. It models a small marketplace with:
  * 12 domain-verified stores (the trusted core) and 38 unverified ones
  * the same physical products sold under different names (so GTIN matching beats name matching)
  * a wash-trading ring: 5 unverified stores whose "buyers" only buy from each other, to show authority ignores them
  * a store that buys from itself, and refunds, which must not count
Usage: python scripts/build_demo_graph.py
"""
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "services/common/python"))
from agentmesh_common import graph as g  # noqa: E402
from agentmesh_common.ranking import TIER_2  # noqa: E402

OUT = ROOT / "data" / "graph" / "agentshop-trust-demo.rl"
BASE = datetime(2026, 12, 1, tzinfo=timezone.utc)  # fixed, so the store is reproducible
PRODUCTS = [  # (gtin, [names the same product is sold under], base price)
    ("4006381333931", ["Ceramic Coffee Mug 350ml", "Mug, ceramic (350 ml)", "Coffee mug - white", "MUG 350"], 11.0),
    ("5012345678900", ["Hand-carved Olive Wood Bowl", "Olive wood bowl, hand carved", "Wooden salad bowl (olive)"], 34.0),
    ("0736372103002", ["Beaded Leather Tote", "Leather tote bag, beaded", "Tote - beaded leather"], 89.0),
    ("8710103855437", ["Organic Rooibos Tea 100g", "Rooibos tea, organic (100 g)"], 6.5),
    ("3760123456785", ["Linen Table Runner 180cm", "Table runner, linen, 180 cm"], 24.0),
    ("9780140449136", ["Woven Basket (medium)", "Medium woven basket", "Basket, woven, M"], 28.0),
]


def build() -> dict:
    rnd = random.Random(2026)
    stores = {}
    for i in range(50):
        verified = i < 12
        stores[f"shop{i:02d}"] = {"storeId": f"shop{i:02d}", "name": f"Demo Shop {i:02d}", "domain": f"shop{i:02d}.example",
                                  "payoutWallet": f"0x{i:040x}", "trustTier": TIER_2 if verified else "TIER_1_UNCLAIMED",
                                  "platform": rnd.choice(["woocommerce", "shopify", "html"]),
                                  "readiness": {"score": rnd.randint(70, 95) if verified else rnd.randint(25, 80)}}
    ring = [f"shop{i:02d}" for i in range(45, 50)]  # unverified, trade only with each other
    ids = [s for s in stores if s not in ring]
    products = {}
    for sid in stores:
        lst = []
        for gtin, names, base in rnd.sample(PRODUCTS, rnd.randint(2, 5)):
            lst.append({"sku": f"{gtin[-4:]}-{rnd.randint(1, 99)}", "name": rnd.choice(names), "gtin": gtin if rnd.random() < 0.8 else None,
                        "priceMin": f"{base * rnd.uniform(0.8, 1.3):.2f}", "inStock": rnd.random() < 0.9})
        products[sid] = lst
    orders, n = [], 0

    def order(store, payer, total, status="SETTLED", days=None):
        nonlocal n
        n += 1
        when = BASE - timedelta(days=rnd.uniform(0, 120) if days is None else days)
        orders.append({"orderId": f"d{n:05d}", "storeId": store, "payer": payer, "total": f"{total:.2f}", "currency": "USDC",
                       "status": status, "createdAt": when.isoformat()})

    buyers = [f"0xdemo{j:04d}" for j in range(220)]
    for b in buyers:  # genuine buyers shop at 1-4 stores, mostly verified ones; a few refunds
        for sid in rnd.sample(ids, rnd.randint(1, 4)):
            for _ in range(rnd.choice([1, 1, 1, 2, 3])):
                order(sid, b, rnd.uniform(8, 220), status=rnd.choices(["SETTLED", "REFUNDED"], [94, 6])[0])
    for k, sid in enumerate(ring):  # wash trading: fake wallets buy only inside the ring, in large amounts
        for j in range(30):
            order(sid, f"0xring{k}{j:02d}", rnd.uniform(150, 400))
            order(ring[(k + 1) % len(ring)], f"0xring{k}{j:02d}", rnd.uniform(150, 400))
    for sid in ("shop20", "shop21"):  # self-purchases by the store's own wallet and its own email domain
        for _ in range(15):
            order(sid, stores[sid]["payoutWallet"], 300)
    return g.build_graph(str(OUT), stores, products, orders)


if __name__ == "__main__":
    counts = build()
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1e6:.2f} MB): {counts}")
    siblings = [p.name for p in OUT.parent.iterdir() if p != OUT and p.name != "README.md"]
    print("other files in data/graph:", siblings or "none (single-file store)")
