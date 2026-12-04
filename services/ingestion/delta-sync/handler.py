"""EventBridge schedule (every 6h) -> start a delta-sync workflow for every live store (AC-1.6).

One schedule + a dispatcher scales better than one rule per store (EventBridge rule quotas).
"""
import json
import os
import time

import boto3

from agentmesh_common.log import get_logger, log
from agentmesh_common.repo import Repo

logger = get_logger("delta-sync")


def lambda_handler(event, context, repo: Repo | None = None, sfn=None):
    repo = repo or Repo()
    sfn = sfn or boto3.client("stepfunctions")
    started = skipped = failed = 0
    key = None
    while True:
        stores, key = repo.list_complete_stores(limit=100, start_key=key)
        for s in stores:
            if s.get("ingestionStatus") != "COMPLETE":
                skipped += 1
                continue
            try:
                sfn.start_execution(
                    stateMachineArn=os.environ["STATE_MACHINE_ARN"],
                    name=f"sync-{s['storeId']}-{int(time.time())}",
                    input=json.dumps({"storeId": s["storeId"], "origin": s["origin"], "root": s["origin"] + s.get("basePath", ""),
                                      "platform": s["platform"], "deltaSync": True}))
                started += 1
            except Exception as e:  # noqa: BLE001 - one failure must not stop the sweep
                failed += 1
                log(logger, "sync_start_failed", storeId=s["storeId"], error=str(e)[:200])
        if not key:
            break
    log(logger, "sweep_done", started=started, skipped=skipped, failed=failed)
    return {"started": started, "skipped": skipped, "failed": failed}
