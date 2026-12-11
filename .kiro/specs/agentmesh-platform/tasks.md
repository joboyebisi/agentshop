# Tasks

Legend: [x] built and tested locally · [~] built, not exercised against AWS · [ ] not built

## Phase 1: Infrastructure and data
- [x] CoreDataStack synthesizes (DynamoDB + GSIs, KMS P-256, S3, Cognito, event bus, layer)
- [ ] OpenSearch Serverless collection and data-access policies (least privilege: directory-api read-only, embedder create/read/write, explicit role ARNs; synth verified, not exercised on AWS)
- [ ] `cdk deploy` to a real account (first deploy is the next milestone)

## Phase 2: Zero-code ingestion
- [x] SSRF-safe fetcher, platform detection, WooCommerce/Shopify extractors, 429 backoff, robots.txt
- [x] Ingest API (domain dedupe, restart failed), provisioner, delta-sync diffing
- [ ] Bedrock Converse extraction for custom HTML, Titan embeddings, OpenSearch indexing
- [ ] Authenticated catalogue import after claim (for sites that block crawlers; real stock counts)

## Phase 3: Trust and discovery
- [x] KMS-signed manifest with signed `payTo`, public key endpoint, cache + re-sign on change
- [x] DNS / WooCommerce / Shopify claim flows, takeover protection
- [x] Directory MCP + per-store MCP (Streamable HTTP), lexical fallback search
- [x] relate trust graph (AC-2.5 to 2.10): `agentmesh_common/graph.py`, daily snapshot from rank-refresh to S3 `graph/`, read-only `store_trust_profile` and `find_same_product` tools, relate ARM64 wheel in the layer.. Authority matches the Python path on 200 random worlds. Deployed to eu-west-1 on 2026-12-11 and exercised: relate loads on Lambda ARM64, RankRefresh used the graph, snapshot in S3, both MCP tools answered. Live data has no orders or GTINs yet, so only the empty paths ran live
- [ ] Register Directory MCP as an AgentCore Gateway target

## Phase 4: Payments
- [x] Rail A x402 v2: challenge, verify, atomic reserve, settle, rollback, replay protection
- [ ] Rail B payment-intent API, PSP connector creation, sweeper
- [ ] Human fiat checkout page (Buyer Approval SDK + Stripe/PayPal/Amazon Pay elements)
- [ ] Escrow payout and x402 refund automation (currently manual by design)

## Phase 5: Multi-agent harness
- [x] Orchestrator, trust verifier, spend-capped session, x402 client, scoped MCP, tracing, 17 evals
- [x] Harness: any failure after a payment is accepted ends the purchase as NEEDS_RECONCILIATION and never tries another store
- [ ] Strands buyer/seller agents (tools tested; live LLM runs not)
- [ ] `AgentCorePayer` (ProcessPayment) against a real Payment Manager
- [ ] Deploy agents on AgentCore Runtime

## Phase 6: Fulfilment and web
- [x] Order pusher (WooCommerce/Shopify), claim email, DLQ + alarm
- [x] Next.js onboarding, storefront mirror, claim wizard, merchant dashboard (builds, untested in browser)
- [ ] Buyer chat/voice UI, per-store subdomains
