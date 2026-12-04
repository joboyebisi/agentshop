"""MeshRank: explainable ranking of stores and products for AI agents.

final = 0.50 relevance + 0.20 readiness + 0.15 authority + 0.10 availability + 0.05 price

* relevance    how well the item matches the query (vector similarity, or lexical fallback).
* readiness    a transparent 0-100 checklist of what agents need: GTIN, brand, images, description, stock,
               structured data, verified domain, payment rails... Each missing item names its fix.
* authority    TrustRank-style personalised PageRank over real purchases. Verified stores are the trusted seeds;
               trust flows to buyers they served and on to other stores those buyers use, and fades with distance.
               Fake buyers and fake stores with no path from the trusted core earn nothing.
* availability in stock and recently synced.
* price        cheaper than comparable offers in the same result set.

Every result carries its full breakdown so a merchant (or an agent) can see exactly why it ranked where it did.
"""
import math
import time
from dataclasses import dataclass

WEIGHTS = {"relevance": 0.50, "readiness": 0.20, "authority": 0.15, "availability": 0.10, "price": 0.05}
TIER_2 = "TIER_2_DOMAIN_VERIFIED"
STRUCTURED = {"json-ld", "microdata", "woocommerce-api", "shopify-admin-api", "api"}


# ------------------------------------------------------------------ readiness (static checklist)
def _frac(products: list[dict], pred) -> tuple[float, int]:
    n = len(products) or 1
    ok = sum(1 for p in products if pred(p))
    return ok / n, len(products) - ok


def readiness_report(store: dict, products: list[dict]) -> dict:
    """0-100 agent-readiness with one entry per factor: earned/max, how many products are affected, and the fix."""
    live = [p for p in products if not p.get("removed")]
    platform = store.get("platform", "html")
    factors: list[dict] = []

    def add(fid, group, label, maxp, ratio, affected, why, fix, **extra):
        factors.append({"id": fid, "group": group, "label": label, "max": maxp, "earned": round(maxp * ratio, 1), "ratio": round(ratio, 3),
                        "affected": affected, "why": why, "fix": fix, **extra})

    r, miss = _frac(live, lambda p: p.get("gtin"))
    add("gtin", "product", "Product identifiers (GTIN/UPC/EAN)", 14, r, miss,
        "Agents match your product against other sellers by GTIN. Products without one are often dropped instead of ranked lower.",
        {"woocommerce": "Add the GTIN/UPC field to each product (WooCommerce 9.2+ has a built-in field) or a GTIN plugin.",
         "shopify": "Fill the Barcode (ISBN, UPC, GTIN) field on each variant.",
         "html": "Add a gtin13 (or gtin12/gtin8) property to each product's JSON-LD."}[platform])
    r, miss = _frac(live, lambda p: p.get("images"))
    add("images", "product", "Product images", 8, r, miss, "Agents show and verify products with images.", "Add at least one image to every product.")
    r, miss = _frac(live, lambda p: len(p.get("description", "")) >= 80)
    add("description", "product", "Descriptive text (80+ characters)", 8, r, miss,
        "Agents match shopper intent against specifications and descriptions, not slogans.", "Write specification-led descriptions: materials, size, use, compatibility.")
    r, miss = _frac(live, lambda p: p.get("priceMin") and p.get("priceCurrency"))
    add("price", "product", "Price and currency", 7, r, miss, "A missing price makes a product impossible to buy.", "Give every product a price and currency.")
    r, miss = _frac(live, lambda p: p.get("stockCount") is not None)
    add("stock", "product", "Live stock counts", 6, r, miss, "Agents avoid recommending items that may be out of stock.",
        "Turn on stock management so quantities are available." if platform != "html" else "Expose availability in JSON-LD (offers.availability) and keep it current.")
    r, miss = _frac(live, lambda p: p.get("brand"))
    add("brand", "product", "Brand", 6, r, miss, "Brand is a core attribute agents filter and rank by.",
        "Set the brand on each product (in JSON-LD: brand.name)." if platform == "html" else "Fill the brand/vendor field on each product.")
    r, miss = _frac(live, lambda p: any(v.get("attributes") for v in p.get("variants", [])))
    add("specs", "product", "Specification attributes (size, colour, material)", 6, r, miss,
        "Attributes let an agent answer 'the blue one in medium' without guessing.", "Add product attributes or variant options.")

    structured_share = (sum(1 for p in live if p.get("extractedBy", "api") in STRUCTURED) / len(live)) if live else 0
    add("structured", "store", "Machine-readable product pages", 8, structured_share, round(len(live) * (1 - structured_share)),
        "Agents read structured data, not page layout. Pages we could only read as text are invisible to most agents.",
        "Add schema.org Product JSON-LD to each product page (name, image, description, sku, gtin, brand, offers).")
    add("verified", "store", "Verified domain", 12, 1.0 if store.get("trustTier") == TIER_2 else 0.0, 1,
        "Agents spend more freely with verified merchants, and only verified stores are paid directly.", "Verify your domain in the dashboard (DNS record, or connect your platform).")
    fresh = 0.0
    if store.get("lastSyncAt"):
        try:
            from datetime import datetime, timezone
            age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(store["lastSyncAt"])).total_seconds() / 3600
            fresh = 1.0 if age_h <= 24 else max(0.0, 1 - (age_h - 24) / 144)
        except ValueError:
            pass
    add("fresh", "store", "Recently synced catalogue", 6, fresh, 1, "Stale prices and stock make agents distrust a store.", "Keep the store reachable so the 6-hour sync can run.")
    rails = 1 + (1 if store.get("paymentConnectorId") else 0)  # USDC (escrow or direct) is always on; a card connector adds a second
    add("rails", "store", "Ways to pay", 8, min(1.0, rails / 2), 1, "More accepted payment methods means more agents can complete a purchase.",
        "Add a card/PayPal/Amazon Pay connector in addition to USDC.")
    add("connected", "store", "Orders flow into your dashboard", 6, 1.0 if store.get("fulfilmentConnector") else 0.0, 1,
        "Connected stores can confirm orders, so agents see fewer failures.", "Connect WooCommerce or Shopify with one click.")
    add("payout", "store", "Payout destination set", 5, 1.0 if store.get("payoutWallet") or store.get("paymentConnectorId") else 0.0, 1,
        "Without a payout destination, agent payments wait in escrow.", "Add a USDC payout wallet or connect a card provider.")

    total = sum(f["max"] for f in factors)
    score = round(100 * sum(f["earned"] for f in factors) / total) if total else 0
    for f in factors:
        f["gain"] = round(f["max"] - f["earned"], 1)
    recs = sorted((f for f in factors if f["gain"] >= 0.5), key=lambda f: -f["gain"])
    return {"score": score, "factors": factors,
            "recommendations": [{"id": f["id"], "title": f["label"], "gain": f["gain"], "affected": f["affected"], "why": f["why"], "fix": f["fix"]} for f in recs]}


# ------------------------------------------------------------------ authority (TrustRank-style PPR)
def personalized_pagerank(edges: dict[tuple[str, str], float], seeds: dict[str, float], d: float = 0.85, iters: int = 80, tol: float = 1e-10) -> dict[str, float]:
    """Power iteration on an undirected weighted graph with a seed-biased teleport (TrustRank). Pure Python, no numpy."""
    adj: dict[str, dict[str, float]] = {}
    for (a, b), w in edges.items():
        if w > 0:
            adj.setdefault(a, {})[b] = adj.get(a, {}).get(b, 0) + w
            adj.setdefault(b, {})[a] = adj.get(b, {}).get(a, 0) + w
    nodes = set(adj) | set(seeds)
    if not nodes:
        return {}
    tot = sum(seeds.values()) or 1.0
    p = {n: seeds.get(n, 0.0) / tot for n in nodes} if seeds else {n: 1 / len(nodes) for n in nodes}
    out = {u: sum(nb.values()) for u, nb in adj.items()}
    r = dict(p)
    for _ in range(iters):
        nxt = {n: (1 - d) * p[n] for n in nodes}
        dangling = sum(r[n] for n in nodes if n not in out)
        for u, nb in adj.items():
            share = d * r[u] / out[u]
            for v, w in nb.items():
                nxt[v] += share * w
        for n in nodes:  # mass at dangling nodes returns to the trusted seeds
            nxt[n] += d * dangling * p[n]
        delta = sum(abs(nxt[n] - r[n]) for n in nodes)
        r = nxt
        if delta < tol:
            break
    return r


def build_purchase_graph(stores: dict[str, dict], orders: list[dict], now: float | None = None, halflife_days: float = 90.0) -> dict[tuple[str, str], float]:
    """Edges buyer<->store from settled orders, hardened against self-dealing, dust and wash trading."""
    now = now or time.time()
    agg: dict[tuple[str, str], float] = {}
    bad: dict[tuple[str, str], float] = {}
    for o in orders:
        s = stores.get(o.get("storeId", ""))
        buyer = o.get("payer") or (("email:" + o["buyerEmail"].lower()) if o.get("buyerEmail") else None)
        if not s or not buyer or o.get("currency") not in ("USD", "USDC"):
            continue
        key = (f"B:{buyer}", f"S:{s['storeId']}")
        if o.get("status") in ("REFUNDED", "REFUND_PENDING"):
            bad[key] = bad.get(key, 0) + 1.0
            continue
        if o.get("status") != "SETTLED":
            continue
        amount = float(o.get("total", 0) or 0)
        email = str(o.get("buyerEmail") or "").lower()
        if amount < 5 or buyer.lower() == str(s.get("payoutWallet", "")).lower() or (email and email.endswith("@" + s.get("domain", "~"))):
            continue  # dust and self-purchases never count
        try:
            from datetime import datetime
            age = max(0.0, (now - datetime.fromisoformat(o["createdAt"]).timestamp()) / 86400)
        except (KeyError, ValueError):
            age = 0.0
        agg[key] = agg.get(key, 0) + math.log1p(amount) * 0.5 ** (age / halflife_days)
    edges = {}
    for key, w in agg.items():
        w = min(w, 5.0)  # a single buyer cannot buy their way to dominance
        edges[key] = max(0.0, w - 2.0 * bad.get(key, 0))
    return edges


def authority_scores(stores: dict[str, dict], orders: list[dict], now: float | None = None) -> dict[str, dict]:
    """Per store: {score 0-1, seeded, buyers, orders, reasons[]}. Seeds are the domain-verified stores."""
    edges = build_purchase_graph(stores, orders, now)
    seeds = {f"S:{sid}": 1.0 for sid, s in stores.items() if s.get("trustTier") == TIER_2}
    ppr = personalized_pagerank(edges, seeds)
    raw = {sid: ppr.get(f"S:{sid}", 0.0) for sid in stores}
    top = max(raw.values()) if raw else 0.0
    out = {}
    for sid, s in stores.items():
        buyers = {a for (a, b), w in edges.items() if b == f"S:{sid}" and w > 0}
        n_orders = sum(1 for o in orders if o.get("storeId") == sid and o.get("status") == "SETTLED")
        score = raw[sid] / top if top else 0.0
        reasons = []
        if s.get("trustTier") == TIER_2:
            reasons.append("Domain-verified stores are the trusted core")
        if buyers:
            reasons.append(f"{len(buyers)} distinct buyer agent{'s' if len(buyers) != 1 else ''} completed purchases")
        if not reasons:
            reasons.append("No verified purchases yet. Authority builds as trusted buyers shop here")
        out[sid] = {"score": round(score, 4), "seeded": s.get("trustTier") == TIER_2, "buyers": len(buyers), "orders": n_orders, "reasons": reasons}
    return out


# ------------------------------------------------------------------ final ranking
@dataclass
class Hit:
    store: dict
    sku: str
    name: str
    price: float
    currency: str
    in_stock: bool
    relevance: float  # raw, any positive scale; normalised across the result set


def _availability(h: Hit, now: float) -> tuple[float, str]:
    if not h.in_stock:
        return 0.0, "out of stock"
    from datetime import datetime
    try:
        age_h = (datetime.fromtimestamp(now).astimezone() - datetime.fromisoformat(h.store["lastSyncAt"])).total_seconds() / 3600
    except (KeyError, ValueError, TypeError):
        return 0.6, "in stock, sync time unknown"
    return (1.0, "in stock, synced within 24h") if age_h <= 24 else (max(0.3, 1 - age_h / 240), f"in stock, last synced {int(age_h)}h ago")


def rank(hits: list[Hit], now: float | None = None, weights: dict | None = None) -> list[dict]:
    """Score and order hits. Returns dicts: {storeId, sku, name, price, score, factors[], why}."""
    now, w = now or time.time(), weights or WEIGHTS
    if not hits:
        return []
    top_rel = max(h.relevance for h in hits) or 1.0
    cheapest: dict[str, float] = {}
    for h in hits:
        if h.relevance >= 0.6 * top_rel and h.in_stock and h.price > 0:
            cheapest[h.name.lower()] = min(cheapest.get(h.name.lower(), h.price), h.price)
    out = []
    for h in hits:
        rel = h.relevance / top_rel
        ready = (h.store.get("readiness") or {}).get("score", 0) / 100
        auth = (h.store.get("authority") or {}).get("score", 0.0)
        avail, avail_note = _availability(h, now)
        best = cheapest.get(h.name.lower())
        price_v = min(1.0, best / h.price) if best and h.price > 0 and h.in_stock else (0.5 if h.price > 0 else 0.0)
        parts = [
            ("relevance", rel, f"matches the query at {rel:.0%} of the best match"),
            ("readiness", ready, f"agent-readiness {int(ready * 100)}/100"),
            ("authority", auth, "; ".join((h.store.get("authority") or {}).get("reasons", [])[:1]) or "no authority yet"),
            ("availability", avail, avail_note),
            ("price", price_v, "cheapest comparable offer" if price_v >= 0.999 else f"{h.price:.2f} vs best {best:.2f}" if best else "no comparable offers"),
        ]
        factors = [{"id": k, "value": round(v, 3), "weight": w[k], "contribution": round(v * w[k], 4), "detail": d} for k, v, d in parts]
        score = round(sum(f["contribution"] for f in factors), 4)
        lead = max(factors, key=lambda f: f["contribution"])
        weakest = min(factors, key=lambda f: f["value"])
        out.append({"storeId": h.store["storeId"], "sku": h.sku, "name": h.name, "price": h.price, "currency": h.currency, "score": score,
                    "factors": factors, "why": f"Strongest signal: {lead['id']} ({lead['detail']}). Weakest: {weakest['id']} ({weakest['detail']})."})
    out.sort(key=lambda x: (-x["score"], x["price"]))
    return out
