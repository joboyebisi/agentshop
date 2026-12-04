# How we built AgentShop with Kiro

AgentShop was built by one founder working with Kiro, from an empty folder to a deployed multi-tenant AWS platform: 10 CDK stacks,
13 Lambda functions, a Next.js portal, 167 Python tests and a multi-agent test harness. This page covers which Kiro features we used,
where, and what each one caught. Everything is in the repo under `.kiro/`, so you can check it.

## Where we used Kiro

| Surface | Used? | How |
|---|---|---|
| **Kiro IDE** | Yes, for all of it | Agent chat in the IDE wrote and ran the code, deployed to AWS through the terminal tool, and drove a headless browser for UI checks. |
| Kiro CLI | No | Our deploys and tests ran through the IDE agent's terminal. The `deploy-verifier` agent below works from either surface. |
| Kiro Web / Crew | No | One builder, one workspace. We did not need shared or long-running remote sessions for this hackathon. |

We only list features we actually used.

## Spec-driven development, compared with vibe coding

We used both, on purpose, for different jobs.

**Specs for anything with money, identity or other people's stores.** The first thing Kiro produced from our PRD was
`.kiro/specs/agentmesh-platform/requirements.md`: user stories with EARS acceptance criteria ("WHEN an agent pays with x402 THEN the
system SHALL verify ... IF settlement fails THEN the system SHALL release reserved stock"). Then `design.md` (stacks, data model,
payment rails, threat model) and `tasks.md`. Its legend separates `[x]` built and tested, `[~]` built but not run on AWS, and `[ ]` not built.
That legend kept our status honest, and `docs/STATUS.md` uses the same three levels.

The second spec, `.kiro/specs/merchant-improvement-loop/`, covers the twin, metrics, notifications and one-click fixes. Writing
requirements first forced decisions before any code existed:
- *Who gets emailed?* Owners and admins, never staff, and only for orders, failures and applied fixes (Req 3.2).
- *What if the store is unclaimed?* Only the claim email (Req 3.3). This one caught a real bug. The new order notification sent a
  second email and broke the claim-email test, and the requirement told us which behaviour was right.
- *Can the AI write GTINs?* No (Req 4.2). Barcodes are registered numbers; an invented one would break marketplace listings.
- *How big can a description batch be?* Ten. The design records that one model call has to finish inside API Gateway's 29-second limit.

Each acceptance criterion maps to a named test (see `tasks.md`), so "done" means a test passes rather than the code merely existing.

**Vibe coding for exploration and polish.** Some work starts with "this looks wrong": the brand kit, landing copy, chat-onboarding
tone, and probing real stores ("why does curiosityafricanboutique.com say Shopify?"). For those we talked to Kiro directly and
iterated. The Shopify question is a good example. Kiro fetched the site, found `/products.json`, the `x.myshopify.com` name in the page,
18 `cdn.shopify.com` files and a Cloudflare front, and concluded the detection was correct but unexplained. The fix was to *show the
evidence* ("How I know"), not change the classifier. That small UX change came from a conversation, not a spec.

Our rule of thumb: if a mistake would cost a merchant money or trust, it gets a spec. If it is look and feel, we vibe.

## Steering

`.kiro/steering/` holds four always-included files that every Kiro session reads:
- `product.md`: AgentShop is the brand and AgentMesh the network, so stacks are never renamed. Never invent merchant facts. Merchants approve every write.
- `tech.md`: stack, commands, and the hard-won conventions. These cover the pinned region, rebuilding the layer before deploy, a
  per-stack layer, `scopePermissionToMethod: false`, and no regex literals in the CloudFront function.
- `security.md`: everything goes through `safe_fetch`; merchant text is wrapped as data; where secrets live; RBAC in handlers; the shared account is off-limits.
- `structure.md`: where things go, and the checklist for adding a route (handler, `ROUTES`, `api-stack.ts`, RBAC test).

Each convention in `tech.md` is a lesson from a real failure while building this. Steering stops a fresh session from repeating it:

| Incident | Cause | Steering rule |
|---|---|---|
| Deploy went to London instead of Ireland | AWS profile default region | Always `-c region=eu-west-1` |
| `Runtime.ImportModuleError` in production | Stale Lambda layer | Rebuild the layer before every deploy (also enforced by a hook) |
| Stack update blocked | Shared exported layer | `layerFor(this)` per stack |
| Deploy failed: policy over 20 KB | Per-method Lambda permissions | `scopePermissionToMethod: false` |
| Every page returned 503 | Regex escapes stripped in the inline CloudFront function | No regex literals there; guarded by a test |

## Agent hooks

`.kiro/hooks/` (created with Kiro's hook tool):

| Hook | Trigger | What it does |
|---|---|---|
| `shell-guard` | Before any shell command | Runs `scripts/hooks/pre_shell_guard.py`. Blocks `cdk deploy` if `build/layer` is older than `services/common` (the production import error above). Blocks `git commit`/`git push` if a changed file contains an AWS key, Google OAuth secret, Stripe live key, Shopify or WooCommerce token, or a private key. We tested it with a planted fake key: exit code 2, commit blocked. |
| `python-tests-on-save` | Saving a `.py` file under `services/` or `agents/` | Runs pytest with `-x` and feeds the result back to the agent. |
| `cloudfront-rewrite-test` | Saving `infra/lib/web-stack.ts` | Runs `test/cf-rewrite.test.ts` (9 URL cases), because that file once took the whole site down. |
| `spec-sync-reminder` | Saving a handler or stack | Prompts the agent to update the matching `tasks.md` status and add an EARS criterion for new behaviour. |

Hooks activate at the next session start, so for the first GitHub push we ran the guard script by hand on the staged files.

## Custom agents and sub-agents

- **`deploy-verifier`** (`.kiro/agents/deploy-verifier.md`), created with Kiro's custom-agent creator. It is a read-only agent with only
  read and shell tools. Its prompt tells it to check every `AgentMesh-*` stack's status, the web routes that 503 when CloudFront breaks,
  public and secured API routes, the CloudWatch alarms, and the "AgentShop errors" Logs Insights query. It reports pass or fail with a likely
  fix. It is told never to touch other products' stacks in the shared account.
- **Validation sub-agent.** After the first big build (payments, escrow, manifests), we asked Kiro's validation agent to check the
  work against the PRD in a clean context. It found a real bug: functions that re-sign manifests did not all receive the same x402
  network and escrow wallet settings, so a manifest could advertise a different payee from the one the payment handler checked. We fixed it in
  `shared.ts` (every function gets `X402_NETWORK` and `PLATFORM_ESCROW_WALLET`) and added `infra/test/env-check.ts`
  ("12 signing functions have x402 settings").
- **Web search and fetch** grounded the decisions that depend on the outside world: AgentCore payments regions and API shapes, x402 v2
  headers, Shopify OAuth scopes, Celo's x402 support, and live checks of real stores and domain availability.

## What Kiro did well, and where we steered it

- **Carrying work end to end.** It wrote the code, ran the tests, deployed, read CloudFormation errors, fixed them and redeployed. The
  20 KB policy limit, the cross-stack layer export and the CloudFront 503 were each diagnosed from the live error.
- **Being honest about what was verified.** The `[~]` status and `STATUS.md` came from asking it never to claim something works on AWS
  until it had run there.
- **Where we had to push.** Early on it scaffolded more than the first milestone needed. We now scope each spec's tasks before
  building. It also assumed the profile's default region once; that is now a steering rule and a pinned `-c region`.

## Reproduce

Open the repo in Kiro. Steering loads automatically and the hooks activate at session start. Try:
- "Add a `GET /v1/stores/{storeId}/insights` route": steering's checklist leads to handler, route, stack and RBAC test.
- "Deploy": the shell guard blocks it until the layer is rebuilt.
- Run the `deploy-verifier` agent after deploying.
