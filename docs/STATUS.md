# Status: what is verified, what is not
Last full run: 167 Python tests pass; `tsc`, `cdk synth` (10 stacks), the CloudFront rewrite test and `next build` pass.
**Deployed to eu-west-1** (see DEPLOYED.md): onboarding, twin, manifests, MCP, sandbox, directory, Cognito + Google, RBAC, shop names, merchant dashboard, CloudWatch alarms and dashboard. One-click fixes are tested against fake WooCommerce/Shopify APIs, not yet against a real connected store. The sections below were written before the first deploy; where they say "not exercised", check DEPLOYED.md first.

## Verified by automated tests (real handler code, moto DynamoDB/KMS, software facilitator)
- URL safety: private/loopback/link-local/metadata/IPv6-mapped hosts, bad schemes and ports, redirect re-validation.
- Ingest API: validation, domain de-duplication, failed-store restart, status endpoint.
- Provisioning and delta sync: content-hash diffing, removed products, failed delta sync never takes a live store offline.
- Manifest signing and caching (KMS ECDSA P-256 via moto, verified with only the exported public key).
- x402 Rail A: 402 challenge, underpayment/tampering rejected, verification failure, replay returns the same order, settlement failure restocks, concurrent last-unit race, quote discount applied once, forged/mismatched/expired quotes, escrow vs verified payTo.
- Fiat Rail B (against a fake AgentCore client): create → approval URL → initiate → authorize → settled, FUTURE capture, cancel restocks, abandoned-checkout sweeper, unavailable until a PSP is connected.
- Merchant API: DNS TXT, WooCommerce key and Shopify token claim flows, takeover protection, settings validation, refund state machine.
- Fulfilment: WooCommerce push with discount-scaled lines, retry on failure, claim email once, idempotency.
- Discovery and MCP: store and directory MCP servers, vector hit de-duplication, lexical fallback.
- Agent harness (17 evals): trust-based fallback, forged manifest, swapped `payTo`, inflated amount, budget and per-payment caps, quote expiry margin, transient retries, lost-response retry without double charge, ambiguous payment stops for reconciliation, no secrets in traces, tool scoping. A mutation check confirmed the `payTo` test fails when the check is removed.
- Strands agents: tool registration, human-approval gate, seller quote cannot breach the floor.

## Verified against the real internet
- Platform detection and Shopify extraction on a live store (sodastream.com: 168 products with prices).
- Large brands often block us (HTTP 403/429, Cloudflare). We back off on 429 and tell the merchant clearly.

## Verified against documentation / SDK models only (not executed against AWS)
- AgentCore payment-intent calls and field names (checked against botocore 1.44.18 service models and the AWS docs).
- `ProcessPayment` input shape for `CRYPTO_X402` in `AgentCorePayer` (buyer side; the harness uses `SimulatedPayer` in tests).
- Control-plane connector creation (`connect/psp`) and the Payment Manager setup script.
- IAM actions follow the AgentCore docs; AgentCore's credential storage may need additional permissions we could not confirm.

## Not exercised at all
- Bedrock Converse extraction and Titan embeddings (mocked), OpenSearch Serverless calls (`oss.py`), SES, the real x402 facilitator over the network, Cognito/Amplify sign-in, WAF rules, `cdk deploy`.
- `_delete_by_query` on a vector-search collection (support is unconfirmed; query-time de-duplication covers stale vectors).

## Known gaps (by design or not yet built)
- **No human fiat checkout UI.** Rail B is API-complete; the page using the Buyer Approval SDK and Stripe/PayPal/Amazon Pay elements is not built. Human buyers cannot pay yet; agents pay with x402.
- **No buyer chat/voice UI** (Nova Sonic is not wired).
- **Escrow payout is manual.** AgentMesh does not custody or move funds. Claiming flags orders `PAYOUT_PENDING`. x402 refunds are also manual (`REFUND_PENDING` → merchant sends funds → `refund/confirm`), because a non-custodial seller cannot reverse a USDC transfer. Only an *authorized, uncaptured* fiat payment can be released automatically.
- **Solana is not supported** (EVM/Base only); the x402 `exact` scheme on Solana needs facilitator-supplied fee-payer data.
- **Blocked sites** can only be imported if the merchant allows our crawler. The planned fix is catalogue import with the merchant's Woo/Shopify API credentials after claim (also gives real stock counts).
- **Stock** is only decremented locally when the source exposes a count. Shopify's public JSON has none; sales then rely on the merchant's own inventory after the order is pushed.
- **Subdomains** (`{slug}.agentmesh.io`) need DNS/CloudFront setup (see DEPLOYMENT.md).
- **Delta sync resets** locally decremented stock to the source value; the 6-hour window can oversell stores without a connected platform.
- Lambda `logRetention` is deprecated in current CDK and still works.

## Deviations from the PRD (and why)
| PRD | Built | Reason |
|---|---|---|
| Seller uses `ProcessPayment` to verify and refund | Seller verifies/settles via an x402 facilitator | `ProcessPayment` is a buyer-side signing call |
| `PAYMENT-SIGNATURE` + custom `X-PAYMENT-REQUIRED` JSON | x402 v2: base64 `PAYMENT-REQUIRED` / `PAYMENT-SIGNATURE` / `PAYMENT-RESPONSE`, CAIP-2 networks | Matches the published spec |
| Fiat via a single "Commerce API" call | Payment-intent lifecycle with buyer approval, on the merchant's own PSP connector | That is how AgentCore payments works |
| Per-store EventBridge rule | One 6-hour rule + dispatcher Lambda | Avoids rule quotas |
| `agent.json` without payee | `x402.payTo` and `escrow` are signed into the manifest | Lets buyers detect a swapped wallet |
| Cognito authorizer on ingest | Public ingest with WAF + stage throttling | Anyone can onboard by URL; claiming requires login |
| Refund "executes" via ProcessPayment | State machine + restock; money moves out-of-band (or hold released for uncaptured fiat) | Non-custodial |
