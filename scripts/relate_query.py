#!/usr/bin/env python3
"""Run any Cypher against the committed Relate store, read-only. Judges: this is the quickest way to explore the graph.

Usage:
  python scripts/relate_query.py                       # schema + a few example queries
  python scripts/relate_query.py "MATCH (s:Store) RETURN s.id, s.verified LIMIT 5"
  python scripts/relate_query.py --store path/to/other.rl "MATCH (n) RETURN count(n) AS n"

The store is opened with read_only=True, so nothing you type can change it. Needs only: pip install relate-db
"""
import argparse
import sys
from pathlib import Path

import relate

DEFAULT = Path(__file__).resolve().parent.parent / "data" / "graph" / "agentshop-trust-demo.rl"
EXAMPLES = [
    ("Node counts by label", "MATCH (n) RETURN labels(n)[0] AS label, count(n) AS n ORDER BY n DESC"),
    ("Relationship counts", "MATCH ()-[r]->() RETURN type(r) AS type, count(r) AS n ORDER BY n DESC"),
    ("Verified stores (the trusted core)", "MATCH (s:Store {verified: true}) RETURN s.id AS id, s.name AS name, s.readiness AS readiness ORDER BY id LIMIT 5"),
    ("Who sells GTIN 4006381333931, cheapest first",
     "MATCH (:Gtin {code: '4006381333931'})<-[:HAS_GTIN]-(p:Product)<-[:SELLS]-(s:Store) "
     "RETURN s.id AS store, s.verified AS verified, p.name AS sold_as, p.price AS price ORDER BY price LIMIT 5"),
    ("The fake-buyer ring (shop45-49): large purchases, but every buyer shops only inside the ring. "
     "They count as purchases; they earn 0 authority because no buyer links them to a verified store (run scripts/relate_demo.py for the score)",
     "MATCH (b:Buyer)-[:PURCHASED]->(r:Store) WHERE r.id >= 'shop45' WITH DISTINCT b "
     "MATCH (b)-[p:PURCHASED]->(s:Store) "
     "RETURN count(DISTINCT b) AS ring_buyers, count(p) AS purchases, sum(p.amount) AS usd, "
     "sum(CASE WHEN s.id >= 'shop45' THEN 0 ELSE 1 END) AS purchases_outside_the_ring"),
]


def show(rows: list[dict]) -> None:
    if not rows:
        print("  (no rows)")
        return
    cols = list(rows[0].keys())
    cells = [[("" if r[c] is None else f"{r[c]:.2f}" if isinstance(r[c], float) else str(r[c])) for c in cols] for r in rows]
    widths = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(cols)]
    print("  " + "  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    print("  " + "  ".join("-" * w for w in widths))
    for row in cells:
        print("  " + "  ".join(v.ljust(w) for v, w in zip(row, widths)))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cypher", nargs="?", help="a Cypher statement (omit to run the examples)")
    ap.add_argument("--store", default=str(DEFAULT), help="path to a .rl store (default: the committed demo store)")
    a = ap.parse_args()
    if not Path(a.store).is_file():
        print(f"store not found: {a.store}", file=sys.stderr)
        return 2
    conn = relate.connect(a.store, read_only=True)
    try:
        for title, q in ([("Your query", a.cypher)] if a.cypher else EXAMPLES):
            print(f"\n{title}\n  {q}")
            try:
                show([dict(r) for r in conn.execute(q).fetchall()])
            except relate.Error as e:
                print(f"  error: {e}", file=sys.stderr)
                return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
