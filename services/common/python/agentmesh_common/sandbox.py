"""Sandbox: a private, test-money MCP connector so a merchant can buy from their own store in ChatGPT/Claude.

Nothing here moves money, decrements real stock, or notifies fulfilment. Orders are stored under SBXORDER#.
"""
import secrets
import time

from . import negotiation as neg
from . import metrics, notify
from .directory import ITEMS_SCHEMA, quote_tool
from .mcp import McpServer, ToolError
from .repo import Repo, now_iso
from .service import price_cart, public_product, search_products

TTL_DAYS = 7
MAX_ORDERS = 200


def get_or_create(repo: Repo, store: dict) -> str:
    token = store.get("sandboxToken")
    if token:
        return token
    token = "sbx_" + secrets.token_urlsafe(24)
    repo.table.put_item(Item={"PK": f"SANDBOX#{token}", "SK": "META", "storeId": store["storeId"],
                              "ttl": int(time.time()) + TTL_DAYS * 86400, "createdAt": now_iso()})
    repo.update_store(store["storeId"], sandboxToken=token)
    return token


def resolve(repo: Repo, token: str) -> dict | None:
    r = repo.table.get_item(Key={"PK": f"SANDBOX#{token}", "SK": "META"}).get("Item")
    if not r or int(r.get("ttl", 0)) < time.time():
        return None
    return repo.get_store(r["storeId"])


def list_orders(repo: Repo, store_id: str, limit: int = 20) -> list[dict]:
    from boto3.dynamodb.conditions import Key

    r = repo.table.query(KeyConditionExpression=Key("PK").eq(f"STORE#{store_id}") & Key("SK").begins_with("SBXORDER#"),
                         Limit=limit, ScanIndexForward=False)
    return [{k: v for k, v in i.items() if k not in ("PK", "SK")} for i in r["Items"]]


def build_sandbox_mcp(repo: Repo, signer, store: dict) -> McpServer:
    sid = store["storeId"]
    m = McpServer(f"agentmesh-sandbox-{store['slug']}", "1.0.0",
                  f"TEST MODE for {store.get('name')}. Browse the catalogue, negotiate a quote, and use `buy` to place a test order. "
                  "No real money moves. Tell the user what happened after each step.")

    @m.tool("search_catalog", "Search this store's products by keyword.",
            {"type": "object", "required": ["query"], "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}})
    def search_catalog(a):
        return {"products": search_products(repo.list_products(sid), str(a["query"]), int(a.get("limit", 10)))}

    @m.tool("get_product", "Get one product by SKU.", {"type": "object", "required": ["sku"], "properties": {"sku": {"type": "string"}}})
    def get_product(a):
        p = repo.get_products(sid, [str(a["sku"])]).get(str(a["sku"]))
        if not p or p.get("removed"):
            raise ToolError("Product not found")
        return public_product(p)

    @m.tool("negotiate_quote", "Ask the store's seller agent for a signed 15-minute quote. askPercent is the discount you want; "
            "the seller never goes below the merchant's floor.",
            {"type": "object", "required": ["items"], "properties": {"items": ITEMS_SCHEMA, "askPercent": {"type": "number", "minimum": 0, "maximum": 100}}})
    def negotiate_quote(a):
        return quote_tool(repo, signer, store, a)

    @m.tool("buy", "Place a TEST order (no real money). Pass quoteToken from negotiate_quote to get the negotiated price.",
            {"type": "object", "required": ["items"], "properties": {"items": ITEMS_SCHEMA, "quoteToken": {"type": "string"}}})
    def buy(a):
        if len(list_orders(repo, sid, MAX_ORDERS)) >= MAX_ORDERS:
            raise ToolError("Sandbox order limit reached")
        try:
            lines = price_cart(repo, sid, a["items"])
            list_total = neg.money(neg.total_of(lines))
            total, quote_id = list_total, None
            if a.get("quoteToken"):
                q = neg.verify_quote(a["quoteToken"], signer, store_id=sid)
                if sorted((i["sku"], i["qty"]) for i in q["items"]) != sorted((ln["sku"], ln["qty"]) for ln in lines):
                    raise neg.QuoteError("quote_mismatch", "Cart does not match the quote")
                total, quote_id = neg.money(q["discountedTotal"]), q["quoteId"]
        except neg.QuoteError as e:
            raise ToolError(f"{e.code}: {e}")
        oid = "sbx_ord_" + secrets.token_hex(6)
        repo.table.put_item(Item={"PK": f"STORE#{sid}", "SK": f"SBXORDER#{now_iso()}#{oid}", "orderId": oid, "status": "TEST_PAID",
                                  "total": str(total), "listTotal": str(list_total), "currency": lines[0]["currency"], "quoteId": quote_id,
                                  "items": [{"sku": ln["sku"], "name": ln["name"], "qty": ln["qty"], "unitPrice": ln["unitPrice"]} for ln in lines],
                                  "createdAt": now_iso(), "ttl": int(time.time()) + TTL_DAYS * 86400})
        metrics.record(repo, sid, "sandboxOrders")
        notify.notify(repo, store, "test_order", f"Test order received: {total} {lines[0]['currency']}",
                      "An AI agent placed a test order through your private connector. No money moved.", "success")
        return {"orderId": oid, "status": "TEST_PAID", "total": str(total), "currency": lines[0]["currency"],
                "saved": str(list_total - total), "note": "Test order. No money moved and stock was not changed.",
                "whatHappensLive": "A real order would be paid in USDC (x402) or by card, then pushed to your store dashboard."}

    return m
