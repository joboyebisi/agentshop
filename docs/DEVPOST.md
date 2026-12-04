# Devpost submission: copy and paste

## Project name
AgentShop

## Elevator pitch (≤200)
Paste your store's URL. In minutes, AI shopping agents can find it, trust it and pay for it: signed identity, MCP connector, x402 and card payments, and one-click catalogue fixes.

## About the project

## Inspiration
Shoppers are starting to hand their shopping to AI agents. Ask ChatGPT, Claude or an Amazon agent to "find me a hand-carved wooden bowl under £40 and buy it", and the agent needs four things from a shop: a structured catalogue, a seller identity it can verify, a way to pay without a human filling in a form, and somewhere to discover the shop in the first place.

Big retailers will build all of that. The independent shop on WooCommerce, Shopify or a hand-built site, with no developer, will not. We kept looking at shops like Curiosity African Boutique, a South African crafts store with 1,172 handmade products, and asking: when agents do the shopping, who finds them?

## What it does
A merchant pastes a URL into a chat. AgentShop's agents then:
1. **Detect the platform** in under 10 seconds and say how they know (Curiosity runs Shopify behind Cloudflare on its own domain, so it doesn't look like Shopify).
2. **Build a live twin** of the catalogue from the WooCommerce Store API, the Shopify feed, or JSON-LD/microdata/HTML with Claude Haiku 4.5 as a last resort. It re-syncs every 6 hours by content hash.
3. **Sign an identity**: an `agent.json` manifest signed with AWS KMS (ECDSA P-256) that covers the payout address, so a buyer agent can detect a swapped wallet.
4. **Open connectors**: a per-shop MCP server, plus a private sandbox the merchant can test with their own AI before going live.
5. **Rank for discovery** with MeshRank, which explains every score:
$$\text{score} = 0.50\,\text{relevance} + 0.20\,\text{readiness} + 0.15\,\text{authority} + 0.10\,\text{availability} + 0.05\,\text{price}$$
   Authority is a TrustRank-style personalised PageRank over the buyer-store purchase graph, seeded on domain-verified stores. 200 fake buyers with no path to the trusted core earn about zero (tested).
6. **Take payment**: agents pay USDC over **x402** on Base. People and agents pay by card, PayPal or Amazon Pay through **Amazon Bedrock AgentCore payments**. Unclaimed shops are paid into escrow and the owner gets a claim email.
7. **Fulfil**: paid orders are pushed into the merchant's own Shopify or WooCommerce admin.
8. **Improve**: the merchant sees what agents do (seen → searched → quoted → checkout → paid) and gets notifications. AI drafts better descriptions using only facts the shop already has. The merchant reviews each before and after, then one click writes the change back to their store. We never invent barcodes.

Merchants claim a unique shop name, prove the domain (DNS TXT, one-click WooCommerce approval or a Shopify install), and invite their team as owner, admin or staff.

## How we built it
- **AWS, 10 CDK stacks in eu-west-1** (chosen because AgentCore payments supports card, PayPal and Amazon Pay there):
  - API Gateway with WAF, and 13 Python Lambdas.
  - Step Functions for ingestion, a single-table DynamoDB, EventBridge, and OpenSearch Serverless vectors with Titan v2 embeddings.
  - Bedrock Converse with forced tool schemas for extraction, insights and fix drafts.
  - KMS signing, Cognito with Google sign-in, SES, and CloudFront + S3 for a static Next.js app.
- **Observability**:
  - A metric filter on every function's logs, with alarms to email.
  - A CloudWatch dashboard and Embedded Metric Format counters for agent activity.
  - Every API 500 returns an `errorId` you can paste into a saved Logs Insights query.
- **Safety**:
  - Every merchant URL is fetched through an SSRF-safe fetcher that pins DNS and blocks private ranges.
  - Prices come from the server side, never the client.
  - Stock reservation, replay protection and single-use quotes run in one DynamoDB transaction.
  - Merchant text is wrapped as untrusted data in every prompt.
- **Tests**: 167 Python tests (moto-backed) and a multi-agent harness with 17 evals. The evals cover attacks like a forged manifest, a swapped `payTo`, an inflated amount and budget caps.
- **Kiro, everywhere** (details below): specs first, steering for conventions, hooks as guard rails, and sub-agents plus a custom agent for verification.

## Challenges we ran into
- **Real shops fight back.** Locale paths (`/en-us`), Cloudflare fronts, sites with no product API. We had to show *evidence* for detection, because merchants rightly doubted "Detected Shopify" on a site that doesn't look like Shopify.
- **AWS limits in production.** Per-method Lambda permissions blew Lambda's 20 KB resource-policy limit. A shared exported layer blocked stack updates. Backslashes stripped from an inline CloudFront function took the site down with 503s. A stale layer caused `ImportModuleError`. Each one became a steering rule, a hook or a test.
- **Money without custody.** We wanted unclaimed shops to be payable without us holding funds forever. That led to signed payout addresses, escrow with claim emails, and manual, auditable payouts by design.
- **API Gateway's 29-second limit** versus AI drafting. We cap description batches at 10.

## What we learned
- Agents need *verifiable* facts more than pretty pages. Signatures and structured data matter more than copy.
- Merchants trust what they can check: evidence for detection, before/after diffs for fixes, every score explained.
- Spec-driven work is worth it wherever a mistake costs someone money. Vibe coding is fine for look and feel.

## What's next
A human checkout page for fiat, automated escrow payouts, a Celo x402 facilitator, weekly digests, and re-measuring readiness after each fix.

## Built with (tags)
python, typescript, aws-cdk, aws-lambda, amazon-api-gateway, aws-step-functions, amazon-dynamodb, amazon-opensearch-serverless, amazon-bedrock, claude, amazon-bedrock-agentcore, aws-kms, amazon-cognito, amazon-cloudfront, amazon-s3, amazon-eventbridge, amazon-ses, amazon-cloudwatch, aws-waf, next.js, react, mcp, x402, shopify, woocommerce

## "Try it out" links
- https://d3a24ufjcfj8es.cloudfront.net
- https://github.com/joboyebisi/agentshop

## Category
**Frankenstein**: it stitches together USDC over x402, card rails via AgentCore payments, MCP, KMS-signed manifests, a PageRank-style trust graph, LLM extraction, and two e-commerce platforms' admin APIs into one zero-code product.

## Repo URL
https://github.com/joboyebisi/agentshop

## Working demo URL
https://d3a24ufjcfj8es.cloudfront.net

## Testing instructions (judges only)
1. Open https://d3a24ufjcfj8es.cloudfront.net and paste a store address, e.g. `curiosityafricanboutique.com` or `mawuafrica.com` (any public Shopify/WooCommerce store works; a new store takes 1-3 minutes to import).
2. In the reply, open **Test here** to watch an AI buyer search and order from the sandbox (test money only), or copy the MCP URL into ChatGPT, Claude or Cursor as a custom connector.
3. Ask follow-ups in the chat: "What should I fix first?", "How do I rank higher in agent search?"
4. Signed manifest: `https://5k3qyxt2z2.execute-api.eu-west-1.amazonaws.com/prod/v1/agents/st_78a0a2b8c1286e55/.well-known/agent.json`
5. Dashboard: choose **Your shops** and sign up with email or Google. Claiming a shop needs control of its domain, so judges can see sign-in and the claim flow but cannot claim stores they don't own.
6. Run locally without AWS: see the README Quick start (`pytest`, `scripts/dev_server.py`).

## How the project meets the Kiro requirement
We built the whole project in the **Kiro IDE**. `/.kiro` is at the repo root; the write-up is in `docs/KIRO.md`.
- **Specs**: `.kiro/specs/agentmesh-platform/` and `.kiro/specs/merchant-improvement-loop/` hold EARS requirements, design and tasks. Their status legend is `[x]` tested, `[~]` built but not run on AWS, `[ ]` not built. Each acceptance criterion maps to a named test. We used a spec for everything touching money, identity or writes to merchant stores. That caught a real double-email bug for unclaimed stores.
- **Steering**: `.kiro/steering/{product,tech,security,structure}.md`. These cover brand vs network naming, "never invent merchant facts", the pinned region, the layer rebuild, IAM and CloudFront pitfalls, SSRF-safe fetch, where secrets live, and the checklist for adding a new route. Each production incident became a rule.
- **Hooks** (`.kiro/hooks/`):
  - `shell-guard` (PreToolUse) blocks `cdk deploy` with a stale Lambda layer and blocks `git commit`/`push` when files contain secrets. We tested it with a planted key.
  - `python-tests-on-save` runs pytest.
  - `cloudfront-rewrite-test` runs the test that guards a past 503 outage.
  - `spec-sync-reminder` keeps `tasks.md` in step with code.
- **Custom agent**: `.kiro/agents/deploy-verifier.md` is read-only and checks stacks, web routes, the API, CloudWatch alarms and the error query after each deploy.
- **Sub-agents**: Kiro's validation agent reviewed the payments build in a clean context and found a real bug. Not every function that signs a manifest got the same x402 network and escrow wallet. Fixed, and guarded by `infra/test/env-check.ts`.
- **Kiro tools**: web search and fetch grounded the AgentCore payments, x402 and Shopify OAuth decisions, plus live checks of real stores. The terminal tool ran the tests and the AWS deploys.
- Not used: Kiro CLI, Web, Crew, Powers, MCP servers inside Kiro, or property-based testing.

## Pre-existing code or work
None. All code was written during the submission period. We reused a Google OAuth client from an existing WanderWrap Cognito pool for sign-in: configuration, not code. Standard open-source libraries: Next.js, React, AWS CDK, boto3, lucide icons, Playwright (screenshots and the demo video), moto (tests). Demo narration: Amazon Polly (generative voice).

## Bonus prizes
**Startup Project.** I confirm I am a founder of WanderWrap, the startup behind AgentShop. LinkedIn: `<YOUR LINKEDIN URL>` · Website: https://www.wanderwrap.co.uk
