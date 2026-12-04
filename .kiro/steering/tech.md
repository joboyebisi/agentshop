---
inclusion: always
---
# Tech stack and commands

- **Backend:** Python 3.12 Lambdas (ARM64). Shared code in `services/common/python/agentmesh_common`, shipped as a Lambda layer.
- **Infra:** AWS CDK v2 (TypeScript) in `infra/`. Region **eu-west-1**, always pinned with `-c region=eu-west-1`
  (the `wanderwrap` profile defaults to eu-west-2 and once misrouted a deploy).
- **Data:** single DynamoDB table (`PK`/`SK`, GSIs 1-4, TTL attribute `ttl`), OpenSearch Serverless vectors, S3, KMS P-256 signing key.
- **AI:** Bedrock Converse with `eu.anthropic.claude-haiku-4-5-20251001-v1:0` (tool use for structured output), Titan v2 embeddings.
- **Web:** Next.js static export on S3 + CloudFront; runtime settings from `/config.json`; routes use query params (`/dashboard/?id=`).
- **Auth:** Cognito user pool with Google federation; groups `merchants`, `platform-admins`.

## Commands (PowerShell, from the repo root)
- Tests: `.\.venv\Scripts\python -m pytest -q` (moto for AWS; no network). Infra: `cd infra; npx tsc --noEmit; npx ts-node test/cf-rewrite.test.ts`.
- Web: `cd apps/web; npx tsc --noEmit; Remove-Item -Recurse -Force .next,out; npx next build`.
- **Before every deploy:** `.\.venv\Scripts\python scripts/build_layer.py` (a stale layer caused `Runtime.ImportModuleError` in prod).
  The `shell-guard` hook blocks `cdk deploy` when the layer is stale.
- Deploy: see `docs/DEPLOYMENT.md`. Run it in the background and tee to `build\deploy.log`.

## Conventions
- Outbound HTTP goes through `ssrf.safe_fetch` only (DNS-pinned, private ranges blocked, size and time limits).
- API handlers use `api.api_handler`; raise `ApiError(status, code, message)`. Unhandled errors return an `errorId` that is in CloudWatch.
- Log with `log.log(logger, "event_name", **ctx)` (JSON). Never log secrets, tokens or full card/wallet data.
- Per-function layer via `layerFor(this)` (a shared exported layer blocked updates). API Lambda permissions use
  `scopePermissionToMethod: false` (per-method grants exceeded the 20 KB policy limit).
- No regex literals inside the inline CloudFront function in `web-stack.ts` (escapes were stripped and caused 503s).
- Merchant counters and feeds must never fail the request they measure: catch, log, continue.
