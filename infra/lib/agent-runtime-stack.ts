import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import { CoreDataStack } from './core-data-stack';
import { Settings, pyFunction, layerFor } from './shared';

interface Props extends cdk.StackProps { core: CoreDataStack; settings: Settings }

/**
 * AgentRuntimeStack: the agent-facing surface of every store and the platform directory.
 *   agent-api      per-store: signed manifest, catalogue, quotes (seller policy), per-store MCP server
 *   directory-api  platform: Directory MCP server, semantic search, public signing key
 * Both speak MCP over HTTPS (Streamable HTTP), so Claude, Cursor, ChatGPT connectors and Strands'
 * MCPClient can connect directly. Registering the Directory with AgentCore Gateway is an optional
 * deploy-time step (see docs/DEPLOYMENT.md).
 */
export class AgentRuntimeStack extends cdk.Stack {
  public readonly agentApi: lambda.Function;
  public readonly directoryApi: lambda.Function;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    const { core } = props;
    const layer = layerFor(this);
    const env = { TABLE_NAME: core.table.tableName, SIGNING_KEY_ARN: core.signingKey.keyArn };
    const kms = new iam.PolicyStatement({ actions: ['kms:Sign', 'kms:Verify', 'kms:GetPublicKey'], resources: [core.signingKey.keyArn] });

    this.agentApi = pyFunction(this, 'AgentApi', { dir: 'trust-verifier/agent-manifest', layer, env,
      description: 'Per-store manifest, catalogue, quotes and MCP' });
    core.table.grantReadWriteData(this.agentApi);
    this.agentApi.addToRolePolicy(kms);

    this.directoryApi = pyFunction(this, 'DirectoryApi', { dir: 'trust-verifier/directory-api', layer, memory: 1024,
      env: { ...env, OPENSEARCH_ENDPOINT: core.collection.attrCollectionEndpoint, ASSETS_BUCKET: core.assetsBucket.bucketName },
      description: 'Directory MCP + semantic search + trust-graph tools' });
    core.table.grantReadWriteData(this.directoryApi);
    // Reads the daily relate trust-graph snapshot (read-only, graph/ prefix only).
    core.assetsBucket.grantRead(this.directoryApi, 'graph/*');
    this.directoryApi.addToRolePolicy(kms);
    this.directoryApi.addToRolePolicy(new iam.PolicyStatement({ actions: ['bedrock:InvokeModel'],
      resources: [`arn:aws:bedrock:${this.region}::foundation-model/amazon.titan-embed-text-v2:0`] }));
    this.directoryApi.addToRolePolicy(new iam.PolicyStatement({ actions: ['aoss:APIAccessAll'], resources: [core.collection.attrArn] }));
    core.grantCollectionAccess(this, 'agentmesh-directory-data', [this.directoryApi.role!.roleArn], 'read');
  }
}
