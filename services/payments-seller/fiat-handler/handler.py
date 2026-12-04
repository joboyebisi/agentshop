"""Rail B: fiat checkout via Amazon Bedrock AgentCore payments (Stripe / PayPal / Amazon Pay).

Lifecycle (https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce.html):
  POST /checkout/fiat                          CreatePaymentIntent + reserve stock + PENDING order
  POST /checkout/fiat/{orderId}/approval       CreateBuyerApprovalUrl (embed in OUR page, never the agent)
  POST /checkout/fiat/{orderId}/initiate       GetPaymentIntent -> InitiatePaymentIntent -> partnerIntentData
  POST /checkout/fiat/{orderId}/authorize      AuthorizePaymentIntent -> CAPTURED/AUTHORIZED -> OrderConfirmed
  POST /checkout/fiat/{orderId}/cancel         CancelPaymentIntent + release stock

Funds go to the *merchant's own* PSP account through their connector, so this rail only
opens for domain-verified stores that have connected a PSP (store.paymentConnectorId).
Approval URLs are bearer credentials: they are returned to the buyer's browser and never logged.
"""
import hashlib
import json
import os
import secrets
from datetime import datetime, timedelta, timezone

import boto3
from botocore.exceptions import ClientError

from agentmesh_common import metrics
from agentmesh_common import negotiation as neg
from agentmesh_common.api import ApiError, api_handler, parse_json_body, path_param, respond
from agentmesh_common.log import get_logger, log
from agentmesh_common.repo import Repo, ReserveConflict, now_iso
from agentmesh_common.service import TIER_2, price_cart, require_live_store
from agentmesh_common.signing import KmsSigner

logger = get_logger("fiat-handler")
_state: dict = {}
PENDING_MINUTES = 30
SUPPORTED_CURRENCIES = ("USD", "EUR")


def deps() -> dict:
    if not _state:
        _state.update(repo=Repo(), signer=KmsSigner(os.environ["SIGNING_KEY_ARN"]),
                      pay=boto3.client("bedrock-agentcore"), events=boto3.client("events"))
    return _state


def buyer_user_id(order: dict) -> str:
    """Stable per-order buyer id, derived server-side (never from model/client input)."""
    return "buyer-" + hashlib.sha256(f"{order['storeId']}:{order.get('buyerEmail') or order['orderId']}".encode()).hexdigest()[:24]


def token(order_id: str, purpose: str) -> str:
    """Idempotency token: 33-256 chars, letters/digits/hyphens, alnum at both ends."""
    return f"{order_id}-{purpose}".replace("_", "-").ljust(33, "0")


def _aws_error(e: ClientError) -> ApiError:
    code = e.response.get("Error", {}).get("Code", "Error")
    status = {"ConflictException": 409, "ValidationException": 422, "ResourceNotFoundException": 404,
              "ThrottlingException": 429, "AccessDeniedException": 502}.get(code, 502)
    log(logger, "agentcore_error", code=code)
    return ApiError(status, f"agentcore_{code}", e.response.get("Error", {}).get("Message", "Payment provider error")[:300])


def load_order(d: dict, event: dict, store_id: str) -> dict:
    o = d["repo"].get_order(store_id, path_param(event, "orderId"))
    if not o or o.get("paymentRail") != "fiat":
        raise ApiError(404, "order_not_found", "Order not found")
    return o


def create(d: dict, store: dict, body: dict) -> dict:
    if store.get("trustTier") != TIER_2 or not store.get("paymentConnectorId"):
        raise ApiError(409, "fiat_unavailable", "This store has not connected a payment provider yet")
    strategy = body.get("captureStrategy", "INSTANT")
    if strategy not in ("INSTANT", "FUTURE"):
        raise ApiError(400, "invalid_capture_strategy", "captureStrategy must be INSTANT or FUTURE")
    try:
        lines = price_cart(d["repo"], store["storeId"], body.get("items"))
        total, quote_id = neg.money(neg.total_of(lines)), None
        if body.get("quoteToken"):
            q = neg.verify_quote(body["quoteToken"], d["signer"], store_id=store["storeId"])
            if sorted((i["sku"], i["qty"]) for i in q["items"]) != sorted((ln["sku"], ln["qty"]) for ln in lines):
                raise neg.QuoteError("quote_mismatch", "Cart does not match the quote")
            if neg.money(q["originalTotal"]) != total:
                raise neg.QuoteError("quote_stale", "Prices changed since the quote was issued")
            total, quote_id = neg.money(q["discountedTotal"]), q["quoteId"]
    except neg.QuoteError as e:
        raise ApiError({"quote_expired": 410, "unknown_sku": 404}.get(e.code, 422), e.code, str(e))
    currency = lines[0]["currency"]
    if currency not in SUPPORTED_CURRENCIES:
        raise ApiError(422, "unsupported_currency", "Fiat checkout supports USD and EUR")

    order_id = "ord_" + secrets.token_hex(12)
    expires = (datetime.now(timezone.utc) + timedelta(minutes=PENDING_MINUTES)).isoformat()
    order = {"orderId": order_id, "storeId": store["storeId"], "items": lines, "total": str(total),
             "originalTotal": str(neg.money(neg.total_of(lines))), "currency": currency, "paymentRail": "fiat",
             "pspProvider": store.get("pspProvider", "stripe"), "status": "PENDING", "quoteId": quote_id,
             "captureStrategy": strategy, "buyerEmail": str(body.get("buyerEmail", ""))[:254] or None,
             "GSI4PK": "PENDING", "GSI4SK": expires}
    order = {k: v for k, v in order.items() if v is not None}
    try:
        d["repo"].reserve_order(order, quote_id=quote_id)
    except ReserveConflict as e:
        raise ApiError(409, "quote_used" if e.kind == "quote_used" else "insufficient_stock",
                       "Quote already used" if e.kind == "quote_used" else f"Stock changed for {e.detail}")

    # Line items must reconcile to the total: when a discount applies, send one summarised line.
    discount = neg.money(neg.total_of(lines)) - total
    items = [{"sku": ln["sku"], "quantity": ln["qty"], "amount": {"value": ln["unitPrice"], "currency": currency}}
             for ln in lines]
    details = {"totalAmount": {"value": str(total), "currency": currency}, "lineItems": items,
               "returnUrl": f"{os.environ.get('WEB_ORIGIN', '').rstrip('/')}/checkout/{store['storeId']}/{order_id}/return",
               "referenceId": order_id, "merchant": {"name": store.get("name", store["domain"])[:100],
                                                     "website": store["origin"]}}
    if discount > 0:
        details["amountBreakdown"] = {"discount": {"value": str(discount), "currency": currency}}
    try:
        r = d["pay"].create_payment_intent(
            userId=buyer_user_id(order), paymentManagerArn=os.environ["PAYMENT_MANAGER_ARN"],
            paymentConnectorId=store["paymentConnectorId"], captureStrategy=strategy, checkoutDetails=details,
            clientToken=token(order_id, "create"))
    except ClientError as e:
        d["repo"].release_order(store["storeId"], order_id, lines, "FAILED", "intent_create_failed")
        raise _aws_error(e)
    pi = r["paymentIntent"]["paymentIntentId"]
    d["repo"].update_order(store["storeId"], order_id, remove=(), paymentIntentId=pi, paymentRef=pi)
    return {"orderId": order_id, "paymentIntentId": pi, "total": str(total), "currency": currency,
            "status": "PENDING", "expiresAt": expires, "provider": order["pspProvider"]}


def step(d: dict, store: dict, order: dict, action: str, body: dict) -> dict:
    pay, mgr = d["pay"], os.environ["PAYMENT_MANAGER_ARN"]
    common = {"userId": buyer_user_id(order), "paymentManagerArn": mgr}
    pi = order.get("paymentIntentId")
    if not pi:
        raise ApiError(409, "no_payment_intent", "Order has no payment intent")
    try:
        if action == "approval":
            origin = os.environ["WEB_ORIGIN"].rstrip("/")
            r = pay.create_buyer_approval_url(**common, paymentIntentId=pi, parentOrigin=origin,
                                              clientToken=token(order["orderId"], "approval"))
            return {"buyerApprovalUrl": r["buyerApprovalUrl"], "expiresAt": str(r.get("expiresAt"))}
        if action == "initiate":
            cur = pay.get_payment_intent(**common, paymentIntentId=pi)["paymentIntent"]
            if cur.get("buyerApprovalStatus") != "BUYER_APPROVAL_CONFIRMED":
                raise ApiError(409, "approval_required", f"Buyer approval is {cur.get('buyerApprovalStatus')}")
            r = pay.initiate_payment_intent(**common, paymentIntentId=pi)
            return {"provider": order.get("pspProvider"), "partnerIntentData": r.get("partnerIntentData", {})}
        if action == "authorize":
            kw = {"partnerCallbackResult": str(body["partnerCallbackResult"])} if body.get("partnerCallbackResult") else {}
            r = pay.authorize_payment_intent(**common, paymentIntentId=pi, **kw,
                                             clientToken=token(order["orderId"], "authorize"))
            status = r["paymentIntent"]["status"]
            if status in ("CAPTURED", "AUTHORIZED") and order["status"] == "PENDING":
                new = "SETTLED" if status == "CAPTURED" else "AUTHORIZED"
                d["repo"].update_order(store["storeId"], order["orderId"], expected_status="PENDING", status=new,
                                       settledAt=now_iso())
                d["events"].put_events(Entries=[{
                    "Source": "agentmesh.payments", "DetailType": "OrderConfirmed",
                    "EventBusName": os.environ["EVENT_BUS_NAME"],
                    "Detail": json.dumps({"orderId": order["orderId"], "storeId": store["storeId"], "rail": "fiat",
                                          "provider": order.get("pspProvider"), "total": order["total"],
                                          "currency": order["currency"], "escrow": False,
                                          "captureRequired": status == "AUTHORIZED"})}])
                metrics.record(d["repo"], store["storeId"], "orders")
                metrics.record(d["repo"], store["storeId"], "revenueCents", int(float(order["total"]) * 100))
                return {"orderId": order["orderId"], "status": new, "intentStatus": status}
            return {"orderId": order["orderId"], "status": order["status"], "intentStatus": status}
        if action == "cancel":
            pay.cancel_payment_intent(**common, paymentIntentId=pi)
            d["repo"].release_order(store["storeId"], order["orderId"], order["items"], "CANCELLED", "buyer_cancelled")
            return {"orderId": order["orderId"], "status": "CANCELLED"}
    except ClientError as e:
        raise _aws_error(e)
    raise ApiError(404, "not_found", "Unknown checkout action")


@api_handler
def lambda_handler(event, context):
    d = deps()
    store = require_live_store(d["repo"], path_param(event, "storeId"))
    if (event.get("resource") or "").endswith("/checkout/fiat"):
        return respond(201, create(d, store, parse_json_body(event)))
    action = (event.get("resource") or "").rsplit("/", 1)[-1]
    return respond(200, step(d, store, load_order(d, event, store["storeId"]), action, parse_json_body(event)))
