#!/usr/bin/env python3
"""One-time, per-account: create the AgentCore Payment Manager that backs fiat checkout (Rail B).

Creates the service role AgentCore assumes (trust + base permissions from the AWS docs, scoped to `<name>-*`) and a
Payment Manager with the AWS_IAM authorizer, which is required for the agent/backend role split. Prints the CDK flags.

Docs: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html
Default is a dry run; pass --apply to create resources. Idempotent: an existing manager with the same name is reused.
"""
import argparse
import json
import time

import boto3
from botocore.exceptions import ClientError

ROLE = "AgentMeshPaymentsResourceRetrievalRole"


def policies(account: str, region: str, name: str) -> tuple[dict, dict]:
    trust = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "bedrock-agentcore.amazonaws.com"}, "Action": "sts:AssumeRole",
        "Condition": {"StringEquals": {"aws:SourceAccount": account},
                      "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{region}:{account}:payment-manager/{name}-*"}}}]}
    wid = f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default"
    base = {"Version": "2012-10-17", "Statement": [
        {"Sid": "WorkloadIdentityManagement", "Effect": "Allow",
         "Action": ["bedrock-agentcore:CreateWorkloadIdentity", "bedrock-agentcore:DeleteWorkloadIdentity"],
         "Resource": [wid, f"{wid}/workload-identity/*"]},
        {"Sid": "WorkloadIdentityAccess", "Effect": "Allow", "Action": ["bedrock-agentcore:GetWorkloadAccessToken"],
         "Resource": [wid, f"{wid}/workload-identity/{name}-*"]},
        {"Sid": "PaymentTokens", "Effect": "Allow", "Action": ["bedrock-agentcore:GetResourcePaymentToken"],
         "Resource": [f"arn:aws:bedrock-agentcore:{region}:{account}:token-vault/*"]},
        {"Sid": "ManagedSecrets", "Effect": "Allow", "Action": ["secretsmanager:GetSecretValue"],
         "Resource": [f"arn:aws:secretsmanager:{region}:{account}:secret:bedrock-agentcore*"],
         "Condition": {"StringEquals": {"aws:ResourceAccount": account}}}]}
    return trust, base


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--region", default="eu-west-1")
    ap.add_argument("--name", default="agentmesh")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    account = boto3.client("sts").get_caller_identity()["Account"]
    trust, base = policies(account, a.region, a.name)
    if not a.apply:
        print(json.dumps({"trust": trust, "permissions": base}, indent=2))
        print(f"\nDry run. Re-run with --apply to create role {ROLE} and payment manager '{a.name}' in {a.region}.")
        return
    iam = boto3.client("iam")
    try:
        role_arn = iam.create_role(RoleName=ROLE, AssumeRolePolicyDocument=json.dumps(trust),
                                   Description="Assumed by AgentCore payments for AgentMesh")["Role"]["Arn"]
        time.sleep(10)  # IAM propagation
    except iam.exceptions.EntityAlreadyExistsException:
        role_arn = iam.get_role(RoleName=ROLE)["Role"]["Arn"]
        iam.update_assume_role_policy(RoleName=ROLE, PolicyDocument=json.dumps(trust))
    iam.put_role_policy(RoleName=ROLE, PolicyName="AgentCorePaymentsBase", PolicyDocument=json.dumps(base))
    time.sleep(8)
    ctl = boto3.client("bedrock-agentcore-control", region_name=a.region)
    existing = [m for m in ctl.list_payment_managers().get("paymentManagers", []) if m.get("name") == a.name]
    if existing:
        pm = existing[0]
    else:
        try:
            pm = ctl.create_payment_manager(name=a.name, description="AgentMesh fiat checkout", authorizerType="AWS_IAM", roleArn=role_arn,
                                            clientToken=f"agentmesh-payment-manager-{account}-{a.region}".ljust(33, "0"))
        except ClientError as e:
            raise SystemExit(f"CreatePaymentManager failed: {e}")
    print(json.dumps({"paymentManagerArn": pm["paymentManagerArn"], "paymentManagerId": pm["paymentManagerId"], "status": pm.get("status")}))


if __name__ == "__main__":
    main()
