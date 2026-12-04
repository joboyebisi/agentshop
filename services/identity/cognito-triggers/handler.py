"""Cognito triggers for AgentShop sign-in.

PreSignUp_ExternalProvider: link a Google sign-in to an existing email/password account with the same email, so one
  person has one identity and one set of store roles. Only when Google says the email is verified: linking on an
  unverified email would let anyone take over an account.
PreSignUp_*: auto-verify the email for Google users whose email Google has verified.
PostConfirmation_ConfirmSignUp: put every new user in the `merchants` group (platform admins are added by hand).
"""
import json
import logging
import os

import boto3

log = logging.getLogger()
log.setLevel(logging.INFO)
_cognito = None
MERCHANTS = "merchants"


def cognito():
    global _cognito
    _cognito = _cognito or boto3.client("cognito-idp")
    return _cognito


def _verified(attrs: dict) -> bool:
    return str(attrs.get("email_verified", "")).lower() == "true"


def _escape(v: str) -> str:
    return v.replace("\\", "\\\\").replace('"', '\\"')


def pre_signup(event: dict, c) -> dict:
    attrs = event["request"].get("userAttributes", {})
    email = str(attrs.get("email", "")).lower()
    if event["triggerSource"] != "PreSignUp_ExternalProvider":
        return event  # email/password sign-ups confirm with an emailed code as usual
    if not email or not _verified(attrs):
        log.info(json.dumps({"msg": "external_signup_unverified_email", "user": event["userName"]}))
        return event  # no linking and no auto-verification without a verified email
    event["response"]["autoVerifyEmail"] = True
    event["response"]["autoConfirmUser"] = True
    provider, _, provider_sub = event["userName"].partition("_")
    provider = {"google": "Google"}.get(provider.lower(), provider)
    users = c.list_users(UserPoolId=event["userPoolId"], Filter=f'email = "{_escape(email)}"', Limit=10).get("Users", [])
    native = [u for u in users if u.get("UserStatus") != "EXTERNAL_PROVIDER"]
    if native:
        c.admin_link_provider_for_user(
            UserPoolId=event["userPoolId"],
            DestinationUser={"ProviderName": "Cognito", "ProviderAttributeValue": native[0]["Username"]},
            SourceUser={"ProviderName": provider, "ProviderAttributeName": "Cognito_Subject", "ProviderAttributeValue": provider_sub})
        log.info(json.dumps({"msg": "linked_external_identity", "provider": provider, "into": native[0]["Username"]}))
    return event


def post_confirmation(event: dict, c) -> dict:
    if event["triggerSource"] == "PostConfirmation_ConfirmSignUp":
        try:
            c.admin_add_user_to_group(UserPoolId=event["userPoolId"], Username=event["userName"], GroupName=MERCHANTS)
        except Exception as e:  # noqa: BLE001 - never block sign-up on group assignment
            log.warning(json.dumps({"msg": "group_assign_failed", "error": str(e)[:200]}))
    return event


def lambda_handler(event, context, client=None):
    c = client or cognito()
    src = event.get("triggerSource", "")
    if src.startswith("PreSignUp_"):
        return pre_signup(event, c)
    if src.startswith("PostConfirmation_"):
        return post_confirmation(event, c)
    return event


_ = os
