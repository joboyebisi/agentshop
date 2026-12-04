#!/usr/bin/env python3
"""Copy the Google OAuth client (id + secret) from an existing Cognito Google provider into Secrets Manager
for AgentShop, without ever printing the secret.

    python scripts/copy_google_oauth.py --profile wanderwrap \
        --source-region eu-west-2 --source-pool eu-west-2_RcH8Tqp6S --target-region eu-west-1
"""
import argparse
import json

import boto3

SECRET = "/agentshop/google-oauth"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--source-region", required=True)
    ap.add_argument("--source-pool", required=True)
    ap.add_argument("--target-region", required=True)
    a = ap.parse_args()
    s = boto3.Session(profile_name=a.profile)
    det = s.client("cognito-idp", region_name=a.source_region).describe_identity_provider(
        UserPoolId=a.source_pool, ProviderName="Google")["IdentityProvider"]["ProviderDetails"]
    value = json.dumps({"client_id": det["client_id"], "client_secret": det["client_secret"]})
    sm = s.client("secretsmanager", region_name=a.target_region)
    try:
        sm.create_secret(Name=SECRET, SecretString=value, Description="Google OAuth client used by AgentShop sign-in (Cognito)")
        print(f"created {SECRET} in {a.target_region}")
    except sm.exceptions.ResourceExistsException:
        sm.put_secret_value(SecretId=SECRET, SecretString=value)
        print(f"updated {SECRET} in {a.target_region}")
    print("client_id:", det["client_id"])  # the id is public; the secret is never printed


if __name__ == "__main__":
    main()
