# Deployment

Prerequisites: AWS account and CLI credentials, Node 20+, Python 3.12+, CDK bootstrapped in the target region
(`us-east-1` recommended: AgentCore payments connectors are available in us-east-1, us-east-2, us-west-2, eu-west-1, eu-west-3).

## 1. Bedrock model access
Enable in the Bedrock console: **Claude 3.5 Haiku** (catalogue extraction), **Amazon Titan Text Embeddings V2** (discovery),
and **Claude 3.5 Sonnet** if you run the Strands agents. The extractor uses a cross-region inference profile by default
(`us.anthropic.claude-3-5-haiku-20241022-v1:0`). If your account uses a newer Haiku, pass `-c extractionModelId=<id>` and
widen the IAM resource in `ingestion-stack.ts` if needed.

## 2. SES
Verify the sender address/domain (`sesFromEmail`). New accounts are in the SES sandbox: verify recipient addresses too, or request production access.

## 3. Payment rails
**Rail A (USDC / x402)**
- Create a platform **escrow wallet** (EVM address on Base). Pass it as `-c escrowWallet=0x...`. Unclaimed stores are paid here.
  Releasing escrow to a merchant after they claim is an operational step: orders are flagged `PAYOUT_PENDING` and a
  `StoreVerified` event is published to the `agentmesh-orders` bus. AgentMesh does not move escrowed funds automatically.
- Default network is Base Sepolia (`eip155:84532`) with the public test facilitator. For mainnet set
  `-c x402Network=eip155:8453 -c x402FacilitatorUrl=<your facilitator>` (the Coinbase CDP facilitator needs credentials: add auth to `FacilitatorClient`).

**Rail B (cards / PayPal / Amazon Pay)**
```powershell
python scripts/setup_payment_manager.py --region us-east-1            # dry run
python scripts/setup_payment_manager.py --region us-east-1 --apply    # prints the -c flags below
```
Redeploy with `-c paymentManagerArn=... -c paymentManagerId=...`. Merchants then connect their own PSP from the dashboard.
The fiat checkout page (Buyer Approval SDK + PSP element) is **not built yet**, so Rail B is API-complete but has no human UI.

## 4. Deploy the backend
```powershell
python scripts/build_layer.py
cd infra; npm install
npx cdk deploy --all `
  -c webOrigin=https://app.example.com -c sesFromEmail=orders@example.com `
  -c escrowWallet=0x... -c platformDomain=agentmesh.io
```
Outputs: `ApiUrl`, `UserPoolId`, `UserPoolClientId`, `SigningKeyArn`.

## 5. Deploy the web app (Amplify Hosting)
Connect `apps/web` as a monorepo app (app root `apps/web`) and set `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_USER_POOL_ID`,
`NEXT_PUBLIC_USER_POOL_CLIENT_ID` from the stack outputs. Set `webOrigin` in step 4 to the Amplify domain so CORS and the AgentCore approval widget origin match.

## 6. Optional
- **Per-store subdomains** (`{slug}.agentmesh.io`): add a wildcard certificate + API Gateway custom domain or CloudFront rule that rewrites `{slug}.host/*` to `/v1/agents/{storeId}/*`. Today stores are served at `{api}/v1/agents/{storeId}`.
- **AgentCore Gateway**: the Directory MCP is a standard Streamable-HTTP MCP server at `POST {api}/v1/mcp`. Register it as a Gateway target if you want Gateway's auth/observability in front of it.
- **OpenSearch**: the network policy allows public SigV4-authenticated access. Move to VPC endpoints for stricter isolation.

## Smoke test after deploy
```powershell
curl -X POST $API/v1/stores/ingest -H "content-type: application/json" -d '{"url":"https://www.sodastream.com"}'
curl $API/v1/stores/<storeId>                     # poll until ingestionStatus = COMPLETE
curl $API/v1/agents/<storeId>/.well-known/agent.json
curl $API/v1/.well-known/agentmesh-public-key.pem
```
