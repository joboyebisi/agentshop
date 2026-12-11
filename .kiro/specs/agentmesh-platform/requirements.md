# Product Requirements Document: AgentMesh
## Zero-Code "Enter Your URL" Agentic Commerce Network

---

## 1. Executive Summary & Vision

**AgentMesh** is a multi-tenant, zero-code SaaS platform on AWS that transforms traditional websites and e-commerce stores (WordPress/WooCommerce, Shopify, custom HTML) into autonomous, discoverable, transactable AI agent nodes.

Merchants paste their store URL. AgentMesh crawls and structures their catalogue, provisions a cryptographically verified **Hosted Agent Node** (`{store-slug}.agentmesh.io`), registers the store in a cross-platform **Discovery Directory**, enables autonomous negotiation and dual-rail payments via **Amazon Bedrock AgentCore Payments** (USDC via x402 + Fiat via Stripe/PayPal/Amazon Pay), and bridges confirmed orders back to the merchant's existing dashboard for fulfilment — with zero code changes to the merchant's site.

---

## 2. Reference Resources

| Resource | URL | Purpose |
|
---

## 3. Core System Pillars & User Stories

---

### Pillar 1: Zero-Code "Enter Your URL" Ingestion & Hosted Agent Node

**User Story:** As a traditional e-commerce merchant, I want to paste my store URL and immediately generate a live, AI-transactable version of my store without touching my website code.

#### Acceptance Criteria

**AC-1.1** WHEN a merchant submits a valid store URL via `POST /v1/stores/ingest`, THE SYSTEM SHALL detect the underlying platform (WooCommerce, Shopify, or generic HTML) within 10 seconds and return a `storeId` and `status: INGESTING`.

**AC-1.2** IF the target URL is WooCommerce, THE SYSTEM SHALL query:
- `/wp-json/wc/store/v1/products` (public, no auth) for product titles, descriptions, variants, pricing, images, and stock status.
- `/sitemap.xml` as a fallback index for product page URLs.

**AC-1.3** IF the target URL is Shopify, THE SYSTEM SHALL query:
- `/products.json` (public endpoint) for structured product data.
- `/sitemap.xml` as supplementary page discovery.

**AC-1.4** IF the target URL is a custom website without a public JSON product API, THE SYSTEM SHALL:
1. Crawl all `<a>` links within the same domain up to depth 3.
2. Identify product/service pages by heuristic signals (price patterns, `schema.org/Product` microdata, `og:type=product`).
3. Pass each page's HTML to **Amazon Bedrock `anthropic.claude-3-5-haiku-20241022-v1:0`** with a strict JSON schema enforcement prompt to extract: `{ sku, name, description, variants: [{ price, currency, attributes }], images, inStock, stockCount }`.

**AC-1.5** WHEN ingestion completes, THE SYSTEM SHALL:
- Write the store record and all product records to **AgentMeshTable** (DynamoDB).
- Generate vector embeddings for all products using **Amazon Bedrock `amazon.titan-embed-text-v2:0`** and index them in **Amazon OpenSearch Serverless**.
- Provision a hosted agent endpoint at `https://{store-slug}.agentmesh.io` exposing both an MCP Server interface and an x402/Commerce Checkout API.
- Provision a hosted **Agentic Web Storefront** at `https://{store-slug}.agentmesh.io/shop`.
- Generate a KMS-signed `agent.json` manifest at `GET /.well-known/agent.json`.

**AC-1.6** THE SYSTEM SHALL create an **Amazon EventBridge** scheduled rule firing every 6 hours per store to run a delta-sync, re-fetching products and updating changed prices, stock counts, and descriptions in both DynamoDB and OpenSearch.

**AC-1.7** WHEN the EventBridge sync fires, THE SYSTEM SHALL only update DynamoDB and OpenSearch records where the source data has changed (detected via content hash), to avoid unnecessary write costs.

---

### Pillar 2: Cross-Platform Discovery & Negotiation Agent Network

**User Story:** As a buyer (human or personal AI agent), I want a Discovery Agent that searches across all registered stores, compares prices and terms, and negotiates the best deal on my behalf.

#### Acceptance Criteria

**AC-2.1** THE SYSTEM SHALL host a central **Directory MCP Server** on **Amazon Bedrock AgentCore Gateway** that any external MCP-compatible client (Claude Desktop, ChatGPT, Cursor, custom agents) can connect to, exposing these tools:

| Tool | Input | Output |
|---|---|---|
| `discover_stores` | `query: string`, `category?: string`, `maxResults?: number` | List of matching stores with metadata |
| `compare_products` | `query: string`, `storeIds?: string[]` | Ranked product matches across stores with price comparison |
| `request_negotiation` | `storeId: string`, `items: CartItem[]`, `buyerContext?: object` | Signed quote token or negotiation rejection |
| `get_store_manifest` | `storeId: string` | The store's `agent.json` manifest |

**AC-2.2** WHEN a buyer agent calls `discover_stores` or `compare_products`, THE SYSTEM SHALL perform a semantic vector search against the OpenSearch Serverless index using the buyer's query as the embedding source.

**AC-2.3** WHEN a buyer agent calls `request_negotiation`, THE SYSTEM SHALL invoke the target store's dedicated **Seller Agent** (Python, Strands Agents SDK). The Seller Agent SHALL:
1. Load the store's negotiation floor rules (`maxDiscountPercent`, `minOrderValue`, `bundleThresholds`) from DynamoDB.
2. Evaluate the buyer's cart (quantity, bundle composition, total value).
3. Compute an applicable discount within configured limits.
4. Issue a **Quote** record (DynamoDB `QUOTE#<quoteId>`) containing: `quoteId`, `storeId`, `items`, `originalTotal`, `discountedTotal`, `discountPercent`, `expiresAt` (15 minutes TTL), `signature` (KMS ECDSA P-256 over the quote payload).
5. Return the signed quote token to the buyer agent.

**AC-2.4** THE SYSTEM SHALL enforce quote expiry: any `ProcessPayment` referencing a `quoteId` whose `expiresAt` is in the past SHALL be rejected with `HTTP 410 Gone`.

**AC-2.5** WHEN the daily rank refresh runs, THE SYSTEM SHALL write the platform's purchase, trust and catalogue facts to a read-only relate trust graph (a single `.rl` snapshot in the assets bucket under `graph/`) in which buyer identities are one-way hashes and no email address or wallet address is stored.

**AC-2.6** WHEN the trust graph is available, THE SYSTEM SHALL compute each store's authority from it, and the result SHALL equal the in-Python TrustRank result for the same orders. IF the graph cannot be built or relate is not installed, THEN THE SYSTEM SHALL compute authority with the in-Python path and complete the refresh. IF publishing the snapshot fails, THEN THE SYSTEM SHALL keep the previous snapshot and still store the new authority scores.

**AC-2.7** THE SYSTEM SHALL expose the trust graph to agents only through the named, parameterised, read-only Directory MCP tools `store_trust_profile` and `find_same_product`, and SHALL NOT accept free-form Cypher from agents.

**AC-2.8** WHEN a buyer agent calls `store_trust_profile` for a store, THE SYSTEM SHALL return that store's distinct and repeat buyer counts, refund rate, the stores its buyers also use, and the shortest chain of counted purchases linking it to a domain-verified store, or `null` for the chain when none exists.

**AC-2.9** WHEN a buyer agent calls `find_same_product` with a GTIN, THE SYSTEM SHALL return the offers for that product across stores matched on the normalised GTIN, in-stock offers first and cheapest first, regardless of product names.

**AC-2.10** IF no trust graph snapshot is available, THEN THE SYSTEM SHALL answer `store_trust_profile` and `find_same_product` with a tool error that says the graph is not ready, and every other Directory tool SHALL continue to work unchanged.

---

### Pillar 3: Cryptographic Trust & Domain Verification Layer

**User Story:** As an autonomous buyer agent, I want to cryptographically verify that the agent I am paying legitimately represents the real merchant domain before releasing funds.

#### Acceptance Criteria

**AC-3.1** WHEN a store record is created, THE SYSTEM SHALL generate a machine-readable manifest at `GET /v1/agents/{storeId}/.well-known/agent.json` with the following structure:

```json
{
  "schemaVersion": "1.0",
  "storeId": "<uuid>",
  "storeName": "<name>",
  "domain": "<merchant-domain>",
  "agentEndpoint": "https://<store-slug>.agentmesh.io",
  "trustTier": "TIER_1_UNCLAIMED | TIER_2_DOMAIN_VERIFIED",
  "paymentRails": ["x402", "stripe", "paypal", "amazon_pay"],
  "issuedAt": "<ISO8601>",
  "signature": "<base64url-ECDSA-P256-over-canonical-JSON>"
}
```

**AC-3.2** THE SYSTEM SHALL sign `agent.json` using an asymmetric **AWS KMS ECDSA P-256** key (`agentmesh-signing-key`). The public key SHALL be published at `GET /v1/.well-known/agentmesh-public-key.pem`.

**AC-3.3** THE SYSTEM SHALL assign each store a `trustTier`:
- `TIER_1_UNCLAIMED`: Store was ingested from a public URL. Payments are held in escrow pending merchant claim. The hosted storefront is live but displays an "Unverified" badge.
- `TIER_2_DOMAIN_VERIFIED`: Merchant has proven domain ownership by one of:
  - Publishing a DNS TXT record `_agentmesh-verify=<token>` on their domain and calling `POST /v1/stores/{storeId}/verify-domain`.
  - Completing a one-click WooCommerce OAuth handshake (which grants an Admin API key).
  - Completing a Shopify App OAuth install.

**AC-3.4** WHEN domain verification is confirmed, THE SYSTEM SHALL:
1. Update `trustTier` to `TIER_2_DOMAIN_VERIFIED` in DynamoDB.
2. Re-sign and re-publish `agent.json`.
3. Release any escrowed payments to the merchant's configured payout destination.

**AC-3.5** BEFORE executing `ProcessPayment` for a transaction above the platform's configurable trust threshold (default: $10 USD equivalent), THE BUYER AGENT SHALL (by convention documented in the AgentMesh SDK):
1. Fetch and validate the seller's `agent.json` signature against the published AgentMesh KMS public key.
2. Confirm `trustTier == TIER_2_DOMAIN_VERIFIED`.
3. Abort and surface a warning to the human buyer if either check fails.

---

### Pillar 4: Dual-Rail AgentCore Payments & Fulfilment Bridge

**User Story:** As a merchant, I want to accept both autonomous USDC agent payments and standard fiat checkouts, and see confirmed orders appear in my existing WooCommerce/Shopify dashboard ready to ship.

#### Acceptance Criteria

##### Rail A — Autonomous Stablecoin via x402

**AC-4.1** WHEN a buyer agent calls `POST /v1/agents/{storeId}/orders` with a valid cart payload but no payment proof, THE SYSTEM SHALL return:
```
HTTP 402 Payment Required
X-PAYMENT-REQUIRED: { "version": "x402/1.0", "amount": "<USDC>", "network": "base | solana", "payTo": "<merchant-wallet>", "quoteId": "<id>", "nonce": "<uuid>", "expiresAt": "<ISO8601>" }
```

**AC-4.2** WHEN the buyer agent retries the same `POST /v1/agents/{storeId}/orders` with a `PAYMENT-SIGNATURE` header, THE SYSTEM SHALL:
1. Validate the signature against the nonce, amount, and `payTo` address using the x402 facilitator (`AgentCorePaymentsPlugin` / `ProcessPayment`).
2. Check the nonce has not been replayed (DynamoDB `NONCE#<nonce>` conditional write).
3. Atomically decrement stock in DynamoDB using a conditional update.
4. Create an `ORDER#<orderId>` record with status `SETTLED`.
5. Publish an `OrderConfirmed` event to **Amazon EventBridge**.
6. Return `HTTP 201 Created` with the order record.

**AC-4.3** THE SYSTEM SHALL reject payment proofs where `expiresAt` has elapsed with `HTTP 410 Gone`.

**AC-4.4** THE SYSTEM SHALL reject duplicate nonces with `HTTP 409 Conflict`.

##### Rail B — Fiat Agentic Commerce (Stripe / PayPal / Amazon Pay)

**AC-4.5** WHEN a buyer selects fiat checkout (human or agent), THE SYSTEM SHALL call the **Amazon Bedrock AgentCore Commerce API** to create a payment intent (`INSTANT` or `FUTURE` capture mode) and return the AgentCore-hosted buyer approval widget URL and a `sessionToken`.

**AC-4.6** WHEN the buyer approves the exact cart total in the AgentCore widget, THE SYSTEM SHALL capture funds into the merchant's connected PSP account (Stripe Connect / PayPal / Amazon Pay), create an `ORDER#<orderId>` record with status `SETTLED`, and publish an `OrderConfirmed` event to EventBridge.

**AC-4.7** THE SYSTEM SHALL never charge the buyer more than the amount shown in the widget. Any discrepancy between the cart total and the captured amount SHALL cause the payment to be voided and the order to be set to `FAILED`.

##### Fulfilment Bridge

**AC-4.8** WHEN an `OrderConfirmed` event is received by the Fulfilment Bridge Lambda, THE SYSTEM SHALL:
- **IF** the merchant has a WooCommerce Admin API key stored in AWS Secrets Manager: call `POST /wp-json/wc/v3/orders` with `status: processing` and all order line items, and store the returned WooCommerce order ID on the AgentMesh order record.
- **IF** the merchant has a Shopify Admin token in Secrets Manager: call `POST /admin/api/2024-01/orders.json` with equivalent order data.
- **IF** no API key is configured: send a notification email via **Amazon SES** containing the order details and a one-click magic link to the merchant claim & connect flow.

**AC-4.9** WHEN a buyer requests a refund on an order with status `SETTLED` and the merchant platform confirms the item is unshipped / unconsumed:
- **Rail A**: THE SYSTEM SHALL execute a spend-capped seller refund via `ProcessPayment` (x402 reverse transfer) and restore stock in DynamoDB.
- **Rail B**: THE SYSTEM SHALL call the AgentCore Commerce Refund API and restore stock in DynamoDB.
- In both cases, THE SYSTEM SHALL update the order status to `REFUNDED` and publish an `OrderRefunded` event to EventBridge.

---

## 4. Technical Architecture

### AWS Service Map

| Component | Service / Technology | Responsibility |
|---|---|---|
| IaC & Deployment | AWS CDK (TypeScript) | Five modular stacks (see §5) |
| Frontend Portal | Next.js 15 + AWS Amplify | Merchant onboarding, hosted storefront mirror, buyer agent chat UI |
| Agent Runtime | Amazon Bedrock AgentCore Runtime | FastAPI containers (Python 3.12) hosting Strands Agents |
| Discovery Gateway | Amazon Bedrock AgentCore Gateway | Multi-tenant MCP server, x402 Bazaar bridge |
| Payments & Vault | Amazon Bedrock AgentCore Payments | `PaymentManager`, `PaymentConnector`, `PaymentSession`, `TokenVault` |
| Ingestion & Sync | AWS Lambda + Step Functions + EventBridge | URL probe → platform detect → crawl/extract → embed → store |
| Operational Database | Amazon DynamoDB (single-table) | Stores, Products, Quotes, Orders, Nonces, VerificationTokens |
| Vector Search | Amazon OpenSearch Serverless | Semantic product discovery across all stores |
| Trust & Signing | AWS KMS (ECDSA P-256) | Signs `agent.json` manifests and quote tokens |
| Secret Storage | AWS Secrets Manager | Merchant WooCommerce keys, Shopify tokens, PSP credentials |
| Notifications | Amazon SES | Merchant claim emails, order notifications |
| DNS Verification | Amazon Route 53 (or external) | TXT record polling for domain ownership proof |

### Non-Functional Requirements

**NFR-1 Latency:** Platform detection `POST /v1/stores/ingest` MUST return a `storeId` within 10 seconds. Full ingestion (crawl + embed + provision) MUST complete within 5 minutes for stores up to 500 products.

**NFR-2 Availability:** All public-facing agent endpoints MUST target 99.9% monthly uptime. Use multi-AZ DynamoDB, OpenSearch, and Lambda for all critical paths.

**NFR-3 Security:** All inter-service calls MUST use IAM roles with least-privilege policies. No hardcoded credentials anywhere in the codebase. Merchant credentials MUST be stored exclusively in AWS Secrets Manager with per-store KMS encryption.

**NFR-4 Multi-tenancy Isolation:** A buyer or agent authenticated to Store A MUST NOT be able to read or write records for Store B. DynamoDB access patterns, IAM conditions, and AgentCore Gateway tenant isolation MUST enforce this.

**NFR-5 Idempotency:** All payment and order mutation endpoints MUST be idempotent. Callers MAY safely retry with the same `idempotencyKey` and receive the same response without double-charging.

**NFR-6 Observability:** All Lambdas, Step Functions, and agent containers MUST emit structured JSON logs to Amazon CloudWatch and publish custom metrics: `IngestionSuccessRate`, `PaymentSettlementLatencyMs`, `NegotiationAcceptRate`.

---

## 5. CDK Stack Breakdown

### Stack 1: `CoreDataStack`
Provisions the foundational data, identity, and secret infrastructure all other stacks depend on.

Resources:
- Amazon Cognito User Pool (merchant authentication)
- Amazon DynamoDB table `AgentMeshTable` (single-table, PAY_PER_REQUEST, PITR enabled)
- AWS KMS asymmetric key `agentmesh-signing-key` (SIGN_VERIFY, ECC_NIST_P256)
- Amazon S3 bucket `agentmesh-assets` (crawled HTML, extracted JSON, product images)
- Amazon OpenSearch Serverless collection `agentmesh-products` (vectorSearch type)
- AWS Secrets Manager namespace `/agentmesh/stores/{storeId}/...`

### Stack 2: `IngestionStack`
Orchestrates the zero-code URL ingestion pipeline.

Resources:
- API Gateway `POST /v1/stores/ingest` → Ingestion Trigger Lambda
- AWS Step Functions state machine `IngestionWorkflow`:
  - State 1: `PlatformDetector` Lambda — HTTP probe, header/meta analysis, returns `{ platform: "woocommerce|shopify|html", confidence: 0–1 }`
  - State 2: `ProductExtractor` Lambda — calls Store API or Bedrock HTML extraction
  - State 3: `EmbeddingGenerator` Lambda — Titan Embeddings v2, OpenSearch bulk index
  - State 4: `StoreProvisioner` Lambda — creates DynamoDB records, generates `agent.json`, creates EventBridge sync rule
- EventBridge Scheduler rule (every 6 hours, per store) → `DeltaSync` Lambda

### Stack 3: `AgentRuntimeStack`
Hosts the multi-agent system on AgentCore Runtime.

Resources:
- AgentCore Runtime: `SellerAgent` container (Strands, Python 3.12)
- AgentCore Runtime: `BuyerPersonalAgent` container (Strands, Python 3.12)
- AgentCore Gateway: Directory MCP Server (`discover_stores`, `compare_products`, `request_negotiation`, `get_store_manifest`)
- AgentCore Gateway: Per-store MCP Server (`search_catalog`, `get_product`, `create_checkout`)

### Stack 4: `PaymentsStack`
Wires up dual-rail payment infrastructure.

Resources:
- AgentCore Payments: `PaymentManager` and `PaymentConnector` (Stripe, PayPal, Amazon Pay)
- x402 Seller Lambda (`POST /v1/agents/{storeId}/orders` — 402 issuance + payment verification)
- `TokenVault` entries per merchant (wallet addresses, PSP account IDs)
- KMS-encrypted nonce table (DynamoDB `NONCE#` partition, 15-minute TTL)

### Stack 5: `FulfilmentStack`
Bridges settled orders back to merchant platforms and handles notifications.

Resources:
- EventBridge rule: `OrderConfirmed` → `FulfilmentBridge` Lambda
- EventBridge rule: `OrderRefunded` → `RefundProcessor` Lambda
- `FulfilmentBridge` Lambda: reads Secrets Manager, calls WooCommerce or Shopify REST API
- Amazon SES: verified sending domain, email templates for merchant claim and buyer receipt
- Magic link token store (DynamoDB `CLAIM#` partition, 48-hour TTL)

---

## 6. DynamoDB Single-Table Design (`AgentMeshTable`)

Primary key: `PK` (string) + `SK` (string)

### Entity: Store
```
PK: STORE#<storeId>       SK: METADATA
storeId, slug, domain, name, description, platform,
trustTier, ingestionStatus, lastSyncAt, productCount,
agentEndpoint, walletAddress, maxDiscountPercent,
minOrderValue, createdAt, updatedAt
```

### Entity: Product
```
PK: STORE#<storeId>       SK: PROD#<sku>
sku, name, description, variants (list), images (list),
inStock, stockCount, priceMin, priceCurrency,
embeddingVector (stored in OpenSearch, not DDB),
contentHash, lastSyncAt
```

### Entity: Quote
```
PK: STORE#<storeId>       SK: QUOTE#<quoteId>
quoteId, buyerAgentId, items (list), originalTotal,
discountedTotal, discountPercent, currency,
expiresAt (TTL), signature, status (PENDING|USED|EXPIRED)
```

### Entity: Order
```
PK: STORE#<storeId>       SK: ORDER#<orderId>
orderId, buyerEmail, buyerWallet, items (list), total,
currency, paymentRail (x402|stripe|paypal|amazon_pay),
paymentRef, status (PENDING|SETTLED|REFUNDED|FAILED),
nativeOrderId, fulfilmentStatus, createdAt, settledAt

GSI1: PK = BUYER#<buyerEmail>  SK = ORDER#<orderId>  (buyer order history)
```

### Entity: Nonce
```
PK: NONCE#<nonce>         SK: META
usedAt, storeId, orderId, amount, ttl (15 min)
```

### Entity: VerificationToken
```
PK: STORE#<storeId>       SK: VERIFY#<token>
token, method (dns|woocommerce_oauth|shopify_oauth),
createdAt, expiresAt (TTL 48h), verified (bool)
```

### Entity: ClaimToken
```
PK: CLAIM#<token>         SK: META
storeId, orderId, createdAt, expiresAt (TTL 48h), used (bool)
```

---

## 7. Phased Build Sequence

### Phase 1 — Infrastructure & Data Foundation
**Target files:** `infra/lib/core-data-stack.ts`

Deliverables:
- Cognito User Pool with hosted UI and merchant JWT authorizer
- `AgentMeshTable` DynamoDB table with all GSIs
- KMS ECDSA P-256 signing key with key policy
- S3 assets bucket with server-side encryption
- OpenSearch Serverless collection and access policy
- Secrets Manager namespace and resource policy

### Phase 2 — Zero-Code URL Ingestion Engine
**Target files:** `infra/lib/ingestion-stack.ts`, `services/ingestion/`

Deliverables:
- `PlatformDetector` Lambda: HTTP HEAD/GET + heuristic signals
- `ProductExtractor` Lambda: WooCommerce Store API path + Bedrock HTML extraction path
- `EmbeddingGenerator` Lambda: Titan Embeddings v2 + OpenSearch bulk upsert
- `StoreProvisioner` Lambda: DynamoDB writes + `agent.json` generation + EventBridge rule creation
- Step Functions `IngestionWorkflow` wiring all four Lambdas
- API Gateway `POST /v1/stores/ingest` with Cognito authorizer
- `DeltaSync` Lambda and EventBridge scheduler

### Phase 3 — Cryptographic Trust & Discovery MCP
**Target files:** `services/trust-verifier/`, `agents/discovery_mcp/`

Deliverables:
- `agent.json` generation and KMS signing utility
- `GET /v1/agents/{storeId}/.well-known/agent.json` endpoint
- `GET /v1/.well-known/agentmesh-public-key.pem` endpoint
- DNS TXT verification poller Lambda
- WooCommerce OAuth callback handler
- Shopify OAuth callback handler
- `POST /v1/stores/{storeId}/verify-domain` endpoint
- FastMCP Directory Server with `discover_stores`, `compare_products`, `request_negotiation`, `get_store_manifest` tools
- AgentCore Gateway registration for the Directory MCP Server

### Phase 4 — Dual-Rail AgentCore Payments
**Target files:** `infra/lib/payments-stack.ts`, `services/payments-seller/`

Deliverables:
- x402 Seller Lambda (`POST /v1/agents/{storeId}/orders`): 402 issuance, signature verification, nonce replay prevention, stock decrement, order creation
- AgentCore `PaymentManager` and `PaymentConnector` provisioning (Stripe, PayPal, Amazon Pay)
- Fiat payment intent creation endpoint
- AgentCore widget redirect/callback handler
- `TokenVault` entries per store
- Idempotency key handling on all order endpoints

### Phase 5 — Multi-Agent Negotiation Loop
**Target files:** `agents/seller_agent/`, `agents/buyer_agent/`

Deliverables:
- `SellerAgent` (Strands): loads floor rules, evaluates cart, signs and returns quote
- `BuyerPersonalAgent` (Strands): calls Discovery MCP, fetches and verifies `agent.json`, calls `request_negotiation`, executes payment via AgentCore
- Quote expiry enforcement (15-minute TTL, `HTTP 410` on expired quotes)
- Per-store MCP Server (`search_catalog`, `get_product`, `create_checkout`) on AgentCore Gateway
- AgentCore Runtime deployment for both agents

### Phase 6 — Fulfilment Bridge & Web UI
**Target files:** `infra/lib/fulfilment-stack.ts`, `services/fulfilment-bridge/`, `apps/web/`

Deliverables:
- `FulfilmentBridge` Lambda: EventBridge consumer, Secrets Manager read, WooCommerce/Shopify order push
- `RefundProcessor` Lambda: x402 reverse + AgentCore Commerce Refund API + stock restore
- SES email templates: merchant claim, buyer receipt, order notification
- Magic link generation and claim flow Lambda
- Next.js 15 pages:
  - `/onboard` — URL submission, ingestion progress, trust tier badge
  - `/claim` — merchant account creation + API key connect wizard
  - `/stores/[slug]` — hosted agentic storefront mirror
  - `/agent` — buyer personal agent chat UI (voice via Nova Sonic, text via Claude 3.5 Sonnet)
  - `/dashboard` — merchant order management, sync status, analytics

---

## 8. Monorepo Structure

```
agentmesh/
├── .kiro/
│   └── specs/agentmesh-platform/
│       ├── requirements.md          ← this file
│       ├── design.md                ← generated by Kiro
│       └── tasks.md                 ← generated by Kiro
├── infra/
│   ├── bin/
│   │   └── agentmesh.ts             ← CDK app entry point
│   └── lib/
│       ├── core-data-stack.ts
│       ├── ingestion-stack.ts
│       ├── agent-runtime-stack.ts
│       ├── payments-stack.ts
│       └── fulfilment-stack.ts
├── services/
│   ├── ingestion/
│   │   ├── platform-detector/       ← Lambda: HTTP probe + heuristics
│   │   ├── product-extractor/       ← Lambda: Store API + Bedrock extraction
│   │   ├── embedding-generator/     ← Lambda: Titan Embeddings + OpenSearch
│   │   ├── store-provisioner/       ← Lambda: DDB writes + agent.json + EventBridge
│   │   └── delta-sync/              ← Lambda: 6-hour scheduled re-ingestion
│   ├── trust-verifier/
│   │   ├── agent-manifest/          ← Lambda: agent.json generation + KMS signing
│   │   ├── dns-poller/              ← Lambda: TXT record verification
│   │   └── oauth-handlers/          ← Lambda: WooCommerce + Shopify OAuth callbacks
│   ├── payments-seller/
│   │   ├── x402-handler/            ← Lambda: 402 issuance + payment verification
│   │   └── fiat-handler/            ← Lambda: AgentCore Commerce intent + capture
│   └── fulfilment-bridge/
│       ├── order-pusher/            ← Lambda: WooCommerce/Shopify order creation
│       ├── refund-processor/        ← Lambda: x402 reverse + fiat refund
│       └── claim-handler/           ← Lambda: magic link token + merchant connect
├── agents/
│   ├── discovery_mcp/
│   │   └── server.py                ← FastMCP Directory Server
│   ├── seller_agent/
│   │   └── agent.py                 ← Strands SellerAgent
│   └── buyer_agent/
│       └── agent.py                 ← Strands BuyerPersonalAgent
└── apps/
    └── web/
        ├── app/
        │   ├── onboard/             ← URL submission + ingestion progress
        │   ├── claim/               ← Merchant claim + API key connect
        │   ├── stores/[slug]/       ← Hosted agentic storefront
        │   ├── agent/               ← Buyer personal agent UI
        │   └── dashboard/           ← Merchant order management
        ├── components/
        └── lib/
```
