import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as sfn from 'aws-cdk-lib/aws-stepfunctions';
import * as tasks from 'aws-cdk-lib/aws-stepfunctions-tasks';
import { CoreDataStack } from './core-data-stack';
import { Settings, pyFunction, layerFor } from './shared';

interface Props extends cdk.StackProps { core: CoreDataStack; settings: Settings }

/**
 * IngestionStack: the zero-code "enter your URL" pipeline.
 *   ingest-api (public, detects platform <10s) -> Step Functions:
 *   Extract (Store API / Shopify / crawl + Bedrock) -> Provision (DDB + signed manifest) -> Embed (Titan -> OpenSearch)
 * plus one EventBridge schedule (every 6h) that dispatches a delta sync per live store.
 */
export class IngestionStack extends cdk.Stack {
  public readonly ingestApi: lambda.Function;
  public readonly workflow: sfn.StateMachine;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    const { core, settings } = props;
    const layer = layerFor(this);
    const base = { TABLE_NAME: core.table.tableName, ASSETS_BUCKET: core.assetsBucket.bucketName,
      SIGNING_KEY_ARN: core.signingKey.keyArn, PLATFORM_DOMAIN: settings.platformDomain };
    const fn = (name: string, dir: string, o: Partial<Parameters<typeof pyFunction>[2]> = {}) =>
      pyFunction(this, name, { dir, layer, env: base, ...o });

    const extractor = fn('ProductExtractor', 'ingestion/product-extractor', {
      timeout: cdk.Duration.minutes(15), memory: 1024, env: { ...base, EXTRACTION_MODEL_ID: settings.extractionModelId },
      description: 'Extract catalogue via WooCommerce/Shopify API or crawl + Bedrock structured extraction',
    });
    core.assetsBucket.grantReadWrite(extractor);
    core.table.grantReadWriteData(extractor);
    extractor.addToRolePolicy(new iam.PolicyStatement({ actions: ['secretsmanager:GetSecretValue'],
      resources: [`arn:aws:secretsmanager:${this.region}:${this.account}:secret:/agentmesh/stores/*`] }));
    extractor.addToRolePolicy(new iam.PolicyStatement({
      actions: ['bedrock:InvokeModel', 'bedrock:Converse'],
      resources: ['arn:aws:bedrock:*::foundation-model/anthropic.claude-3-5-haiku-*', 'arn:aws:bedrock:*::foundation-model/anthropic.claude-haiku-4-5-*',
        `arn:aws:bedrock:*:${this.account}:inference-profile/*anthropic.claude-3-5-haiku-*`,
        `arn:aws:bedrock:*:${this.account}:inference-profile/*anthropic.claude-haiku-4-5-*`],
    }));

    const textModel = new iam.PolicyStatement({
      actions: ['bedrock:InvokeModel', 'bedrock:Converse'],
      resources: ['arn:aws:bedrock:*::foundation-model/anthropic.claude-haiku-4-5-*', 'arn:aws:bedrock:*::foundation-model/anthropic.claude-3-5-haiku-*',
        `arn:aws:bedrock:*:${this.account}:inference-profile/*anthropic.claude-haiku-4-5-*`, `arn:aws:bedrock:*:${this.account}:inference-profile/*anthropic.claude-3-5-haiku-*`],
    });
    const modelEnv = { EXTRACTION_MODEL_ID: settings.extractionModelId };
    const provisioner = fn('StoreProvisioner', 'ingestion/store-provisioner', {
      timeout: cdk.Duration.minutes(5), memory: 1024, env: { ...base, ...modelEnv, SES_FROM_EMAIL: settings.sesFromEmail }, description: 'Write store + catalogue, sign manifest' });
    core.table.grantReadWriteData(provisioner);
    // Sync/import failure emails to store owners and admins
    provisioner.addToRolePolicy(new iam.PolicyStatement({ actions: ['ses:SendEmail'], resources: ['*'],
      conditions: { StringEquals: { 'ses:FromAddress': settings.sesFromEmail } } }));
    provisioner.addToRolePolicy(textModel);
    core.assetsBucket.grantRead(provisioner);
    provisioner.addToRolePolicy(new iam.PolicyStatement({ actions: ['kms:Sign', 'kms:Verify', 'kms:GetPublicKey'], resources: [core.signingKey.keyArn] }));

    const embedder = fn('EmbeddingGenerator', 'ingestion/embedding-generator', {
      timeout: cdk.Duration.minutes(15), memory: 1024,
      env: { ...base, OPENSEARCH_ENDPOINT: core.collection.attrCollectionEndpoint }, description: 'Titan v2 embeddings -> OpenSearch Serverless' });
    core.table.grantReadWriteData(embedder);
    core.assetsBucket.grantRead(embedder);
    embedder.addToRolePolicy(new iam.PolicyStatement({ actions: ['bedrock:InvokeModel'],
      resources: [`arn:aws:bedrock:${this.region}::foundation-model/amazon.titan-embed-text-v2:0`] }));
    embedder.addToRolePolicy(new iam.PolicyStatement({ actions: ['aoss:APIAccessAll'], resources: [core.collection.attrArn] }));
    core.grantCollectionAccess(this, 'agentmesh-ingest-data', [embedder.role!.roleArn], 'write');

    const fail = new tasks.LambdaInvoke(this, 'MarkFailed', {
      lambdaFunction: provisioner, payloadResponseOnly: true,
      payload: sfn.TaskInput.fromObject({ action: 'fail', storeId: sfn.JsonPath.stringAt('$.storeId'),
        deltaSync: sfn.JsonPath.objectAt('$.deltaSync'), error: sfn.JsonPath.objectAt('$.error') }),
    }).next(new sfn.Fail(this, 'IngestionFailed', { cause: 'Ingestion failed; store marked FAILED' }));

    const retry = { errors: ['Lambda.ServiceException', 'Lambda.TooManyRequestsException', 'Lambda.SdkClientException'], interval: cdk.Duration.seconds(2), maxAttempts: 3, backoffRate: 2 };
    const extract = new tasks.LambdaInvoke(this, 'ExtractCatalogue', { lambdaFunction: extractor, payloadResponseOnly: true })
      .addRetry(retry).addCatch(fail, { resultPath: '$.error' });
    const provision = new tasks.LambdaInvoke(this, 'ProvisionStore', { lambdaFunction: provisioner, payloadResponseOnly: true })
      .addRetry(retry).addCatch(fail, { resultPath: '$.error' });
    const embed = new tasks.LambdaInvoke(this, 'IndexForDiscovery', { lambdaFunction: embedder, payloadResponseOnly: true, resultPath: sfn.JsonPath.DISCARD })
      .addRetry(retry);
    // Indexing is best-effort: the store is already live and transactable if it fails.
    embed.addCatch(new sfn.Pass(this, 'IndexingSkipped'), { resultPath: '$.indexError' });

    const workflow = this.workflow = new sfn.StateMachine(this, 'IngestionWorkflow', {
      stateMachineName: 'AgentMesh-IngestionWorkflow',
      definitionBody: sfn.DefinitionBody.fromChainable(extract.next(provision).next(embed)),
      timeout: cdk.Duration.minutes(40), tracingEnabled: true,
    });

    this.ingestApi = fn('IngestApi', 'ingestion/ingest-api', {
      timeout: cdk.Duration.seconds(28), env: { ...base, ...modelEnv, STATE_MACHINE_ARN: workflow.stateMachineArn },
      description: 'POST /v1/stores/ingest, GET /v1/stores/{id}',
    });
    core.table.grantReadWriteData(this.ingestApi);
    workflow.grantStartExecution(this.ingestApi);
    this.ingestApi.addToRolePolicy(textModel);

    const sync = fn('DeltaSync', 'ingestion/delta-sync', {
      timeout: cdk.Duration.minutes(10), env: { ...base, STATE_MACHINE_ARN: workflow.stateMachineArn },
      description: 'Every 6h: start a delta sync for each live store' });
    core.table.grantReadData(sync);
    workflow.grantStartExecution(sync);
    const rankRefresh = fn('RankRefresh', 'ranking/rank-refresh', {
      timeout: cdk.Duration.minutes(10), memory: 1024, description: 'Daily: recompute authority (TrustRank over purchases) and agent-readiness' });
    core.table.grantReadWriteData(rankRefresh);
    // Publishes the relate trust-graph snapshot. Write-only and limited to the graph/ prefix.
    core.assetsBucket.grantPut(rankRefresh, 'graph/*');
    new events.Rule(this, 'RankSchedule', {
      schedule: events.Schedule.rate(cdk.Duration.days(1)), targets: [new targets.LambdaFunction(rankRefresh)],
      description: 'AgentMesh daily MeshRank refresh' });
    new events.Rule(this, 'SyncSchedule', {
      schedule: events.Schedule.rate(cdk.Duration.hours(6)), targets: [new targets.LambdaFunction(sync)],
      description: 'AgentMesh 6-hour catalogue sync (prices + stock)' });
  }
}
