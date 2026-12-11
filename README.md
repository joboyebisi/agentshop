<p align="center"><img src="apps/web/public/logo.svg" alt="AgentShop" height="56"></p>

<p align="center"><b>Paste your store URL. AI agents can find it, trust it and pay for it in minutes.</b><br>
AgentShop is a zero-code layer that turns any WooCommerce, Shopify or hand-built shop into an agent-ready store on the AgentMesh network.</p>

<p align="center">
<a href="https://d3a24ufjcfj8es.cloudfront.net">Live demo</a> ·
<a href="docs/ARCHITECTURE.md">Architecture</a> ·
<a href="docs/PAYMENTS.md">Payments</a> ·
<a href="docs/KIRO.md">How we built it with Kiro</a> ·
<a href="docs/STATUS.md">Status</a>
</p>

---

> **Relate at a glance (for judges)**
>
> | | |
> |---|---|
> | Relate mode | **Single file** |
> | Persistent store | [`data/graph/agentshop-trust-demo.rl`](data/graph/agentshop-trust-demo.rl) (0.59 MB, synthetic data; guide in [`data/graph/README.md`](data/graph/README.md)) |
> | Where Relate runs in code | [`services/common/python/agentmesh_common/graph.py`](services/common/python/agentmesh_common/graph.py), used by the daily job and the live Directory MCP |
> | See it in under a minute | `pip install relate-db`, then `python scripts/relate_demo.py` and `python scripts/relate_query.py` (Python 3.10+, no AWS, no keys) |
> | Deeper | [How it uses Relate](#how-it-uses-relate) |

## Why

Shoppers are starting to buy through AI agents (ChatGPT, Claude, Gemini, Amazon's agents). Agents need structured catalogues, a
verifiable seller identity, a machine-readable way to pay, and somewhere to discover shops. Most of the world's small shops have none of
that, and no developer to add it. AgentShop gives them all four from one URL.

## What it does

| Step | What happens | Where |
|---|---|---|
| **1. Paste a URL** | Detects the platform in under 10 s and explains how it knows ("`/products.json` answered, page names `x.myshopify.com`, behind Cloudflare"). | `detect.py` |
| **2. Twin** | Imports the catalogue (WooCommerce Store API, Shopify feed, or JSON-LD/microdata/HTML with Claude Haiku 4.5 as a last resort) into a live twin, re-synced every 6 hours by content hash. | `ingestion/*` |
| **3. Identity** | Signs an `agent.json` manifest with KMS (ECDSA P-256), including the payout address, so buyers can detect a swapped wallet. | `service.py`, `signing.py` |
| **4. Connect** | Per-store MCP server and a private sandbox connector the merchant can test with their own agent before going live. | `mcp.py`, `sandbox.py` |
| **5. Discover** | Directory MCP ranks shops with **MeshRank**: relevance, agent-readiness, TrustRank-style authority, availability, price. Every score is explained. | `ranking.py`, `directory.py` |
| **6. Get paid** | Agents pay USDC over **x402** (Base); humans and agents pay by card, PayPal or Amazon Pay through **AgentCore payments**. Unclaimed shops are paid into escrow and the owner gets a claim email. | `payments-seller/*` |
| **7. Fulfil** | Paid orders are pushed into the merchant's WooCommerce or Shopify admin with discount-scaled lines. | `order-pusher` |
| **8. Improve** | Merchant sees agent activity (impressions → searches → quotes → checkouts → orders), gets notifications, and applies AI-drafted fixes to their real store after reviewing each before/after. | `metrics.py`, `notify.py`, `improve.py` |

Merchants claim a unique shop name (`/s/<name>`), prove their domain (DNS TXT, WooCommerce one-click approval or Shopify install),
and invite their team as owner, admin or staff.

## Architecture

```
                      ┌─────────────────────── CloudFront + S3 (Next.js static) ──────────────────────┐
 merchant ── browser ─┤ chat onboarding · dashboard (twin, activity, notifications, one-click fixes)  │
                      └───────────────┬────────────────────────────────────────────────────────────────┘
                                      │ Cognito (email + Google)            AI agents (MCP, x402)
                                      ▼                                              │
                     ┌──────────── API Gateway (REST, WAF) ◄─────────────────────────┘
                     │
   ┌─────────────────┼───────────────────┬──────────────────────┬───────────────────────┐
   ▼                 ▼                   ▼                      ▼                       ▼
 Ingest API     Merchant API        Agent API / MCP        Directory MCP         x402 + fiat handlers
   │            (RBAC, connectors,  (catalogue, quotes,    (MeshRank search)     (AgentCore payments,
   │             fixes, metrics)     sandbox)                                      escrow, replay guard)
   ▼                 │                   │                      │                       │
 Step Functions: detect → extract (Bedrock Haiku 4.5) → provision + sign (KMS) → embed (Titan v2 → OpenSearch Serverless)
                     │                                                                  │
                     └──────── DynamoDB single table · EventBridge ──► order-pusher ──► WooCommerce / Shopify
                                         │
                         CloudWatch: EMF agent metrics, error metric filters, alarms → SNS email, dashboard
```

Ten CDK stacks (`infra/lib`): CoreData, Ingestion, AgentRuntime, Trust, Payments, Fulfilment, Api, Observability, Web, Budget.
Details in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## MeshRank (discovery ranking)

`score = 0.50 relevance + 0.20 readiness + 0.15 authority + 0.10 availability + 0.05 price`

- **Readiness (0-100):** what agents actually read: GTINs, images, descriptions, brand, specs, stock, structured data, verified domain,
  payment rails, connected platform, payout. Each gap names its fix and its point gain, and many can be fixed with one click.
- **Authority:** personalised PageRank seeded on domain-verified stores over the buyer-store purchase graph. Self-purchases, dust and
  refunded orders do not count; one buyer is capped; old orders decay. 200 fake buyers with no path to the trusted core earn about 0 (tested).

## How it uses Relate
**Relate mode: single file.** The persistent store is [`data/graph/agentshop-trust-demo.rl`](data/graph/agentshop-trust-demo.rl)
(0.59 MB, one `.rl` file, no sidecar files). The data in it is synthetic: 50 stores, 186 products, 372 buyers, 1,157 orders, generated by
[`scripts/build_demo_graph.py`](scripts/build_demo_graph.py) with a fixed seed.

[Relate](https://relatedb.ai) (`relate-db`, Python client) holds AgentShop's trust graph, which is what an AI shopping agent asks before it pays a shop it has never met:
```
(:Store)-[:SELLS]->(:Product)-[:HAS_GTIN]->(:Gtin)          (:Buyer)-[:PURCHASED {amount, at, status, counted}]->(:Store)
```
- **Why a single file:** a file is built once a day from DynamoDB (the source of truth), uploaded to S3 and opened **read-only** by the directory
  Lambda. Relate loads a read-only store once, so a warm Lambda answers from memory with no database server, and a file is one object to
  version, ship and roll back. A directory store would need several files and a writer lock, and `:memory:` would lose the graph on every cold start.
- **Where the code is:** [`services/common/python/agentmesh_common/graph.py`](services/common/python/agentmesh_common/graph.py) builds the graph
  (`UNWIND` batches), computes authority, and exposes named, parameterised, read-only queries. There is no free-form Cypher for agents.
  The daily job is [`services/ranking/rank-refresh`](services/ranking/rank-refresh/handler.py); the agent-facing tools are `store_trust_profile` and
  `find_same_product` on the Directory MCP ([`directory.py`](services/common/python/agentmesh_common/directory.py)).
- **What Relate answers that a name search cannot:**
  1. **Authority:** the graph filters out dust, self-purchases and refunds in Cypher and a personalised PageRank runs over what is left. A ring of 5 fake stores
     making 300 large purchases among themselves scores exactly 0. Scores equal the previous in-Python implementation on 200 random marketplaces (tested).
  2. **Same product across stores:** matching on GTIN finds all 28 sellers of one mug sold under 4 different names. Matching on the product name connects at most 8 of them.
  3. **Evidence:** a store's buyers, repeat buyers, refund rate, the other stores its buyers use, and the shortest purchase chain to a domain-verified store.
- **Privacy and safety:** buyer ids are one-way hashes (no emails or wallets in the file); the snapshot is opened read-only; writes are refused.
- **Fallback:** if Relate is missing or the build fails, the daily refresh uses the previous pure-Python calculation and still completes.

Try it (no AWS, no keys; Python 3.10 or newer; works on Windows, macOS and Linux):
```
git clone https://github.com/joboyebisi/agentshop && cd agentshop
python -m venv .venv
. .venv/bin/activate            # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements-relate.txt     # relate-db, plus pytest and moto for the tests (no strands, no AWS)
python scripts/relate_demo.py              # opens the store read-only and prints the three answers above
python scripts/relate_query.py             # schema counts and example Cypher with results
python scripts/relate_query.py "MATCH (s:Store {verified: true}) RETURN count(s) AS verified"    # your own read-only query (prints 12)
python -m pytest -q services/tests/test_graph.py   # 11 tests, including 200 random marketplaces vs the Python reference
python scripts/graph_benchmark.py          # 300 stores / 30,000 orders: agreement, timings, GTIN coverage (about a minute)
```
With the Relate CLI ([install](https://relatedb.ai/docs/get-started/install/)): `relate --database data/graph/agentshop-trust-demo.rl --read-only --mode envelope "MATCH (s:Store {verified: true}) RETURN count(s) AS verified"`.
CI runs the same steps on a clean Linux machine on every push (job `relate`), so the store built on Windows is checked to open on Linux.

Status: **deployed** to the live AWS stack (eu-west-1) on 2026-12-11 and exercised there. On Lambda (ARM64, Python 3.12) the daily job built the graph
from the real catalogue, computed authority from it (`authoritySource: graph`), and uploaded `graph/trust-v1.rl` to S3. The live Directory MCP now lists
`store_trust_profile` and `find_same_product`, and `store_trust_profile` answered for a real store by opening that snapshot with Relate.
The live marketplace is still small (2 stores, 3,036 products, 0 orders, no GTINs), so live trust profiles are empty and `find_same_product` returns no offers yet.
The committed demo store above is where the populated behaviour (fake-buyer ring scoring 0, 28 GTIN matches, a trust path) can be seen.

## Quick start (no AWS account needed)

```powershell
python -m venv .venv; .\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -q                         # 167 tests (moto; no network)
.\.venv\Scripts\python scripts/dev_server.py                # local API :8787 + a plain-HTML test shop :8081
cd apps/web; copy .env.example .env.local; npm install; npm run dev   # http://localhost:3000
```

Paste `http://127.0.0.1:8081` into the chat. The agents read the shop, give you a sandbox connector and a "Test here" button that plays
an AI buyer. Other helpers: `scripts/probe_store.py <url>` (real detection and extraction), `scripts/demo_local.py` (multi-agent harness).

## Deploy

```powershell
.\.venv\Scripts\python scripts/build_layer.py               # always first: a stale layer breaks imports in Lambda
cd infra; npm install; npx cdk bootstrap -c region=eu-west-1
npx cdk deploy --all -c region=eu-west-1 -c deployWeb=true -c webOrigin=https://<your-cloudfront> -c sesFromEmail=<you@domain> `
  -c extractionModelId=eu.anthropic.claude-haiku-4-5-20251001-v1:0 -c googleClientId=<id> -c authDomainPrefix=<prefix>
```

eu-west-1 is used because AgentCore payments supports card, PayPal and Amazon Pay there. Full guide: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Operating it

- **Dashboard** `AgentShop` in CloudWatch: errors per function, API 5xx and latency, agent activity by kind.
- **Alarms** `agentshop-logged-errors` and `agentshop-api-5xx` email the operator.
- **API 500s return an `errorId`.** Search for it with the saved Logs Insights query "AgentShop errors" to get the stack trace.
- A read-only Kiro agent, `deploy-verifier`, checks stacks, web, API and alarms after each deploy.

## Security model

- Merchant URLs are fetched only through `safe_fetch`: public IPs only, connection pinned to the validated IP, redirects re-validated,
  sizes and times capped.
- Prices come from the server-side catalogue or a signed quote, never from the client. Stock reservation, replay protection and
  single-use quotes run in one DynamoDB transaction.
- Merchant text is treated as untrusted data in every model prompt; model output is forced into tool schemas and validated.
- Connector credentials live in Secrets Manager; PSP keys go to AgentCore Identity and are never stored by us.
- RBAC: Cognito proves identity; every handler checks the store role (owner > admin > staff). Brand, route and staff shop names are reserved.
- Writes to a merchant's store happen only after an admin approves the exact change. GTINs are never generated.

## Repository layout

```
apps/web/            Next.js portal: chat onboarding, public shop pages, dashboard, account, invites
infra/               AWS CDK (TypeScript), 10 stacks, plus tests for the CloudFront rewrite and env wiring
services/common/     agentmesh_common: the shared Lambda layer
services/*/          Lambda handlers: ingestion, trust-verifier, payments-seller, fulfilment-bridge, identity, ranking
agents/              multi-agent harness, Strands buyer/seller agents, evals
brand/               logo and favicon generator, DESIGN.md
docs/                architecture, payments, deployment, status, Kiro write-up
.kiro/               specs, steering, hooks and a custom agent used to build this
```

## Status and limits

Deployed and working in eu-west-1: onboarding, twin, signed manifests, MCP, sandbox, directory, Cognito with Google, RBAC, shop names,
merchant dashboard. Not finished: a human checkout page for fiat, automated escrow payout (manual by design, we never custody funds),
Solana x402, and Celo. Large brands behind bot protection may block imports until the merchant connects their store.
See [docs/STATUS.md](docs/STATUS.md).

## Built with Kiro

Specs, steering, hooks, sub-agents and a custom agent: [docs/KIRO.md](docs/KIRO.md).
