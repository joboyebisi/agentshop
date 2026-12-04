"""EventBridge OrderConfirmed -> merchant's WooCommerce / Shopify dashboard, or a claim email (AC-4.8).

Idempotent: EventBridge delivers at-least-once, so we skip orders already pushed / emailed.
A push failure raises so EventBridge retries and finally dead-letters the event.
"""
import base64
import json
import os
import secrets
import time
from decimal import Decimal

import boto3

from agentmesh_common import notify
from agentmesh_common.log import get_logger, log
from agentmesh_common.negotiation import money
from agentmesh_common.repo import Repo, now_iso
from agentmesh_common.ssrf import safe_fetch

logger = get_logger("order-pusher")
SHOPIFY_VERSION = os.environ.get("SHOPIFY_API_VERSION", "2025-07")


class PushFailed(Exception):
    pass


def scaled_lines(order: dict) -> list[dict]:
    """Per-line totals scaled so they sum exactly to the paid total (handles negotiated discounts)."""
    paid, orig = money(order["total"]), money(order.get("originalTotal", order["total"]))
    ratio = paid / orig if orig else Decimal(1)
    out, running = [], Decimal(0)
    for i, ln in enumerate(order["items"]):
        raw = Decimal(ln["unitPrice"]) * ln["qty"]
        t = money(raw * ratio) if i < len(order["items"]) - 1 else paid - running
        running += t
        out.append({**ln, "lineTotal": str(t)})
    return out


def push_woocommerce(origin: str, secret: dict, order: dict, products: dict, fetch=safe_fetch) -> str:
    auth = "Basic " + base64.b64encode(f"{secret['consumer_key']}:{secret['consumer_secret']}".encode()).decode()
    items = []
    for ln in scaled_lines(order):
        pid = (products.get(ln["sku"]) or {}).get("sourceId")
        base = {"quantity": ln["qty"], "total": ln["lineTotal"], "subtotal": ln["lineTotal"]}
        items.append({**base, "product_id": int(pid)} if pid and str(pid).isdigit() else {**base, "name": ln.get("name", ln["sku"]), "sku": ln["sku"]})
    payload = {"status": "processing", "set_paid": True, "currency": order["currency"],
               "payment_method": "agentmesh", "payment_method_title": f"AgentMesh ({order['paymentRail']})",
               "transaction_id": order.get("paymentRef") or "", "line_items": items,
               "meta_data": [{"key": "_agentmesh_order_id", "value": order["orderId"]}]}
    r = fetch(f"{origin}/wp-json/wc/v3/orders", method="POST", body=json.dumps(payload).encode(), timeout=20,
              headers={"Authorization": auth, "Content-Type": "application/json"}, max_bytes=500_000)
    if r.status not in (200, 201):
        raise PushFailed(f"WooCommerce responded {r.status}")
    return str(json.loads(r.text)["id"])


def push_shopify(secret: dict, order: dict, fetch=safe_fetch) -> str:
    items = [{"title": ln.get("name", ln["sku"]), "sku": ln["sku"], "quantity": ln["qty"],
              "price": str(money(Decimal(ln["lineTotal"]) / ln["qty"]))} for ln in scaled_lines(order)]
    payload = {"order": {"line_items": items, "financial_status": "paid", "currency": order["currency"],
                         "tags": "agentmesh", "note": f"AgentMesh order {order['orderId']}",
                         "inventory_behaviour": "decrement_obeying_policy", "send_receipt": False}}
    r = fetch(f"https://{secret['shop_domain']}/admin/api/{SHOPIFY_VERSION}/orders.json", method="POST",
              body=json.dumps(payload).encode(), timeout=20, max_bytes=500_000,
              headers={"X-Shopify-Access-Token": secret["access_token"], "Content-Type": "application/json"})
    if r.status not in (200, 201):
        raise PushFailed(f"Shopify responded {r.status}")
    return str(json.loads(r.text)["order"]["id"])


def send_claim_email(repo: Repo, ses, store: dict, order: dict) -> bool:
    to = store.get("merchantEmail")
    if not to:
        return False
    token = secrets.token_urlsafe(24)
    repo.table.put_item(Item={"PK": f"CLAIM#{token}", "SK": "META", "storeId": store["storeId"],
                              "orderId": order["orderId"], "createdAt": now_iso(), "ttl": int(time.time()) + 48 * 3600})
    link = f"{os.environ.get('WEB_ORIGIN', '').rstrip('/')}/claim/?token={token}"
    ses.send_email(
        Source=os.environ["SES_FROM_EMAIL"], Destination={"ToAddresses": [to]},
        Message={"Subject": {"Data": f"You have a paid order from an AI agent on {store['domain']}"},
                 "Body": {"Text": {"Data": (
                     f"An AI shopping agent just paid {order['total']} {order['currency']} for an order on your store "
                     f"({store['domain']}) through AgentMesh.\n\nOrder: {order['orderId']}\n\n"
                     f"Claim your store to receive the funds and see this order in your dashboard (valid 48 hours):\n{link}\n\n"
                     "Claiming takes about a minute: verify your domain, then connect your store or payment provider.")}}})
    return True


def lambda_handler(event, context, repo: Repo | None = None, sm=None, ses=None, fetch=safe_fetch):
    repo = repo or Repo()
    d = event.get("detail") or {}
    store_id, order_id = d.get("storeId"), d.get("orderId")
    order = repo.get_order(store_id, order_id) if store_id and order_id else None
    if not order:
        log(logger, "order_missing", storeId=store_id, orderId=order_id)
        return {"status": "skipped"}
    if order.get("nativeOrderId") or order.get("fulfilmentStatus") in ("PUSHED", "CLAIM_EMAIL_SENT"):
        return {"status": "already_processed"}
    store = repo.get_store(store_id) or {}
    if store:
        notify.notify(repo, store, "order", f"New agent order: {order['total']} {order['currency']}",
                      f"{len(order.get('items', []))} item(s), paid by {order.get('paymentRail')}{' into escrow' if order.get('escrow') else ''}.", "success",
                      link=os.environ.get("WEB_ORIGIN", "").rstrip("/") + f"/dashboard/?id={store_id}", ses=ses,
                      email=store.get("trustTier") == "TIER_2_DOMAIN_VERIFIED")  # unclaimed stores get the claim email instead
    sm = sm or boto3.client("secretsmanager")
    connector = store.get("fulfilmentConnector")
    native = None
    if connector and store.get("trustTier") == "TIER_2_DOMAIN_VERIFIED":
        try:
            secret = json.loads(sm.get_secret_value(SecretId=f"/agentmesh/stores/{store_id}/{connector}")["SecretString"])
            if connector == "woocommerce":
                native = push_woocommerce(store["origin"], secret, order,
                                          repo.get_products(store_id, [i["sku"] for i in order["items"]]), fetch)
            elif connector == "shopify":
                native = push_shopify(secret, order, fetch)
        except PushFailed as e:
            repo.update_order(store_id, order_id, remove=(), fulfilmentStatus="PUSH_FAILED", fulfilmentError=str(e)[:200])
            raise
    if native:
        repo.update_order(store_id, order_id, remove=(), nativeOrderId=native, fulfilmentStatus="PUSHED")
        log(logger, "pushed", storeId=store_id, orderId=order_id, connector=connector)
        return {"status": "pushed", "nativeOrderId": native}
    sent = send_claim_email(repo, ses or boto3.client("ses"), store, order)
    repo.update_order(store_id, order_id, remove=(),
                      fulfilmentStatus="CLAIM_EMAIL_SENT" if sent else "AWAITING_MERCHANT")
    log(logger, "claim_email", storeId=store_id, orderId=order_id, sent=sent)
    return {"status": "claim_email_sent" if sent else "awaiting_merchant"}
