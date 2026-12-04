"""Merchant notifications: an in-app activity feed for every store event, and email for the ones that need action.

Feed items: `STORE#id / NOTIF#<iso>#<id>` (90-day TTL). Email goes to owners and admins, once per event, and only for
kinds in EMAIL_KINDS so merchants are not spammed. SES is optional: without it the feed still works.
"""
import os
import secrets
import time

from .log import get_logger, log
from .repo import now_iso

EMAIL_KINDS = {"order", "sync_failed", "ingest_failed", "improvement_applied"}
LEVELS = {"info", "success", "warning", "error"}
_logger = get_logger("notify")


def notify(repo, store: dict, kind: str, title: str, body: str = "", level: str = "info", link: str | None = None, ses=None, email: bool = True) -> dict:
    item = {"PK": f"STORE#{store['storeId']}", "SK": f"NOTIF#{now_iso()}#{secrets.token_hex(4)}", "kind": kind, "title": title[:160],
            "body": body[:1000], "level": level if level in LEVELS else "info", "read": False, "createdAt": now_iso(),
            "ttl": int(time.time()) + 90 * 86400}
    if link:
        item["link"] = link[:300]
    try:
        repo.table.put_item(Item=item)
    except Exception as e:  # noqa: BLE001
        log(_logger, "notify_store_failed", storeId=store["storeId"], error=str(e)[:200])
    if email and kind in EMAIL_KINDS and os.environ.get("SES_FROM_EMAIL"):
        _email(repo, store, title, body, link, ses)
    return item


def _email(repo, store: dict, title: str, body: str, link: str | None, ses) -> None:
    from .identity import list_members

    to = sorted({m["email"] for m in list_members(repo, store["storeId"]) if m.get("email") and m["role"] in ("owner", "admin")})
    if not to and store.get("merchantEmail"):
        to = [store["merchantEmail"]]
    if not to:
        return
    try:
        import boto3

        (ses or boto3.client("ses")).send_email(
            Source=os.environ["SES_FROM_EMAIL"], Destination={"ToAddresses": to[:20]},
            Message={"Subject": {"Data": f"{store.get('name', 'Your shop')}: {title}"},
                     "Body": {"Text": {"Data": body + (f"\n\n{link}" if link else "") + "\n\nManage notifications in your AgentShop dashboard."}}})
    except Exception as e:  # noqa: BLE001 - email is best effort
        log(_logger, "notify_email_failed", storeId=store["storeId"], error=str(e)[:200])


def feed(repo, store_id: str, limit: int = 30) -> list[dict]:
    from boto3.dynamodb.conditions import Key

    r = repo.table.query(KeyConditionExpression=Key("PK").eq(f"STORE#{store_id}") & Key("SK").begins_with("NOTIF#"),
                         ScanIndexForward=False, Limit=max(1, min(limit, 100)))
    return [{"id": i["SK"][6:], **{k: i.get(k) for k in ("kind", "title", "body", "level", "read", "createdAt", "link")}} for i in r["Items"]]


def mark_read(repo, store_id: str, ids: list[str]) -> int:
    n = 0
    for i in ids[:100]:
        try:
            repo.table.update_item(Key={"PK": f"STORE#{store_id}", "SK": f"NOTIF#{i}"}, UpdateExpression="SET #r = :t",
                                   ConditionExpression="attribute_exists(PK)", ExpressionAttributeNames={"#r": "read"},
                                   ExpressionAttributeValues={":t": True})
            n += 1
        except Exception:  # noqa: BLE001 - unknown ids are ignored
            pass
    return n
