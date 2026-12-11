"""Daily: recompute each store's authority (TrustRank over real purchases) and agent-readiness, and store them on the store record.

Both are shown to merchants in the dashboard and used by the directory when ranking results.

The purchase facts are also written to a relate graph (`agentmesh_common.graph`). When that works, authority is computed
from the graph and the `.rl` snapshot is published to S3 for the directory's trust tools. When relate is missing or
anything in that path fails, the original in-Python calculation runs instead: the graph is an extra, never a dependency.
"""
import os
import tempfile
import time

from agentmesh_common import graph
from agentmesh_common.log import get_logger, log
from agentmesh_common.ranking import authority_scores, readiness_report
from agentmesh_common.repo import Repo

logger = get_logger("rank-refresh")


def _graph_authority(stores: dict, products: dict, orders: list, now: float, s3, bucket: str | None) -> tuple[dict | None, dict | None]:
    """Build the graph, compute authority from it, publish the snapshot. Returns (authority, graph facts) or (None, None)."""
    if not graph.available():
        return None, None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "trust.rl")
            counts = graph.build_graph(path, stores, products, orders)
            tg = graph.TrustGraph(path)
            try:
                auth = tg.authority(now)
                for sid in stores:  # evidence merchants and agents can check: how this store is reached from the verified core
                    tp = tg.trust_path(sid) if not auth[sid]["seeded"] else None
                    if tp:
                        n = tp["hops"] // 2  # each store-to-store step goes through one buyer
                        auth[sid]["reasons"].append(f"Linked to a domain-verified store through {n} shared buyer{'s' if n != 1 else ''}")
            finally:
                tg.close()
            published = False
            if s3 and bucket:  # a failed upload keeps yesterday's snapshot; it must not discard today's authority scores
                try:
                    graph.publish_snapshot(s3, bucket, path)
                    published = True
                except Exception as e:
                    log(logger, "graph_publish_failed", error=type(e).__name__, detail=str(e)[:300])
        return auth, {**counts, "published": published}
    except Exception as e:  # never fail the refresh because of the graph
        log(logger, "graph_refresh_failed", error=type(e).__name__, detail=str(e)[:300])
        return None, None


def lambda_handler(event, context, repo: Repo | None = None, now: float | None = None, s3=None):
    repo = repo or Repo()
    now = now or time.time()
    stores, key = {}, None
    while True:
        items, key = repo.list_complete_stores(100, key)
        stores.update({s["storeId"]: s for s in items if s.get("ingestionStatus") == "COMPLETE"})
        if not key:
            break
    orders = [o for sid in stores for o in repo.list_orders(sid, 1000)]
    products = {sid: repo.list_products(sid) for sid in stores}
    bucket = os.environ.get("ASSETS_BUCKET")
    if s3 is None and bucket:
        import boto3
        s3 = boto3.client("s3")
    auth, graph_facts = _graph_authority(stores, products, orders, now, s3, bucket)
    source = "graph" if auth is not None else "python"
    if auth is None:
        auth = authority_scores(stores, orders, now)
    updated = 0
    for sid, s in stores.items():
        repo.update_store(sid, authority=auth[sid], readiness=readiness_report(s, products[sid]))
        updated += 1
    log(logger, "rank_refreshed", stores=updated, orders=len(orders), authoritySource=source,
        **{f"graph_{k}": v for k, v in (graph_facts or {}).items()})
    return {"stores": updated, "orders": len(orders), "authoritySource": source}
