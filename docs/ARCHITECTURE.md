# AgentMesh architecture

This document explains how AgentMesh works, component by component. Read `README.md` for the quick start and `docs/OPERATIONS.md` for running it.

## 1. What the system does

A merchant types their store address. AgentMesh then:

1. **Reads the store**: detects the platform, imports products, prices and stock (Section 3).
2. **Analyses it**: computes facts from the catalogue, scores agent-readiness, and has an LLM write an assessment (Section 4).
3. **Publishes it to agents**: a KMS-signed identity manifest, a per-store MCP server, and a place in the discovery directory (Sections 5 and 6).
4. **Lets the merchant test it**: a private sandbox MCP connector that uses test money (Section 7).
5. **Takes real payments**: USDC over x402, or cards/PayPal/Amazon Pay through AgentCore payments (Section 8).
6. **Delivers orders**: pushes paid orders into WooCommerce or Shopify, or emails the merchant (Section 9).

## 2. Deployment layout

| Stack | Contents |
|---|---|
| `AgentMesh-CoreData` | Cognito user pool, DynamoDB `AgentMeshTable` (4 GSIs), KMS ECC P-256 signing key, S3 assets bucket, OpenSearch Serverless vector collection, `agentmesh-orders` event bus |
| `AgentMesh-Ingestion` | Ingest API Lambda, Step Functions workflow (extract → provision → index), 6-hourly delta sync, daily MeshRank refresh |
| `AgentMesh-AgentRuntime` | Per-store agent API (manifest, catalogue, quotes, MCP, sandbox MCP), directory API (directory MCP, search, public key) |
| `AgentMesh-Trust` | Merchant API: claim and verify, one-click connectors, PSP connector, settings, refunds |
| `AgentMesh-Payments` | x402 handler (Rail A), fiat handler (Rail B), abandoned-checkout sweeper |
| `AgentMesh-Fulfilment` | Order pusher (Woo/Shopify/claim email), DLQ and alarm |
| `AgentMesh-Api` | One REST API with all routes, Cognito authorizer, WAF rate limits |
| `AgentMesh-Web` | Static Next.js export on S3 + CloudFront; `/config.json` is written at deploy time |
| `AgentMesh-Budget` | Account-wide monthly cost budget with email alerts |

Each Lambda stack ships its own copy of the shared layer (`services/common/python/agentmesh_common`). One shared layer exported from CoreData blocked updates, because CloudFormation cannot replace an export that other stacks still import.

## 3. Ingestion

`POST /v1/stores/ingest {url, email?}` → `services/ingestion/ingest-api`.

1. **URL safety** (`ssrf.py`): only http/https on ports 80/443; the host must resolve to public IPs; the connection is pinned to the validated IP (prevents DNS rebinding); every redirect is re-validated; auth headers are dropped on cross-host redirects; responses are size-capped.
2. **Market path** (`ssrf.locale_prefix`): a path like `/en-us` or `/fr` is kept. Shopify Markets and WPML price per market, so `mawuafrica.com` and `mawuafrica.com/en-us` are different catalogues with different prices. Each market is its own store record (the domain lock key is `domain + path`).
3. **Platform detection** (`detect.py`, under 8 s): WooCommerce Store API, then Shopify `products.json`, then homepage markers, else custom HTML.
4. **Workflow** (Step Functions):
   - **Extract** (`product-extractor`): WooCommerce Store API (or v3 API with the merchant's key), Shopify `products.json` (or Admin API with the merchant's token), else sitemap/crawl + `structured.py` (JSON-LD → microdata → OpenGraph → conservative heuristic). Only pages that none of these can read go to the LLM (Claude Haiku 4.5, forced tool schema, page text marked untrusted). Results are staged in S3.
   - **Provision** (`store-provisioner`): content-hash diff (only changed products are written), readiness score, LLM insights, signed manifest.
   - **Index** (`embedding-generator`): Titan Text Embeddings v2 → OpenSearch Serverless. Best-effort: a failure leaves the store live.
   - **Failures**: the first import marks the store `FAILED` with a readable reason. A failed delta sync never takes a live store offline.
5. **Blocked sites**: HTTP 403/429 from bot protection is reported clearly. The merchant can then connect with their own API key (Section 10), which bypasses the public site entirely.

## 4. Analysis

- `analyst.store_facts`: every number (counts, price range, categories, brands, GTIN coverage) is computed from the catalogue. The model never produces figures.
- `analyst.generate_insights`: Bedrock Converse with a forced `record_assessment` tool and a system prompt that forbids inventing facts and following instructions inside `<merchant_data>`. If the model is unavailable, a rule-based summary built from the same facts is shown, labelled as such.
- `analyst.advise` (`POST /v1/stores/{id}/ask`): answers the merchant's questions from the facts, the readiness fixes and the matching products. Rate limited by WAF (60 per 5 minutes per IP).
- `ranking.readiness_report`: the 0-100 agent-readiness checklist (Section 6).

## 5. Trust

- **Manifest** (`GET /v1/agents/{id}/.well-known/agent.json`): store id, domain, endpoints, trust tier, payment rails, x402 `payTo` wallet and network, expiry. Signed with the KMS ECDSA P-256 key over canonical JSON. The public key is at `GET /v1/.well-known/agentmesh-public-key.pem`. Buyers compare the 402 `payTo` with the signed one, so a swapped wallet is detected.
- **Tiers**: `TIER_1_UNCLAIMED` (imported by anyone; USDC goes to the platform escrow wallet) and `TIER_2_DOMAIN_VERIFIED` (the owner proved control with a DNS TXT record, a working WooCommerce key or a Shopify install).
- **Quotes**: negotiated by a deterministic policy (`negotiation.py`): volume tiers (3+ units 5%, 5+ 8%, 10+ 12%), a bundle bonus (3+ SKUs, 2%), capped at the merchant's `maxDiscountPercent`. Signed, 15-minute expiry, single use.

## 6. Discovery and MeshRank

`ranking.py`. Final score = 0.50 relevance + 0.20 readiness + 0.15 authority + 0.10 availability + 0.05 price. Every result carries the factor table and a one-line explanation.

- **Relevance**: vector similarity (Titan + OpenSearch k-NN), with a lexical fallback.
- **Readiness** (0-100): GTIN 14, verified domain 12, images 8, description 8, structured pages 8, ways to pay 8, price 7, stock 6, brand 6, specs 6, fresh sync 6, connected platform 6, payout 5. Each gap reports the points it would add, how many products it affects, and a platform-specific fix.
- **Authority**: TrustRank-style personalised PageRank on a buyer↔store purchase graph, seeded on verified stores. Self-purchases, dust (<5 USD), refunded orders and non-USD orders are excluded; one buyer's weight is capped; old orders decay with a 90-day half-life. Recomputed daily.
- **Availability**: in stock and synced recently. **Price**: relative to the cheapest comparable offer.
- MCP: `discover_stores {query, explain?}`, `compare_products {query, sort: best|price}`, `request_negotiation`, `get_store_manifest`.

The weights are starting values. Tune them once real agent traffic exists.

**Trust graph (relate).** The daily rank refresh also writes the purchase, trust and catalogue facts to a [relate](https://relatedb.ai) graph (`agentmesh_common/graph.py`), uploads the single `.rl` file to `s3://<assets>/graph/trust-v1.rl`, and computes authority from it. DynamoDB stays the source of truth; if relate or the build fails, the refresh falls back to the in-Python calculation. The directory opens the snapshot read-only (relate loads it once per warm Lambda) and adds two MCP tools: `store_trust_profile` (buyers, repeat buyers, refund rate, co-shopped stores, the purchase chain to a verified store) and `find_same_product` (match by GTIN, not by name). Agents get only these named queries, never free-form Cypher. Buyer ids in the graph are one-way hashes. The layer carries the `manylinux2014_aarch64` relate wheel (about 34 MB unzipped). `scripts/graph_benchmark.py` measures it against the Python path.

## 7. Sandbox

`POST /v1/stores/{id}/sandbox` returns a private MCP URL (`/v1/sandbox/{token}/mcp`, 7-day token). Tools: `search_catalog`, `get_product`, `negotiate_quote`, `buy`. `buy` records a `TEST_PAID` order under `SBXORDER#`. No money moves, stock is unchanged and fulfilment is not triggered. The web page polls `/v1/sandbox/{token}/orders` and shows the receipt.

## 8. Payments

**Rail A, x402 (USDC)**, `POST /v1/agents/{id}/orders`:
1. No `PAYMENT-SIGNATURE` header → 402 with a base64 `PAYMENT-REQUIRED` (x402 v2, `exact` scheme, CAIP-2 network). The price comes from the server-side catalogue or a verified quote, never the client.
2. With the header → facilitator `/verify` → one DynamoDB transaction (idempotency key + quote use + stock decrement + PENDING order) → facilitator `/settle` → `SETTLED` → `OrderConfirmed` event. A failed settlement restores stock. Replaying the same payment returns the same order.
3. **Payee**: verified stores with a payout wallet are paid directly; others pay the platform escrow wallet (`-c escrowWallet=...`). Escrow release is a manual operation.
4. **Networks**: Base (`eip155:8453`) or Base Sepolia (`eip155:84532`) today. See `docs/PAYMENTS.md` for Celo and others.

**Rail B, cards / PayPal / Amazon Pay** through AgentCore payments (eu-west-1):
1. The merchant connects their own PSP (`POST /connect/psp`). Credentials go to AgentCore Identity (MANAGED). We store only the connector id.
2. `POST /checkout/fiat` → `CreatePaymentIntent` (stock reserved, PENDING order, 30-minute expiry).
3. `/approval` → `CreateBuyerApprovalUrl` (embedded by our checkout page, never given to an agent) → `/initiate` (checks `BUYER_APPROVAL_CONFIRMED`) → `/authorize` → `CAPTURED`/`AUTHORIZED` → `OrderConfirmed`.
4. The sweeper cancels abandoned intents every 10 minutes and restores stock.
5. IAM follows the AgentCore role split: no role available to an agent can create approval URLs or move money.

## 9. Fulfilment

`OrderConfirmed` → `order-pusher`: a verified store with a connected platform gets a WooCommerce order (`processing`, paid) or a Shopify order (`paid`); line totals are scaled so negotiated discounts add up exactly. Otherwise the merchant gets an SES email with a 48-hour claim link. Delivery is idempotent; failures retry and then go to a DLQ with an alarm.

## 10. One-click connectors

- **WooCommerce**: `POST /connect/woocommerce/start` → the merchant approves on their own `/wc-auth/v1/authorize` page → WooCommerce posts the key to `/v1/connectors/woocommerce/callback` → we check the single-use state, then prove the key works against the recorded store origin before trusting it → Tier 2, secret stored, full re-import with real stock.
- **Shopify**: OAuth with HMAC and state checks, a shop-domain match, and token exchange. Needs a Shopify app (`/agentmesh/shopify-app` secret with `client_id`, `client_secret`).
- **Custom sites**: DNS TXT verification.

## 11. Multi-agent harness

`agents/agentmesh_harness`: Discovery → Trust → Negotiator → Payment agents, each with a tool allow-list. Business refusals move to the next store; only network errors are retried; an unknown payment outcome stops everything (`NEEDS_RECONCILIATION`) to avoid paying twice. Spend caps, the trust policy and an optional human-approval hook live in code, not prompts. `local.py` runs the real handlers in-process; `strands_agents.py` exposes guarded tools to Strands/Bedrock models.

## 12. Data model (`AgentMeshTable`)

| Item | PK | SK |
|---|---|---|
| Store | `STORE#id` | `METADATA` |
| Product | `STORE#id` | `PROD#sku` |
| Order / sandbox order | `STORE#id` | `ORDER#id` / `SBXORDER#ts#id` |
| Manifest / quote | `STORE#id` | `MANIFEST` / `QUOTE#id` |
| Domain lock | `DOMAIN#domain/path` | `LOCK` |
| Idempotency / quote use | `IDEM#hash` / `QUOTEUSE#id` | `META` |
| Sandbox / connect state / claim | `SANDBOX#t` / `CONNECT#t` / `CLAIM#t` | `META` |

GSIs: `GSI1` buyer orders, `GSI2` slug, `GSI3` all live stores, `GSI4` pending fiat orders (sparse).
