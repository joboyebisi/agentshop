import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as sqs from 'aws-cdk-lib/aws-sqs';
import { CoreDataStack } from './core-data-stack';
import { Settings, pyFunction, layerFor } from './shared';

interface Props extends cdk.StackProps { core: CoreDataStack; settings: Settings }

/**
 * FulfilmentStack: OrderConfirmed -> WooCommerce/Shopify order (status processing / paid),
 * or an SES claim email with a 48h magic link when the merchant has not connected yet.
 * Failed pushes retry, then land in a DLQ with an alarm.
 */
export class FulfilmentStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    const { core, settings } = props;
    const layer = layerFor(this);
    const pusher = pyFunction(this, 'OrderPusher', { dir: 'fulfilment-bridge/order-pusher', layer,
      timeout: cdk.Duration.seconds(60),
      env: { TABLE_NAME: core.table.tableName, SES_FROM_EMAIL: settings.sesFromEmail, WEB_ORIGIN: settings.webOrigin },
      description: 'Push paid orders to the merchant platform or send a claim email' });
    core.table.grantReadWriteData(pusher);
    pusher.addToRolePolicy(new iam.PolicyStatement({ actions: ['secretsmanager:GetSecretValue'],
      resources: [`arn:aws:secretsmanager:${this.region}:${this.account}:secret:/agentmesh/stores/*`] }));
    pusher.addToRolePolicy(new iam.PolicyStatement({ actions: ['ses:SendEmail'], resources: ['*'],
      conditions: { StringEquals: { 'ses:FromAddress': settings.sesFromEmail } } }));

    const dlq = new sqs.Queue(this, 'OrderDlq', { retentionPeriod: cdk.Duration.days(14), enforceSSL: true });
    new events.Rule(this, 'OrderConfirmedRule', {
      eventBus: core.bus, ruleName: 'agentmesh-order-confirmed',
      eventPattern: { source: ['agentmesh.payments'], detailType: ['OrderConfirmed'] },
      targets: [new targets.LambdaFunction(pusher, { retryAttempts: 5, deadLetterQueue: dlq, maxEventAge: cdk.Duration.hours(6) })],
    });
    new cloudwatch.Alarm(this, 'DlqAlarm', {
      metric: dlq.metricApproximateNumberOfMessagesVisible(), threshold: 1, evaluationPeriods: 1,
      alarmDescription: 'Paid orders could not be delivered to a merchant platform' });
  }
}
