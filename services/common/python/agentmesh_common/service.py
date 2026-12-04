"""Business logic shared by the REST handlers and both MCP servers."""
import os
import time
from decimal import Decimal

from . import negotiation as neg
from .repo import Repo, now_iso
from .signing import Signer, sign_document

TIER_1, TIER_2 = "TIER_1_UNCLAIMED", "TIER_2_DOMAIN_VERIFIED"
MANIFEST_TTL = 7 * 86400


def api_base(event: dict | None = None) -> str:
    """Public API base URL. Env override, else derived from the API Gateway request."""
    env = os.environ.get("PUBLIC_API_BASE")
    if env:
        return env.rstrip("/")
    rc = (event or {}).get("requestContext") or {}
    if rc.get("domainName"):
        stage = rc.get("stage", "")
        custom = "execute-api" not in rc["domainName"]
        return f"https://{rc['domainName']}" + ("" if custom or not stage else f"/{stage}")
    return ""


def endpoints(base: str, store_id: str) -> dict:
    root = f"{base}/v1/agents/{store_id}"
    return {"agentEndpoint": root, "mcpEndpoint": f"{root}/mcp", "catalogEndpoint": f"{root}/catalog",
            "quoteEndpoint": f"{root}/quote", "ordersEndpoint": f"{root}/orders",
            "manifestEndpoint": f"{root}/.well-known/agent.json"}


def payment_rails(store: dict) -> list[str]:
    rails = []
    if store.get("payoutWallet") or os.environ.get("PLATFORM_ESCROW_WALLET"):
        rails.append("x402")
    if store.get("paymentConnectorId") and store.get("trustTier") == TIER_2:
        rails.append(store.get("pspProvider", "stripe"))
    return rails


def x402_pay_to(store: dict) -> tuple[str, bool]:
    """(wallet, escrow). Only domain-verified stores with their own wallet get paid directly;
    everything else pays into the platform escrow wallet until the merchant claims the store."""
    if store.get("trustTier") == TIER_2 and store.get("payoutWallet"):
        return store["payoutWallet"], False
    return os.environ.get("PLATFORM_ESCROW_WALLET", ""), True


def build_manifest(store: dict, signer: Signer, now: int | None = None) -> dict:
    now = now or int(time.time())
    ep = endpoints(store["apiBase"], store["storeId"])
    doc = {
        "schemaVersion": "1.0", "storeId": store["storeId"], "storeName": store.get("name", store["domain"]),
        "domain": store["domain"], "origin": store["origin"], "platform": store.get("platform"),
        **ep, "trustTier": store.get("trustTier", TIER_1), "paymentRails": payment_rails(store),
        "x402": {"network": os.environ.get("X402_NETWORK", "eip155:84532"), "asset": "USDC",
                 "payTo": x402_pay_to(store)[0], "escrow": x402_pay_to(store)[1]},
        "currency": store.get("currency", "USD"), "issuedAt": now, "expiresAt": now + MANIFEST_TTL,
        **({"handle": store["handle"], "shopMcpEndpoint": f"{store['apiBase']}/v1/shops/{store['handle']}/mcp"} if store.get("handle") else {}),
    }
    return sign_document(doc, signer)


def get_manifest(repo: Repo, store: dict, signer: Signer, now: int | None = None) -> dict:
    """Return the cached signed manifest, re-signing when trust/rails changed or it nears expiry."""
    now = now or int(time.time())
    r = repo.table.get_item(Key={"PK": f"STORE#{store['storeId']}", "SK": "MANIFEST"})
    cached = r.get("Item", {}).get("doc")
    if cached and int(cached["expiresAt"]) - now > 86400 and cached["trustTier"] == store.get("trustTier") \
            and cached["paymentRails"] == payment_rails(store) and cached["storeName"] == store.get("name") \
            and cached.get("x402", {}).get("payTo") == x402_pay_to(store)[0] and cached.get("handle") == store.get("handle"):
        return _unwrap(cached)
    doc = build_manifest(store, signer, now)
    repo.table.put_item(Item={"PK": f"STORE#{store['storeId']}", "SK": "MANIFEST", "doc": doc})
    return doc


def _unwrap(v):
    if isinstance(v, Decimal):
        return int(v)
    if isinstance(v, dict):
        return {k: _unwrap(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_unwrap(x) for x in v]
    return v


def require_live_store(repo: Repo, store_id: str) -> dict:
    from .api import ApiError

    s = repo.get_store(store_id)
    if not s:
        raise ApiError(404, "store_not_found", "Store not found")
    if s.get("ingestionStatus") not in ("COMPLETE",):
        raise ApiError(409, "store_not_ready", f"Store ingestion is {s.get('ingestionStatus', 'UNKNOWN')}")
    return s


def price_cart(repo: Repo, store_id: str, items: list[dict]) -> list[dict]:
    if not isinstance(items, list):
        raise neg.QuoteError("invalid_cart", "items must be a list")
    skus = [i.get("sku") for i in items if isinstance(i, dict) and isinstance(i.get("sku"), str)]
    catalog = repo.get_products(store_id, skus)
    lines = neg.price_lines([i for i in items if isinstance(i, dict)], catalog)
    for ln in lines:
        ln["tracksStock"] = catalog[ln["sku"]].get("stockCount") is not None
    return lines


def make_quote(repo: Repo, signer: Signer, store: dict, items: list[dict], ask_percent=None,
               buyer_ref: str = "") -> dict:
    lines = price_cart(repo, store["storeId"], items)
    decision = neg.evaluate(neg.Policy.from_store(store), lines, ask_percent)
    issued = neg.issue_quote(store_id=store["storeId"], lines=lines, decision=decision, signer=signer,
                             buyer_ref=buyer_ref)
    q = issued["quote"]
    repo.table.put_item(Item={"PK": f"STORE#{store['storeId']}", "SK": f"QUOTE#{q['quoteId']}", **q,
                              "ttl": int(q["expiresAt"]) + 86400, "createdAt": now_iso()})
    return {**issued, "reasons": decision.reasons, "eligibleDiscountPercent": str(decision.eligible_percent)}


def public_product(p: dict) -> dict:
    return {"sku": p["sku"], "name": p["name"], "description": p.get("description", ""),
            "price": p.get("priceMin"), "currency": p.get("priceCurrency", "USD"),
            "variants": p.get("variants", []), "images": p.get("images", []),
            "inStock": bool(p.get("inStock", True)), "stockCount": p.get("stockCount")}


def search_products(products: list[dict], query: str, limit: int = 10) -> list[dict]:
    """Lexical fallback search used by per-store catalogs (the directory uses vectors)."""
    terms = [t for t in query.lower().split() if t]
    scored = []
    for p in products:
        if p.get("removed"):
            continue
        hay = f"{p['name']} {p.get('description', '')}".lower()
        score = sum(hay.count(t) + (3 if t in p["name"].lower() else 0) for t in terms) if terms else 1
        if score:
            scored.append((score, p))
    scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    return [{**public_product(p), "relevance": s} for s, p in scored[:max(1, min(limit, 50))]]
