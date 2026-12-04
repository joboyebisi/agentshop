import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as budgets from 'aws-cdk-lib/aws-budgets';
import { Settings } from './shared';

interface Props extends cdk.StackProps { settings: Settings }

/** Monthly cost guardrail: emails at 50%, 80% (actual) and 100% (forecast) of the limit. Needs `-c alertEmail=...`. */
export class BudgetStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    const email = this.node.tryGetContext('alertEmail') as string | undefined;
    if (!email) {
      cdk.Annotations.of(this).addWarning('No -c alertEmail set: budget alarm skipped.');
      return;
    }
    const limit = Number(this.node.tryGetContext('monthlyBudgetUsd') ?? 50);
    const notify = (threshold: number, type: string) => ({
      notification: { notificationType: type, comparisonOperator: 'GREATER_THAN', threshold, thresholdType: 'PERCENTAGE' },
      subscribers: [{ subscriptionType: 'EMAIL', address: email }],
    });
    new budgets.CfnBudget(this, 'Monthly', {
      budget: { budgetName: 'agentmesh-monthly', budgetType: 'COST', timeUnit: 'MONTHLY', budgetLimit: { amount: limit, unit: 'USD' } },
      notificationsWithSubscribers: [notify(50, 'ACTUAL'), notify(80, 'ACTUAL'), notify(100, 'FORECASTED')],
    });
  }
}
