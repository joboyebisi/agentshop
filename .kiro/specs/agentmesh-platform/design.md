# Design: AgentMesh

Companion to `requirements.md`. Code is the source of truth; `docs/STATUS.md` records verification status and PRD deviations.

## Architecture

```
Merchant URL ──► ingest-api (Lambda, public, WAF) ──► Step Functions IngestionWorkflow
                    │ detect platform (<10s, SSRF-safe)     ├─ Extract   (Woo Store API | Shopify JSON | crawl + Bedrock tool-use)
                    │ domain lock + store record            ├─ Provision (DynamoDB, KMS-signed manifest)
                    ▼                                       └─ Index     (Titan v2 -> OpenSearch Serverless; best effort)
        EventBridge (6h) ► delta-sync dispatcher ► same workflow (content-hash diff)

Agents / buyers ──► API Gateway ──► agent-api      /v1/agents/{id}: manifest, catalogue, quote, MCP
                                 ├─► directory-api  /v1/mcp, /v1/directory/search, public key
                                 ├─► x402-handler   POST /orders  (Rail A)
                                 └─► fiat-handler   /checkout/fiat/* (Rail B)
Merchants ──(Cognito)──► merchant-api  verify (DNS/Woo/Shopify), connect PSP, settings, refunds
OrderConfirmed ──► EventBridge bus ──► order-pusher ──► WooCommerce | Shopify | SES claim email (DLQ + alarm)
```

## Stacks
`CoreDataStack` (Cognito, DynamoDB + 4 GSIs, KMS P-256, S3, OpenSearch Serverless, event bus, layer) · `IngestionStack` · `AgentRuntimeStack` ·
`TrustStack` · `PaymentsStack` · `FulfilmentStack` · `ApiStack` (all routes, Cognito authorizer, WAF).

## Data model (single table `AgentMeshTable`)
| Entity | PK | SK | Notes |
|---|---|---|---|
| Store | `STORE#id` | `METADATA` | GSI2 slug, GSI3 `STORES` (live stores) |
| Product | `STORE#id` | `PROD#sku` | `contentHash`, `stockCount` (null = untracked) |
| Order | `STORE#id` | `ORDER#id` | GSI1 buyer, GSI4 sparse `PENDING` (checkout expiry) |
| Manifest / Quote | `STORE#id` | `MANIFEST` / `QUOTE#id` | quote TTL |
| Domain lock | `DOMAIN#domain` | `LOCK` | one store per domain |
| Idempotency / quote use | `IDEM#hash` / `QUOTEUSE#id` | `META` | written inside the order transaction |
| Verify / Claim / Owner | `STORE#id`/`CLAIM#tok`/`OWNER#sub` | `VERIFY#sub` / `META` / `STORE#id` | TTL 48h |

## Key decisions
- **Server-side pricing.** Totals come from the catalogue or a verified signed quote; clients never send prices.
- **One transaction for reservation.** Idempotency key + quote use + stock decrement + PENDING order, then settle, then SETTLED (or release).
- **Deterministic seller policy.** `negotiation.evaluate` is the only source of discounts; LLM agents wrap it as a tool.
- **Signed `payTo`.** The manifest attests the payee; buyers compare it to the 402.
- **Harness, not prompts, enforces limits.** `PaymentSession`, `TrustPolicy`, tool scoping, human approval and retries live in code.
- **Non-custodial.** Escrow payouts and x402 refunds are explicit operational steps.

## Harness (`agents/agentmesh_harness`)
`Orchestrator` runs Discovery → Trust → Negotiator → Payment agents, each with a `ScopedMcp` allowlist. It falls back store-to-store on refusals,
retries only network errors, reuses the identical `PAYMENT-SIGNATURE` on retry (server dedupes), and stops with `NEEDS_RECONCILIATION` on an unknown outcome.
`local.py` runs the real handlers in-process for tests and demos. `strands_agents.py` exposes guarded tools to Strands/Bedrock models.
