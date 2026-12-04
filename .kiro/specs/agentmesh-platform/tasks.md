# Tasks

Legend: [x] built and tested locally · [~] built, not exercised against AWS · [ ] not built

## Phase 1: Infrastructure and data
- [x] CoreDataStack synthesizes (DynamoDB + GSIs, KMS P-256, S3, Cognito, event bus, layer)
- [~] OpenSearch Serverless collection and data-access policies
- [ ] `cdk deploy` to a real account (first deploy is the next milestone)

## Phase 2: Zero-code ingestion
- [x] SSRF-safe fetcher, platform detection, WooCommerce/Shopify extractors, 429 backoff, robots.txt
- [x] Ingest API (domain dedupe, restart failed), provisioner, delta-sync diffing
- [~] Bedrock Converse extraction for custom HTML, Titan embeddings, OpenSearch indexing
- [ ] Authenticated catalogue import after claim (for sites that block crawlers; real stock counts)

## Phase 3: Trust and discovery
- [x] KMS-signed manifest with signed `payTo`, public key endpoint, cache + re-sign on change
- [x] DNS / WooCommerce / Shopify claim flows, takeover protection
- [x] Directory MCP + per-store MCP (Streamable HTTP), lexical fallback search
- [ ] Register Directory MCP as an AgentCore Gateway target

## Phase 4: Payments
- [x] Rail A x402 v2: challenge, verify, atomic reserve, settle, rollback, replay protection
- [~] Rail B payment-intent API, PSP connector creation, sweeper
- [ ] Human fiat checkout page (Buyer Approval SDK + Stripe/PayPal/Amazon Pay elements)
- [ ] Escrow payout and x402 refund automation (currently manual by design)

## Phase 5: Multi-agent harness
- [x] Orchestrator, trust verifier, spend-capped session, x402 client, scoped MCP, tracing, 17 evals
- [~] Strands buyer/seller agents (tools tested; live LLM runs not)
- [~] `AgentCorePayer` (ProcessPayment) against a real Payment Manager
- [ ] Deploy agents on AgentCore Runtime

## Phase 6: Fulfilment and web
- [x] Order pusher (WooCommerce/Shopify), claim email, DLQ + alarm
- [x] Next.js onboarding, storefront mirror, claim wizard, merchant dashboard (builds, untested in browser)
- [ ] Buyer chat/voice UI, per-store subdomains
