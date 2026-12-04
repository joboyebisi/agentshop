"""DynamoDB access for the single-table design (AgentMeshTable)."""
import os
import time
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

GSI_BUYER = "GSI1-BuyerOrders"
GSI_SLUG = "GSI2-SlugLookup"
GSI_STORES = "GSI3-AllStores"
GSI_PENDING = "GSI4-PendingOrders"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ReserveConflict(Exception):
    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}")
        self.kind, self.detail = kind, detail


def _db(v):
    """DynamoDB rejects floats: store them as Decimals (via str, so 0.1 stays 0.1)."""
    if isinstance(v, float):
        return Decimal(str(v))
    if isinstance(v, list):
        return [_db(x) for x in v]
    if isinstance(v, dict):
        return {k: _db(x) for k, x in v.items()}
    return v


def _plain(v):
    """Convert DynamoDB Decimals in loaded items back to int/float."""
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, list):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v


class Repo:
    def __init__(self, table=None, client=None):
        if table is None:
            table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
        self.table = table
        self.client = client or table.meta.client
        self.table_name = table.name

    # ----- stores -----
    def get_store(self, store_id: str) -> dict | None:
        r = self.table.get_item(Key={"PK": f"STORE#{store_id}", "SK": "METADATA"}, ConsistentRead=True)
        return _plain(r.get("Item")) if r.get("Item") else None

    def put_store(self, store: dict) -> None:
        self.table.put_item(Item=_db({"PK": f"STORE#{store['storeId']}", "SK": "METADATA", **store}))

    def update_store(self, store_id: str, **fields) -> None:
        fields = {**fields, "updatedAt": now_iso()}
        names = {f"#f{i}": k for i, k in enumerate(fields)}
        values = {f":v{i}": _db(v) for i, v in enumerate(fields.values())}
        expr = "SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(fields)))
        self.table.update_item(Key={"PK": f"STORE#{store_id}", "SK": "METADATA"}, UpdateExpression=expr,
                               ConditionExpression="attribute_exists(PK)",
                               ExpressionAttributeNames=names, ExpressionAttributeValues=values)

    def claim_domain(self, domain: str, store_id: str) -> str | None:
        """Atomically reserve a domain. Returns the existing storeId if already taken, else None."""
        try:
            self.table.put_item(Item={"PK": f"DOMAIN#{domain}", "SK": "LOCK", "storeId": store_id,
                                      "createdAt": now_iso()}, ConditionExpression="attribute_not_exists(PK)")
            return None
        except self.client.exceptions.ConditionalCheckFailedException:
            return self.table.get_item(Key={"PK": f"DOMAIN#{domain}", "SK": "LOCK"})["Item"]["storeId"]

    def list_complete_stores(self, limit: int = 100, start_key: dict | None = None) -> tuple[list[dict], dict | None]:
        kw = {"IndexName": GSI_STORES, "KeyConditionExpression": Key("GSI3PK").eq("STORES"),
              "Limit": limit, "ScanIndexForward": False}
        if start_key:
            kw["ExclusiveStartKey"] = start_key
        r = self.table.query(**kw)
        return [_plain(i) for i in r.get("Items", [])], r.get("LastEvaluatedKey")

    # ----- products -----
    def list_products(self, store_id: str) -> list[dict]:
        out, kw = [], {"KeyConditionExpression": Key("PK").eq(f"STORE#{store_id}") & Key("SK").begins_with("PROD#")}
        while True:
            r = self.table.query(**kw)
            out += [_plain(i) for i in r["Items"]]
            if "LastEvaluatedKey" not in r:
                return out
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def get_products(self, store_id: str, skus: list[str]) -> dict[str, dict]:
        out = {}
        for sku in skus:
            r = self.table.get_item(Key={"PK": f"STORE#{store_id}", "SK": f"PROD#{sku}"}, ConsistentRead=True)
            if "Item" in r:
                out[sku] = _plain(r["Item"])
        return out

    def put_products(self, store_id: str, products: list[dict]) -> None:
        with self.table.batch_writer(overwrite_by_pkeys=["PK", "SK"]) as b:
            for p in products:
                b.put_item(Item={"PK": f"STORE#{store_id}", "SK": f"PROD#{p['sku']}", "storeId": store_id,
                                 "lastSyncAt": now_iso(), **p})

    # ----- orders -----
    def get_order(self, store_id: str, order_id: str) -> dict | None:
        r = self.table.get_item(Key={"PK": f"STORE#{store_id}", "SK": f"ORDER#{order_id}"}, ConsistentRead=True)
        return _plain(r["Item"]) if "Item" in r else None

    def list_orders(self, store_id: str, limit: int = 50) -> list[dict]:
        r = self.table.query(KeyConditionExpression=Key("PK").eq(f"STORE#{store_id}") & Key("SK").begins_with("ORDER#"),
                             Limit=limit, ScanIndexForward=False)
        return [_plain(i) for i in r["Items"]]

    def update_order(self, store_id: str, order_id: str, expected_status: str | None = None,
                     remove: tuple = ("GSI4PK", "GSI4SK"), **fields) -> None:
        fields = {**fields, "updatedAt": now_iso()}
        names = {f"#f{i}": k for i, k in enumerate(fields)}
        values = {f":v{i}": v for i, v in enumerate(fields.values())}
        cond = "attribute_exists(PK)"
        if expected_status:
            names["#st"], values[":exp"] = "status", expected_status
            cond += " AND #st = :exp"
        self.table.update_item(Key={"PK": f"STORE#{store_id}", "SK": f"ORDER#{order_id}"},
                               UpdateExpression="SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(fields)))
                               + (" REMOVE " + ", ".join(remove) if remove else ""),
                               ConditionExpression=cond, ExpressionAttributeNames=names,
                               ExpressionAttributeValues=values)

    def reserve_order(self, order: dict, *, idem_key: str | None = None, quote_id: str | None = None) -> None:
        """Atomically: claim idempotency key, consume quote, decrement stock, create PENDING order.

        Raises ReserveConflict(kind in {'duplicate','quote_used','stock'})."""
        store_id = order["storeId"]
        ttl = int(time.time()) + 30 * 86400
        items, tags = [], []
        if idem_key:
            items.append({"Put": {"TableName": self.table_name, "Item": ({"PK": f"IDEM#{idem_key}", "SK": "META",
                          "storeId": store_id, "orderId": order["orderId"], "ttl": ttl}),
                          "ConditionExpression": "attribute_not_exists(PK)"}})
            tags.append(("duplicate", idem_key))
        if quote_id:
            items.append({"Put": {"TableName": self.table_name, "Item": ({"PK": f"QUOTEUSE#{quote_id}", "SK": "META",
                          "orderId": order["orderId"], "ttl": ttl}),
                          "ConditionExpression": "attribute_not_exists(PK)"}})
            tags.append(("quote_used", quote_id))
        for ln in order["items"]:
            if ln.get("tracksStock"):
                items.append({"Update": {"TableName": self.table_name,
                              "Key": ({"PK": f"STORE#{store_id}", "SK": f"PROD#{ln['sku']}"}),
                              "UpdateExpression": "SET stockCount = stockCount - :q",
                              "ConditionExpression": "attribute_exists(PK) AND stockCount >= :q",
                              "ExpressionAttributeValues": ({":q": ln["qty"]})}})
                tags.append(("stock", ln["sku"]))
        rec = {"PK": f"STORE#{store_id}", "SK": f"ORDER#{order['orderId']}", "createdAt": now_iso(), **order}
        if order.get("buyerEmail"):
            rec["GSI1PK"], rec["GSI1SK"] = f"BUYER#{order['buyerEmail'].lower()}", f"ORDER#{order['orderId']}"
        items.append({"Put": {"TableName": self.table_name, "Item": (rec),
                              "ConditionExpression": "attribute_not_exists(PK)"}})
        tags.append(("order", order["orderId"]))
        try:
            self.client.transact_write_items(TransactItems=items)
        except self.client.exceptions.TransactionCanceledException as e:
            for i, reason in enumerate(e.response.get("CancellationReasons", [])):
                if reason.get("Code") == "ConditionalCheckFailed" and i < len(tags):
                    raise ReserveConflict(*tags[i])
            raise

    def release_order(self, store_id: str, order_id: str, items: list[dict], new_status: str, reason: str) -> None:
        """Restock lines that tracked stock and move the order out of PENDING/SETTLED."""
        tx = []
        for ln in items:
            if ln.get("tracksStock"):
                tx.append({"Update": {"TableName": self.table_name,
                           "Key": ({"PK": f"STORE#{store_id}", "SK": f"PROD#{ln['sku']}"}),
                           "UpdateExpression": "SET stockCount = stockCount + :q",
                           "ConditionExpression": "attribute_exists(PK)",
                           "ExpressionAttributeValues": ({":q": ln["qty"]})}})
        tx.append({"Update": {"TableName": self.table_name,
                   "Key": ({"PK": f"STORE#{store_id}", "SK": f"ORDER#{order_id}"}),
                   "UpdateExpression": "SET #s = :n, statusReason = :r, updatedAt = :t REMOVE GSI4PK, GSI4SK",
                   "ConditionExpression": "#s IN (:p, :s, :a)",
                   "ExpressionAttributeNames": {"#s": "status"},
                   "ExpressionAttributeValues": ({":n": new_status, ":r": reason, ":t": now_iso(),
                                                     ":p": "PENDING", ":s": "SETTLED", ":a": "AUTHORIZED"})}})
        self.client.transact_write_items(TransactItems=tx)

    def expired_pending(self, before_iso: str, limit: int = 100) -> list[dict]:
        r = self.table.query(IndexName=GSI_PENDING, Limit=limit,
                             KeyConditionExpression=Key("GSI4PK").eq("PENDING") & Key("GSI4SK").lt(before_iso))
        return [_plain(i) for i in r.get("Items", [])]