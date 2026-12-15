"""Store-facing read API: signed manifest, catalogue, quotes, per-store MCP, order lookup.

Routes (API Gateway resource -> behaviour), all under /v1/agents/{storeId}:
  GET  /.well-known/agent.json   KMS-signed manifest (AC-3.1)
  GET  /catalog, /catalog/{sku}  catalogue
  POST /quote                    signed negotiated quote (AC-2.3)
  POST /mcp                      per-store MCP server
  GET  /orders/{orderId}         order status (the unguessable id is the capability)
"""
import os

from agentmesh_common import negotiation as neg
from agentmesh_common.api import ApiError, api_handler, parse_json_body, path_param, respond
from agentmesh_common import sandbox
from agentmesh_common.directory import build_store_mcp, mcp_http
from agentmesh_common.repo import Repo
from agentmesh_common.service import get_manifest, make_quote, public_product, require_live_store, search_products
from agentmesh_common.signing import KmsSigner

_repo = _signer = None


def deps():
    global _repo, _signer
    _repo = _repo or Repo()
    _signer = _signer or KmsSigner(os.environ["SIGNING_KEY_ARN"])
    return _repo, _signer


def public_order(o: dict) -> dict:
    keys = ("orderId", "storeId", "status", "total", "currency", "paymentRail", "items", "createdAt", "settledAt",
            "fulfilmentStatus", "escrow", "statusReason")
    return {k: o[k] for k in keys if k in o}


@api_handler
def lambda_handler(event, context):
    repo, signer = deps()
    resource, method = event.get("resource", ""), event.get("httpMethod", "").upper()
    if resource.endswith("/sandbox/{token}/mcp") and method == "POST":
        sbx_store = sandbox.resolve(repo, path_param(event, "token"))
        if not sbx_store:
            raise ApiError(404, "sandbox_not_found", "This sandbox link is invalid or has expired")
        return mcp_http(sandbox.build_sandbox_mcp(repo, signer, sbx_store), event.get("body") or "")
    if resource.startswith("/v1/shops/{handle}"):
        from agentmesh_common.identity import handle_owner
        sid = handle_owner(repo, str(path_param(event, "handle")).lower())
        if not sid:
            raise ApiError(404, "shop_not_found", "No ShopAgent shop with that name")
        event = {**event, "pathParameters": {**(event.get("pathParameters") or {}), "storeId": sid},
                 "resource": resource.replace("/v1/shops/{handle}", "/v1/agents/{storeId}")}
        resource = event["resource"]
    store_id = path_param(event, "storeId")
    store = require_live_store(repo, store_id)

    if resource.endswith("/.well-known/agent.json") and method == "GET":
        return respond(200, get_manifest(repo, store, signer), {"Cache-Control": "public, max-age=300"})

    if resource.endswith("/catalog") and method == "GET":
        qs = event.get("queryStringParameters") or {}
        products = repo.list_products(store_id)
        if qs.get("q"):
            items = search_products(products, qs["q"], int(qs.get("limit", 20) or 20))
        else:
            items = [public_product(p) for p in products if not p.get("removed")][:max(1, min(int(qs.get("limit", 100) or 100), 500))]
        return respond(200, {"storeId": store_id, "count": len(items), "products": items})

    if resource.endswith("/catalog/{sku}") and method == "GET":
        sku = path_param(event, "sku")
        p = repo.get_products(store_id, [sku]).get(sku)
        if not p or p.get("removed"):
            raise ApiError(404, "product_not_found", "Product not found")
        return respond(200, public_product(p))

    if resource.endswith("/quote") and method == "POST":
        body = parse_json_body(event)
        try:
            q = make_quote(repo, signer, store, body.get("items"), body.get("askPercent"), str(body.get("buyerRef", "")))
        except neg.QuoteError as e:
            raise ApiError(422 if e.code != "unknown_sku" else 404, e.code, str(e))
        return respond(200, q)

    if resource.endswith("/mcp") and method == "POST":
        return mcp_http(build_store_mcp(repo, signer, store), event.get("body") or "")

    if resource.endswith("/orders/{orderId}") and method == "GET":
        o = repo.get_order(store_id, path_param(event, "orderId"))
        if not o:
            raise ApiError(404, "order_not_found", "Order not found")
        return respond(200, public_order(o))

    raise ApiError(404, "not_found", "Route not found")
