"""Trust graph on relate (relatedb.ai): the platform's purchase, trust and catalogue facts as one property graph.

DynamoDB stays the source of truth. A daily job (rank-refresh) rebuilds this graph from it into a single `.rl` file,
uploads it to S3, and the directory opens the snapshot READ-ONLY. relate loads a read-only store once, so a warm
Lambda answers graph questions from memory with no round trip.

Model
    (:Store {id, name, domain, tier, verified, readiness, platform})
    (:Product {key, sku, name, brand, gtin, price, inStock})
    (:Gtin {code})
    (:Buyer {id})                                  id is a one-way hash; emails and wallets never enter the graph
    (:Store)-[:SELLS]->(:Product)-[:HAS_GTIN]->(:Gtin)
    (:Buyer)-[:PURCHASED {orderId, amount, at, status, usd, counted}]->(:Store)

`counted` is the one rule the graph is built on: a settled USD/USDC order of at least 5 USD that is not a self-purchase.
Everything agents can ask is a named, parameterised, read-only query below. There is no free-form Cypher for agents:
the graph holds commercial data about other merchants.
"""
import hashlib
import math
import os
import time
from datetime import datetime
from pathlib import Path

from .log import get_logger, log
from .ranking import TIER_2, personalized_pagerank

logger = get_logger("graph")

GRAPH_KEY = "graph/trust-v1.rl"
DUST_USD = 5.0
HALFLIFE_DAYS = 90.0
PAIR_CAP = 5.0
REFUND_PENALTY = 2.0
CHUNK = 500
ROW_CAP = 200_000  # a read with no LIMIT is refused by design; this bounds the purchase scan


def available() -> bool:
    try:
        import relate  # noqa: F401
        return True
    except ImportError:
        return False


def buyer_hash(payer: str | None, email: str | None) -> str | None:
    raw = payer or (("email:" + email.lower()) if email else None)
    return "b_" + hashlib.sha256(raw.lower().encode()).hexdigest()[:20] if raw else None


def _epoch(iso: str | None) -> float | None:
    try:
        return datetime.fromisoformat(iso).timestamp() if iso else None
    except ValueError:
        return None


def _num(v, default=0.0) -> float:
    try:
        return float(v or default)
    except (TypeError, ValueError):
        return default


def _gtin(v) -> str | None:
    d = "".join(ch for ch in str(v or "") if ch.isdigit())
    return d.lstrip("0") or None if len(d) >= 8 else None  # GTIN-8/12/13/14 compare equal once zero padding is removed


def _chunks(rows: list, n: int = CHUNK):
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


# ------------------------------------------------------------------ build
def build_graph(path: str, stores: dict[str, dict], products: dict[str, list[dict]], orders: list[dict]) -> dict:
    """Write the graph to `path` (a .rl file, replaced if present). Returns counts."""
    import relate
    p = Path(path)
    for f in p.parent.glob(p.name + "*"):
        f.unlink()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = relate.connect(str(p))
    try:
        conn.execute("UNWIND $rows AS r CREATE (:Store {id: r.id, name: r.name, domain: r.domain, tier: r.tier, verified: r.verified, "
                     "readiness: r.readiness, platform: r.platform})",
                     {"rows": [{"id": sid, "name": s.get("name") or sid, "domain": s.get("domain") or "", "tier": s.get("trustTier") or "",
                                "verified": s.get("trustTier") == TIER_2, "readiness": int((s.get("readiness") or {}).get("score", 0)),
                                "platform": s.get("platform") or ""} for sid, s in stores.items()]}) if stores else None
        sells, gtins = [], []
        for sid, plist in products.items():
            if sid not in stores:
                continue
            for pr in plist:
                if pr.get("removed"):
                    continue
                g = _gtin(pr.get("gtin"))
                row = {"store": sid, "key": f"{sid}:{pr['sku']}", "sku": pr["sku"], "name": pr.get("name") or "", "brand": pr.get("brand") or "",
                       "gtin": g or "", "price": _num(pr.get("priceMin", pr.get("price"))), "inStock": bool(pr.get("inStock", True))}
                sells.append(row)
                if g:
                    gtins.append({"key": row["key"], "code": g})
        for ch in _chunks(sells):
            conn.execute("UNWIND $rows AS r MATCH (s:Store {id: r.store}) CREATE (s)-[:SELLS]->(:Product {key: r.key, sku: r.sku, name: r.name, "
                         "brand: r.brand, gtin: r.gtin, price: r.price, inStock: r.inStock})", {"rows": ch})
        for ch in _chunks(sorted({g["code"] for g in gtins})):
            conn.execute("UNWIND $rows AS code CREATE (:Gtin {code: code})", {"rows": ch})
        for ch in _chunks(gtins):
            conn.execute("UNWIND $rows AS r MATCH (p:Product {key: r.key}), (g:Gtin {code: r.code}) CREATE (p)-[:HAS_GTIN]->(g)", {"rows": ch})

        edges, buyers = [], set()
        for o in orders:
            s = stores.get(o.get("storeId", ""))
            b = buyer_hash(o.get("payer"), o.get("buyerEmail"))
            if not s or not b:
                continue
            amount = _num(o.get("total"))
            usd = o.get("currency") in ("USD", "USDC")
            email = str(o.get("buyerEmail") or "").lower()
            self_buy = (str(o.get("payer") or "").lower() == str(s.get("payoutWallet", "")).lower() and bool(o.get("payer"))) or \
                       bool(email and email.endswith("@" + s.get("domain", "~")))
            counted = usd and o.get("status") == "SETTLED" and amount >= DUST_USD and not self_buy
            buyers.add(b)
            edges.append({"b": b, "s": s["storeId"], "id": str(o.get("orderId", "")), "amount": amount, "at": _epoch(o.get("createdAt")),
                          "status": o.get("status") or "", "usd": usd, "counted": counted})
        for ch in _chunks(sorted(buyers)):
            conn.execute("UNWIND $rows AS id CREATE (:Buyer {id: id})", {"rows": ch})
        for ch in _chunks(edges):
            conn.execute("UNWIND $rows AS r MATCH (b:Buyer {id: r.b}), (s:Store {id: r.s}) CREATE (b)-[:PURCHASED {orderId: r.id, amount: r.amount, "
                         "at: r.at, status: r.status, usd: r.usd, counted: r.counted}]->(s)", {"rows": ch})
    finally:
        conn.close()
    return {"stores": len(stores), "products": len(sells), "gtins": len({g["code"] for g in gtins}), "buyers": len(buyers), "orders": len(edges)}


# ------------------------------------------------------------------ read-only queries
class TrustGraph:
    """Read-only handle on a graph snapshot. One instance per Lambda container; not shared across threads."""

    def __init__(self, path: str):
        import relate
        self.path = path
        self.conn = relate.connect(path, read_only=True)

    def close(self) -> None:
        self.conn.close()

    def _q(self, cypher: str, **params) -> list[dict]:
        return [dict(r) for r in self.conn.execute(cypher, params).fetchall()]

    # -- authority --------------------------------------------------
    def authority_edges(self, now: float | None = None) -> dict[tuple[str, str], float]:
        """Buyer<->store edge weights, identical to ranking.build_purchase_graph, with the filtering and
        aggregation done by the graph: decayed log-spend per pair (capped), minus a penalty per refund."""
        now = now or time.time()
        rows = self._q(
            "MATCH (b:Buyer)-[p:PURCHASED]->(s:Store) WHERE p.counted "
            "WITH b, s, p, CASE WHEN $now - coalesce(p.at, $now) < 0 THEN 0.0 ELSE ($now - coalesce(p.at, $now)) / 86400.0 END AS age "
            "WITH b, s, sum(log(1 + p.amount) * 0.5 ^ (age / $hl)) AS w "
            "RETURN b.id AS buyer, s.id AS store, w ORDER BY store, buyer LIMIT $cap", now=float(now), hl=HALFLIFE_DAYS, cap=ROW_CAP)
        bad = {(r["buyer"], r["store"]): r["n"] for r in self._q(
            "MATCH (b:Buyer)-[p:PURCHASED]->(s:Store) WHERE p.usd AND p.status IN ['REFUNDED', 'REFUND_PENDING'] "
            "RETURN b.id AS buyer, s.id AS store, count(p) AS n LIMIT $cap", cap=ROW_CAP)}
        edges = {}
        for r in rows:
            key = (r["buyer"], r["store"])
            w = max(0.0, min(r["w"], PAIR_CAP) - REFUND_PENALTY * bad.get(key, 0))  # a single buyer cannot buy their way to dominance
            edges[(f"B:{r['buyer']}", f"S:{r['store']}")] = w
        return edges

    def authority(self, now: float | None = None) -> dict[str, dict]:
        """Per store {score 0-1, seeded, buyers, orders, reasons[]}: the same contract as ranking.authority_scores."""
        edges = self.authority_edges(now)
        stores = {r["id"]: r for r in self._q("MATCH (s:Store) RETURN s.id AS id, s.verified AS verified LIMIT $cap", cap=ROW_CAP)}
        ppr = personalized_pagerank(edges, {f"S:{sid}": 1.0 for sid, s in stores.items() if s["verified"]})
        raw = {sid: ppr.get(f"S:{sid}", 0.0) for sid in stores}
        top = max(raw.values()) if raw else 0.0
        counts = {r["id"]: r for r in self._q(
            "MATCH (s:Store) OPTIONAL MATCH (b:Buyer)-[p:PURCHASED]->(s) WHERE p.counted "
            "RETURN s.id AS id, count(DISTINCT b) AS buyers LIMIT $cap", cap=ROW_CAP)}
        settled = {r["id"]: r["n"] for r in self._q(
            "MATCH (:Buyer)-[p:PURCHASED {status: 'SETTLED'}]->(s:Store) RETURN s.id AS id, count(p) AS n LIMIT $cap", cap=ROW_CAP)}
        out = {}
        for sid, s in stores.items():
            weighted_buyers = {a for (a, b), w in edges.items() if b == f"S:{sid}" and w > 0}
            reasons = []
            if s["verified"]:
                reasons.append("Domain-verified stores are the trusted core")
            if weighted_buyers:
                reasons.append(f"{len(weighted_buyers)} distinct buyer agent{'s' if len(weighted_buyers) != 1 else ''} completed purchases")
            if not reasons:
                reasons.append("No verified purchases yet. Authority builds as trusted buyers shop here")
            out[sid] = {"score": round(raw[sid] / top if top else 0.0, 4), "seeded": bool(s["verified"]), "buyers": len(weighted_buyers),
                        "orders": settled.get(sid, 0), "reasons": reasons}
        return out

    # -- explanations agents and merchants can check ------------------
    def trust_path(self, store_id: str, max_hops: int = 6) -> dict | None:
        """Shortest chain of counted purchases from any verified store to this one, as the stores it passes through."""
        if not isinstance(max_hops, int) or not 1 <= max_hops <= 8:
            raise ValueError("max_hops must be 1..8")
        rows = self._q(
            f"MATCH (t:Store {{id: $id}}) MATCH (seed:Store {{verified: true}}) WHERE seed.id <> $id "
            f"MATCH p = shortestPath((seed)-[:PURCHASED*1..{max_hops}]-(t)) WHERE all(r IN relationships(p) WHERE r.counted) "
            f"RETURN [n IN nodes(p) WHERE n:Store | n.id] AS stores, length(p) AS hops ORDER BY hops LIMIT 1", id=store_id)
        return {"stores": rows[0]["stores"], "hops": rows[0]["hops"]} if rows else None

    def store_profile(self, store_id: str) -> dict | None:
        s = self._q("MATCH (s:Store {id: $id}) RETURN s.id AS id, s.name AS name, s.domain AS domain, s.tier AS tier, s.verified AS verified, "
                    "s.readiness AS readiness LIMIT 1", id=store_id)
        if not s:
            return None
        o = self._q("MATCH (b:Buyer)-[p:PURCHASED]->(:Store {id: $id}) WITH b, count(p) AS n, "
                    "sum(CASE WHEN p.counted THEN 1 ELSE 0 END) AS counted, "
                    "sum(CASE WHEN p.usd AND p.status IN ['REFUNDED', 'REFUND_PENDING'] THEN 1 ELSE 0 END) AS refunds, "
                    "sum(CASE WHEN p.counted THEN p.amount ELSE 0.0 END) AS volume "
                    "RETURN count(b) AS buyers, sum(n) AS orders, sum(counted) AS counted, sum(refunds) AS refunds, sum(volume) AS volume, "
                    "sum(CASE WHEN counted >= 2 THEN 1 ELSE 0 END) AS repeatBuyers LIMIT 1", id=store_id)[0]
        orders = o["orders"] or 0
        co = self._q("MATCH (:Store {id: $id})<-[a:PURCHASED]-(b:Buyer)-[c:PURCHASED]->(o:Store) WHERE a.counted AND c.counted AND o.id <> $id "
                     "RETURN o.id AS storeId, o.name AS name, o.verified AS verified, count(DISTINCT b) AS sharedBuyers "
                     "ORDER BY sharedBuyers DESC, storeId LIMIT 5", id=store_id)
        return {**s[0], "orders": orders, "countedOrders": o["counted"] or 0, "distinctBuyers": o["buyers"] or 0, "repeatBuyers": o["repeatBuyers"] or 0,
                "refunds": o["refunds"] or 0, "refundRate": round((o["refunds"] or 0) / orders, 4) if orders else None,
                "countedVolumeUsd": round(o["volume"] or 0.0, 2), "alsoShoppedAt": co, "trustPath": self.trust_path(store_id)}

    # -- catalogue ----------------------------------------------------
    def offers_by_gtin(self, gtin: str, limit: int = 25) -> list[dict]:
        """The same physical product across stores, matched on GTIN rather than on a product name."""
        code = _gtin(gtin)
        if not code:
            return []
        return self._q("MATCH (g:Gtin {code: $code})<-[:HAS_GTIN]-(p:Product)<-[:SELLS]-(s:Store) "
                       "RETURN s.id AS storeId, s.name AS storeName, s.verified AS verified, s.readiness AS readiness, p.sku AS sku, p.name AS name, "
                       "p.price AS price, p.inStock AS inStock ORDER BY p.inStock DESC, p.price ASC, storeId LIMIT $limit",
                       code=code, limit=max(1, min(int(limit), 50)))

    def stats(self) -> dict:
        count = lambda label: self._q(f"MATCH (n:{label}) RETURN count(n) AS n")[0]["n"]
        return {"stores": count("Store"), "products": count("Product"), "buyers": count("Buyer")}


# ------------------------------------------------------------------ S3 snapshot
def publish_snapshot(s3, bucket: str, path: str, key: str = GRAPH_KEY) -> dict:
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        s3.put_object(Bucket=bucket, Key=key, Body=f, ContentType="application/octet-stream",
                      Metadata={"builtAt": str(int(time.time())), "format": "relate-rl"})
    return {"key": key, "bytes": size}


def open_snapshot(s3, bucket: str, key: str = GRAPH_KEY, cache_dir: str = "/tmp", previous: TrustGraph | None = None) -> TrustGraph | None:
    """Download the snapshot when its ETag changed and open it read-only. Returns None when there is no snapshot
    or relate is not installed, so the caller falls back to the DynamoDB path. Never raises."""
    if not available():
        return None
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
        etag = head["ETag"].strip('"')
        dest = Path(cache_dir) / f"trust-{etag}.rl"
        if previous is not None and previous.path == str(dest):
            return previous
        if not dest.exists():
            tmp = dest.with_suffix(".part")
            s3.download_file(bucket, key, str(tmp))
            tmp.replace(dest)
            for old in Path(cache_dir).glob("trust-*.rl"):
                if old != dest:
                    old.unlink(missing_ok=True)
        if previous is not None:
            previous.close()
        return TrustGraph(str(dest))
    except Exception as e:  # a graph is an extra, never a reason to fail a request
        log(logger, "graph_snapshot_unavailable", error=type(e).__name__, detail=str(e)[:200])
        return None
