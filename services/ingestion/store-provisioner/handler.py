"""Step 2 of IngestionWorkflow: write the store + catalogue, sign the manifest, go live.

Also handles action='fail' (Step Functions Catch) to record a human-readable failure.
Delta syncs only write changed products (content hash, AC-1.7) and mark vanished ones.
"""
import json
import os

import boto3

from agentmesh_common.log import get_logger, log
from agentmesh_common.repo import Repo, now_iso
from agentmesh_common import analyst, notify
from agentmesh_common.ranking import readiness_report
from agentmesh_common.service import get_manifest
from agentmesh_common.signing import KmsSigner

logger = get_logger("store-provisioner")


def analyse(products: list[dict]) -> dict:
    """Small, honest summary shown to the merchant while we set things up."""
    n = len(products) or 1
    methods: dict[str, int] = {}
    for p in products:
        methods[p.get("extractedBy", "api")] = methods.get(p.get("extractedBy", "api"), 0) + 1
    return {"products": len(products), "withImages": sum(1 for p in products if p.get("images")),
            "withDescription": sum(1 for p in products if len(p.get("description", "")) >= 40),
            "inStock": sum(1 for p in products if p.get("inStock")), "stockTracked": sum(1 for p in products if p.get("stockCount") is not None),
            "methods": methods, "currency": products[0].get("priceCurrency", "USD") if products else "USD",
            "sample": [{"name": p["name"], "price": p["priceMin"], "currency": p["priceCurrency"]} for p in products[:3]],
            "pctImages": round(100 * sum(1 for p in products if p.get("images")) / n)}


def diff(existing: list[dict], incoming: list[dict]) -> tuple[list[dict], list[str]]:
    old = {p["sku"]: p for p in existing if not p.get("removed")}
    new_skus = {p["sku"] for p in incoming}
    # Also rewrite when the store's own product id is newly known: one-click fixes need it to write back to the store.
    changed = [p for p in incoming if p["sku"] not in old or old[p["sku"]].get("contentHash") != p["contentHash"]
               or (p.get("sourceId") and not old[p["sku"]].get("sourceId"))]
    removed = [s for s in old if s not in new_skus]
    return changed, removed


def lambda_handler(event, context, repo: Repo | None = None, s3=None, signer=None):
    repo = repo or Repo()
    store_id = event["storeId"]
    if event.get("action") == "fail":
        err = (event.get("error") or {})
        cause = str(err.get("Cause", err.get("Error", "Ingestion failed")))
        try:
            msg = json.loads(cause).get("errorMessage", cause)
        except ValueError:
            msg = cause
        if event.get("deltaSync"):  # a transient source outage must never take a live store offline
            repo.update_store(store_id, lastSyncError=str(msg)[:300], lastSyncErrorAt=now_iso())
            s = repo.get_store(store_id)
            if s:
                notify.notify(repo, s, "sync_failed", "Catalogue sync failed", f"Your live shop is unchanged. Reason: {str(msg)[:300]}", "warning")
            log(logger, "delta_sync_failed", storeId=store_id, error=str(msg)[:300])
            return {"storeId": store_id, "failed": True, "deltaSync": True}
        repo.update_store(store_id, ingestionStatus="FAILED", ingestionError=str(msg)[:300])
        s = repo.get_store(store_id)
        if s and s.get("merchantEmail"):
            notify.notify(repo, s, "ingest_failed", "We could not import your store", str(msg)[:300], "error")
        log(logger, "ingest_failed", storeId=store_id, error=str(msg)[:300])
        return {**{k: v for k, v in event.items() if k != "error"}, "failed": True}

    s3 = s3 or boto3.client("s3")
    body = s3.get_object(Bucket=os.environ["ASSETS_BUCKET"], Key=event["productsKey"])["Body"].read()
    incoming = json.loads(body)
    existing = repo.list_products(store_id)
    changed, removed = diff(existing, incoming)
    if changed:
        repo.put_products(store_id, changed)
    if removed:
        old = {p["sku"]: p for p in existing}
        repo.put_products(store_id, [{**old[s], "inStock": False, "removed": True, "stockCount": 0} for s in removed])

    store = repo.get_store(store_id)
    first_time = store.get("ingestionStatus") != "COMPLETE"
    fields = {"ingestionStatus": "COMPLETE", "stage": "SIGNED", "analysis": analyse(incoming), "ingestionError": None, "productCount": len(incoming),
              "lastSyncAt": now_iso(), "currency": incoming[0].get("priceCurrency", "USD")}
    if first_time:
        fields.update(GSI3PK="STORES", GSI3SK=store.get("createdAt", now_iso()))
    repo.update_store(store_id, **fields)
    store = repo.get_store(store_id)
    products = repo.list_products(store_id)
    readiness = readiness_report(store, products)
    before = (store.get("readiness") or {}).get("score")
    history = (store.get("readinessHistory") or [])[-19:] + [{"at": now_iso(), "score": readiness["score"]}]
    repo.update_store(store_id, readiness=readiness, readinessHistory=history, lastSyncChanged=len(changed), lastSyncRemoved=len(removed),
                      lastSyncError=None)
    store = repo.get_store(store_id)
    if first_time:
        notify.notify(repo, store, "live", f"Your shop is live with {len(incoming)} products",
                      f"Agent-readiness is {readiness['score']}/100. Your private test connector is ready.", "success")
    elif changed or removed:
        delta = "" if before is None or before == readiness["score"] else f" Agent-readiness {before} -> {readiness['score']}."
        notify.notify(repo, store, "synced", f"Synced: {len(changed)} updated, {len(removed)} removed", f"Your twin now matches your store.{delta}")
    if first_time or not store.get("insights") or event.get("refreshInsights"):
        converse = None
        if os.environ.get("EXTRACTION_MODEL_ID"):
            converse = boto3.client("bedrock-runtime").converse
        repo.update_store(store_id, insights=analyst.generate_insights(analyst.store_facts(store, products), converse, os.environ.get("EXTRACTION_MODEL_ID", "")))
        store = repo.get_store(store_id)
    get_manifest(repo, store, signer or KmsSigner(os.environ["SIGNING_KEY_ARN"]))
    log(logger, "provisioned", storeId=store_id, changed=len(changed), removed=len(removed), first=first_time)
    return {**event, "changedSkus": [p["sku"] for p in changed], "removedSkus": removed,
            "storeName": store.get("name")}
