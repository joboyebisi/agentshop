#!/usr/bin/env node
import 'source-map-support/register';
import * as cdk from 'aws-cdk-lib';
import { AgentRuntimeStack } from '../lib/agent-runtime-stack';
import { ApiStack } from '../lib/api-stack';
import { BudgetStack } from '../lib/budget-stack';
import { CoreDataStack } from '../lib/core-data-stack';
import { FulfilmentStack } from '../lib/fulfilment-stack';
import { IngestionStack } from '../lib/ingestion-stack';
import { ObservabilityStack } from '../lib/observability-stack';
import { PaymentsStack } from '../lib/payments-stack';
import { loadSettings } from '../lib/shared';
import { TrustStack } from '../lib/trust-stack';
import { WebStack } from '../lib/web-stack';

const app = new cdk.App();
const settings = loadSettings(app);
// Region comes from -c region=... (or AGENTMESH_REGION), never from the CLI profile, so a profile's default cannot redirect a deploy.
const region = String(app.node.tryGetContext('region') ?? process.env.AGENTMESH_REGION ?? 'eu-west-1');
const env = { account: process.env.CDK_DEFAULT_ACCOUNT, region };

const core = new CoreDataStack(app, 'AgentMesh-CoreData', { env });
const ingestion = new IngestionStack(app, 'AgentMesh-Ingestion', { env, core, settings });
const runtime = new AgentRuntimeStack(app, 'AgentMesh-AgentRuntime', { env, core, settings });
const trust = new TrustStack(app, 'AgentMesh-Trust', { env, core, settings, workflow: ingestion.workflow });
const payments = new PaymentsStack(app, 'AgentMesh-Payments', { env, core, settings });
new BudgetStack(app, 'AgentMesh-Budget', { env, settings });
const fulfilment = new FulfilmentStack(app, 'AgentMesh-Fulfilment', { env, core, settings });
const api = new ApiStack(app, 'AgentMesh-Api', {
  env, core, settings,
  fns: { ingest: ingestion.ingestApi, agent: runtime.agentApi, directory: runtime.directoryApi, merchant: trust.merchantApi,
    x402: payments.x402Handler, fiat: payments.fiatHandler },
});
new ObservabilityStack(app, 'AgentMesh-Observability', {
  env, api: api.api, stacks: [ingestion, runtime, trust, payments, fulfilment],
  alertEmail: String(app.node.tryGetContext('alertEmail') ?? settings.sesFromEmail),
});
if (app.node.tryGetContext('deployWeb') === 'true') new WebStack(app, 'AgentMesh-Web', { env, core, api });
