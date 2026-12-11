"""Directory search + the two MCP servers (per-store and platform directory)."""
import json
from typing import Callable

from . import negotiation as neg
from . import metrics, ranking
from .mcp import McpServer, ToolError
from .repo import Repo
from .service import (TIER_1, endpoints, get_manifest, make_quote, payment_rails, price_cart, public_product,
                      search_products)
from .signing import Signer

Embedder = Callable[[str], list[float]]

ITEMS_SCHEMA = {"type": "array", "minItems": 1, "maxItems": 50, "items": {
    "type": "object", "required": ["sku", "qty"],
    "properties": {"sku": {"type": "string"}, "qty": {"type": "integer", "minimum": 1}}}}


def _dedupe(hits: list[dict]) -> list[dict]:
    best: dict[tuple, dict] = {}
    for h in hits:
        k = (h["storeId"], h["sku"])
        if k not in best or h.get("embeddedAt", 0) > best[k].get("embeddedAt", 0):
            best[k] = h
    return sorted(best.values(), key=lambda h: -(h.get("score") or 0))


class Directory:
    """Semantic search over all stores. Falls back to lexical search if no vector index is configured."""

    def __init__(self, repo: Repo, oss=None, embedder: Embedder | None = None):
        self.repo, self.oss, self.embedder = repo, oss, embedder

    def _stores(self, store_ids: list[str] | None = None) -> dict[str, dict]:
        if store_ids:
            return {sid: s for sid in store_ids if (s := self.repo.get_store(sid)) and s.get("ingestionStatus") == "COMPLETE"}
        out, key = {}, None
        while len(out) < 200:
            items, key = self.repo.list_complete_stores(100, key)
            out.update({s["storeId"]: s for s in items if s.get("ingestionStatus") == "COMPLETE"})
            if not key:
                break
        return out

    def product_hits(self, query: str, k: int = 20, store_ids: list[str] | None = None) -> list[dict]:
        stores = self._stores(store_ids)
        hits: list[dict] = []
        if self.oss and self.embedder:
            try:
                raw = self.oss.knn(self.embedder(query), k=min(k * 3, 100), store_ids=list(stores) if store_ids else None)
                hits = [{**h, "price": str(h.get("priceMin")), "currency": h.get("currency", "USD")}
                        for h in _dedupe(raw) if h["storeId"] in stores]
            except Exception:  # noqa: BLE001 - degrade to lexical rather than fail discovery
                hits = []
        if not hits:
            for sid, s in list(stores.items())[:50]:
                for p in search_products(self.repo.list_products(sid), query, 5):
                    hits.append({"storeId": sid, "sku": p["sku"], "name": p["name"], "price": p["price"],
                                 "currency": p["currency"], "inStock": p["inStock"], "score": float(p.get("relevance", 1.0))})
        for h in hits:
            s = stores.get(h["storeId"], {})
            h["storeName"], h["trustTier"] = s.get("name", h.get("storeName", "")), s.get("trustTier", TIER_1)
        return hits[:k]

    def ranked(self, query: str, store_ids: list[str] | None = None, limit: int = 20) -> list[dict]:
        """MeshRank-ordered offers with a full score breakdown (see ranking.py)."""
        raw = self.product_hits(query, max(limit * 3, 30), store_ids)
        stores = self._stores(store_ids)
        hits = [ranking.Hit(stores[h["storeId"]], h["sku"], h["name"], float(h["price"] or 0), h.get("currency", "USD"),
                            bool(h.get("inStock", True)), float(h.get("score") or 0)) for h in raw if h["storeId"] in stores]
        meta = {(h["storeId"], h["sku"]): h for h in raw}
        out = []
        for r in ranking.rank(hits):
            h = meta[(r["storeId"], r["sku"])]
            out.append({**r, "storeName": h.get("storeName"), "trustTier": h.get("trustTier"), "inStock": bool(h.get("inStock", True))})
        return out[:limit]

    def discover_stores(self, query: str, max_results: int = 10, explain: bool = False) -> list[dict]:
        stores = self._stores()
        by_store: dict[str, dict] = {}
        for r in self.ranked(query, None, 60):
            e = by_store.setdefault(r["storeId"], {"storeId": r["storeId"], "matchingProducts": [], "ranking": {
                "score": r["score"], "why": r["why"], **({"factors": r["factors"]} if explain else {})}})
            if len(e["matchingProducts"]) < 3:
                e["matchingProducts"].append({"sku": r["sku"], "name": r["name"], "price": f"{r['price']:.2f}", "currency": r["currency"], "inStock": r["inStock"]})
        out = []
        for sid, e in by_store.items():
            s = stores.get(sid)
            if s:
                out.append({**e, "relevance": e["ranking"]["score"], "name": s.get("name"), "domain": s.get("domain"), "trustTier": s.get("trustTier"),
                            "agentReadiness": (s.get("readiness") or {}).get("score"), "paymentRails": payment_rails(s),
                            **{k: v for k, v in endpoints(s["apiBase"], sid).items() if k in ("mcpEndpoint", "manifestEndpoint")}})
        out.sort(key=lambda x: -x["ranking"]["score"])
        out = out[:max(1, min(max_results, 25))]
        metrics.record_many(self.repo, [s["storeId"] for s in out], "impressions")
        return out

    def compare_products(self, query: str, store_ids: list[str] | None = None, limit: int = 20, sort: str = "best") -> list[dict]:
        """sort='best' uses MeshRank; sort='price' is cheapest-first among in-stock matches."""
        if sort == "price":
            hits = [h for h in self.product_hits(query, limit * 2, store_ids) if h.get("inStock", True)]
            hits.sort(key=lambda h: (float(h["price"] or 0), h["storeName"]))
            return [{k: h.get(k) for k in ("storeId", "storeName", "trustTier", "sku", "name", "price", "currency", "score")} for h in hits[:limit]]
        offers = [{"storeId": r["storeId"], "storeName": r["storeName"], "trustTier": r["trustTier"], "sku": r["sku"], "name": r["name"],
                   "price": f"{r['price']:.2f}", "currency": r["currency"], "score": r["score"], "ranking": {"factors": r["factors"], "why": r["why"]}}
                  for r in self.ranked(query, store_ids, limit) if r["inStock"]]
        metrics.record_many(self.repo, [o["storeId"] for o in offers], "impressions")
        return offers


def _store_or_error(repo: Repo, store_id: str) -> dict:
    s = repo.get_store(store_id)
    if not s or s.get("ingestionStatus") != "COMPLETE":
        raise ToolError(f"Store {store_id} not found or not ready")
    return s


def quote_tool(repo: Repo, signer: Signer, store: dict, args: dict) -> dict:
    try:
        return make_quote(repo, signer, store, args["items"], args.get("askPercent"), str(args.get("buyerRef", "")))
    except neg.QuoteError as e:
        raise ToolError(f"{e.code}: {e}")


def build_store_mcp(repo: Repo, signer: Signer, store: dict) -> McpServer:
    sid = store["storeId"]
    m = McpServer(f"agentmesh-store-{store['slug']}", "1.0.0",
                  f"Shop at {store.get('name')} ({store['domain']}). Trust tier: {store.get('trustTier')}. "
                  "Verify the signed manifest before paying amounts above your trust threshold.")

    @m.tool("search_catalog", "Search this store's products by keyword.",
            {"type": "object", "required": ["query"], "properties": {
                "query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}})
    def search_catalog(a):
        metrics.record(repo, sid, "searches")
        return {"products": search_products(repo.list_products(sid), str(a["query"]), int(a.get("limit", 10)))}

    @m.tool("get_product", "Get one product by SKU, including variants and stock.",
            {"type": "object", "required": ["sku"], "properties": {"sku": {"type": "string"}}})
    def get_product(a):
        p = repo.get_products(sid, [str(a["sku"])]).get(str(a["sku"]))
        if not p or p.get("removed"):
            raise ToolError("Product not found")
        metrics.record(repo, sid, "productViews")
        return public_product(p)

    @m.tool("negotiate_quote", "Ask the seller for a signed, 15-minute quote with any bundle/quantity discount. "
            "askPercent is the discount you want; the seller never goes below the merchant floor.",
            {"type": "object", "required": ["items"], "properties": {
                "items": ITEMS_SCHEMA, "askPercent": {"type": "number", "minimum": 0, "maximum": 100},
                "buyerRef": {"type": "string"}}})
    def negotiate_quote(a):
        metrics.record(repo, sid, "quotes")
        return quote_tool(repo, signer, store, a)

    @m.tool("create_checkout", "Get everything needed to pay: the orders endpoint, request body, accepted rails "
            "and the exact total. POST the body to ordersEndpoint; an HTTP 402 response carries x402 payment terms.",
            {"type": "object", "required": ["items"], "properties": {
                "items": ITEMS_SCHEMA, "quoteToken": {"type": "string"}, "buyerEmail": {"type": "string"}}})
    def create_checkout(a):
        try:
            lines = price_cart(repo, sid, a["items"])
        except neg.QuoteError as e:
            raise ToolError(f"{e.code}: {e}")
        total = neg.money(neg.total_of(lines))
        body = {"items": [{"sku": ln["sku"], "qty": ln["qty"]} for ln in lines]}
        if a.get("quoteToken"):
            body["quoteToken"] = a["quoteToken"]
            try:
                total = neg.money(neg.verify_quote(a["quoteToken"], signer, store_id=sid)["discountedTotal"])
            except neg.QuoteError as e:
                raise ToolError(f"{e.code}: {e}")
        if a.get("buyerEmail"):
            body["buyerEmail"] = a["buyerEmail"]
        metrics.record(repo, sid, "checkouts")
        return {"ordersEndpoint": endpoints(store["apiBase"], sid)["ordersEndpoint"], "method": "POST", "body": body,
                "total": str(total), "currency": lines[0]["currency"], "paymentRails": payment_rails(store),
                "trustTier": store.get("trustTier"), "protocol": "x402 v2: expect 402 + PAYMENT-REQUIRED header"}

    return m


def build_directory_mcp(repo: Repo, signer: Signer, directory: Directory, graph_provider=None) -> McpServer:
    """`graph_provider` returns the read-only trust graph (or None while no snapshot exists). The graph tools are
    always listed so clients see a stable tool set; without a snapshot they say so instead of guessing."""
    m = McpServer("agentmesh-directory", "1.0.0",
                  "Discover AgentMesh stores, compare prices across them, and request signed quotes.")

    @m.tool("discover_stores", "Find stores that sell something matching a natural-language query, ranked by MeshRank "
            "(relevance, agent-readiness, trust, availability, price). Set explain=true for the full factor breakdown.",
            {"type": "object", "required": ["query"], "properties": {
                "query": {"type": "string"}, "maxResults": {"type": "integer", "minimum": 1, "maximum": 25},
                "explain": {"type": "boolean"}}})
    def discover_stores(a):
        return {"stores": directory.discover_stores(str(a["query"]), int(a.get("maxResults", 10)), bool(a.get("explain", False)))}

    @m.tool("compare_products", "Compare matching in-stock products across stores. sort=best (default) uses MeshRank and explains "
            "each score; sort=price is cheapest first.",
            {"type": "object", "required": ["query"], "properties": {
                "query": {"type": "string"}, "storeIds": {"type": "array", "items": {"type": "string"}},
                "sort": {"type": "string", "enum": ["best", "price"]}}})
    def compare_products(a):
        return {"offers": directory.compare_products(str(a["query"]), a.get("storeIds"), 20, str(a.get("sort", "best")))}

    @m.tool("request_negotiation", "Ask a store's seller agent for a signed quote for a cart.",
            {"type": "object", "required": ["storeId", "items"], "properties": {
                "storeId": {"type": "string"}, "items": ITEMS_SCHEMA,
                "askPercent": {"type": "number", "minimum": 0, "maximum": 100}, "buyerRef": {"type": "string"}}})
    def request_negotiation(a):
        metrics.record(repo, str(a["storeId"]), "quotes")
        return quote_tool(repo, signer, _store_or_error(repo, str(a["storeId"])), a)

    @m.tool("get_store_manifest", "Get the store's KMS-signed agent.json manifest (verify with the AgentMesh public key).",
            {"type": "object", "required": ["storeId"], "properties": {"storeId": {"type": "string"}}})
    def get_store_manifest(a):
        return get_manifest(repo, _store_or_error(repo, str(a["storeId"])), signer)

    def _graph():
        g = graph_provider() if graph_provider else None
        if g is None:
            raise ToolError("The trust graph is not ready yet (it is rebuilt daily). Use discover_stores and get_store_manifest instead.")
        return g

    @m.tool("store_trust_profile", "Evidence behind a store's trust, from real purchases: distinct and repeat buyers, refund rate, "
            "other stores its buyers also use, and the shortest chain of purchases linking it to a domain-verified store. "
            "Buyer identities are never included. Data is refreshed daily.",
            {"type": "object", "required": ["storeId"], "properties": {"storeId": {"type": "string"}}})
    def store_trust_profile(a):
        profile = _graph().store_profile(str(a["storeId"])[:80])
        if not profile:
            raise ToolError("Store not found in the trust graph (it may be newer than the last daily rebuild).")
        return profile

    @m.tool("find_same_product", "Find the same physical product across stores by GTIN (UPC/EAN), cheapest in-stock first. "
            "More reliable than comparing product names.",
            {"type": "object", "required": ["gtin"], "properties": {
                "gtin": {"type": "string", "description": "8 to 14 digits"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}})
    def find_same_product(a):
        offers = _graph().offers_by_gtin(str(a["gtin"])[:20], int(a.get("limit", 25)))
        for o in offers:
            if o.get("storeId"):
                metrics.record(repo, o["storeId"], "impressions")
        return {"offers": offers}

    return m


def mcp_http(server: McpServer, body: str) -> dict:
    """Wrap McpServer.handle as an API Gateway proxy response."""
    from .api import respond

    status, payload = server.handle(body or "")
    return respond(status, payload)


__all__ = ["Directory", "build_store_mcp", "build_directory_mcp", "mcp_http", "json"]
