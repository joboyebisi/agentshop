import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as events from 'aws-cdk-lib/aws-events';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as path from 'path';
import { REPO_ROOT } from './shared';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as oss from 'aws-cdk-lib/aws-opensearchserverless';
import * as s3 from 'aws-cdk-lib/aws-s3';

const COLLECTION = 'agentmesh-products';

/**
 * CoreDataStack: identity, the single DynamoDB table, the signing key, assets bucket,
 * vector collection, order event bus and the shared Lambda layer.
 */
export class CoreDataStack extends cdk.Stack {
  public readonly userPool: cognito.UserPool;
  public readonly userPoolClient: cognito.UserPoolClient;
  public readonly table: dynamodb.Table;
  public readonly signingKey: kms.Key;
  public readonly assetsBucket: s3.Bucket;
  public readonly collection: oss.CfnCollection;
  public readonly bus: events.EventBus;
  public readonly authDomainPrefix: string;

  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    this.userPool = new cognito.UserPool(this, 'MerchantUserPool', {
      userPoolName: 'agentmesh-merchants',
      selfSignUpEnabled: true,
      signInAliases: { email: true },
      autoVerify: { email: true },
      passwordPolicy: { minLength: 12, requireUppercase: true, requireLowercase: true, requireDigits: true, requireSymbols: false },
      accountRecovery: cognito.AccountRecovery.EMAIL_ONLY,
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });
    // ---- Identity: email/password + Google, RBAC groups, account linking ----
    const ctx = (k: string, d = '') => String(this.node.tryGetContext(k) ?? d);
    const webOrigin = ctx('webOrigin', 'http://localhost:3000').replace(/\/$/, '');
    // Other addresses the site is served on (e.g. the CloudFront default name, www), comma-separated.
    const origins = [...new Set([webOrigin, ...ctx('extraWebOrigins').split(',').map((o) => o.trim().replace(/\/$/, '')).filter(Boolean)])];
    const googleClientId = ctx('googleClientId');
    this.authDomainPrefix = ctx('authDomainPrefix', 'agentshop-auth');
    this.userPool.addDomain('AuthDomain', { cognitoDomain: { domainPrefix: this.authDomainPrefix } });

    const providers = [cognito.UserPoolClientIdentityProvider.COGNITO];
    let google: cognito.UserPoolIdentityProviderGoogle | undefined;
    if (googleClientId) {
      google = new cognito.UserPoolIdentityProviderGoogle(this, 'Google', {
        userPool: this.userPool, clientId: googleClientId,
        clientSecretValue: cdk.SecretValue.secretsManager('/agentshop/google-oauth', { jsonField: 'client_secret' }),
        scopes: ['openid', 'email', 'profile'],
        attributeMapping: {
          email: cognito.ProviderAttribute.GOOGLE_EMAIL, givenName: cognito.ProviderAttribute.GOOGLE_GIVEN_NAME,
          familyName: cognito.ProviderAttribute.GOOGLE_FAMILY_NAME, profilePicture: cognito.ProviderAttribute.GOOGLE_PICTURE,
          custom: { email_verified: cognito.ProviderAttribute.other('email_verified') },
        },
      });
      providers.push(cognito.UserPoolClientIdentityProvider.GOOGLE);
    }
    this.userPoolClient = this.userPool.addClient('WebClient', {
      userPoolClientName: 'agentmesh-web',
      generateSecret: false,
      authFlows: { userSrp: true },
      preventUserExistenceErrors: true,
      supportedIdentityProviders: providers,
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL, cognito.OAuthScope.PROFILE],
        callbackUrls: [...origins.map((o) => `${o}/auth/callback/`), 'http://localhost:3000/auth/callback/'],
        logoutUrls: [...origins.map((o) => `${o}/`), 'http://localhost:3000/'],
      },
      idTokenValidity: cdk.Duration.hours(1), accessTokenValidity: cdk.Duration.hours(1), refreshTokenValidity: cdk.Duration.days(30),
    });
    if (google) this.userPoolClient.node.addDependency(google);

    for (const [name, desc, precedence] of [['platform-admins', 'AgentShop staff: may act on any store', 1], ['merchants', 'Every signed-up merchant', 10]] as const) {
      new cognito.CfnUserPoolGroup(this, `Group-${name}`, { userPoolId: this.userPool.userPoolId, groupName: name, description: desc, precedence });
    }

    const triggers = new lambda.Function(this, 'AuthTriggers', {
      runtime: lambda.Runtime.PYTHON_3_12, architecture: lambda.Architecture.ARM_64, handler: 'handler.lambda_handler',
      code: lambda.Code.fromAsset(path.join(REPO_ROOT, 'services', 'identity', 'cognito-triggers')), timeout: cdk.Duration.seconds(5),
      description: 'Link Google sign-ins to existing email accounts; add new users to the merchants group',
    });
    // Wildcard pool ARN avoids a circular dependency between the pool and its own trigger.
    triggers.addToRolePolicy(new iam.PolicyStatement({
      actions: ['cognito-idp:ListUsers', 'cognito-idp:AdminLinkProviderForUser', 'cognito-idp:AdminAddUserToGroup'],
      resources: [`arn:aws:cognito-idp:${this.region}:${this.account}:userpool/*`],
    }));
    this.userPool.addTrigger(cognito.UserPoolOperation.PRE_SIGN_UP, triggers);
    this.userPool.addTrigger(cognito.UserPoolOperation.POST_CONFIRMATION, triggers);

    this.signingKey = new kms.Key(this, 'SigningKey', {
      alias: 'agentmesh-signing-key',
      description: 'ECDSA P-256 key signing agent.json manifests and quote tokens',
      keySpec: kms.KeySpec.ECC_NIST_P256,
      keyUsage: kms.KeyUsage.SIGN_VERIFY,
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });

    this.table = new dynamodb.Table(this, 'Table', {
      tableName: 'AgentMeshTable',
      partitionKey: { name: 'PK', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'SK', type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecovery: true,
      timeToLiveAttribute: 'ttl',
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });
    const gsi = (name: string, pk: string, sk?: string) =>
      this.table.addGlobalSecondaryIndex({
        indexName: name,
        partitionKey: { name: pk, type: dynamodb.AttributeType.STRING },
        ...(sk ? { sortKey: { name: sk, type: dynamodb.AttributeType.STRING } } : {}),
        projectionType: dynamodb.ProjectionType.ALL,
      });
    gsi('GSI1-BuyerOrders', 'GSI1PK', 'GSI1SK');
    gsi('GSI2-SlugLookup', 'GSI2PK');
    gsi('GSI3-AllStores', 'GSI3PK', 'GSI3SK');
    gsi('GSI4-PendingOrders', 'GSI4PK', 'GSI4SK'); // sparse: only abandoned-checkout candidates

    this.assetsBucket = new s3.Bucket(this, 'Assets', {
      encryption: s3.BucketEncryption.S3_MANAGED,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      lifecycleRules: [{ prefix: 'stores/', expiration: cdk.Duration.days(7), id: 'expire-staged-extracts' }],
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });

    const enc = new oss.CfnSecurityPolicy(this, 'OssEncryption', {
      name: `${COLLECTION}-enc`, type: 'encryption',
      policy: JSON.stringify({ Rules: [{ ResourceType: 'collection', Resource: [`collection/${COLLECTION}`] }], AWSOwnedKey: true }),
    });
    const net = new oss.CfnSecurityPolicy(this, 'OssNetwork', {
      name: `${COLLECTION}-net`, type: 'network',
      // Data-plane access is still gated by SigV4 + the data access policies below.
      policy: JSON.stringify([{ Rules: [{ ResourceType: 'collection', Resource: [`collection/${COLLECTION}`] }], AllowFromPublic: true }]),
    });
    this.collection = new oss.CfnCollection(this, 'Products', {
      name: COLLECTION, type: 'VECTORSEARCH', description: 'Semantic product index across all AgentMesh stores',
    });
    this.collection.addDependency(enc);
    this.collection.addDependency(net);

    this.bus = new events.EventBus(this, 'OrdersBus', { eventBusName: 'agentmesh-orders' });

    new cdk.CfnOutput(this, 'UserPoolId', { value: this.userPool.userPoolId });
    new cdk.CfnOutput(this, 'UserPoolClientId', { value: this.userPoolClient.userPoolClientId });
    new cdk.CfnOutput(this, 'AuthDomain', { value: `${this.authDomainPrefix}.auth.${this.region}.amazoncognito.com` });
    new cdk.CfnOutput(this, 'GoogleRedirectUri', { value: `https://${this.authDomainPrefix}.auth.${this.region}.amazoncognito.com/oauth2/idpresponse` });
    new cdk.CfnOutput(this, 'SigningKeyArn', { value: this.signingKey.keyArn });
  }

  /**
   * Grant specific Lambda roles data-plane access to the vector collection (least privilege).
   * 'read' = query only (directory search). 'write' = create the index and write/delete documents (ingestion).
   * Principals must be explicit role ARNs; wildcards are rejected. The role also needs an identity
   * policy with aoss:APIAccessAll on the collection ARN (both layers must allow).
   */
  public grantCollectionAccess(scope: Construct, id: string, principals: string[], access: 'read' | 'write' = 'read'): void {
    if (!principals.length) throw new Error('grantCollectionAccess: at least one principal is required');
    for (const p of principals) {
      if (p.includes('*')) throw new Error('grantCollectionAccess: wildcard principals are not allowed');
    }
    const name = id.toLowerCase().replace(/[^a-z0-9-]/g, '-').slice(0, 32);
    const permission = access === 'write'
      ? ['aoss:CreateIndex', 'aoss:DescribeIndex', 'aoss:ReadDocument', 'aoss:WriteDocument']
      : ['aoss:DescribeIndex', 'aoss:ReadDocument'];
    const policy = new oss.CfnAccessPolicy(scope, id, {
      name, type: 'data',
      policy: JSON.stringify([{
        Rules: [{ ResourceType: 'index', Resource: [`index/${COLLECTION}/*`], Permission: permission }],
        Principal: principals,
      }]),
    });
    // Create the collection first so the policy never references a collection that does not exist yet.
    policy.addDependency(this.collection);
  }
}
