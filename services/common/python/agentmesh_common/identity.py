"""Identity and RBAC for merchants.

Who you are comes from Cognito (email/password or Google), verified by the API Gateway Cognito authorizer.
What you may do is decided here:

* Platform role (Cognito group): `platform-admins` may act on any store (support). Everyone else is a merchant.
* Store role (DynamoDB membership): owner > admin > staff.
    staff  - view settings, orders, readiness
    admin  - change settings, connect platforms and payment providers, capture and refund
    owner  - everything, plus manage members and the shop handle
  A store's first owner is whoever proves control of the domain (DNS, WooCommerce key, Shopify install).
* Shop handle: each verified store can claim one unique, human-friendly handle (shopagent.tech/s/<handle>).
"""
import re
import secrets
import time

from .api import ApiError
from .repo import Repo, now_iso

ROLES = {"staff": 1, "admin": 2, "owner": 3}
PLATFORM_ADMINS = "platform-admins"
INVITE_TTL = 7 * 86400

HANDLE_RE = re.compile(r"^[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){2,29}$")
# Names kept for the platform. Only platform admins can assign them (e.g. to our own showcase shops).
RESERVED_GROUPS = {
    "brand": "shopagent shop-agent shopagenttech agentshop agentmesh agent-shop agent-mesh agentshoptech official verified team staff hq",
    "routes": "s shop shops store stores account accounts dashboard settings me profile login logout signin signup register auth oauth "
              "callback claim invite invites admin new create edit delete search discover explore directory categories category cart checkout "
              "orders order pay payments billing pricing plans home index about contact help support faq docs blog news press careers jobs "
              "legal terms privacy cookies security abuse report status",
    "staff": "administrator root superuser sysadmin moderator mod owner support-team help-desk helpdesk customer-service",
    "infra": "api app apps www mail email smtp imap ftp cdn static assets img images media files download downloads dev staging stage "
             "prod production test testing demo sandbox beta alpha preview localhost mcp sdk x402 webhook webhooks graphql rss",
    "brands": "amazon aws google apple microsoft meta facebook instagram whatsapp tiktok x twitter openai chatgpt claude anthropic gemini "
              "perplexity copilot shopify woocommerce wordpress wix squarespace bigcommerce stripe paypal visa mastercard amex coinbase "
              "circle usdc tether ethereum bitcoin base solana celo",
    "misc": "null undefined none nil true false void anonymous unknown everyone all",
}
RESERVED = {w for words in RESERVED_GROUPS.values() for w in words.split()}
RESERVED_PREFIXES = ("shopagent-", "agentshop-", "agentmesh-", "official-", "admin-", "support-")


class Caller:
    def __init__(self, sub: str, email: str, email_verified: bool, groups: set[str]):
        self.sub, self.email, self.email_verified, self.groups = sub, email, email_verified, groups

    @property
    def is_platform_admin(self) -> bool:
        return PLATFORM_ADMINS in self.groups


def caller(event: dict) -> Caller:
    claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}
    if not claims.get("sub"):
        raise ApiError(401, "unauthorized", "Sign in required")
    raw = claims.get("cognito:groups") or ""
    groups = set(raw if isinstance(raw, list) else re.split(r"[,\s]+", str(raw).strip("[]"))) - {""}
    return Caller(claims["sub"], str(claims.get("email", "")).lower(), str(claims.get("email_verified", "")).lower() == "true", groups)


# ---------------- membership ----------------
def get_role(repo: Repo, store_id: str, sub: str) -> str | None:
    m = repo.table.get_item(Key={"PK": f"STORE#{store_id}", "SK": f"MEMBER#{sub}"}).get("Item")
    if m:
        return m["role"]
    s = repo.get_store(store_id)  # stores claimed before memberships existed
    return "owner" if s and s.get("ownerSub") == sub else None


def put_member(repo: Repo, store: dict, sub: str, email: str, role: str, added_by: str) -> None:
    if role not in ROLES:
        raise ApiError(400, "invalid_role", "Role must be owner, admin or staff")
    item = {"storeId": store["storeId"], "sub": sub, "email": email, "role": role, "addedBy": added_by, "addedAt": now_iso()}
    repo.table.put_item(Item={"PK": f"STORE#{store['storeId']}", "SK": f"MEMBER#{sub}", **item})
    repo.table.put_item(Item={"PK": f"USER#{sub}", "SK": f"STORE#{store['storeId']}", **item, "storeName": store.get("name"),
                              "domain": store.get("domain"), "handle": store.get("handle")})


def remove_member(repo: Repo, store_id: str, sub: str) -> None:
    repo.table.delete_item(Key={"PK": f"STORE#{store_id}", "SK": f"MEMBER#{sub}"})
    repo.table.delete_item(Key={"PK": f"USER#{sub}", "SK": f"STORE#{store_id}"})


def list_members(repo: Repo, store_id: str) -> list[dict]:
    from boto3.dynamodb.conditions import Key

    r = repo.table.query(KeyConditionExpression=Key("PK").eq(f"STORE#{store_id}") & Key("SK").begins_with("MEMBER#"))
    return [{k: i[k] for k in ("sub", "email", "role", "addedAt") if k in i} for i in r["Items"]]


def my_stores(repo: Repo, sub: str) -> list[dict]:
    from boto3.dynamodb.conditions import Key

    r = repo.table.query(KeyConditionExpression=Key("PK").eq(f"USER#{sub}") & Key("SK").begins_with("STORE#"))
    return [{k: i.get(k) for k in ("storeId", "storeName", "domain", "handle", "role")} for i in r["Items"]]


def require(repo: Repo, event: dict, store_id: str, min_role: str) -> tuple[dict, Caller, str]:
    """Return (store, caller, effective role) or raise 401/403/404. Platform admins act as owners."""
    who = caller(event)
    store = repo.get_store(store_id)
    if not store:
        raise ApiError(404, "store_not_found", "Store not found")
    role = "owner" if who.is_platform_admin else get_role(repo, store_id, who.sub)
    if not role:
        raise ApiError(403, "not_a_member", "You do not have access to this store")
    if ROLES[role] < ROLES[min_role]:
        raise ApiError(403, "insufficient_role", f"This needs the {min_role} role; you are {role}")
    return store, who, role


def owner_count(repo: Repo, store_id: str) -> int:
    return sum(1 for m in list_members(repo, store_id) if m["role"] == "owner")


# ---------------- invites ----------------
def create_invite(repo: Repo, store: dict, email: str, role: str, by: Caller) -> str:
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}", email):
        raise ApiError(400, "invalid_email", "Enter a valid email address")
    if role not in ("admin", "staff"):
        raise ApiError(400, "invalid_role", "Invite as admin or staff; ownership is transferred, not invited")
    token = "inv_" + secrets.token_urlsafe(24)
    repo.table.put_item(Item={"PK": f"INVITE#{token}", "SK": "META", "storeId": store["storeId"], "email": email, "role": role,
                              "invitedBy": by.sub, "createdAt": now_iso(), "ttl": int(time.time()) + INVITE_TTL})
    return token


def accept_invite(repo: Repo, token: str, who: Caller) -> dict:
    inv = repo.table.get_item(Key={"PK": f"INVITE#{token}", "SK": "META"}).get("Item")
    if not inv or int(inv.get("ttl", 0)) < time.time():
        raise ApiError(404, "invite_not_found", "This invite is invalid or has expired")
    if not who.email_verified or who.email != inv["email"]:
        raise ApiError(403, "wrong_account", f"This invite is for {inv['email']}. Sign in with that verified email.")
    store = repo.get_store(inv["storeId"])
    current = get_role(repo, store["storeId"], who.sub)
    if not current or ROLES[current] < ROLES[inv["role"]]:
        put_member(repo, store, who.sub, who.email, inv["role"], inv["invitedBy"])
    repo.table.delete_item(Key={"PK": f"INVITE#{token}", "SK": "META"})
    return {"storeId": store["storeId"], "role": get_role(repo, store["storeId"], who.sub)}


# ---------------- handles ----------------
def is_reserved(h: str) -> bool:
    return h in RESERVED or h.startswith(RESERVED_PREFIXES)


def normalize_handle(raw: str, allow_reserved: bool = False) -> str:
    h = str(raw or "").strip().lower()
    if not HANDLE_RE.match(h):
        raise ApiError(400, "invalid_handle", "Use 3-30 lowercase letters, numbers or single hyphens, starting and ending with a letter or number")
    if is_reserved(h) and not allow_reserved:
        raise ApiError(409, "handle_reserved", "That name is reserved")
    return h


def handle_owner(repo: Repo, handle: str) -> str | None:
    i = repo.table.get_item(Key={"PK": f"HANDLE#{handle}", "SK": "LOCK"}).get("Item")
    return i["storeId"] if i else None


def suggest_handles(repo: Repo, store: dict, limit: int = 3) -> list[str]:
    base = re.sub(r"[^a-z0-9]+", "-", str(store.get("domain", "")).split(".")[0].lower()).strip("-")[:24] or "shop"
    out = []
    for c in (base, f"{base}-shop", f"{base}-store", f"{base}-official", f"{base}-{secrets.randbelow(900) + 100}"):
        try:
            c = normalize_handle(c)
        except ApiError:
            continue
        if not handle_owner(repo, c):
            out.append(c)
        if len(out) >= limit:
            break
    return out


def claim_handle(repo: Repo, store: dict, raw: str, by: Caller) -> str:
    """Atomically take a handle (first come, first served) and release the store's previous one."""
    if store.get("trustTier") != "TIER_2_DOMAIN_VERIFIED":
        raise ApiError(409, "verify_first", "Verify your domain before claiming a shop name")
    h = normalize_handle(raw, allow_reserved=by.is_platform_admin)
    if store.get("handle") == h:
        return h
    c = repo.client
    tx = [{"Put": {"TableName": repo.table_name, "Item": {"PK": f"HANDLE#{h}", "SK": "LOCK", "storeId": store["storeId"], "claimedBy": by.sub,
                                                          "claimedAt": now_iso()},
                   "ConditionExpression": "attribute_not_exists(PK)"}},
          {"Update": {"TableName": repo.table_name, "Key": {"PK": f"STORE#{store['storeId']}", "SK": "METADATA"},
                      "UpdateExpression": "SET handle = :h, updatedAt = :t", "ExpressionAttributeValues": {":h": h, ":t": now_iso()}}}]
    if store.get("handle"):
        tx.append({"Delete": {"TableName": repo.table_name, "Key": {"PK": f"HANDLE#{store['handle']}", "SK": "LOCK"},
                              "ConditionExpression": "storeId = :s", "ExpressionAttributeValues": {":s": store["storeId"]}}})
    try:
        c.transact_write_items(TransactItems=tx)
    except c.exceptions.TransactionCanceledException as e:
        if (e.response.get("CancellationReasons") or [{}])[0].get("Code") == "ConditionalCheckFailed":
            raise ApiError(409, "handle_taken", "That shop name is taken")
        raise
    for m in list_members(repo, store["storeId"]):  # keep "my stores" in sync
        repo.table.update_item(Key={"PK": f"USER#{m['sub']}", "SK": f"STORE#{store['storeId']}"}, UpdateExpression="SET handle = :h",
                               ExpressionAttributeValues={":h": h})
    return h
