"""Merchant API (Cognito-authenticated): claim/verify store, connect platforms and PSPs, manage orders.

Claiming proves control of the domain (Tier 2) in one of three ways:
  - DNS TXT  `_agentmesh-verify.<domain>` = `agentmesh-verify=<token>`
  - a working WooCommerce REST API key for that site
  - a working Shopify Admin token whose shop domain matches
Payment-provider credentials go straight to AgentCore Identity (MANAGED); we store only the connector id.
"""
import json
import os
import re
import secrets
import time
import urllib.parse
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

from agentmesh_common import identity, improve, metrics, notify
from agentmesh_common.api import ApiError, api_handler, parse_json_body, path_param, respond
from agentmesh_common.log import get_logger, log
from agentmesh_common.repo import Repo, now_iso
from agentmesh_common.service import TIER_2, api_base, get_manifest, payment_rails
from agentmesh_common.signing import KmsSigner
from agentmesh_common.ssrf import UnsafeUrlError, safe_fetch

logger = get_logger("merchant-api")
_state: dict = {}
WALLET_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
SHOPIFY_VERSION = os.environ.get("SHOPIFY_API_VERSION", "2025-07")


def deps() -> dict:
    if not _state:
        _state.update(repo=Repo(), signer=KmsSigner(os.environ["SIGNING_KEY_ARN"]),
                      secrets=boto3.client("secretsmanager"), events=boto3.client("events"),
                      control=boto3.client("bedrock-agentcore-control"), ses=boto3.client("ses"), bedrock=boto3.client("bedrock-runtime"), pay=boto3.client("bedrock-agentcore"), sfn=boto3.client("stepfunctions"),
                      fetch=safe_fetch)
    return _state


def caller(event: dict) -> str:
    return identity.caller(event).sub


def owned_store(d: dict, event: dict, min_role: str = "admin") -> tuple[dict, str]:
    """RBAC gate: the caller needs at least `min_role` on this store (platform admins always pass)."""
    store, who, _ = identity.require(d["repo"], event, path_param(event, "storeId"), min_role)
    return store, who.sub


def grant_ownership(d: dict, store: dict, sub: str, method: str, email: str = "") -> dict:
    """Mark the store as Tier 2, bind it to the merchant, re-sign the manifest, flag escrowed payouts."""
    if store.get("ownerSub") and store["ownerSub"] != sub:
        raise ApiError(409, "already_claimed", "This store has already been claimed by another account")
    d["repo"].update_store(store["storeId"], ownerSub=sub, trustTier=TIER_2, claimedAt=store.get("claimedAt") or now_iso(),
                           verifiedBy=method)
    store = d["repo"].get_store(store["storeId"])
    identity.put_member(d["repo"], store, sub, email, "owner", sub)
    get_manifest(d["repo"], store, d["signer"])
    released = 0
    for o in d["repo"].list_orders(store["storeId"], 200):
        if o.get("escrow") and o.get("status") in ("SETTLED",) and not o.get("payoutStatus"):
            d["repo"].update_order(store["storeId"], o["orderId"], payoutStatus="PAYOUT_PENDING")
            released += 1
    d["events"].put_events(Entries=[{"Source": "agentmesh.trust", "DetailType": "StoreVerified",
                                     "EventBusName": os.environ["EVENT_BUS_NAME"],
                                     "Detail": json.dumps({"storeId": store["storeId"], "method": method,
                                                           "escrowedOrders": released})}])
    log(logger, "store_verified", storeId=store["storeId"], method=method, escrowed=released)
    return store


# ---------- verification ----------
def dns_start(d, event):
    sub = caller(event)
    store = d["repo"].get_store(path_param(event, "storeId"))
    if not store:
        raise ApiError(404, "store_not_found", "Store not found")
    if store.get("ownerSub") and store["ownerSub"] != sub:
        raise ApiError(409, "already_claimed", "This store has already been claimed")
    tok = secrets.token_hex(16)
    d["repo"].table.put_item(Item={"PK": f"STORE#{store['storeId']}", "SK": f"VERIFY#{sub}", "token": tok,
                                   "createdAt": now_iso(), "ttl": int(time.time()) + 48 * 3600})
    return respond(200, {"recordName": f"_agentmesh-verify.{store['domain']}", "recordType": "TXT",
                         "recordValue": f"agentmesh-verify={tok}", "expiresInHours": 48})


def dns_check(d, event):
    sub = caller(event)
    store = d["repo"].get_store(path_param(event, "storeId"))
    if not store:
        raise ApiError(404, "store_not_found", "Store not found")
    rec = d["repo"].table.get_item(Key={"PK": f"STORE#{store['storeId']}", "SK": f"VERIFY#{sub}"}).get("Item")
    if not rec:
        raise ApiError(409, "verification_not_started", "Start DNS verification first")
    name = f"_agentmesh-verify.{store['domain']}"
    q = urllib.parse.urlencode({"name": name, "type": "TXT"})
    try:
        r = d["fetch"](f"https://cloudflare-dns.com/dns-query?{q}", headers={"Accept": "application/dns-json"}, max_bytes=100_000)
        answers = json.loads(r.text).get("Answer", []) if r.status == 200 else []
    except (UnsafeUrlError, OSError, ValueError):
        raise ApiError(502, "dns_lookup_failed", "DNS lookup failed; try again shortly")
    values = {a.get("data", "").strip('"') for a in answers if a.get("type") == 16}
    if f"agentmesh-verify={rec['token']}" not in values:
        raise ApiError(422, "record_not_found", f"TXT record not found at {name} yet. DNS can take a few minutes.")
    s = grant_ownership(d, store, sub, "dns", identity.caller(event).email)
    return respond(200, {"verified": True, "trustTier": s["trustTier"]})


def connect_woo(d, event):
    sub = caller(event)
    store = d["repo"].get_store(path_param(event, "storeId"))
    if not store:
        raise ApiError(404, "store_not_found", "Store not found")
    body = parse_json_body(event)
    ck, cs = str(body.get("consumerKey", "")), str(body.get("consumerSecret", ""))
    if not (ck.startswith("ck_") and cs.startswith("cs_") and len(ck) < 100 and len(cs) < 100):
        raise ApiError(400, "invalid_credentials", "Provide a WooCommerce consumerKey (ck_...) and consumerSecret (cs_...)")
    if not store["origin"].startswith("https://"):
        raise ApiError(422, "https_required", "WooCommerce keys are only sent over HTTPS")
    import base64
    auth = "Basic " + base64.b64encode(f"{ck}:{cs}".encode()).decode()
    try:
        r = d["fetch"](f"{store['origin']}/wp-json/wc/v3/orders?per_page=1", headers={"Authorization": auth}, max_bytes=200_000)
    except (UnsafeUrlError, OSError):
        raise ApiError(502, "store_unreachable", "Could not reach your store")
    if r.status != 200:
        raise ApiError(422, "credentials_rejected", "WooCommerce rejected these credentials (need Read/Write access)")
    _put_secret(d, f"/agentmesh/stores/{store['storeId']}/woocommerce", {"consumer_key": ck, "consumer_secret": cs})
    d["repo"].update_store(store["storeId"], fulfilmentConnector="woocommerce")
    s = grant_ownership(d, d["repo"].get_store(store["storeId"]), sub, "woocommerce_api", identity.caller(event).email)
    return respond(200, {"connected": True, "trustTier": s["trustTier"]})


def connect_shopify(d, event):
    sub = caller(event)
    store = d["repo"].get_store(path_param(event, "storeId"))
    if not store:
        raise ApiError(404, "store_not_found", "Store not found")
    body = parse_json_body(event)
    shop, tok = str(body.get("shopDomain", "")).lower(), str(body.get("accessToken", ""))
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", shop) or not tok or len(tok) > 200:
        raise ApiError(400, "invalid_credentials", "Provide shopDomain (xxx.myshopify.com) and an Admin API accessToken")
    try:
        r = d["fetch"](f"https://{shop}/admin/api/{SHOPIFY_VERSION}/shop.json", headers={"X-Shopify-Access-Token": tok}, max_bytes=100_000)
        info = json.loads(r.text).get("shop", {}) if r.status == 200 else None
    except (UnsafeUrlError, OSError, ValueError):
        raise ApiError(502, "store_unreachable", "Could not reach Shopify")
    if not info:
        raise ApiError(422, "credentials_rejected", "Shopify rejected this token")
    domains = {str(info.get("domain", "")).lower().removeprefix("www."), str(info.get("myshopify_domain", "")).lower()}
    if store["domain"] not in domains:
        raise ApiError(422, "domain_mismatch", "That Shopify shop does not belong to this website")
    _put_secret(d, f"/agentmesh/stores/{store['storeId']}/shopify", {"shop_domain": shop, "access_token": tok})
    d["repo"].update_store(store["storeId"], fulfilmentConnector="shopify")
    s = grant_ownership(d, d["repo"].get_store(store["storeId"]), sub, "shopify_api", identity.caller(event).email)
    return respond(200, {"connected": True, "trustTier": s["trustTier"]})


def _put_secret(d, name: str, value: dict) -> None:
    sm = d["secrets"]
    try:
        sm.create_secret(Name=name, SecretString=json.dumps(value))
    except sm.exceptions.ResourceExistsException:
        sm.put_secret_value(SecretId=name, SecretString=json.dumps(value))


# ---------- PSP connector (AgentCore payments) ----------
def connect_psp(d, event):
    store, _ = owned_store(d, event)
    b = parse_json_body(event)
    provider = b.get("provider")
    cfg_key, vendor, conn_type, arn_key = {
        "stripe": ("stripeConfiguration", "Stripe", "Stripe", "stripe"),
        "paypal": ("payPalConfiguration", "PayPal", "PayPal", "payPal"),
        "amazon_pay": ("amazonPayConfiguration", "AmazonPay", "AmazonPay", "amazonPay")}.get(provider, (None,) * 4)
    if not cfg_key:
        raise ApiError(400, "invalid_provider", "provider must be stripe, paypal or amazon_pay")
    try:
        if provider == "stripe":
            if not str(b.get("restrictedKey", "")).startswith("rk_"):
                raise ApiError(400, "invalid_credentials", "Provide a Stripe restricted key (rk_...)")
            cfg = {"restrictedKey": b["restrictedKey"], "restrictedKeySource": "MANAGED"}
            if b.get("publishableKey"):
                cfg["publishableKey"] = b["publishableKey"]
        elif provider == "paypal":
            cfg = {"clientId": str(b["clientId"]), "clientSecret": str(b["clientSecret"]), "clientSecretSource": "MANAGED",
                   "environment": b.get("environment", "LIVE")}
        else:
            cfg = {"merchantId": str(b["merchantId"]), "storeId": str(b["pspStoreId"]), "authorizationToken": str(b["authorizationToken"]),
                   "authorizationTokenSource": "MANAGED", "environment": b.get("environment", "LIVE"),
                   "amazonPayRegion": b.get("amazonPayRegion", "NA")}
    except KeyError as e:
        raise ApiError(400, "invalid_credentials", f"Missing field {e.args[0]}")
    base = f"am-{store['storeId'].removeprefix('st_')}-{provider.replace('_', '')}"
    try:
        cp = d["control"].create_payment_credential_provider(name=base, credentialProviderVendor=vendor,
                                                             providerConfigurationInput={cfg_key: cfg})
        conn = d["control"].create_payment_connector(
            paymentManagerId=os.environ["PAYMENT_MANAGER_ID"], name=base, type=conn_type, provisionMode="MANUAL",
            credentialProviderConfigurations=[{arn_key: {"credentialProviderArn": cp["credentialProviderArn"]}}],
            clientToken=f"{base}-connector".replace("_", "-").ljust(33, "0"))
    except ClientError as e:
        log(logger, "psp_connect_failed", code=e.response["Error"]["Code"])
        raise ApiError(422, "psp_rejected", e.response["Error"].get("Message", "Provider rejected the configuration")[:300])
    d["repo"].update_store(store["storeId"], paymentConnectorId=conn["paymentConnectorId"], pspProvider=provider)
    get_manifest(d["repo"], d["repo"].get_store(store["storeId"]), d["signer"])
    return respond(200, {"connected": True, "provider": provider, "paymentConnectorId": conn["paymentConnectorId"],
                         "authorizationUrl": conn.get("authorizationUrl")})


# ---------- settings / orders ----------
SETTINGS = {"maxDiscountPercent": (float, 0, 50), "minOrderValue": (float, 0, 1_000_000)}


def settings(d, event):
    store, _ = owned_store(d, event, "staff" if event["httpMethod"] == "GET" else "admin")
    pub = {k: store.get(k) for k in ("maxDiscountPercent", "minOrderValue", "payoutWallet", "merchantEmail", "trustTier",
                                     "paymentConnectorId", "pspProvider", "fulfilmentConnector", "name", "handle")}
    if event["httpMethod"] == "GET":
        _, who, role = identity.require(d["repo"], event, store["storeId"], "staff")
        return respond(200, {**pub, "paymentRails": payment_rails(store), "role": role})
    b, upd = parse_json_body(event), {}
    for k, (typ, lo, hi) in SETTINGS.items():
        if k in b:
            try:
                v = typ(b[k])
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_setting", f"{k} must be a number")
            if not lo <= v <= hi:
                raise ApiError(400, "invalid_setting", f"{k} must be between {lo} and {hi}")
            upd[k] = format(Decimal(str(b[k])).normalize(), "f")
    if "payoutWallet" in b:
        if b["payoutWallet"] and not WALLET_RE.match(str(b["payoutWallet"])):
            raise ApiError(400, "invalid_setting", "payoutWallet must be an EVM address (0x...)")
        upd["payoutWallet"] = b["payoutWallet"] or None
    if "merchantEmail" in b:
        upd["merchantEmail"] = str(b["merchantEmail"]).lower()[:254]
    if upd:
        d["repo"].update_store(store["storeId"], **upd)
        get_manifest(d["repo"], d["repo"].get_store(store["storeId"]), d["signer"])
    return respond(200, {"updated": sorted(upd)})


def list_orders(d, event):
    store, _ = owned_store(d, event, "staff")
    return respond(200, {"orders": d["repo"].list_orders(store["storeId"], 100)})


def capture(d, event):
    store, _ = owned_store(d, event)
    o = d["repo"].get_order(store["storeId"], path_param(event, "orderId"))
    if not o or o.get("paymentRail") != "fiat" or o.get("status") != "AUTHORIZED":
        raise ApiError(409, "not_capturable", "Only authorized fiat orders can be captured")
    try:
        r = d["pay"].capture_payment_intent(
            userId=_buyer(o), paymentManagerArn=os.environ["PAYMENT_MANAGER_ARN"], paymentIntentId=o["paymentIntentId"],
            clientToken=f"{o['orderId']}-capture".replace("_", "-").ljust(33, "0"))
    except ClientError as e:
        raise ApiError(409, "capture_failed", e.response["Error"].get("Message", "Capture failed")[:300])
    status = r["paymentIntent"]["status"]
    if status == "CAPTURED":
        d["repo"].update_order(store["storeId"], o["orderId"], expected_status="AUTHORIZED", status="SETTLED",
                               capturedAt=now_iso())
    return respond(200, {"orderId": o["orderId"], "intentStatus": status})


def refund(d, event):
    store, _ = owned_store(d, event)
    o = d["repo"].get_order(store["storeId"], path_param(event, "orderId"))
    if not o:
        raise ApiError(404, "order_not_found", "Order not found")
    b = parse_json_body(event)
    if o["status"] not in ("SETTLED", "AUTHORIZED"):
        raise ApiError(409, "not_refundable", f"Order is {o['status']}")
    if o.get("fulfilmentStatus") == "SHIPPED" and not b.get("force"):
        raise ApiError(409, "already_shipped", "Shipped orders are not auto-refundable")
    if o["paymentRail"] == "fiat" and o["status"] == "AUTHORIZED":
        d["pay"].cancel_payment_intent(userId=_buyer(o), paymentManagerArn=os.environ["PAYMENT_MANAGER_ARN"],
                                       paymentIntentId=o["paymentIntentId"])
        d["repo"].release_order(store["storeId"], o["orderId"], o["items"], "REFUNDED", "authorization_released")
        out = {"status": "REFUNDED", "note": "Authorization released; the buyer was never charged."}
    else:
        d["repo"].release_order(store["storeId"], o["orderId"], o["items"], "REFUND_PENDING", "refund_requested")
        out = {"status": "REFUND_PENDING", "note": "Stock restored. Send the refund from your wallet (x402) or PSP "
               "dashboard (fiat), then confirm it with POST .../refund/confirm."}
    d["events"].put_events(Entries=[{"Source": "agentmesh.payments", "DetailType": "OrderRefunded",
                                     "EventBusName": os.environ["EVENT_BUS_NAME"],
                                     "Detail": json.dumps({"orderId": o["orderId"], "storeId": store["storeId"], **out})}])
    return respond(200, out)


def refund_confirm(d, event):
    store, _ = owned_store(d, event)
    oid = path_param(event, "orderId")
    ref = str(parse_json_body(event).get("reference", ""))[:200]
    try:
        d["repo"].update_order(store["storeId"], oid, expected_status="REFUND_PENDING", status="REFUNDED", refundRef=ref)
    except ClientError:
        raise ApiError(409, "not_pending", "Order is not awaiting a refund")
    return respond(200, {"status": "REFUNDED"})


def _buyer(o: dict) -> str:
    import hashlib
    return "buyer-" + hashlib.sha256(f"{o['storeId']}:{o.get('buyerEmail') or o['orderId']}".encode()).hexdigest()[:24]


def claim_info(d, event):
    c = d["repo"].table.get_item(Key={"PK": f"CLAIM#{path_param(event, 'token')}", "SK": "META"}).get("Item")
    if not c:
        raise ApiError(404, "claim_not_found", "This link is invalid or has expired")
    s = d["repo"].get_store(c["storeId"]) or {}
    return respond(200, {"storeId": c["storeId"], "storeName": s.get("name"), "domain": s.get("domain"),
                         "orderId": c.get("orderId"), "trustTier": s.get("trustTier")})


# ---------- one-click connectors ----------
def _start_import(d, store: dict, creds: str) -> None:
    """Re-import the catalogue with the merchant's own credentials (real stock, works when crawlers are blocked)."""
    d["sfn"].start_execution(
        stateMachineArn=os.environ["STATE_MACHINE_ARN"], name=f"connect-{store['storeId']}-{int(time.time())}",
        input=json.dumps({"storeId": store["storeId"], "origin": store["origin"], "root": store["origin"] + store.get("basePath", ""),
                          "platform": store["platform"], "deltaSync": True, "useCredentials": creds}))


def _web(path: str) -> str:
    return os.environ.get("WEB_ORIGIN", "").rstrip("/") + path


def woo_start(d, event):
    """Step 1: send the merchant to their own WooCommerce 'Approve access' screen (wc-auth)."""
    sub = caller(event)
    store = d["repo"].get_store(path_param(event, "storeId"))
    if not store:
        raise ApiError(404, "store_not_found", "Store not found")
    if store.get("ownerSub") and store["ownerSub"] != sub:
        raise ApiError(409, "already_claimed", "This store has already been claimed")
    if not store["origin"].startswith("https://"):
        raise ApiError(422, "https_required", "WooCommerce only issues API keys to HTTPS callbacks. Enable HTTPS on your store first.")
    state = secrets.token_urlsafe(24)
    d["repo"].table.put_item(Item={"PK": f"CONNECT#{state}", "SK": "META", "kind": "woocommerce", "storeId": store["storeId"], "sub": sub, "email": identity.caller(event).email,
                                   "ttl": int(time.time()) + 1800})
    base = api_base(event)
    q = urllib.parse.urlencode({"app_name": "AgentMesh", "scope": "read_write", "user_id": state,
                                "return_url": _web(f"/dashboard/?id={store['storeId']}&connected=woocommerce"),
                                "callback_url": f"{base}/v1/connectors/woocommerce/callback"})
    return respond(200, {"authUrl": f"{store['origin']}/wc-auth/v1/authorize?{q}"})


def woo_callback(d, event):
    """Step 2 (called by the merchant's own site): receive keys, prove they work, claim and import."""
    b = parse_json_body(event)
    state = str(b.get("user_id", ""))
    try:
        gone = d["repo"].table.delete_item(Key={"PK": f"CONNECT#{state}", "SK": "META"}, ReturnValues="ALL_OLD")
    except ClientError:
        gone = {}
    pend = gone.get("Attributes")
    if not pend or pend.get("kind") != "woocommerce" or int(pend.get("ttl", 0)) < time.time():
        raise ApiError(400, "invalid_state", "This connection link expired. Start again from your dashboard.")
    ck, cs = str(b.get("consumer_key", "")), str(b.get("consumer_secret", ""))
    if not (ck.startswith("ck_") and cs.startswith("cs_")) or b.get("key_permissions") != "read_write":
        raise ApiError(400, "invalid_credentials", "Expected a read/write WooCommerce key")
    store = d["repo"].get_store(pend["storeId"])
    import base64
    auth = "Basic " + base64.b64encode(f"{ck}:{cs}".encode()).decode()
    try:
        r = d["fetch"](f"{store['origin']}/wp-json/wc/v3/orders?per_page=1", headers={"Authorization": auth}, max_bytes=200_000)
    except (UnsafeUrlError, OSError):
        raise ApiError(502, "store_unreachable", "Could not reach the store to verify the key")
    if r.status != 200:  # a key that does not work against the recorded origin proves nothing
        raise ApiError(422, "credentials_rejected", "The key was not accepted by the store")
    _put_secret(d, f"/agentmesh/stores/{store['storeId']}/woocommerce", {"consumer_key": ck, "consumer_secret": cs})
    d["repo"].update_store(store["storeId"], fulfilmentConnector="woocommerce", stage="CONNECTED")
    grant_ownership(d, d["repo"].get_store(store["storeId"]), pend["sub"], "woocommerce_oauth", pend.get("email", ""))
    _start_import(d, store, "woocommerce")
    return respond(200, {"connected": True})


def _shopify_app(d) -> dict:
    try:
        return json.loads(d["secrets"].get_secret_value(SecretId="/agentmesh/shopify-app")["SecretString"])
    except Exception:  # noqa: BLE001
        raise ApiError(503, "shopify_not_configured", "Shopify one-click install is not set up on this platform yet")


def shopify_start(d, event):
    sub = caller(event)
    store = d["repo"].get_store(path_param(event, "storeId"))
    if not store:
        raise ApiError(404, "store_not_found", "Store not found")
    if store.get("ownerSub") and store["ownerSub"] != sub:
        raise ApiError(409, "already_claimed", "This store has already been claimed")
    shop = str(parse_json_body(event).get("shopDomain", "")).lower().strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", shop):
        raise ApiError(400, "invalid_shop", "Enter your yourshop.myshopify.com address")
    app = _shopify_app(d)
    state = secrets.token_urlsafe(24)
    d["repo"].table.put_item(Item={"PK": f"CONNECT#{state}", "SK": "META", "kind": "shopify", "storeId": store["storeId"], "sub": sub, "email": identity.caller(event).email,
                                   "shop": shop, "ttl": int(time.time()) + 1800})
    q = urllib.parse.urlencode({"client_id": app["client_id"], "scope": "read_products,write_products,read_inventory,read_orders,write_orders",
                                "redirect_uri": f"{api_base(event)}/v1/connectors/shopify/callback", "state": state})
    return respond(200, {"authUrl": f"https://{shop}/admin/oauth/authorize?{q}"})


def shopify_hmac_ok(params: dict, secret: str) -> bool:
    import hashlib
    import hmac as _hmac
    given = params.get("hmac", "")
    msg = "&".join(f"{k}={v}" for k, v in sorted((k, v) for k, v in params.items() if k != "hmac"))
    return _hmac.compare_digest(_hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest(), given)


def shopify_callback(d, event):
    q = event.get("queryStringParameters") or {}
    app = _shopify_app(d)
    if not shopify_hmac_ok(q, app["client_secret"]):
        raise ApiError(400, "invalid_hmac", "Shopify signature check failed")
    gone = d["repo"].table.delete_item(Key={"PK": f"CONNECT#{q.get('state', '')}", "SK": "META"}, ReturnValues="ALL_OLD")
    pend = gone.get("Attributes")
    if not pend or pend.get("kind") != "shopify" or pend.get("shop") != q.get("shop") or int(pend.get("ttl", 0)) < time.time():
        raise ApiError(400, "invalid_state", "This install link expired. Start again from your dashboard.")
    store = d["repo"].get_store(pend["storeId"])
    try:
        r = d["fetch"](f"https://{q['shop']}/admin/oauth/access_token", method="POST", headers={"Content-Type": "application/json"},
                       body=json.dumps({"client_id": app["client_id"], "client_secret": app["client_secret"], "code": q.get("code", "")}).encode())
        token = json.loads(r.text).get("access_token") if r.status == 200 else None
        info = None
        if token:
            sr = d["fetch"](f"https://{q['shop']}/admin/api/{SHOPIFY_VERSION}/shop.json", headers={"X-Shopify-Access-Token": token}, max_bytes=100_000)
            info = json.loads(sr.text).get("shop") if sr.status == 200 else None
    except (UnsafeUrlError, OSError, ValueError):
        raise ApiError(502, "shopify_unreachable", "Could not complete the Shopify install")
    if not info:
        raise ApiError(422, "credentials_rejected", "Shopify did not accept the install")
    if store["domain"] not in {str(info.get("domain", "")).lower().removeprefix("www."), str(info.get("myshopify_domain", "")).lower()}:
        raise ApiError(422, "domain_mismatch", "That Shopify shop does not belong to this website")
    _put_secret(d, f"/agentmesh/stores/{store['storeId']}/shopify", {"shop_domain": q["shop"], "access_token": token})
    d["repo"].update_store(store["storeId"], fulfilmentConnector="shopify", stage="CONNECTED")
    grant_ownership(d, d["repo"].get_store(store["storeId"]), pend["sub"], "shopify_oauth", pend.get("email", ""))
    _start_import(d, store, "shopify")
    return respond(302, None, {"Location": _web(f"/dashboard/?id={store['storeId']}&connected=shopify")})

# ---------------- identity / RBAC ----------------
def me(d, event):
    who = identity.caller(event)
    return respond(200, {"sub": who.sub, "email": who.email, "emailVerified": who.email_verified, "groups": sorted(who.groups),
                         "platformAdmin": who.is_platform_admin, "stores": identity.my_stores(d["repo"], who.sub)})


def members(d, event):
    store, _ = owned_store(d, event, "staff")
    return respond(200, {"members": identity.list_members(d["repo"], store["storeId"])})


def invite(d, event):
    store, _ = owned_store(d, event, "owner")
    b = parse_json_body(event)
    token = identity.create_invite(d["repo"], store, str(b.get("email", "")), str(b.get("role", "staff")), identity.caller(event))
    link = os.environ.get("WEB_ORIGIN", "").rstrip("/") + f"/invite/?token={token}"
    sent = False
    try:  # best effort; the owner can always copy the link
        d["ses"].send_email(Source=os.environ["SES_FROM_EMAIL"], Destination={"ToAddresses": [str(b["email"]).lower()]},
                            Message={"Subject": {"Data": f"You're invited to manage {store.get('name')} on AgentShop"},
                                     "Body": {"Text": {"Data": f"You have been invited as {b.get('role', 'staff')} for {store.get('name')} ({store['domain']}).\n\n"
                                                               f"Accept within 7 days: {link}\n\nSign in with this email address to accept."}}})
        sent = True
    except Exception:  # noqa: BLE001
        pass
    return respond(201, {"inviteUrl": link, "emailed": sent})


def accept(d, event):
    who = identity.caller(event)
    out = identity.accept_invite(d["repo"], path_param(event, "token"), who)
    s = d["repo"].get_store(out["storeId"])
    if s:
        notify.notify(d["repo"], s, "member", f"{who.email} joined as {out['role']}", level="info")
    return respond(200, out)


def member_update(d, event):
    store, me_sub = owned_store(d, event, "owner")
    target = path_param(event, "sub")
    current = identity.get_role(d["repo"], store["storeId"], target)
    if not current:
        raise ApiError(404, "member_not_found", "That person is not a member of this store")
    if event["httpMethod"] == "DELETE":
        if current == "owner" and identity.owner_count(d["repo"], store["storeId"]) <= 1:
            raise ApiError(409, "last_owner", "A store needs at least one owner. Make someone else owner first.")
        identity.remove_member(d["repo"], store["storeId"], target)
        return respond(200, {"removed": target})
    role = str(parse_json_body(event).get("role", ""))
    if current == "owner" and role != "owner" and identity.owner_count(d["repo"], store["storeId"]) <= 1:
        raise ApiError(409, "last_owner", "A store needs at least one owner. Make someone else owner first.")
    m = next(x for x in identity.list_members(d["repo"], store["storeId"]) if x["sub"] == target)
    identity.put_member(d["repo"], store, target, m.get("email", ""), role, me_sub)
    return respond(200, {"sub": target, "role": role})


def handle_check(d, event):
    identity.caller(event)
    raw = str((event.get("queryStringParameters") or {}).get("handle", ""))
    try:
        h = identity.normalize_handle(raw)
    except ApiError as e:
        return respond(200, {"handle": raw, "available": False, "reason": e.message})
    return respond(200, {"handle": h, "available": identity.handle_owner(d["repo"], h) is None})


def handle_claim(d, event):
    store, _ = owned_store(d, event, "owner")
    b = parse_json_body(event)
    if not b.get("handle"):
        return respond(200, {"suggestions": identity.suggest_handles(d["repo"], store)})
    h = identity.claim_handle(d["repo"], store, b["handle"], identity.caller(event))
    notify.notify(d["repo"], store, "handle", f"Your shop name is now {h}", f"People and agents can find you at /s/{h}.", "success")
    get_manifest(d["repo"], d["repo"].get_store(store["storeId"]), d["signer"])
    return respond(200, {"handle": h, "shopPath": f"/s/{h}"})

# ---------------- twin, metrics, notifications, improvements ----------------
def twin(d, event):
    store, _ = owned_store(d, event, "staff")
    s = store
    hist = s.get("readinessHistory") or []
    return respond(200, {
        "source": {"origin": s["origin"] + s.get("basePath", ""), "platform": s.get("platform"), "hostedOn": (s.get("detection") or {}).get("hostedOn"),
                   "connector": s.get("fulfilmentConnector"), "readsVia": "your store API (live stock)" if s.get("fulfilmentConnector") else "public pages and feeds"},
        "sync": {"lastSyncAt": s.get("lastSyncAt"), "lastChanged": s.get("lastSyncChanged"), "lastRemoved": s.get("lastSyncRemoved"),
                 "lastError": s.get("lastSyncError"), "every": "6 hours"},
        "catalogue": {"products": s.get("productCount", 0), "indexedForSearch": s.get("indexedCount")},
        "trust": {"tier": s.get("trustTier"), "handle": s.get("handle"), "verifiedBy": s.get("verifiedBy")},
        "readiness": {"score": (s.get("readiness") or {}).get("score"), "history": hist},
        "canApplyFixes": s.get("fulfilmentConnector") in ("woocommerce", "shopify"),
    })


def store_metrics(d, event):
    store, _ = owned_store(d, event, "staff")
    days = int((event.get("queryStringParameters") or {}).get("days", 14) or 14)
    return respond(200, metrics.series(d["repo"], store["storeId"], days))


def notifications(d, event):
    store, _ = owned_store(d, event, "staff")
    if event["httpMethod"] == "POST":
        ids = parse_json_body(event).get("ids") or [n["id"] for n in notify.feed(d["repo"], store["storeId"], 100) if not n["read"]]
        return respond(200, {"marked": notify.mark_read(d["repo"], store["storeId"], [str(i) for i in ids])})
    items = notify.feed(d["repo"], store["storeId"], 40)
    return respond(200, {"notifications": items, "unread": sum(1 for n in items if not n["read"])})


def _improve_error(e):
    status = {"nothing_to_fix": 409, "not_connected": 409, "already_applied": 409, "not_found": 404, "model_unavailable": 503}.get(e.code, 422)
    return ApiError(status, e.code, str(e))


def improvements(d, event):
    store, _ = owned_store(d, event, "staff")
    from boto3.dynamodb.conditions import Key
    r = d["repo"].table.query(KeyConditionExpression=Key("PK").eq(f"STORE#{store['storeId']}") & Key("SK").begins_with("IMPROVE#"))
    items = sorted(r["Items"], key=lambda i: i.get("createdAt", ""), reverse=True)[:10]
    return respond(200, {"improvements": [{k: i.get(k) for k in ("improvementId", "kind", "status", "changes", "results", "createdAt", "appliedAt")} for i in items]})


def improvement_preview(d, event):
    store, _ = owned_store(d, event, "admin")
    kind = str(parse_json_body(event).get("kind", ""))
    if kind not in improve.KINDS:
        raise ApiError(400, "invalid_kind", f"kind must be one of {', '.join(improve.KINDS)}")
    converse = d["bedrock"].converse if os.environ.get("EXTRACTION_MODEL_ID") and d.get("bedrock") else None
    try:
        return respond(201, improve.preview(d["repo"], store, kind, converse, os.environ.get("EXTRACTION_MODEL_ID", "")))
    except improve.ImproveError as e:
        raise _improve_error(e)


def improvement_apply(d, event):
    store, _ = owned_store(d, event, "admin")
    connector = store.get("fulfilmentConnector")
    if connector not in ("woocommerce", "shopify"):
        raise ApiError(409, "not_connected", "Connect WooCommerce or Shopify to apply fixes with one click")
    secret = json.loads(d["secrets"].get_secret_value(SecretId=f"/agentmesh/stores/{store['storeId']}/{connector}")["SecretString"])
    skus = parse_json_body(event).get("skus")
    try:
        out = improve.apply(d["repo"], store, path_param(event, "improvementId"), secret, d["fetch"], skus if isinstance(skus, list) else None, SHOPIFY_VERSION)
    except improve.ImproveError as e:
        raise _improve_error(e)
    from agentmesh_common.ranking import readiness_report
    fresh = d["repo"].get_store(store["storeId"])
    readiness = readiness_report(fresh, d["repo"].list_products(store["storeId"]))
    d["repo"].update_store(store["storeId"], readiness=readiness)
    notify.notify(d["repo"], fresh, "improvement_applied", f"Applied {out['applied']} fixes to your store",
                  f"{out['failed']} could not be applied. Agent-readiness is now {readiness['score']}/100.", "success" if out["applied"] else "warning")
    return respond(200, {**out, "readiness": readiness["score"]})


ROUTES = {
    ("POST", "/v1/stores/{storeId}/verify/dns/start"): dns_start,
    ("POST", "/v1/stores/{storeId}/verify/dns"): dns_check,
    ("POST", "/v1/stores/{storeId}/connect/woocommerce"): connect_woo,
    ("POST", "/v1/stores/{storeId}/connect/shopify"): connect_shopify,
    ("POST", "/v1/stores/{storeId}/connect/psp"): connect_psp,
    ("POST", "/v1/stores/{storeId}/connect/woocommerce/start"): woo_start,
    ("POST", "/v1/stores/{storeId}/connect/shopify/start"): shopify_start,
    ("POST", "/v1/connectors/woocommerce/callback"): woo_callback,
    ("GET", "/v1/connectors/shopify/callback"): shopify_callback,
    ("GET", "/v1/stores/{storeId}/settings"): settings,
    ("PUT", "/v1/stores/{storeId}/settings"): settings,
    ("GET", "/v1/stores/{storeId}/orders"): list_orders,
    ("POST", "/v1/stores/{storeId}/orders/{orderId}/capture"): capture,
    ("POST", "/v1/stores/{storeId}/orders/{orderId}/refund"): refund,
    ("POST", "/v1/stores/{storeId}/orders/{orderId}/refund/confirm"): refund_confirm,
    ("GET", "/v1/claims/{token}"): claim_info,
    ("GET", "/v1/me"): me,
    ("GET", "/v1/stores/{storeId}/members"): members,
    ("POST", "/v1/stores/{storeId}/members/invite"): invite,
    ("PUT", "/v1/stores/{storeId}/members/{sub}"): member_update,
    ("DELETE", "/v1/stores/{storeId}/members/{sub}"): member_update,
    ("POST", "/v1/invites/{token}/accept"): accept,
    ("GET", "/v1/handles/check"): handle_check,
    ("POST", "/v1/stores/{storeId}/handle"): handle_claim,
    ("GET", "/v1/stores/{storeId}/twin"): twin,
    ("GET", "/v1/stores/{storeId}/metrics"): store_metrics,
    ("GET", "/v1/stores/{storeId}/notifications"): notifications,
    ("POST", "/v1/stores/{storeId}/notifications/read"): notifications,
    ("GET", "/v1/stores/{storeId}/improvements"): improvements,
    ("POST", "/v1/stores/{storeId}/improvements/preview"): improvement_preview,
    ("POST", "/v1/stores/{storeId}/improvements/{improvementId}/apply"): improvement_apply,
}


@api_handler
def lambda_handler(event, context):
    fn = ROUTES.get((event.get("httpMethod", "").upper(), event.get("resource", "")))
    if not fn:
        raise ApiError(404, "not_found", "Route not found")
    return fn(deps(), event)
