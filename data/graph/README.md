# `data/graph/`: the persistent Relate store

`agentshop-trust-demo.rl` is a **single-file** [Relate](https://relatedb.ai) store (0.59 MB). It is **synthetic**: 50 stores, 186 products, 6 GTINs, 372 buyers and
1,157 orders generated with a fixed seed by [`scripts/build_demo_graph.py`](../../scripts/build_demo_graph.py). No real merchant or buyer data is in it.
Buyer ids are one-way hashes.

## Look at it in 30 seconds (Python 3.10+, no AWS, no keys)
```
pip install relate-db
python scripts/relate_demo.py                 # the three answers AgentShop gives agents
python scripts/relate_query.py                # schema counts + example Cypher with results
python scripts/relate_query.py "MATCH (s:Store {verified: true}) RETURN count(s) AS verified"   # your own query (read-only)
```
With the Relate CLI ([install](https://relatedb.ai/docs/get-started/install/)): `relate --database data/graph/agentshop-trust-demo.rl --read-only --mode envelope "MATCH (n) RETURN count(n) AS n"`

## Schema
```
(:Store   {id, name, domain, tier, verified, readiness, platform})
(:Product {key, sku, name, brand, gtin, price, inStock})
(:Gtin    {code})
(:Buyer   {id})                                              -- id = sha256 prefix, never an email or wallet
(:Store)-[:SELLS]->(:Product)-[:HAS_GTIN]->(:Gtin)
(:Buyer)-[:PURCHASED {orderId, amount, at, status, usd, counted}]->(:Store)
```
`counted` is true for a settled USD/USDC order of at least 5 USD that is not a self-purchase. Authority (TrustRank-style PageRank seeded on `verified` stores)
runs over `counted` purchases; see `TrustGraph.authority` in [`graph.py`](../../services/common/python/agentmesh_common/graph.py).

## What is planted in the data, so you can find it
| Planted | Where | What to look for |
|---|---|---|
| 12 verified stores | `shop00`-`shop11` | the trusted core |
| A fake-buyer ring | `shop45`-`shop49` | 150 buyers, 300 purchases, about $83.7k, none outside the ring; authority exactly 0.0 |
| Self-dealing stores | `shop20`, `shop21` | 15 purchases each from the store's own wallet, ignored (`counted = false`) |
| One mug under 4 names | GTIN `4006381333931` | 28 sellers found by GTIN; matching on name connects at most 8 |
| Refunds | about 6% of genuine orders | `status` is `REFUNDED`; they reduce edge weight |

## Rebuild it
`python scripts/build_demo_graph.py` regenerates the same counts. The file is marked binary in `.gitattributes`, so git never rewrites it.
The same code path, `graph.build_graph`, builds the production snapshot from DynamoDB (`services/ranking/rank-refresh`), uploaded to S3 and opened read-only by the directory Lambda.
