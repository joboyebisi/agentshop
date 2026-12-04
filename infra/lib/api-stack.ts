import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as apigw from 'aws-cdk-lib/aws-apigateway';
import * as waf from 'aws-cdk-lib/aws-wafv2';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import { CoreDataStack } from './core-data-stack';
import { Settings } from './shared';

interface Props extends cdk.StackProps {
  core: CoreDataStack;
  settings: Settings;
  fns: { ingest: lambda.IFunction; agent: lambda.IFunction; directory: lambda.IFunction; merchant: lambda.IFunction;
    x402: lambda.IFunction; fiat: lambda.IFunction };
}

/** ApiStack: one REST API for everything. Public: ingest, agents, directory. Cognito: merchant routes. */
export class ApiStack extends cdk.Stack {
  public readonly api: apigw.RestApi;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    const { core, settings, fns } = props;

    this.api = new apigw.RestApi(this, 'Api', {
      restApiName: 'agentmesh-api',
      deployOptions: { stageName: 'prod', tracingEnabled: true, metricsEnabled: true, throttlingRateLimit: 200, throttlingBurstLimit: 400,
        methodOptions: { '/v1/stores/ingest/POST': { throttlingRateLimit: 2, throttlingBurstLimit: 5 } } },
      defaultCorsPreflightOptions: { allowOrigins: apigw.Cors.ALL_ORIGINS, allowMethods: apigw.Cors.ALL_METHODS,
        allowHeaders: ['Content-Type', 'Authorization', 'PAYMENT-SIGNATURE', 'Mcp-Session-Id'] },
    });
    const auth = new apigw.CognitoUserPoolsAuthorizer(this, 'MerchantAuth', { cognitoUserPools: [core.userPool] });
    const secured = { authorizer: auth, authorizationType: apigw.AuthorizationType.COGNITO };
    // One invoke permission per function, scoped to this API, instead of one per method+path (and another for test-invoke).
    // Per-method permissions pushed the merchant function's resource policy over Lambda's 20 KB limit.
    const integ = (f: lambda.IFunction) => new apigw.LambdaIntegration(f, { scopePermissionToMethod: false, allowTestInvoke: false });

    const add = (parent: apigw.IResource, path: string): apigw.IResource =>
      path.split('/').filter(Boolean).reduce((r, p) => r.getResource(p) ?? r.addResource(p), parent);
    const route = (method: string, path: string, f: lambda.IFunction, opts?: apigw.MethodOptions) =>
      add(this.api.root, path).addMethod(method, integ(f), opts);

    // Public: onboarding + status
    route('POST', 'v1/stores/ingest', fns.ingest);
    route('GET', 'v1/stores/{storeId}', fns.ingest);

    // Merchant (Cognito)
    for (const [m, p] of [
      ['POST', 'verify/dns/start'], ['POST', 'verify/dns'], ['POST', 'connect/woocommerce'], ['POST', 'connect/shopify'],
      ['POST', 'connect/psp'], ['GET', 'settings'], ['PUT', 'settings'], ['GET', 'orders'],
      ['POST', 'orders/{orderId}/capture'], ['POST', 'orders/{orderId}/refund'], ['POST', 'orders/{orderId}/refund/confirm'],
    ]) route(m, `v1/stores/{storeId}/${p}`, fns.merchant, secured);
    route('GET', 'v1/claims/{token}', fns.merchant);
    // Identity and RBAC: the authorizer proves who the caller is; roles are enforced in the handler
    route('GET', 'v1/me', fns.merchant, secured);
    route('GET', 'v1/stores/{storeId}/members', fns.merchant, secured);
    route('POST', 'v1/stores/{storeId}/members/invite', fns.merchant, secured);
    route('PUT', 'v1/stores/{storeId}/members/{sub}', fns.merchant, secured);
    route('DELETE', 'v1/stores/{storeId}/members/{sub}', fns.merchant, secured);
    route('POST', 'v1/invites/{token}/accept', fns.merchant, secured);
    route('GET', 'v1/handles/check', fns.merchant, secured);
    route('POST', 'v1/stores/{storeId}/handle', fns.merchant, secured);
    // Merchant improvement loop: twin, agent activity, notifications, one-click fixes
    for (const [m, p] of [
      ['GET', 'twin'], ['GET', 'metrics'], ['GET', 'notifications'], ['POST', 'notifications/read'],
      ['GET', 'improvements'], ['POST', 'improvements/preview'], ['POST', 'improvements/{improvementId}/apply'],
    ]) route(m, `v1/stores/{storeId}/${p}`, fns.merchant, secured);
    // Public shop lookups by handle
    route('GET', 'v1/shops/{handle}', fns.ingest);
    route('GET', 'v1/shops/{handle}/catalog', fns.agent);
    route('POST', 'v1/shops/{handle}/mcp', fns.agent);
    route('GET', 'v1/shops/{handle}/.well-known/agent.json', fns.agent);
    // One-click connectors: starts need a signed-in merchant; callbacks are called by Woo/Shopify and verified in code
    route('POST', 'v1/stores/{storeId}/connect/woocommerce/start', fns.merchant, secured);
    route('POST', 'v1/stores/{storeId}/connect/shopify/start', fns.merchant, secured);
    route('POST', 'v1/connectors/woocommerce/callback', fns.merchant);
    route('GET', 'v1/connectors/shopify/callback', fns.merchant);
    // Sandbox: test-money MCP connector, private by unguessable token
    route('POST', 'v1/stores/{storeId}/sandbox', fns.ingest);
    route('POST', 'v1/stores/{storeId}/ask', fns.ingest);
    route('GET', 'v1/sandbox/{token}/orders', fns.ingest);
    route('POST', 'v1/sandbox/{token}/mcp', fns.agent);

    // Per-store agent surface (public)
    const a = 'v1/agents/{storeId}';
    route('GET', `${a}/.well-known/agent.json`, fns.agent);
    route('GET', `${a}/catalog`, fns.agent);
    route('GET', `${a}/catalog/{sku}`, fns.agent);
    route('POST', `${a}/quote`, fns.agent);
    route('POST', `${a}/mcp`, fns.agent);
    route('GET', `${a}/orders/{orderId}`, fns.agent);
    route('POST', `${a}/orders`, fns.x402);
    route('POST', `${a}/checkout/fiat`, fns.fiat);
    for (const act of ['approval', 'initiate', 'authorize', 'cancel']) route('POST', `${a}/checkout/fiat/{orderId}/${act}`, fns.fiat);

    // Directory (public)
    route('POST', 'v1/mcp', fns.directory);
    route('GET', 'v1/directory/search', fns.directory);
    route('GET', 'v1/.well-known/agentmesh-public-key.pem', fns.directory);

    // WAF: per-IP rate limits (onboarding triggers outbound crawling, so it is the abuse target).
    const metric = (n: string) => ({ cloudWatchMetricsEnabled: true, metricName: n, sampledRequestsEnabled: true });
    const acl = new waf.CfnWebACL(this, 'Acl', {
      scope: 'REGIONAL', defaultAction: { allow: {} }, visibilityConfig: metric('agentmesh-acl'),
      rules: [
        { name: 'ingest-per-ip', priority: 0, action: { block: {} }, visibilityConfig: metric('ingest-per-ip'),
          statement: { rateBasedStatement: { limit: 20, aggregateKeyType: 'IP', evaluationWindowSec: 300,
            scopeDownStatement: { byteMatchStatement: { searchString: '/v1/stores/ingest', fieldToMatch: { uriPath: {} },
              positionalConstraint: 'ENDS_WITH', textTransformations: [{ priority: 0, type: 'NONE' }] } } } } },
        { name: 'ask-per-ip', priority: 2, action: { block: {} }, visibilityConfig: metric('ask-per-ip'),
          statement: { rateBasedStatement: { limit: 60, aggregateKeyType: 'IP', evaluationWindowSec: 300,
            scopeDownStatement: { byteMatchStatement: { searchString: '/ask', fieldToMatch: { uriPath: {} },
              positionalConstraint: 'ENDS_WITH', textTransformations: [{ priority: 0, type: 'NONE' }] } } } } },
        { name: 'all-per-ip', priority: 1, action: { block: {} }, visibilityConfig: metric('all-per-ip'),
          statement: { rateBasedStatement: { limit: 2000, aggregateKeyType: 'IP', evaluationWindowSec: 300 } } },
      ],
    });
    new waf.CfnWebACLAssociation(this, 'AclAssoc', {
      webAclArn: acl.attrArn,
      resourceArn: `arn:aws:apigateway:${this.region}::/restapis/${this.api.restApiId}/stages/${this.api.deploymentStage.stageName}`,
    }).node.addDependency(this.api.deploymentStage);

    new cdk.CfnOutput(this, 'ApiUrl', { value: this.api.url });
  }
}
