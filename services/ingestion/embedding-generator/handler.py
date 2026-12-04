"""Step 3 of IngestionWorkflow: Titan Text Embeddings v2 -> OpenSearch Serverless (AC-1.5, AC-2.2).

Only changed products are (re-)embedded on delta syncs. Vector-search collections do not
support custom document IDs, so stale documents are deleted best-effort and queries also
de-duplicate by (storeId, sku), keeping the newest.
"""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import boto3

from agentmesh_common.catalog import embed_text
from agentmesh_common.log import get_logger, log
from agentmesh_common.oss import EMBED_DIM, OssClient
from agentmesh_common.repo import Repo

logger = get_logger("embedding-generator")
MODEL = "amazon.titan-embed-text-v2:0"


def embed(bedrock, text: str) -> list[float]:
    r = bedrock.invoke_model(modelId=MODEL, contentType="application/json", accept="application/json",
                             body=json.dumps({"inputText": text[:8000], "dimensions": EMBED_DIM, "normalize": True}))
    return json.loads(r["body"].read())["embedding"]


def lambda_handler(event, context, repo: Repo | None = None, oss=None, bedrock=None, s3=None):
    repo = repo or Repo()
    store_id = event["storeId"]
    oss = oss or OssClient(os.environ["OPENSEARCH_ENDPOINT"])
    bedrock = bedrock or boto3.client("bedrock-runtime")
    s3 = s3 or boto3.client("s3")
    products = json.loads(s3.get_object(Bucket=os.environ["ASSETS_BUCKET"], Key=event["productsKey"])["Body"].read())
    changed = set(event.get("changedSkus") or [])
    todo = [p for p in products if p["sku"] in changed] if event.get("deltaSync") else products
    stale = list(changed | set(event.get("removedSkus") or []))
    store = repo.get_store(store_id) or {}
    oss.ensure_index()
    if stale:
        try:
            oss.delete_skus(store_id, stale)
        except Exception as e:  # noqa: BLE001 - best effort, query-time de-dupe covers it
            log(logger, "delete_failed", storeId=store_id, error=str(e)[:200])
    with ThreadPoolExecutor(max_workers=8) as ex:
        vectors = list(ex.map(lambda p: embed(bedrock, embed_text(p)), todo))
    now = int(time.time())
    docs = [{"storeId": store_id, "storeName": store.get("name", ""), "sku": p["sku"], "name": p["name"],
             "description": p.get("description", "")[:500], "priceMin": float(p["priceMin"]),
             "currency": p["priceCurrency"], "inStock": p["inStock"], "embeddedAt": now, "embedding": v}
            for p, v in zip(todo, vectors)]
    indexed = 0
    for i in range(0, len(docs), 100):
        indexed += oss.bulk_index(docs[i:i + 100])
    # A delta sync only re-embeds changed products, so keep the full-index count rather than overwrite it with the delta size.
    total = indexed if not event.get("deltaSync") else len(products)
    repo.update_store(store_id, indexedAt=now, indexedCount=total, lastIndexedChanged=indexed, stage="INDEXED")
    log(logger, "indexed", storeId=store_id, indexed=indexed)
    return {"storeId": store_id, "indexed": indexed}
