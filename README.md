<p align="center"><img src="docs/images/banner.png" alt="ShopAgent: let AI agents shop your store" width="720"></p>

<h3 align="center">Paste your store's URL. AI shopping agents can find it, trust it and pay for it in minutes.</h3>

<p align="center">
<a href="https://shopagent.tech"><b>Live app: shopagent.tech</b></a> ·
<a href="https://youtu.be/sd1eWmYJD_Q"><b>3-minute demo</b></a> ·
<a href="docs/KIRO.md"><b>How we built it with Kiro</b></a>
</p>

<p align="center">
<img alt="Kiroween 2026" src="https://img.shields.io/badge/Kiroween-2026-0e7a4b">
<img alt="Category" src="https://img.shields.io/badge/category-Frankenstein-17140f">
<img alt="Built with Kiro" src="https://img.shields.io/badge/built%20with-Kiro-0e7a4b">
<img alt="Tests" src="https://img.shields.io/badge/tests-183%20passing-0e7a4b">
<img alt="License" src="https://img.shields.io/badge/license-MIT-17140f">
</p>

> **A note on the name.** The product is now called **ShopAgent**. The demo video and the Kiroween submission were made while it was
> still called **AgentShop**, so you will see that name in the video. It is the same project. The underlying network is **AgentMesh**,
> which is why AWS stacks and the Python package are still named `AgentMesh-*` and `agentmesh_common`.

---

## The problem, in one picture

People are starting to ask AI assistants to buy things for them. Big retailers will adapt. The independent shop on WooCommerce,
Shopify or a hand-built site has no developer, so the assistant can't read it, can't verify it and can't pay it.

```mermaid
flowchart LR
    A["🧑 'Find me a hand-carved bowl under £40 and buy it'"] --> B["🤖 AI shopping agent"]
    B -->|can't parse the catalogue| X1["❌ Small shop"]
    B -->|can't verify the seller| X1
    B -->|can't pay without a checkout form| X1
    B ==>|"reads, verifies, pays"| S["✅ Shop on ShopAgent"]
```

## What ShopAgent does

Paste a URL. Five steps later the shop is live for agents.

```mermaid
flowchart LR
    U["🔗 Paste store URL"] --> T["1. Twin<br/>import + sync catalogue"]
    T --> I["2. Identity<br/>signed manifest"]
    I --> C["3. Connect<br/>MCP + sandbox"]
    C --> P["4. Get paid<br/>x402 · card · PayPal"]
    P --> F["5. Improve<br/>metrics + one-click fixes"]
```

| | What happens | Why it matters |
|---|---|---|
| **1. Twin** | Detects the platform in seconds and says *how it knows*. Imports the catalogue (WooCommerce, Shopify, or plain HTML read by Claude Haiku 4.5) and re-syncs every 6 hours. | No code, no developer. |
| **2. Identity** | Signs a manifest with an AWS KMS key. The payout wallet is inside the signature. | A buying agent refuses a shop whose wallet was swapped. |
| **3. Connect** | Every shop gets its own MCP connector and a private sandbox. | The merchant can test with their own ChatGPT or Claude before going live. |
| **4. Get paid** | Agents pay USDC over **x402**. People pay by card, PayPal or Amazon Pay through **Amazon Bedrock AgentCore payments**. Unclaimed shops are paid into escrow and the owner gets a claim email. | Agents and humans both can buy. |
| **5. Improve** | The merchant sees what agents do with the shop. AI drafts better descriptions from the shop's own data. The merchant approves each change and it is written back to their store. | Never invents facts. Never generates barcodes. |

Paid orders land in the merchant's own Shopify or WooCommerce admin.

## See it

<table>
<tr>
<td width="50%"><img src="docs/images/01-onboarding.jpg" alt="Onboarding chat importing a real store"><br><sub><b>Paste a URL.</b> A real South African crafts shop: 1,172 products imported, platform detected, readiness scored.</sub></td>
<td width="50%"><img src="docs/images/02-signed-identity.jpg" alt="Signed agent manifest"><br><sub><b>A signed identity</b> for every shop, with the payout address inside the signature.</sub></td>
</tr>
<tr>
<td><img src="docs/images/03-see-and-fix.jpg" alt="Agent activity funnel and AI fixes"><br><sub><b>See it, fix it.</b> Agent activity, then AI drafts the merchant reviews before they are applied. (Funnel numbers in this image are sample data.)</sub></td>
<td><img src="docs/images/04-payments.jpg" alt="Payment rails"><br><sub><b>Agents and people can pay.</b> x402 stablecoin, cards, PayPal, Amazon Pay, and escrow for unclaimed shops.</sub></td>
</tr>
</table>

▶ **Watch the 3-minute demo:** https://youtu.be/sd1eWmYJD_Q

## Try it

1. Open **https://shopagent.tech** and paste any public Shopify or WooCommerce store, for example `curiosityafricanboutique.com`.
2. Wait 1 to 3 minutes while the agents report what they find.
3. Open **Test here** to watch an AI buyer search, haggle and order from the sandbox (test money only). Or copy the MCP URL into
   ChatGPT (Settings → Connectors → custom MCP → Streamable HTTP), Claude or Cursor and ask it to buy something.
4. Ask follow-ups in the chat: *"What should I fix first?"*

Signed manifest of a live shop: [`/.well-known/agent.json`](https://5k3qyxt2z2.execute-api.eu-west-1.amazonaws.com/prod/v1/agents/st_78a0a2b8c1286e55/.well-known/agent.json)

## How it works

```mermaid
flowchart TB
    subgraph Web["Merchant portal · Next.js on CloudFront + S3"]
        chat["Chat onboarding"]
        dash["Dashboard: twin, activity,<br/>notifications, one-click fixes"]
    end
    subgraph Agents["AI agents"]
        buyer["ChatGPT · Claude · Cursor<br/>any MCP client"]
    end
    API["API Gateway + WAF"]
    chat --> API
    dash --> API
    buyer -->|MCP · x402| API
    API --> ingest["Ingest + Step Functions<br/>detect → extract → sign → embed"]
    API --> merchant["Merchant API<br/>RBAC · connectors · fixes"]
    API --> agent["Shop MCP + Directory MCP<br/>MeshRank search"]
    API --> pay["Payments<br/>x402 · AgentCore"]
    ingest --> data[("DynamoDB<br/>OpenSearch Serverless<br/>S3 · KMS")]
    merchant --> data
    agent --> data
    pay --> data
    pay -->|OrderConfirmed| push["Order pusher"] --> shop["Merchant's Shopify / WooCommerce"]
    merchant -.->|approved fixes| shop
```

**Ten AWS CDK stacks** (`infra/lib`): CoreData, Ingestion, AgentRuntime, Trust, Payments, Fulfilment, Api, Observability, Web, Budget.
Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### MeshRank: discovery that explains itself

$$\text{score} = 0.50\ \text{relevance} + 0.20\ \text{readiness} + 0.15\ \text{authority} + 0.10\ \text{availability} + 0.05\ \text{price}$$

- **Readiness (0 to 100)** measures what agents actually read: barcodes, images, descriptions, brand, stock, structured data, verified domain.
  Each gap names its fix and its point gain.
- **Authority** is a TrustRank-style personalised PageRank over the buyer and shop purchase graph, seeded on domain-verified shops. Self-purchases, dust
  orders and refunds don't count. 200 fake buyers with no path to the trusted core earn about zero (tested).

### Built to be trusted

| | |
|---|---|
| **Safe fetching** | Every merchant URL goes through an SSRF-safe fetcher: public IPs only, DNS pinned, redirects re-checked, size and time capped. |
| **Prices** | Come from the server-side catalogue or a signed, single-use quote. Never from the client. |
| **Money** | Stock reservation, replay protection and settlement run in one DynamoDB transaction. We never hold funds long term. |
| **AI** | Merchant text is wrapped as untrusted data in every prompt. Output is forced into tool schemas and validated. |
| **Access** | Roles owner > admin > staff, checked in every handler. Reserved shop names are admin-only. |
| **Writes** | Nothing is written to a merchant's store until an admin approves the exact change. |
| **Operations** | CloudWatch alarms and dashboard. Every API 500 returns an `errorId` you can search for in Logs Insights. |

## Built with Kiro (Kiroween 2026)

Everything was built in the **Kiro IDE**, using the features judges ask about. The full write-up, with examples, is in **[docs/KIRO.md](docs/KIRO.md)**.

<p align="center"><img src="docs/images/05-built-with-kiro.jpg" alt="Built with Kiro: specs, steering, hooks, custom agent" width="640"></p>

| Kiro feature | What we did with it | Where |
|---|---|---|
| **Specs** | EARS requirements, design and tasks for anything touching money, identity or a merchant's store. Each criterion maps to a named test. | [`.kiro/specs/`](.kiro/specs) |
| **Steering** | Four always-on files: product, tech, security, structure. Every production incident became a rule. | [`.kiro/steering/`](.kiro/steering) |
| **Hooks** | Block a deploy with a stale Lambda layer. Block commits containing secrets. Run tests on save. Keep specs in step with code. | [`.kiro/hooks/`](.kiro/hooks) |
| **Custom agent** | `deploy-verifier`: a read-only agent that checks stacks, site, API and alarms after each deploy. | [`.kiro/agents/`](.kiro/agents) |
| **Sub-agents** | A validation agent reviewed the payments build in a clean context and found a real bug in x402 and escrow settings. | [docs/KIRO.md](docs/KIRO.md) |
| **Web search and fetch** | Grounded AgentCore payments, x402 and Shopify OAuth decisions, and checked real stores. | [docs/KIRO.md](docs/KIRO.md) |

Spec-driven versus vibe coding: we used specs wherever a mistake costs a merchant money or trust, and plain conversation for look and feel.

## Run it yourself

**Locally, no AWS account needed:**

```powershell
python -m venv .venv; .\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -q                         # 183 tests (moto; no network)
.\.venv\Scripts\python scripts/dev_server.py                # local API :8787 + a plain-HTML test shop :8081
cd apps/web; copy .env.example .env.local; npm install; npm run dev   # http://localhost:3000
```

Paste `http://127.0.0.1:8081` into the chat. Other helpers: `scripts/probe_store.py <url>` (real detection and extraction) and
`scripts/demo_local.py` (the multi-agent buyer and seller harness).

**Deploy to your own AWS account** (eu-west-1, because AgentCore payments supports cards, PayPal and Amazon Pay there):

```powershell
.\.venv\Scripts\python scripts/build_layer.py               # always first: a stale layer breaks imports in Lambda
cd infra; npm install; npx cdk bootstrap -c region=eu-west-1
npx cdk deploy --all -c region=eu-west-1 -c deployWeb=true -c webOrigin=https://<your-domain> -c sesFromEmail=<you@domain> `
  -c extractionModelId=eu.anthropic.claude-haiku-4-5-20251001-v1:0 -c googleClientId=<id> -c authDomainPrefix=<prefix>
```

Full guide: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Repository map

```
apps/web/          Next.js portal: chat onboarding, public shop pages, dashboard, account, invites
infra/             AWS CDK (TypeScript), 10 stacks, plus tests for the CloudFront rewrite and env wiring
services/common/   agentmesh_common: the shared Lambda layer (SSRF-safe fetch, signing, ranking, identity, metrics, notify, improve)
services/*/        Lambda handlers: ingestion, trust-verifier, payments-seller, fulfilment-bridge, identity, ranking
agents/            Multi-agent buyer and seller harness, Strands agents, adversarial evals
brand/             Logo and favicon generator, design tokens
docs/              Architecture, payments, deployment, status, Kiro write-up
.kiro/             Specs, steering, hooks and the custom agent used to build all of this
```

## Honest status

| Works today (live in eu-west-1) | Not finished |
|---|---|
| Onboarding, store twin, signed manifests, MCP connector, sandbox, directory search, sign-in with Google, roles, shop names, merchant dashboard, metrics, notifications, AI fix previews | A human checkout page for card payments, automated escrow payouts (manual by design: we don't custody funds), Solana x402, applying one-click fixes against a real connected store (tested only with fake store APIs) |

Large brands behind bot protection may block imports until the merchant connects their store. More in [docs/STATUS.md](docs/STATUS.md).

## License

MIT. See [LICENSE](LICENSE). Built by [WanderWrap](https://www.wanderwrap.co.uk).
