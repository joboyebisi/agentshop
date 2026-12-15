---
inclusion: always
---
# Product: ShopAgent (shopagent.tech) on the AgentMesh network

ShopAgent turns any online store into a shop AI agents can find, trust and pay, from one pasted URL. AgentMesh is the network underneath
(stack names, Python package `agentmesh_common`, signed manifests). Keep that split: the brand lives only in `apps/web/lib/brand.ts`
and `brand/generate.py --name`; never rename `AgentMesh-*` stacks, `agentmesh_common`, or the CloudWatch `AgentShop` namespace, dashboard and alarm names (renamed from AgentShop in Dec 2026; old names kept so monitoring keeps working).

## Who uses it
- **Merchants** (often non-technical, on WooCommerce, Shopify or a hand-built site). Write UI copy for them: plain words, no jargon,
  say what happens next. Every claim we show must be checkable (for example "How I know" evidence for platform detection).
- **AI shopping agents** (MCP clients, AgentCore buyers). They need structured, honest data: real prices, real stock, signed identity.

## Principles
- Zero-code first: paste a URL and get a live twin. Connecting the store (WooCommerce wc-auth, Shopify OAuth) is an upgrade, not a gate.
- Never invent merchant facts. AI may draft descriptions only from data we hold; the merchant reviews every draft. Never generate GTINs.
- Merchants approve every write to their own store. One-click fixes are preview -> review -> apply.
- Roles: owner > admin > staff per store; platform admins act as owner. The first person to prove the domain is the owner.
- Reserved shop names (`identity.RESERVED_GROUPS`, `RESERVED_PREFIXES`) are only assignable by platform admins.
- Payments: x402 USDC on Base (agents) and card/PayPal/Amazon Pay through AgentCore payments (eu-west-1). Unclaimed stores take
  payment into escrow and get a claim email.
