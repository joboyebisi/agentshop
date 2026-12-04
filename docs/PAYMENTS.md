# Payments setup

## Which wallet do you need for USDC?

AgentMesh needs one **EVM wallet address** that receives USDC for unclaimed stores (the escrow wallet). You do not need a Circle account specifically.

| Option | Good for | Notes |
|---|---|---|
| **Coinbase Wallet / Coinbase account** | Easiest start | Gives a Base address; Coinbase is the main x402 ecosystem |
| **Circle (Circle Mint or a Circle Wallet)** | Businesses converting USDC to bank currency | Requires business onboarding; Circle issues USDC |
| **Any self-custody EVM wallet** (MetaMask, Rabby, a Safe multisig) | Full control | A **Safe multisig** is recommended for escrow, because more than one person must approve a withdrawal |

The address format is the same on every EVM chain (`0x` + 40 hex characters), so one address works on Base, Polygon, Arbitrum and Celo.

## Can we use Celo?

Yes, with conditions:

- x402 is chain-agnostic and Celo runs its own gasless x402 facilitator (`https://api.x402.celo.org` on mainnet, `https://api.x402.sepolia.celo.org` on testnet). It accepts USDC and USDT, and cNGN via Permit2, which matters for Nigerian buyers.
- **Buyers on AgentCore can only pay on Base or Solana.** AgentCore payments (Coinbase CDP and Stripe Privy wallets) settle on those chains. An agent using AgentCore `ProcessPayment` cannot pay a Celo-only seller.
- Recommendation: accept **Base** (largest agent ecosystem, Coinbase facilitator) and add **Celo** as a second accepted network. x402 lets a 402 response list several `accepts` options, and the buyer picks one. Adding Celo is a code change (an extra network in `x402.NETWORKS`, plus routing settlement to the Celo facilitator by network) and is not built yet.

## Configure Rail A

```powershell
cd infra
npx cdk deploy AgentMesh-Payments AgentMesh-AgentRuntime AgentMesh-Ingestion AgentMesh-Trust -c region=eu-west-1 `
  -c escrowWallet=0xYourEscrowAddress -c x402Network=eip155:8453 -c x402FacilitatorUrl=https://x402.org/facilitator   # plus your usual -c flags
```
Start on Base Sepolia (`eip155:84532`, the default) with testnet USDC from the Circle faucet, then switch to mainnet. The default facilitator is the public x402.org one; for production use the Coinbase CDP facilitator (it needs API credentials, which `FacilitatorClient` does not send yet).

## Rail B (cards, PayPal, Amazon Pay)

Requires an AgentCore region (we use **eu-west-1**). The payment manager is created once per account and region:
```powershell
python scripts/setup_payment_manager.py --region eu-west-1 --apply
```
Then each merchant connects their own provider from the dashboard. Funds go straight to the merchant's PSP account; AgentMesh never holds card money. **Still missing**: the human checkout page that embeds the AgentCore Buyer Approval widget and the PSP payment element, so card checkout works through the API but not yet in the web app.

Currencies: payment intents support USD and EUR only.
