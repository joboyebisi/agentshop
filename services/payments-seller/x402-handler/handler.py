"""POST /v1/agents/{storeId}/orders  -  Rail A (x402 v2, USDC).

1. No PAYMENT-SIGNATURE -> 402 with base64 PAYMENT-REQUIRED header (AC-4.1).
2. With PAYMENT-SIGNATURE -> verify via facilitator, atomically reserve stock + dedupe,
   settle, mark SETTLED, emit OrderConfirmed (AC-4.2). If settlement fails, stock is released.

Prices always come from the server-side catalogue (or a verified signed quote), never the client.
Unclaimed (TIER_1) stores pay into the platform escrow wallet; funds are released after the
merchant verifies their domain.
"""
import hashlib
import json
import os
import secrets

import boto3

from agentmesh_common import negotiation as neg
from agentmesh_common import metrics, x402
from agentmesh_common.api import ApiError, api_handler, header, parse_json_body, path_param, respond
from agentmesh_common.log import get_logger, log
from agentmesh_common.repo import Repo, ReserveConflict, now_iso
from agentmesh_common.service import price_cart, require_live_store, x402_pay_to
from agentmesh_common.signing import KmsSigner

logger = get_logger("x402-handler")
_state: dict = {}


def deps() -> dict:
    if not _state:
        _state.update(
            repo=Repo(), signer=KmsSigner(os.environ["SIGNING_KEY_ARN"]),
            facilitator=x402.FacilitatorClient(os.environ.get("X402_FACILITATOR_URL", "https://x402.org/facilitator")),
            events=boto3.client("events"))
    return _state


def pay_to_for(store: dict) -> tuple[str, bool]:
    wallet, escrow = x402_pay_to(store)
    if not wallet:
        raise ApiError(503, "rail_unavailable", "Stablecoin payments are not configured for this store")
    return wallet, escrow


def resolve_total(d: dict, store: dict, body: dict, lines: list[dict]):
    """Return (total, quote_id). Verifies a signed quote when supplied."""
    list_total = neg.money(neg.total_of(lines))
    token = body.get("quoteToken")
    if not token:
        return list_total, None
    q = neg.verify_quote(token, d["signer"], store_id=store["storeId"])
    want = sorted((i["sku"], i["qty"]) for i in q["items"])
    got = sorted((ln["sku"], ln["qty"]) for ln in lines)
    if want != got:
        raise neg.QuoteError("quote_mismatch", "Cart does not match the quote")
    if neg.money(q["originalTotal"]) != list_total:
        raise neg.QuoteError("quote_stale", "Prices changed since the quote was issued; request a new quote")
    return neg.money(q["discountedTotal"]), q["quoteId"]


def process(d: dict, store: dict, body: dict, payment_header: str | None, resource_url: str) -> tuple[int, dict, dict]:
    repo = d["repo"]
    try:
        lines = price_cart(repo, store["storeId"], body.get("items"))
        total, quote_id = resolve_total(d, store, body, lines)
    except neg.QuoteError as e:
        status = {"quote_expired": 410, "unknown_sku": 404, "out_of_stock": 409, "insufficient_stock": 409,
                  "quote_stale": 409}.get(e.code, 422)
        return status, {"error": e.code, "message": str(e)}, {}
    if lines[0]["currency"] != "USD":
        return 422, {"error": "unsupported_currency", "message": "USDC rail supports USD-priced catalogues only"}, {}
    pay_to, escrow = pay_to_for(store)
    try:
        reqs = x402.build_requirements(network=os.environ.get("X402_NETWORK", "eip155:84532"),
                                       amount_atomic=x402.usd_to_atomic(total), pay_to=pay_to)
    except x402.X402Error as e:
        return 422, {"error": "invalid_amount", "message": str(e)}, {}

    def challenge(error: str):
        pr = x402.build_payment_required(resource_url=resource_url, error=error, requirements=reqs,
                                         description=f"Order at {store.get('name')} ({total} USD)")
        return 402, {"error": "payment_required", "message": error, "x402": pr}, {"PAYMENT-REQUIRED": x402.b64_encode_json(pr)}

    if not payment_header:
        return challenge("PAYMENT-SIGNATURE header is required")
    try:
        payload = x402.b64_decode_json(payment_header)
    except x402.X402Error as e:
        return challenge(str(e))
    if not x402.requirements_match(payload, reqs):
        return challenge("Payment terms do not match this order")

    ver = d["facilitator"].verify(payload, reqs)
    if not ver.get("isValid"):
        return challenge(f"Payment verification failed: {ver.get('invalidReason', 'unknown')}")

    order_id = "ord_" + secrets.token_hex(12)
    order = {"orderId": order_id, "storeId": store["storeId"], "items": lines, "total": str(total),
             "originalTotal": str(neg.money(neg.total_of(lines))), "currency": "USD", "paymentRail": "x402",
             "status": "PENDING", "escrow": escrow, "payer": ver.get("payer"), "quoteId": quote_id,
             "buyerEmail": str(body.get("buyerEmail", ""))[:254] or None, "network": reqs["network"]}
    order = {k: v for k, v in order.items() if v is not None}
    idem = hashlib.sha256(payment_header.encode()).hexdigest()
    try:
        repo.reserve_order(order, idem_key=idem, quote_id=quote_id)
    except ReserveConflict as e:
        if e.kind == "duplicate":  # same payment retried: return the original order
            prior = repo.table.get_item(Key={"PK": f"IDEM#{idem}", "SK": "META"}).get("Item", {})
            existing = repo.get_order(store["storeId"], prior.get("orderId", ""))
            if existing:
                return 200, {"orderId": existing["orderId"], "status": existing["status"], "duplicate": True}, {}
        if e.kind == "quote_used":
            return 409, {"error": "quote_used", "message": "This quote was already used"}, {}
        return 409, {"error": "insufficient_stock", "message": f"Stock changed for {e.detail}; payment was not taken"}, {}

    settle = d["facilitator"].settle(payload, reqs)
    if not settle.get("success"):
        repo.release_order(store["storeId"], order_id, lines, "FAILED", f"settle_failed:{settle.get('errorReason')}")
        log(logger, "settle_failed", orderId=order_id, reason=settle.get("errorReason"))
        return 402, {"error": "settlement_failed", "message": settle.get("errorReason", "Settlement failed")}, {}

    repo.update_order(store["storeId"], order_id, expected_status="PENDING", status="SETTLED",
                      settledAt=now_iso(), paymentRef=settle.get("transaction"))
    d["events"].put_events(Entries=[{
        "Source": "agentmesh.payments", "DetailType": "OrderConfirmed",
        "EventBusName": os.environ["EVENT_BUS_NAME"],
        "Detail": json.dumps({"orderId": order_id, "storeId": store["storeId"], "rail": "x402", "total": str(total),
                              "currency": "USD", "escrow": escrow})}])
    log(logger, "order_settled", orderId=order_id, storeId=store["storeId"], escrow=escrow)
    metrics.record(repo, store["storeId"], "orders")
    metrics.record(repo, store["storeId"], "revenueCents", int(total * 100))
    return 201, {"orderId": order_id, "status": "SETTLED", "total": str(total), "currency": "USD",
                 "transaction": settle.get("transaction"), "escrow": escrow}, \
        {"PAYMENT-RESPONSE": x402.b64_encode_json(settle)}


@api_handler
def lambda_handler(event, context):
    d = deps()
    store = require_live_store(d["repo"], path_param(event, "storeId"))
    body = parse_json_body(event)
    url = f"{store['apiBase']}/v1/agents/{store['storeId']}/orders"
    status, payload, headers = process(d, store, body, header(event, "PAYMENT-SIGNATURE"), url)
    return respond(status, payload, headers)

