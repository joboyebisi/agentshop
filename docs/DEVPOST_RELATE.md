# Devpost submission (Relate hackathon): copy and paste

## Form fields

| Field | Answer |
|---|---|
| **Public GitHub repo URL** | https://github.com/joboyebisi/agentshop |
| **Which Relate mode does your project use?** | **A single file** (`.rl`) |
| **Path to the persistent store in your repo** | `data/graph/agentshop-trust-demo.rl` |
| **Why did you choose this mode?** | A daily job builds the trust graph once from DynamoDB and ships it as one `.rl` file that a read-only Lambda opens and loads into memory, so there is no database server, one object to version and roll back, and no writer lock to manage. A directory store would mean many files per deploy, and in-memory would lose the graph on every cold start. |
| **I confirm my repo is public and Relate is running in my code** | Tick it yourself. Facts behind it: the repo is public; `services/common/python/agentmesh_common/graph.py` imports `relate` and runs Cypher; `services/tests/test_graph.py` (9 tests) and `scripts/relate_demo.py` run against the committed store. |
| **Where does each team member currently live?** | **You must fill this in. I do not know it.** Select every country where a team member lives. |

## Project name
AgentShop

## Elevator pitch (200 characters max)
AI shopping agents must decide whether to pay a shop they have never met. We put the trust graph in Relate: it ignores fake-buyer rings, matches products by GTIN, and shows the evidence.

## Inspiration
Shoppers are starting to hand their shopping to AI agents. An agent about to pay a small independent shop has almost nothing to go on: no brand, no reviews it can trust, and a long tail of shops whose product names do not match anyone else's. AgentShop already turns any WooCommerce, Shopify or hand-built shop into an agent-ready store from one pasted URL. The weak spot was trust. Our ranking computed a TrustRank-style score in plain Python loops over DynamoDB rows. It worked, but it could not answer the questions an agent really asks: *who has bought here, did they come back, did they get refunded, and how is this shop connected to a shop I already trust?* Those are graph questions, so we moved them into Relate.

## What it does
AgentShop keeps a property graph of the marketplace in Relate:

```
(:Store)-[:SELLS]->(:Product)-[:HAS_GTIN]->(:Gtin)        (:Buyer)-[:PURCHASED {amount, at, status, counted}]->(:Store)
```

- **Authority that resists fakes.** Cypher filters the purchases (settled, USD or USDC, at least 5 USD, not a self-purchase) and sums decayed spend per buyer and store. A personalised PageRank seeded on domain-verified stores runs over the result. In the committed demo store, a ring of 5 fake stores making 300 large purchases among themselves scores exactly **0.0**.
- **The same product across stores.** Matching on GTIN finds all **28** sellers of one mug that is sold under 4 different names. Matching on the product name connects at most 8 of them.
- **Evidence an agent can check.** `store_trust_profile` returns a shop's distinct and repeat buyers, refund rate, the other shops its buyers also use, and the shortest purchase chain linking it to a verified shop. `find_same_product` returns offers by GTIN. Both are tools on the Directory MCP server.
- **Safe by construction.** Agents never send Cypher. They call named, parameterised, read-only queries. The snapshot is opened read-only, so writes are refused. Buyer ids are one-way hashes, so no email or wallet address is in the file.

## How it uses Relate
- **Mode: single file.** `data/graph/agentshop-trust-demo.rl` (0.59 MB, no sidecar files). It is synthetic data from `scripts/build_demo_graph.py`: 50 stores, 186 products, 372 buyers, 1,157 orders, fixed seed, so it is reproducible.
- **Python client (`relate-db`).** `graph.py` writes the graph in `UNWIND` batches, opens it with `relate.connect(path, read_only=True)`, and runs parameterised Cypher: `MATCH ... WHERE p.counted ... sum(log(1 + p.amount) * 0.5 ^ (age / $hl))`, `shortestPath(...)` with a `WHERE all(r IN relationships(p) WHERE r.counted)` filter, and aggregations for the profile.
- **Pipeline.** DynamoDB stays the source of truth. The daily `rank-refresh` Lambda builds the `.rl` file, computes authority from it, and uploads it to S3. The directory Lambda downloads it when its ETag changes and opens it read-only. If Relate is missing or the build fails, the job falls back to the old Python calculation and still finishes.
- **Lambda fit.** Relate publishes one `manylinux2014_aarch64` abi3 wheel (12.9 MB zipped, 33.7 MB unzipped) that works on Python 3.12 ARM64. Our layer build fetches that wheel explicitly, so a Windows build machine cannot ship the wrong binary.

## How we built it
- **Reference-model testing.** The graph path must agree with the old in-Python implementation. A test builds **200 random marketplaces** (self-purchases, dust, refunds, non-USD orders, bad dates) and requires identical authority scores to 1e-9. Another test pins the committed store: counts, the zero-score ring, 28 GTIN matches, and refused writes.
- **Failure isolation.** A failed S3 upload no longer discards a good result, and a graph failure never fails the nightly refresh. Both are tested.
- **Measured, not claimed.** `scripts/graph_benchmark.py` on 300 stores and 30,000 orders: scores identical (max difference 0), authority compute about the same speed as the Python path (about 5 s, **no speed gain**), snapshot build about 4 s, 10.5 MB, cold open about 150 ms. A GTIN lookup takes about 3 ms and a full trust profile about 30 ms. GTIN matching connected 202 of 202 sellers where name matching connected at most 57.
- **Stack around it.** AWS CDK (10 stacks, eu-west-1), Lambda (Python 3.12, ARM64), Step Functions, DynamoDB, OpenSearch Serverless, Bedrock (Claude Haiku 4.5, Titan v2), KMS signed manifests, x402 USDC and AgentCore card payments, MCP, Next.js on CloudFront. 167+ tests.
- **Built with Kiro.** Specs, steering, hooks and sub-agents. The new acceptance criteria are AC-2.5 to AC-2.10 in `.kiro/specs/agentmesh-platform/requirements.md`.

## Challenges we ran into
- **Matching a Python reference exactly.** Decay, the per-pair cap, and refund penalties had to produce the same numbers once moved into Cypher. The 200-world test caught a weight bug early (I had double-handled the decay factor).
- **Trust is not the same as matching.** GTIN matching returned cheap offers from the fake ring. Relate tells you they are the same product; it does not tell you to trust the seller. The demo prints `verified` next to each offer for this reason, and agents should combine both tools.
- **Single-writer files.** A Relate file store has one writer and a connection belongs to one thread. That shaped the design: one job writes, many Lambdas read a downloaded copy.
- **Honest performance.** Moving authority into Relate did not make it faster. The gain is in what we can now ask.

## What we learned
- A graph database earns its place on the questions that follow relationships (paths, shared buyers), not on a calculation you already do in a loop.
- Read-only by default, named queries instead of free-form Cypher, and a one-way hash on identities made it easy to say yes to a graph full of commercial data about other merchants.

## What's next
- Deploy the graph to the live AWS stack and register `store_trust_profile` and `find_same_product` with AgentCore Gateway.
- Feed the authority score back as a column on `find_same_product` offers, so one call returns both match and trust.
- Use Relate for the merchant improvement loop (which fixes lifted which scores).

## Status and honesty notes (read this)
- **The Relate integration runs locally and in tests, not yet on the live site.** The Lambda layer and IAM changes are written and typechecked, but the AWS deployment of this feature is pending, so https://d3a24ufjcfj8es.cloudfront.net does not use Relate yet. The committed store and the scripts below are the working proof.
- **The demo data is synthetic.** It is generated, not taken from real merchants or buyers.
- **AgentShop existed before this hackathon.** The platform (ingestion, signed manifests, MCP, payments, dashboard) was built earlier and entered in another hackathon. **The Relate trust graph, the two MCP tools, the committed store, the demo scripts, the tests and the benchmark are the new work for this submission.** See the git history: the Relate work is in commits after `d5497c9`.

## Built with (tags)
relate, python, graph-database, cypher, mcp, aws-lambda, aws-cdk, amazon-s3, amazon-dynamodb, amazon-bedrock, typescript, next.js, x402

## "Try it out" links
- https://github.com/joboyebisi/agentshop
- https://d3a24ufjcfj8es.cloudfront.net (the product; does not use Relate until the pending deploy)

## Testing instructions (judges)
No AWS account or keys needed. Python 3.12+.
```powershell
git clone https://github.com/joboyebisi/agentshop; cd agentshop
python -m venv .venv; .\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\python scripts/relate_demo.py                      # opens data/graph/agentshop-trust-demo.rl read-only; prints the three answers
.\.venv\Scripts\python -m pytest -q services/tests/test_graph.py   # 9 tests, incl. 200 random marketplaces vs the Python reference
.\.venv\Scripts\python scripts/graph_benchmark.py 300 30000        # measurements (takes about a minute)
```
Expected from `relate_demo.py`: the 5 ring stores score `0.0`; 28 stores sell the mug under 4 names, listed cheapest first with a `verified` flag; a trust profile shows buyers, repeat buyers, refund rate and the purchase chain to a verified shop.
Where to read the code: `services/common/python/agentmesh_common/graph.py`, `services/ranking/rank-refresh/handler.py`, `services/common/python/agentmesh_common/directory.py` (MCP tools).

## Demo video
`<ADD YOUR VIDEO URL>`: suggested 2-minute script: (1) run `relate_demo.py` and show the ring scoring 0.0; (2) show the same mug under four names and 28 sellers; (3) `store_trust_profile` for one shop; (4) show the read-only refusal and the test run.

## Team
`<YOUR NAME>` · `<LINKEDIN>` · countries of residence: `<FILL IN>`
