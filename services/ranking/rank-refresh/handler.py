"""Daily: recompute each store's authority (TrustRank over real purchases) and agent-readiness, and store them on the store record.

Both are shown to merchants in the dashboard and used by the directory when ranking results.
"""
import time

from agentmesh_common.log import get_logger, log
from agentmesh_common.ranking import authority_scores, readiness_report
from agentmesh_common.repo import Repo

logger = get_logger("rank-refresh")


def lambda_handler(event, context, repo: Repo | None = None, now: float | None = None):
    repo = repo or Repo()
    stores, key = {}, None
    while True:
        items, key = repo.list_complete_stores(100, key)
        stores.update({s["storeId"]: s for s in items if s.get("ingestionStatus") == "COMPLETE"})
        if not key:
            break
    orders = [o for sid in stores for o in repo.list_orders(sid, 1000)]
    auth = authority_scores(stores, orders, now or time.time())
    updated = 0
    for sid, s in stores.items():
        repo.update_store(sid, authority=auth[sid], readiness=readiness_report(s, repo.list_products(sid)))
        updated += 1
    log(logger, "rank_refreshed", stores=updated, orders=len(orders))
    return {"stores": updated, "orders": len(orders)}
