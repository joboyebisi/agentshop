"""Every 10 minutes: cancel abandoned fiat checkouts and return their reserved stock."""
import os
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

from agentmesh_common.log import get_logger, log
from agentmesh_common.repo import Repo

logger = get_logger("order-sweeper")


def lambda_handler(event, context, repo: Repo | None = None, pay=None):
    repo = repo or Repo()
    pay = pay or boto3.client("bedrock-agentcore")
    released = skipped = 0
    for o in repo.expired_pending(datetime.now(timezone.utc).isoformat(), 100):
        if o.get("paymentIntentId"):
            try:
                import hashlib
                uid = "buyer-" + hashlib.sha256(f"{o['storeId']}:{o.get('buyerEmail') or o['orderId']}".encode()).hexdigest()[:24]
                pay.cancel_payment_intent(userId=uid, paymentManagerArn=os.environ["PAYMENT_MANAGER_ARN"],
                                          paymentIntentId=o["paymentIntentId"])
            except ClientError as e:
                if e.response["Error"]["Code"] == "ConflictException":  # mid-payment: leave it for the next sweep
                    skipped += 1
                    continue
        try:
            repo.release_order(o["storeId"], o["orderId"], o["items"], "CANCELLED", "checkout_expired")
            released += 1
        except ClientError:  # already moved on (race with authorize)
            skipped += 1
    log(logger, "sweep", released=released, skipped=skipped)
    return {"released": released, "skipped": skipped}
