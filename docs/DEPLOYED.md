# Current deployment

| | |
|---|---|
| Account | <ACCOUNT_ID> (shared with other products; CLI profile `wanderwrap`, signed in as root) |
| Region | **eu-west-1 (Ireland)**: supports AgentCore card/PayPal/Amazon Pay connectors |
| Web app | https://shopagent.tech |
| API | https://5k3qyxt2z2.execute-api.eu-west-1.amazonaws.com/prod |
| Payment manager | `arn:aws:bedrock-agentcore:eu-west-1:<ACCOUNT_ID>:payment-manager/agentmesh-maphbgh63u` (AWS_IAM authorizer) |
| Text model | `eu.anthropic.claude-haiku-4-5-20251001-v1:0` (Claude Haiku 4.5 is not subscribed in eu-west-2, so London cannot use it) |
| Budget | `agentmesh-monthly`, $50, alerts to job@chatpye.com at 50%, 80% (actual) and 100% (forecast). Budgets are account-wide, so this counts all spend in the account |
| SES sender | job@chatpye.com: **pending**. Click the AWS verification email to activate order emails |

## Identity (Cognito)
| | |
|---|---|
| User pool | `eu-west-1_pNQugdrkD`; email/password (12+ chars, emailed code) and Google |
| Hosted auth domain | `agentshop-auth.auth.eu-west-1.amazoncognito.com` |
| Google client | Reused from WanderWrap's `wanderwrap-development-users` pool; secret copied to Secrets Manager `/agentshop/google-oauth` (never in code) |
| Groups | `merchants` (everyone, added by the PostConfirmation trigger), `platform-admins` (add staff by hand: `aws cognito-idp admin-add-user-to-group ... --group-name platform-admins`) |
| Store roles | owner > admin > staff, stored per store in DynamoDB (`MEMBER#`). First owner = whoever proves the domain. Owners invite (7-day links) and manage roles; the last owner cannot be removed |
| Account linking | PreSignUp links a Google sign-in to an existing email account only when Google reports the email verified |
| Shop handles | `/s/<handle>`, unique, 3-30 chars, reserved words blocked, owners only, verified stores only |

**Google sign-in is waiting for one step in Google Cloud Console** (APIs & Services → Credentials → the OAuth client
`145765774211-anbnttc...`): add the authorized redirect URI
`https://agentshop-auth.auth.eu-west-1.amazoncognito.com/oauth2/idpresponse`. Until then Google answers `redirect_uri_mismatch`.
The consent screen will show WanderWrap's app name; create a separate AgentShop OAuth client before launch and re-run
`scripts/copy_google_oauth.py` (or put the new id/secret in `/agentshop/google-oauth` and pass `-c googleClientId=...`).

Redeploy flags now also need: `-c googleClientId=145765774211-anbnttc324pcl7rg4suo865ekckt3f7f.apps.googleusercontent.com -c authDomainPrefix=agentshop-auth`.

## Leftovers in eu-west-2 (London)
The first deployment's backend stacks are still in London (CoreData, Ingestion, AgentRuntime, Trust, Payments, Fulfilment, Api, Budget). Its web stack was deleted to free the CloudFront names. London is no longer used. To remove it: `cdk destroy` the seven AgentMesh stacks there with `-c region=eu-west-2`. **Keep `AgentMesh-Budget`**, which holds the account budget. Then delete the retained DynamoDB table, KMS key, S3 bucket and Cognito pool by hand.

## Redeploy (Ireland)
```powershell
python scripts/build_layer.py
cd apps/web; npm run build; cd ../../infra
$env:AWS_PROFILE='wanderwrap'; $env:CDK_DEFAULT_ACCOUNT='<ACCOUNT_ID>'
npx cdk deploy AgentMesh-CoreData AgentMesh-Ingestion AgentMesh-AgentRuntime AgentMesh-Trust AgentMesh-Payments AgentMesh-Fulfilment AgentMesh-Api AgentMesh-Web `
  --require-approval never -c region=eu-west-1 -c deployWeb=true -c extractionModelId=eu.anthropic.claude-haiku-4-5-20251001-v1:0 `
  -c webOrigin=https://shopagent.tech -c sesFromEmail=job@chatpye.com `
  -c paymentManagerArn=arn:aws:bedrock-agentcore:eu-west-1:<ACCOUNT_ID>:payment-manager/agentmesh-maphbgh63u -c paymentManagerId=agentmesh-maphbgh63u
```
- The region comes from `-c region=...`, **not** the CLI profile. The `wanderwrap` profile defaults to eu-west-2, which once redirected a deploy to London.
- Each Lambda stack ships its own layer copy, because CloudFormation will not change an export that other stacks use.
- Add `-c escrowWallet=0x...` once you have a USDC wallet (see `docs/PAYMENTS.md`).

## Verified live in Ireland
- mawuafrica.com/en-us: 1,828 products with the correct /en-us prices (e.g. Cambridge Leather Bag 184.26 USD, not the 92.13 default-market price).
- AI assessment from Claude Haiku 4.5, grounded in computed facts (category counts, price range, brands, GTIN and stock coverage).
- AI advisor answers questions in the chat from the store's data. Answers render as formatted lists.
- Sandbox connector, signed manifest, readiness score.

## Not verified live
Sign-in, WooCommerce/Shopify one-click connectors, SES sending, fiat checkout, x402 settlement on a real network.

## Observability and the merchant loop (deployed)
- Stack `AgentMesh-Observability`: 13 log metric filters into `AgentShop/Errors LogErrors`; alarms `agentshop-logged-errors` and
  `agentshop-api-5xx` email job@chatpye.com through SNS. **The SNS subscription is pending: click the confirmation email from AWS Notifications.**
- CloudWatch dashboard `AgentShop`; Logs Insights saved query "AgentShop errors". API 500 responses include `errorId`; search for it there.
- Verified live by invoking the merchant Lambda directly: `twin`, `metrics`, `notifications` return 200; `improvements/preview`
  drafted descriptions with Haiku 4.5 for the Curiosity African Boutique twin. Without a token, the routes return 401 through API Gateway.
- Not verified live: `improvements/{id}/apply` (needs a connected WooCommerce or Shopify store with write access).
## Relate trust graph (deployed 2026-12-11)
- Stacks updated: AgentMesh-Ingestion (RankRefresh may write only graph/*) and AgentMesh-AgentRuntime (DirectoryApi may read only graph/*). New common layer version carries the relate-db manylinux2014_aarch64 wheel.
- Verified live: RankRefresh invoked by hand returned authoritySource=graph; snapshot s3://<assets bucket>/graph/trust-v1.rl (1.7 MB); Directory MCP lists store_trust_profile and find_same_product and store_trust_profile answered for a real store from the snapshot.
- Live data is thin: 2 stores, 3,036 products, 0 orders, 0 GTINs, so profiles are empty and find_same_product returns no offers until real orders and GTINs exist.
- Not yet verified live: the find_same_product happy path and a non-empty trust path (no live data to show them).
- Deployed from the committed code; the unreviewed OpenSearch policy edits were stashed and are NOT part of this deploy.

## Custom domain
- `https://shopagent.tech` (and `www`) on CloudFront. Registered at GoDaddy; nameservers point to the Route 53 zone `Z04670772KNC6RSZXIZSB`.
- Certificate: ACM in us-east-1 (DNS-validated in that zone). The old CloudFront address still works and stays in the sign-in callbacks.
- Deploy with: `-c webOrigin=https://shopagent.tech -c extraWebOrigins=https://www.shopagent.tech,https://d3a24ufjcfj8es.cloudfront.net -c webDomain=shopagent.tech -c webCertArn=<ACM ARN> -c webZoneId=Z04670772KNC6RSZXIZSB`