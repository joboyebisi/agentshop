import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import { CoreDataStack } from './core-data-stack';
import { Settings, pyFunction, layerFor } from './shared';

interface Props extends cdk.StackProps { core: CoreDataStack; settings: Settings }

/**
 * PaymentsStack: dual-rail checkout.
 *   Rail A  x402-handler: HTTP 402 + facilitator verify/settle (USDC)
 *   Rail B  fiat-handler: AgentCore payment intents (Stripe / PayPal / Amazon Pay) on the merchant's own connector
 * The fiat role gets the CheckoutBackendRole permissions from the AgentCore docs. No agent role exists in
 * this stack, so an agent can never create approval URLs or move money.
 */
export class PaymentsStack extends cdk.Stack {
  public readonly x402Handler: lambda.Function;
  public readonly fiatHandler: lambda.Function;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    const { core, settings } = props;
    const layer = layerFor(this);
    const base = { TABLE_NAME: core.table.tableName, SIGNING_KEY_ARN: core.signingKey.keyArn, EVENT_BUS_NAME: core.bus.eventBusName };
    const kms = new iam.PolicyStatement({ actions: ['kms:Verify', 'kms:Sign'], resources: [core.signingKey.keyArn] });
    const manager = `arn:aws:bedrock-agentcore:*:${this.account}:payment-manager/*`;
    const pmEnv = { PAYMENT_MANAGER_ARN: settings.paymentManagerArn || 'not-configured', WEB_ORIGIN: settings.webOrigin };

    this.x402Handler = pyFunction(this, 'X402Handler', { dir: 'payments-seller/x402-handler', layer,
      env: { ...base, X402_NETWORK: settings.x402Network, X402_FACILITATOR_URL: settings.x402FacilitatorUrl, PLATFORM_ESCROW_WALLET: settings.escrowWallet },
      description: 'Rail A: x402 v2 USDC orders' });
    core.table.grantReadWriteData(this.x402Handler);
    core.bus.grantPutEventsTo(this.x402Handler);
    this.x402Handler.addToRolePolicy(kms);

    this.fiatHandler = pyFunction(this, 'FiatHandler', { dir: 'payments-seller/fiat-handler', layer,
      env: { ...base, ...pmEnv }, description: 'Rail B: AgentCore payment-intent checkout' });
    core.table.grantReadWriteData(this.fiatHandler);
    core.bus.grantPutEventsTo(this.fiatHandler);
    this.fiatHandler.addToRolePolicy(kms);
    this.fiatHandler.addToRolePolicy(new iam.PolicyStatement({
      actions: ['bedrock-agentcore:CreatePaymentIntent', 'bedrock-agentcore:GetPaymentIntent', 'bedrock-agentcore:CancelPaymentIntent',
        'bedrock-agentcore:CreateBuyerApprovalUrl', 'bedrock-agentcore:InitiatePaymentIntent', 'bedrock-agentcore:AuthorizePaymentIntent'],
      resources: [manager] }));

    const sweeper = pyFunction(this, 'OrderSweeper', { dir: 'payments-seller/order-sweeper', layer,
      env: { ...base, ...pmEnv }, timeout: cdk.Duration.minutes(2), description: 'Release stock held by abandoned fiat checkouts' });
    core.table.grantReadWriteData(sweeper);
    sweeper.addToRolePolicy(new iam.PolicyStatement({ actions: ['bedrock-agentcore:CancelPaymentIntent'], resources: [manager] }));
    new events.Rule(this, 'SweepSchedule', { schedule: events.Schedule.rate(cdk.Duration.minutes(10)), targets: [new targets.LambdaFunction(sweeper)] });
  }
}
