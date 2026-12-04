"""Step 1 of IngestionWorkflow: extract the catalogue and stage it in S3.

Staging in S3 (not in Step Functions state) avoids the 256 KB payload limit.
"""
import json
import os
import time

import boto3

import base64
import json as _json

from agentmesh_common.extract import (SourceBlocked, extract_html, extract_shopify, extract_shopify_admin, extract_woocommerce,
                                      extract_woocommerce_v3)
from agentmesh_common.repo import Repo
from agentmesh_common.log import get_logger, log
from agentmesh_common.ssrf import safe_fetch

logger = get_logger("product-extractor")
EXTRACTION_MODEL = os.environ.get("EXTRACTION_MODEL_ID", "us.anthropic.claude-3-5-haiku-20241022-v1:0")
BUDGET_SECONDS = 12 * 60


class NoProductsFound(Exception):
    pass


def lambda_handler(event, context):
    store_id, platform = event["storeId"], event["platform"]
    origin = event["origin"]
    root = event.get("root") or origin  # includes a market prefix such as /en-us when the merchant typed one
    deadline = time.monotonic() + BUDGET_SECONDS
    products: list[dict] = []
    blocked: SourceBlocked | None = None
    try:
        Repo().update_store(store_id, stage="EXTRACTING")
    except Exception:  # noqa: BLE001 - progress is cosmetic
        pass
    try:
        creds = event.get("useCredentials")
        if creds == "woocommerce":
            s = _json.loads(boto3.client("secretsmanager").get_secret_value(SecretId=f"/agentmesh/stores/{store_id}/woocommerce")["SecretString"])
            auth = "Basic " + base64.b64encode(f"{s['consumer_key']}:{s['consumer_secret']}".encode()).decode()
            products = extract_woocommerce_v3(origin, auth, safe_fetch, deadline)
            for p in products:
                p["extractedBy"] = "woocommerce-api"
        elif creds == "shopify":
            s = _json.loads(boto3.client("secretsmanager").get_secret_value(SecretId=f"/agentmesh/stores/{store_id}/shopify")["SecretString"])
            products = extract_shopify_admin(s["shop_domain"], origin, s["access_token"], os.environ.get("SHOPIFY_API_VERSION", "2025-07"), safe_fetch, deadline)
            for p in products:
                p["extractedBy"] = "shopify-admin-api"
        elif platform == "woocommerce":
            products = extract_woocommerce(root, safe_fetch, deadline)
        elif platform == "shopify":
            products = extract_shopify(root, safe_fetch, deadline)
    except SourceBlocked as e:
        blocked = e
        log(logger, "api_blocked", storeId=store_id, platform=platform, status=e.status)
    if not products:  # JSON API missing/empty, or generic HTML site: crawl + LLM extraction
        bedrock = boto3.client("bedrock-runtime")
        products = extract_html(root, safe_fetch, bedrock.converse, EXTRACTION_MODEL, deadline)
    if not products:
        if blocked:
            raise NoProductsFound(f"{origin} blocks automated access (HTTP {blocked.status}). Allow the AgentMesh-Crawler user agent, "
                                  "or sign in and connect your store API key to import your catalogue instead.")
        raise NoProductsFound(f"No purchasable products were found at {origin}")
    key = f"stores/{store_id}/extract/{int(time.time())}.json"
    boto3.client("s3").put_object(Bucket=os.environ["ASSETS_BUCKET"], Key=key,
                                  Body=json.dumps(products).encode(), ContentType="application/json")
    log(logger, "extracted", storeId=store_id, platform=platform, count=len(products))
    return {**event, "productsKey": key, "productCount": len(products)}
