"""POST /v1/stores/ingest and GET /v1/stores/{storeId}.

Anyone can onboard a store by submitting its URL. The call is public (rate limited at the
API stage), SSRF-validated, idempotent per domain, and returns in <10s with the detected
platform while the Step Functions workflow does the heavy lifting.
"""
import json
import os
import re
import secrets
import time
import urllib.parse

import boto3

from agentmesh_common.api import ApiError, api_handler, parse_json_body, path_param, respond
from agentmesh_common.catalog import slugify
from agentmesh_common.detect import detect_platform
from agentmesh_common.log import get_logger, log
from agentmesh_common.repo import Repo, now_iso
from agentmesh_common import analyst, sandbox
from agentmesh_common.service import TIER_1, api_base, endpoints, payment_rails
from agentmesh_common.ssrf import UnsafeUrlError, locale_prefix, normalize_store_url

logger = get_logger("ingest-api")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")

_repo = None
_sfn = None
_bedrock = None


def _converse():
    """Bedrock Converse, or None when not configured (local dev) so the advisor degrades to rules."""
    global _bedrock
    if not os.environ.get("EXTRACTION_MODEL_ID"):
        return None
    _bedrock = _bedrock or boto3.client("bedrock-runtime")
    return _bedrock.converse


def repo() -> Repo:
    global _repo
    _repo = _repo or Repo()
    return _repo


def sfn():
    global _sfn
    _sfn = _sfn or boto3.client("stepfunctions")
    return _sfn


def public_status(store: dict) -> dict:
    ep = endpoints(store["apiBase"], store["storeId"]) if store.get("apiBase") else {}
    out = {"storeId": store["storeId"], "name": store.get("name"), "domain": store.get("domain"),
           "platform": store.get("platform"), "ingestionStatus": store.get("ingestionStatus"),
           "ingestionError": store.get("ingestionError"), "trustTier": store.get("trustTier"),
           "stage": store.get("stage", "DETECTED"), "analysis": store.get("analysis"), "readiness": store.get("readiness"), "insights": store.get("insights"), "detection": store.get("detection"), "basePath": store.get("basePath"), "handle": store.get("handle"),
           "trustTierLabel": "Verified" if store.get("trustTier") == "TIER_2_DOMAIN_VERIFIED" else "Unclaimed", "authority": store.get("authority"), "platformConfidence": store.get("platformConfidence"),
           "productCount": store.get("productCount", 0), "lastSyncAt": store.get("lastSyncAt"),
           "paymentRails": payment_rails(store), **ep}
    base = os.environ.get("PLATFORM_DOMAIN")
    if base and store.get("slug"):
        out["hostedUrl"] = f"https://{store['slug']}.{base}"
    return out


def start_workflow(store: dict, deltaSync: bool = False) -> None:
    sfn().start_execution(
        stateMachineArn=os.environ["STATE_MACHINE_ARN"],
        name=f"ingest-{store['storeId']}-{int(time.time())}",
        input=json.dumps({"storeId": store["storeId"], "origin": store["origin"], "root": store["origin"] + store.get("basePath", ""),
                          "platform": store["platform"], "deltaSync": deltaSync}))


@api_handler
def lambda_handler(event, context):
    method = event.get("httpMethod", "").upper()
    res = event.get("resource", "")
    if res.endswith("/sandbox") and method == "POST":
        s = repo().get_store(path_param(event, "storeId"))
        if not s or s.get("ingestionStatus") != "COMPLETE":
            raise ApiError(409, "store_not_ready", "The store is not ready yet")
        token = sandbox.get_or_create(repo(), s)
        return respond(200, {"token": token, "mcpUrl": f"{s['apiBase']}/v1/sandbox/{token}/mcp",
                             "ordersUrl": f"{s['apiBase']}/v1/sandbox/{token}/orders", "expiresInDays": sandbox.TTL_DAYS})
    if res.endswith("/sandbox/{token}/orders") and method == "GET":
        s = sandbox.resolve(repo(), path_param(event, "token"))
        if not s:
            raise ApiError(404, "sandbox_not_found", "This sandbox link is invalid or has expired")
        return respond(200, {"orders": sandbox.list_orders(repo(), s["storeId"])})
    if res.endswith("/ask") and method == "POST":
        s = repo().get_store(path_param(event, "storeId"))
        if not s or s.get("ingestionStatus") != "COMPLETE":
            raise ApiError(409, "store_not_ready", "The store is not ready yet")
        q = str(parse_json_body(event).get("question", "")).strip()
        if len(q) < 3:
            raise ApiError(400, "invalid_question", "Ask a question of at least a few words")
        products = repo().list_products(s["storeId"])
        return respond(200, analyst.advise(q, analyst.store_facts(s, products), products, _converse(), os.environ.get("EXTRACTION_MODEL_ID", "")))
    if res.endswith("/shops/{handle}") and method == "GET":
        from agentmesh_common.identity import handle_owner
        sid = handle_owner(repo(), str(path_param(event, "handle")).lower())
        s = repo().get_store(sid) if sid else None
        if not s or s.get("ingestionStatus") != "COMPLETE":
            raise ApiError(404, "shop_not_found", "No ShopAgent shop with that name")
        return respond(200, public_status(s), {"Cache-Control": "public, max-age=60"})
    if method == "GET":
        s = repo().get_store(path_param(event, "storeId"))
        if not s:
            raise ApiError(404, "store_not_found", "Store not found")
        return respond(200, public_status(s))
    if method != "POST":
        raise ApiError(405, "method_not_allowed", "Method not allowed")

    body = parse_json_body(event)
    raw_url = body.get("url")
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise ApiError(400, "invalid_url", "A store URL is required")
    email = body.get("email")
    if email is not None and (not isinstance(email, str) or not EMAIL_RE.match(email)):
        raise ApiError(400, "invalid_email", "email is not valid")
    try:
        origin = normalize_store_url(raw_url)
    except UnsafeUrlError as e:
        raise ApiError(400, "invalid_url", str(e))
    host = urllib.parse.urlsplit(origin).hostname
    domain = host[4:] if host.startswith("www.") else host

    base = locale_prefix(raw_url)
    detected = detect_platform(origin + base)
    if detected["platform"] == "html" and not detected.get("reachable", True):
        raise ApiError(422, "unreachable", "We could not reach that website. Check the URL and try again.")

    store_id = "st_" + secrets.token_hex(8)
    existing_id = repo().claim_domain(domain + base, store_id)
    if existing_id:
        existing = repo().get_store(existing_id)
        if existing and existing.get("ingestionStatus") == "FAILED":
            repo().update_store(existing_id, ingestionStatus="INGESTING", ingestionError=None)
            existing["ingestionStatus"] = "INGESTING"
            start_workflow(existing)
        return respond(200, {**public_status(existing or {"storeId": existing_id}), "existing": True})

    name = (detected.get("siteName") or domain).split("|")[0].split(" - ")[0].strip()[:80] or domain
    store = {
        "storeId": store_id, "origin": origin, "basePath": base, "domain": domain, "name": name, "platform": detected["platform"],
        "slug": f"{slugify(domain.split('.')[0], 40)}-{store_id[3:7]}", "apiBase": api_base(event),
        "trustTier": TIER_1, "ingestionStatus": "INGESTING", "stage": "DETECTED", "platformConfidence": str(detected.get("confidence")),
        "detection": {"evidence": detected.get("evidence", [])[:5], "hostedOn": detected.get("hostedOn"), "cdn": detected.get("cdn")}, "productCount": 0, "currency": "USD",
        "maxDiscountPercent": 15, "minOrderValue": 0, "createdAt": now_iso(), "updatedAt": now_iso(),
    }
    if email:
        store["merchantEmail"] = email.lower()
    store["GSI2PK"] = f"SLUG#{store['slug']}"
    repo().put_store(store)
    start_workflow(store)
    log(logger, "ingest_started", storeId=store_id, platform=store["platform"], domain=domain)
    return respond(202, {**public_status(store), "detection": detected,
                         "statusUrl": f"{store['apiBase']}/v1/stores/{store_id}"})
