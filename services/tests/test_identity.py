import json

import pytest

from agentmesh_common import identity
from agentmesh_common.api import ApiError
from conftest import FakeEvents, load_handler, make_store

merchant = load_handler("trust-verifier/oauth-handlers")
triggers = load_handler("identity/cognito-triggers")


def ev(method, resource, body=None, path=None, sub="u-owner", email="owner@shop.com", groups=None, qs=None):
    claims = {"sub": sub, "email": email, "email_verified": "true"}
    if groups:
        claims["cognito:groups"] = groups
    return {"httpMethod": method, "resource": resource, "pathParameters": path or {}, "queryStringParameters": qs,
            "body": json.dumps(body) if body is not None else None, "headers": {},
            "requestContext": {"domainName": "x.execute-api.eu-west-1.amazonaws.com", "stage": "prod",
                               **({"authorizer": {"claims": claims}} if sub else {})}}


class Ses:
    def __init__(self):
        self.sent = []

    def send_email(self, **kw):
        self.sent.append(kw)


@pytest.fixture
def m(repo, signer):
    store = make_store(repo, trustTier="TIER_2_DOMAIN_VERIFIED", ownerSub="u-owner", domain="shop.example.com")
    identity.put_member(repo, store, "u-owner", "owner@shop.com", "owner", "u-owner")
    merchant._state.clear()
    merchant._state.update(repo=repo, signer=signer, events=FakeEvents(), ses=Ses(), secrets=None, fetch=None, sfn=None, control=None, pay=None)
    return merchant._state


P = {"storeId": "st_test1"}


def call(method, res, body=None, path=None, **kw):
    r = merchant.lambda_handler(ev(method, res, body, path={**P, **(path or {})}, **kw), None)
    return r["statusCode"], json.loads(r["body"]) if r["body"] else None


# ---------- roles ----------
def test_role_matrix(m, repo):
    store = repo.get_store("st_test1")
    identity.put_member(repo, store, "u-admin", "a@shop.com", "admin", "u-owner")
    identity.put_member(repo, store, "u-staff", "s@shop.com", "staff", "u-owner")
    for sub, can_view, can_edit, can_invite in [("u-owner", 200, 200, 201), ("u-admin", 200, 200, 403), ("u-staff", 200, 403, 403), ("u-out", 403, 403, 403)]:
        assert call("GET", "/v1/stores/{storeId}/settings", sub=sub)[0] == can_view, sub
        assert call("PUT", "/v1/stores/{storeId}/settings", {"maxDiscountPercent": 5}, sub=sub)[0] == can_edit, sub
        assert call("POST", "/v1/stores/{storeId}/members/invite", {"email": "x@y.com", "role": "staff"}, sub=sub)[0] == can_invite, sub
    assert call("GET", "/v1/stores/{storeId}/orders", sub="u-staff")[0] == 200
    assert call("POST", "/v1/stores/{storeId}/orders/{orderId}/refund", {}, path={"orderId": "o1"}, sub="u-staff")[0] == 403
    assert call("GET", "/v1/stores/{storeId}/settings", sub="u-staff")[1]["role"] == "staff"


def test_platform_admin_group_can_act_and_unsigned_requests_are_rejected(m):
    assert call("PUT", "/v1/stores/{storeId}/settings", {"maxDiscountPercent": 7}, sub="support-1", groups="platform-admins")[0] == 200
    assert call("PUT", "/v1/stores/{storeId}/settings", {"maxDiscountPercent": 7}, sub="support-1", groups="merchants")[0] == 403
    assert call("GET", "/v1/me", sub=None)[0] == 401


def test_me_lists_stores_and_roles(m):
    s, body = call("GET", "/v1/me")
    assert s == 200 and body["email"] == "owner@shop.com" and body["stores"][0]["role"] == "owner" and body["platformAdmin"] is False


# ---------- invites ----------
def test_invite_accept_requires_matching_verified_email(m, repo):
    s, body = call("POST", "/v1/stores/{storeId}/members/invite", {"email": "New@Shop.com", "role": "admin"})
    assert s == 201 and body["emailed"] is True and "/invite/?token=inv_" in body["inviteUrl"]
    token = body["inviteUrl"].split("token=")[1]
    assert call("POST", "/v1/invites/{token}/accept", path={"token": token}, sub="u-new", email="other@x.com")[0] == 403
    s, body = call("POST", "/v1/invites/{token}/accept", path={"token": token}, sub="u-new", email="new@shop.com")
    assert s == 200 and body["role"] == "admin"
    assert call("POST", "/v1/invites/{token}/accept", path={"token": token}, sub="u-new", email="new@shop.com")[0] == 404  # single use
    assert {x["sub"]: x["role"] for x in identity.list_members(repo, "st_test1")} == {"u-owner": "owner", "u-new": "admin"}


def test_owner_cannot_be_invited_and_last_owner_is_protected(m, repo):
    assert call("POST", "/v1/stores/{storeId}/members/invite", {"email": "x@y.com", "role": "owner"})[0] == 400
    assert call("DELETE", "/v1/stores/{storeId}/members/{sub}", path={"sub": "u-owner"})[0] == 409
    assert call("PUT", "/v1/stores/{storeId}/members/{sub}", {"role": "staff"}, path={"sub": "u-owner"})[0] == 409
    identity.put_member(repo, repo.get_store("st_test1"), "u-2", "b@shop.com", "staff", "u-owner")
    assert call("PUT", "/v1/stores/{storeId}/members/{sub}", {"role": "owner"}, path={"sub": "u-2"})[0] == 200
    assert call("PUT", "/v1/stores/{storeId}/members/{sub}", {"role": "staff"}, path={"sub": "u-owner"})[0] == 200  # now allowed
    assert call("GET", "/v1/stores/{storeId}/members", sub="u-owner")[0] == 200


# ---------- handles ----------
def test_handle_rules_reserved_and_atomic_uniqueness(m, repo):
    for bad in ("ab", "-shop", "shop-", "my--shop", "Shop!", "a" * 31):
        with pytest.raises(ApiError):
            identity.normalize_handle(bad)
    for reserved in ("admin", "agentshop", "api", "www"):
        with pytest.raises(ApiError) as e:
            identity.normalize_handle(reserved)
        assert e.value.code == "handle_reserved"
    s, body = call("POST", "/v1/stores/{storeId}/handle", {})
    assert body["suggestions"][0] == "shop-shop"  # "shop" itself is reserved
    assert call("POST", "/v1/stores/{storeId}/handle", {"handle": "Mawu-Africa"})[1]["handle"] == "mawu-africa"
    make_store(repo, "st_two", trustTier="TIER_2_DOMAIN_VERIFIED", ownerSub="u-two")
    identity.put_member(repo, repo.get_store("st_two"), "u-two", "t@two.com", "owner", "u-two")
    s, body = call("POST", "/v1/stores/{storeId}/handle", {"handle": "mawu-africa"}, path={"storeId": "st_two"}, sub="u-two")
    assert s == 409 and body["error"] == "handle_taken"
    assert call("GET", "/v1/handles/check", qs={"handle": "mawu-africa"})[1]["available"] is False


def test_reserved_names_are_kept_for_the_platform(m, repo):
    for name in ("shopagent", "shopagent-store", "agentshop", "agentmesh", "agentshop-store", "official-shop", "support", "shopify", "openai", "checkout", "mcp", "null"):
        assert identity.is_reserved(name), name
    assert not identity.is_reserved("mawu-africa")
    assert call("POST", "/v1/stores/{storeId}/handle", {"handle": "agentshop"})[1]["error"] == "handle_reserved"
    s, body = call("POST", "/v1/stores/{storeId}/handle", {"handle": "agentshop"}, sub="staff-1", groups="platform-admins")
    assert s == 200 and body["handle"] == "agentshop"


def test_renaming_releases_the_old_handle_and_syncs_my_stores(m, repo):
    call("POST", "/v1/stores/{storeId}/handle", {"handle": "first-name"})
    call("POST", "/v1/stores/{storeId}/handle", {"handle": "second-name"})
    assert identity.handle_owner(repo, "first-name") is None and identity.handle_owner(repo, "second-name") == "st_test1"
    assert identity.my_stores(repo, "u-owner")[0]["handle"] == "second-name"


def test_shop_is_reachable_by_handle_for_people_and_agents(m, repo, signer, monkeypatch):
    from agentmesh_common.signing import verify_document
    ingest = load_handler("ingestion/ingest-api")
    agent = load_handler("trust-verifier/agent-manifest")
    monkeypatch.setattr(ingest, "_repo", repo)
    monkeypatch.setattr(agent, "_repo", repo)
    monkeypatch.setattr(agent, "_signer", signer)
    call("POST", "/v1/stores/{storeId}/handle", {"handle": "mawu"})
    r = ingest.lambda_handler({"httpMethod": "GET", "resource": "/v1/shops/{handle}", "pathParameters": {"handle": "MAWU"}, "headers": {}}, None)
    assert r["statusCode"] == 200 and json.loads(r["body"])["storeId"] == "st_test1" and json.loads(r["body"])["handle"] == "mawu"
    missing = ingest.lambda_handler({"httpMethod": "GET", "resource": "/v1/shops/{handle}", "pathParameters": {"handle": "nobody"}, "headers": {}}, None)
    assert missing["statusCode"] == 404
    rpc = {"httpMethod": "POST", "resource": "/v1/shops/{handle}/mcp", "pathParameters": {"handle": "mawu"}, "headers": {},
           "body": json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})}
    tools = json.loads(agent.lambda_handler(rpc, None)["body"])["result"]["tools"]
    assert {t["name"] for t in tools} >= {"search_catalog", "negotiate_quote"}
    man = json.loads(agent.lambda_handler({"httpMethod": "GET", "resource": "/v1/shops/{handle}/.well-known/agent.json",
                                           "pathParameters": {"handle": "mawu"}, "headers": {}}, None)["body"])
    assert man["handle"] == "mawu" and man["shopMcpEndpoint"].endswith("/v1/shops/mawu/mcp") and verify_document(man, signer.public_key_pem())


def test_handle_needs_verified_store_and_owner_role(m, repo):
    identity.put_member(repo, repo.get_store("st_test1"), "u-admin", "a@shop.com", "admin", "u-owner")
    assert call("POST", "/v1/stores/{storeId}/handle", {"handle": "nice-name"}, sub="u-admin")[0] == 403
    repo.update_store("st_test1", trustTier="TIER_1_UNCLAIMED")
    assert call("POST", "/v1/stores/{storeId}/handle", {"handle": "nice-name"})[1]["error"] == "verify_first"


# ---------- Cognito triggers ----------
class FakeCognito:
    def __init__(self, users=None):
        self.users, self.links, self.groups = users or [], [], []

    def list_users(self, UserPoolId, Filter, Limit):
        email = Filter.split('"')[1]
        return {"Users": [u for u in self.users if u["email"] == email]}

    def admin_link_provider_for_user(self, **kw):
        self.links.append(kw)

    def admin_add_user_to_group(self, **kw):
        self.groups.append(kw)


def signup(source, user, **attrs):
    return {"triggerSource": source, "userPoolId": "pool", "userName": user, "request": {"userAttributes": attrs}, "response": {}}


def test_google_signin_links_to_existing_email_account_only_when_verified():
    c = FakeCognito([{"Username": "native-1", "email": "a@b.com", "UserStatus": "CONFIRMED"}])
    out = triggers.lambda_handler(signup("PreSignUp_ExternalProvider", "Google_12345", email="A@b.com", email_verified="true"), None, c)
    assert out["response"]["autoVerifyEmail"] is True and c.links[0]["SourceUser"] == {
        "ProviderName": "Google", "ProviderAttributeName": "Cognito_Subject", "ProviderAttributeValue": "12345"}
    assert c.links[0]["DestinationUser"]["ProviderAttributeValue"] == "native-1"
    c2 = FakeCognito([{"Username": "native-1", "email": "a@b.com", "UserStatus": "CONFIRMED"}])
    out = triggers.lambda_handler(signup("PreSignUp_ExternalProvider", "Google_9", email="a@b.com", email_verified="false"), None, c2)
    assert c2.links == [] and "autoVerifyEmail" not in out["response"]


def test_email_signups_are_untouched_and_new_users_join_merchants():
    c = FakeCognito()
    out = triggers.lambda_handler(signup("PreSignUp_SignUp", "x", email="x@y.com"), None, c)
    assert out["response"] == {}
    triggers.lambda_handler(signup("PostConfirmation_ConfirmSignUp", "x"), None, c)
    assert c.groups == [{"UserPoolId": "pool", "Username": "x", "GroupName": "merchants"}]
    triggers.lambda_handler(signup("PostConfirmation_ConfirmForgotPassword", "x"), None, c)
    assert len(c.groups) == 1
