import * as cdk from 'aws-cdk-lib';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import { Construct } from 'constructs';
import * as fs from 'fs';
import * as path from 'path';

export const REPO_ROOT = path.join(__dirname, '..', '..');

/** Deployment settings, read from `cdk.json` context or `-c key=value`. */
export interface Settings {
  webOrigin: string;
  sesFromEmail: string;
  x402Network: string;
  x402FacilitatorUrl: string;
  escrowWallet: string;
  platformDomain: string;
  paymentManagerArn: string;
  paymentManagerId: string;
  extractionModelId: string;
}

export function loadSettings(app: cdk.App): Settings {
  const get = (k: string, d: string): string => String(app.node.tryGetContext(k) ?? d);
  return {
    webOrigin: get('webOrigin', 'http://localhost:3000'),
    sesFromEmail: get('sesFromEmail', 'noreply@example.com'),
    x402Network: get('x402Network', 'eip155:84532'), // Base Sepolia (testnet). Use eip155:8453 for mainnet.
    x402FacilitatorUrl: get('x402FacilitatorUrl', 'https://x402.org/facilitator'),
    escrowWallet: get('escrowWallet', ''),
    platformDomain: get('platformDomain', ''),
    paymentManagerArn: get('paymentManagerArn', ''),
    paymentManagerId: get('paymentManagerId', ''),
    extractionModelId: get('extractionModelId', 'us.anthropic.claude-3-5-haiku-20241022-v1:0'),
  };
}

export function layerFor(scope: Construct): lambda.LayerVersion {
  return new lambda.LayerVersion(scope, 'CommonLayer', {
    code: lambda.Code.fromAsset(layerDir()), compatibleRuntimes: [lambda.Runtime.PYTHON_3_12],
    compatibleArchitectures: [lambda.Architecture.ARM_64, lambda.Architecture.X86_64],
    description: 'agentmesh_common + current boto3 (AgentCore payments APIs)',
  });
}

export function layerDir(): string {
  const dir = path.join(REPO_ROOT, 'build', 'layer');
  if (!fs.existsSync(path.join(dir, 'python', 'agentmesh_common'))) {
    throw new Error('Lambda layer not built. Run:  python scripts/build_layer.py');
  }
  return dir;
}

export interface FnOptions {
  /** Directory under services/, e.g. "ingestion/ingest-api". */
  dir: string;
  layer: lambda.ILayerVersion;
  env?: Record<string, string>;
  timeout?: cdk.Duration;
  memory?: number;
  description?: string;
}

export function pyFunction(scope: Construct, id: string, o: FnOptions): lambda.Function {
  return new lambda.Function(scope, id, {
    runtime: lambda.Runtime.PYTHON_3_12,
    architecture: lambda.Architecture.ARM_64,
    handler: 'handler.lambda_handler',
    code: lambda.Code.fromAsset(path.join(REPO_ROOT, 'services', o.dir)),
    layers: [o.layer],
    timeout: o.timeout ?? cdk.Duration.seconds(29),
    memorySize: o.memory ?? 512,
    environment: {
      LOG_LEVEL: 'INFO',
      // Every function that can build or re-sign a manifest must agree on the payee and network.
      X402_NETWORK: String(scope.node.tryGetContext('x402Network') ?? 'eip155:84532'),
      PLATFORM_ESCROW_WALLET: String(scope.node.tryGetContext('escrowWallet') ?? ''),
      ...(o.env ?? {}),
    },
    description: o.description,
    logRetention: logs.RetentionDays.ONE_MONTH,
    tracing: lambda.Tracing.ACTIVE,
  });
}
