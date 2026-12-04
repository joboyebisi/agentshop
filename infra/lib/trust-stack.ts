import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import { CoreDataStack } from './core-data-stack';
import { Settings, pyFunction, layerFor } from './shared';

import * as sfn from 'aws-cdk-lib/aws-stepfunctions';

interface Props extends cdk.StackProps { core: CoreDataStack; settings: Settings; workflow: sfn.IStateMachine }

/**
 * TrustStack: the merchant-facing claim/verify/settings API (Cognito-authenticated).
 * Domain proof (DNS TXT, WooCommerce key, Shopify token) promotes a store to TIER_2 and re-signs its manifest.
 * PSP credentials are handed to AgentCore Identity (MANAGED); only the connector id is stored.
 */
export class TrustStack extends cdk.Stack {
  public readonly merchantApi: lambda.Function;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    const { core, settings } = props;
    const layer = layerFor(this);
    this.merchantApi = pyFunction(this, 'MerchantApi', {
      dir: 'trust-verifier/oauth-handlers', layer,
      env: { TABLE_NAME: core.table.tableName, SIGNING_KEY_ARN: core.signingKey.keyArn, EVENT_BUS_NAME: core.bus.eventBusName,
        PAYMENT_MANAGER_ARN: settings.paymentManagerArn || 'not-configured', PAYMENT_MANAGER_ID: settings.paymentManagerId || 'not-configured',
        STATE_MACHINE_ARN: props.workflow.stateMachineArn, WEB_ORIGIN: settings.webOrigin, SES_FROM_EMAIL: settings.sesFromEmail,
        EXTRACTION_MODEL_ID: settings.extractionModelId },
      description: 'Claim, verify, connect platform/PSP, settings, refunds',
    });
    const fn = this.merchantApi;
    core.table.grantReadWriteData(fn);
    core.bus.grantPutEventsTo(fn);
    props.workflow.grantStartExecution(fn);
    fn.addToRolePolicy(new iam.PolicyStatement({ actions: ['ses:SendEmail'], resources: ['*'],
      conditions: { StringEquals: { 'ses:FromAddress': settings.sesFromEmail } } }));
    fn.addToRolePolicy(new iam.PolicyStatement({ actions: ['secretsmanager:GetSecretValue'],
      resources: [`arn:aws:secretsmanager:${this.region}:${this.account}:secret:/agentmesh/shopify-app*`,
        // one-click fixes read the merchant's own connector credentials
        `arn:aws:secretsmanager:${this.region}:${this.account}:secret:/agentmesh/stores/*`] }));
    // AI drafts for one-click description fixes (the merchant reviews every draft before it is applied)
    fn.addToRolePolicy(new iam.PolicyStatement({ actions: ['bedrock:InvokeModel', 'bedrock:Converse'],
      resources: ['arn:aws:bedrock:*::foundation-model/anthropic.claude-haiku-4-5-*',
        `arn:aws:bedrock:*:${this.account}:inference-profile/*anthropic.claude-haiku-4-5-*`] }));
    fn.addToRolePolicy(new iam.PolicyStatement({ actions: ['kms:Sign', 'kms:Verify', 'kms:GetPublicKey'], resources: [core.signingKey.keyArn] }));
    fn.addToRolePolicy(new iam.PolicyStatement({
      actions: ['secretsmanager:CreateSecret', 'secretsmanager:PutSecretValue', 'secretsmanager:TagResource'],
      resources: [`arn:aws:secretsmanager:${this.region}:${this.account}:secret:/agentmesh/stores/*`] }));
    // Connect a merchant's PSP (control plane) and capture/cancel authorised payments (data plane).
    fn.addToRolePolicy(new iam.PolicyStatement({
      actions: ['bedrock-agentcore:CreatePaymentCredentialProvider'],
      resources: [`arn:aws:bedrock-agentcore:*:${this.account}:token-vault/*/paymentcredentialprovider/*`] }));
    fn.addToRolePolicy(new iam.PolicyStatement({
      actions: ['bedrock-agentcore:CreatePaymentConnector'],
      resources: [`arn:aws:bedrock-agentcore:*:${this.account}:payment-manager/*`, `arn:aws:bedrock-agentcore:*:${this.account}:payment-manager/*/connector/*`] }));
    fn.addToRolePolicy(new iam.PolicyStatement({
      actions: ['bedrock-agentcore:CapturePaymentIntent', 'bedrock-agentcore:CancelPaymentIntent', 'bedrock-agentcore:GetPaymentIntent'],
      resources: [`arn:aws:bedrock-agentcore:*:${this.account}:payment-manager/*`] }));
  }
}
