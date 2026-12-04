"""Agent activity metrics per store: what agents do with a shop, counted per day, shown to the merchant.

Two sinks:
* DynamoDB daily counters (`STORE#id / METRIC#YYYY-MM-DD`, atomic ADD) power the merchant dashboard.
* CloudWatch Embedded Metric Format lines on stdout become `AgentShop` namespace metrics with no extra API calls.
Counting never breaks the request it measures: failures are swallowed and logged.
"""
import json
import time
from datetime import datetime, timedelta, timezone

from .log import get_logger, log

KINDS = ("impressions", "searches", "productViews", "quotes", "checkouts", "orders", "sandboxOrders", "revenueCents")
FUNNEL = ("impressions", "searches", "quotes", "checkouts", "orders")
_logger = get_logger("metrics")


def _day(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).strftime("%Y-%m-%d")


def emf(kind: str, value: float, store_id: str) -> None:
    """One CloudWatch EMF record (picked up from Lambda's stdout)."""
    print(json.dumps({"_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [{
        "Namespace": "AgentShop", "Dimensions": [["Kind"], ["Kind", "StoreId"]], "Metrics": [{"Name": "AgentActivity", "Unit": "Count"}]}]},
        "Kind": kind, "StoreId": store_id, "AgentActivity": value}))


def record(repo, store_id: str, kind: str, n: int = 1, ts: float | None = None) -> None:
    if kind not in KINDS or not store_id or n <= 0:
        return
    try:
        repo.table.update_item(Key={"PK": f"STORE#{store_id}", "SK": f"METRIC#{_day(ts)}"},
                               UpdateExpression="ADD #k :n SET #ttl = if_not_exists(#ttl, :t)",
                               ExpressionAttributeNames={"#k": kind, "#ttl": "ttl"}, ExpressionAttributeValues={":n": n, ":t": int(time.time()) + 400 * 86400})
        emf(kind, n, store_id)
    except Exception as e:  # noqa: BLE001 - never fail the measured request
        log(_logger, "metric_record_failed", storeId=store_id, kind=kind, error=str(e)[:200])


def record_many(repo, store_ids, kind: str) -> None:
    for sid in dict.fromkeys(store_ids):
        record(repo, sid, kind)


def series(repo, store_id: str, days: int = 14, now: float | None = None) -> dict:
    days = max(1, min(int(days), 90))
    end = datetime.fromtimestamp(now or time.time(), timezone.utc).date()
    start = end - timedelta(days=days - 1)
    from boto3.dynamodb.conditions import Key

    r = repo.table.query(KeyConditionExpression=Key("PK").eq(f"STORE#{store_id}") & Key("SK").between(f"METRIC#{start}", f"METRIC#{end}"))
    by_day = {i["SK"][7:]: i for i in r.get("Items", [])}
    rows = []
    for k in range(days):
        d = str(start + timedelta(days=k))
        item = by_day.get(d, {})
        rows.append({"day": d, **{kind: int(item.get(kind, 0)) for kind in KINDS}})
    totals = {kind: sum(r_[kind] for r_ in rows) for kind in KINDS}
    funnel = []
    prev = None
    for kind in FUNNEL:
        v = totals[kind]
        funnel.append({"stage": kind, "count": v, "rate": round(v / prev, 3) if prev else None})
        prev = v or None
    return {"days": days, "series": rows, "totals": {**totals, "revenue": round(totals["revenueCents"] / 100, 2)}, "funnel": funnel}
