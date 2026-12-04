import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as apigw from 'aws-cdk-lib/aws-apigateway';
import * as cw from 'aws-cdk-lib/aws-cloudwatch';
import * as cwActions from 'aws-cdk-lib/aws-cloudwatch-actions';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as sns from 'aws-cdk-lib/aws-sns';
import * as subs from 'aws-cdk-lib/aws-sns-subscriptions';

interface Props extends cdk.StackProps { stacks: cdk.Stack[]; api: apigw.RestApi; alertEmail: string }

/** Our own service functions (not CDK custom-resource helpers): they all use handler.lambda_handler. */
export function serviceFunctions(stacks: cdk.Stack[]): lambda.Function[] {
  return stacks.flatMap((s) => s.node.findAll()).filter((c): c is lambda.Function =>
    c instanceof lambda.Function && (c.node.defaultChild as lambda.CfnFunction).handler === 'handler.lambda_handler');
}

/**
 * ObservabilityStack: find and fix errors fast.
 * - Every service function's log group gets a metric filter for errors, tracebacks and timeouts (AgentShop/Errors LogErrors).
 * - Alarms (any logged error, Lambda errors, API 5xx) email the operator through SNS.
 * - A dashboard shows errors per function, API health and agent activity; a saved Logs Insights query lists recent errors.
 * API 500 responses carry an errorId; search the "AgentShop errors" query for it to land on the stack trace.
 */
export class ObservabilityStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    const fns = serviceFunctions(props.stacks);
    const topic = new sns.Topic(this, 'Alerts', { displayName: 'AgentShop alerts' });
    if (props.alertEmail) topic.addSubscription(new subs.EmailSubscription(props.alertEmail));
    const notifyOps = new cwActions.SnsAction(topic);

    const groups = fns.map((fn, i) => {
      const name = fn.node.id;
      const lg = logs.LogGroup.fromLogGroupName(this, `Logs${i}${name}`, `/aws/lambda/${fn.functionName}`);
      new logs.MetricFilter(this, `ErrFilter${i}${name}`, {
        logGroup: lg, metricNamespace: 'AgentShop/Errors', metricName: 'LogErrors', metricValue: '1', defaultValue: 0,
        filterPattern: logs.FilterPattern.anyTerm('ERROR', 'Traceback', 'Task timed out', 'Runtime.ImportModuleError'),
      });
      return { fn, name, lg };
    });

    const logErrors = new cw.Metric({ namespace: 'AgentShop/Errors', metricName: 'LogErrors', statistic: 'Sum', period: cdk.Duration.minutes(5) });
    new cw.Alarm(this, 'AnyLoggedError', {
      alarmName: 'agentshop-logged-errors', alarmDescription: 'A Lambda logged an error, traceback or timeout. Open the "AgentShop errors" Logs Insights query.',
      metric: logErrors, threshold: 1, evaluationPeriods: 1, comparisonOperator: cw.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      treatMissingData: cw.TreatMissingData.NOT_BREACHING,
    }).addAlarmAction(notifyOps);

    const api5xx = props.api.metricServerError({ period: cdk.Duration.minutes(5), statistic: 'Sum' });
    new cw.Alarm(this, 'Api5xx', {
      alarmName: 'agentshop-api-5xx', alarmDescription: 'The API returned 5 or more server errors in 5 minutes.',
      metric: api5xx, threshold: 5, evaluationPeriods: 1, treatMissingData: cw.TreatMissingData.NOT_BREACHING,
      comparisonOperator: cw.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
    }).addAlarmAction(notifyOps);

    new logs.QueryDefinition(this, 'ErrorsQuery', {
      queryDefinitionName: 'AgentShop errors',
      logGroups: groups.map((g) => g.lg),
      queryString: new logs.QueryString({
        fields: ['@timestamp', '@log', 'errorId', 'msg', 'path', '@message'],
        filterStatements: ['level = "ERROR" or @message like /Traceback|Task timed out|ImportModuleError/'],
        sort: '@timestamp desc', limit: 100,
      }),
    });

    const dash = new cw.Dashboard(this, 'Dashboard', { dashboardName: 'AgentShop' });
    dash.addWidgets(
      new cw.TextWidget({ markdown: '# AgentShop operations\nErrors link to the **AgentShop errors** query in Logs Insights. API 500s return an `errorId`: search for it there.', width: 24, height: 2 }),
      new cw.GraphWidget({ title: 'Logged errors (all functions)', left: [logErrors], width: 8 }),
      new cw.GraphWidget({ title: 'API requests and 5xx', left: [props.api.metricCount({ period: cdk.Duration.minutes(5) })], right: [api5xx], width: 8 }),
      new cw.GraphWidget({ title: 'API latency p90 (ms)', left: [props.api.metricLatency({ statistic: 'p90', period: cdk.Duration.minutes(5) })], width: 8 }),
      new cw.GraphWidget({ title: 'Lambda errors by function', width: 12, height: 8, stacked: true,
        left: groups.map((g) => g.fn.metricErrors({ label: g.name, period: cdk.Duration.minutes(5) })) }),
      new cw.GraphWidget({ title: 'Lambda duration p90 by function (ms)', width: 12, height: 8,
        left: groups.map((g) => g.fn.metricDuration({ label: g.name, statistic: 'p90', period: cdk.Duration.minutes(5) })) }),
      new cw.GraphWidget({ title: 'Agent activity by kind', width: 24,
        left: [new cw.MathExpression({ label: '', period: cdk.Duration.hours(1),
          expression: "SEARCH('{AgentShop,Kind} MetricName=\"AgentActivity\"', 'Sum', 3600)" })] }),
      new cw.LogQueryWidget({ title: 'Recent errors', width: 24, height: 8, logGroupNames: groups.map((g) => g.lg.logGroupName),
        queryLines: ['fields @timestamp, @log, errorId, msg, @message',
          'filter level = "ERROR" or @message like /Traceback|Task timed out|ImportModuleError/', 'sort @timestamp desc', 'limit 50'] }),
    );
  }
}
