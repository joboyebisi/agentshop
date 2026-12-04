import importlib.util
import json
import os
import pathlib
import sys

import boto3
import pytest
from moto import mock_aws

ROOT = pathlib.Path(__file__).parent
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
os.environ.update(TABLE_NAME="AgentMeshTable", EVENT_BUS_NAME="agentmesh-orders", SIGNING_KEY_ARN="local",
                  PLATFORM_ESCROW_WALLET="0x" + "e" * 40, X402_NETWORK="eip155:84532",
                  WEB_ORIGIN="https://app.agentmesh.test", SES_FROM_EMAIL="noreply@agentmesh.test",
                  PAYMENT_MANAGER_ARN="arn:aws:bedrock-agentcore:us-east-1:123456789012:payment-manager/pm-abcdefghij",
                  PAYMENT_MANAGER_ID="pm-abcdefghij", ASSETS_BUCKET="assets", STATE_MACHINE_ARN="arn:sfn")

from agentmesh_common.repo import Repo  # noqa: E402
from agentmesh_common.signing import LocalSigner  # noqa: E402


def load_handler(rel: str):
    """Import services/<rel>/handler.py (directories contain hyphens, so load by path)."""
    path = ROOT / rel / "handler.py"
    name = "h_" + rel.replace("/", "_").replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def aws():
    with mock_aws():
        yield


@pytest.fixture
def repo(aws):
    ddb = boto3.resource("dynamodb")
    t = ddb.create_table(
        TableName="AgentMeshTable", BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": a, "AttributeType": "S"} for a in
                              ("PK", "SK", "GSI1PK", "GSI1SK", "GSI2PK", "GSI3PK", "GSI3SK", "GSI4PK", "GSI4SK")],
        GlobalSecondaryIndexes=[
            {"IndexName": "GSI1-BuyerOrders", "KeySchema": [{"AttributeName": "GSI1PK", "KeyType": "HASH"}, {"AttributeName": "GSI1SK", "KeyType": "RANGE"}], "Projection": {"ProjectionType": "ALL"}},
            {"IndexName": "GSI2-SlugLookup", "KeySchema": [{"AttributeName": "GSI2PK", "KeyType": "HASH"}], "Projection": {"ProjectionType": "ALL"}},
            {"IndexName": "GSI3-AllStores", "KeySchema": [{"AttributeName": "GSI3PK", "KeyType": "HASH"}, {"AttributeName": "GSI3SK", "KeyType": "RANGE"}], "Projection": {"ProjectionType": "ALL"}},
            {"IndexName": "GSI4-PendingOrders", "KeySchema": [{"AttributeName": "GSI4PK", "KeyType": "HASH"}, {"AttributeName": "GSI4SK", "KeyType": "RANGE"}], "Projection": {"ProjectionType": "ALL"}},
        ])
    return Repo(t)


@pytest.fixture
def signer():
    return LocalSigner()


def make_store(repo: Repo, store_id="st_test1", **over):
    s = {"storeId": store_id, "origin": "https://shop.example.com", "domain": "shop.example.com", "name": "Example Shop",
         "platform": "woocommerce", "slug": "shop-test", "apiBase": "https://api.test/prod", "trustTier": "TIER_1_UNCLAIMED",
         "ingestionStatus": "COMPLETE", "productCount": 3, "currency": "USD", "maxDiscountPercent": 15,
         "minOrderValue": 0, "createdAt": "2025-01-01T00:00:00+00:00", "GSI3PK": "STORES",
         "GSI3SK": "2025-01-01T00:00:00+00:00", **over}
    repo.put_store(s)
    repo.put_products(store_id, [
        {"sku": "MUG", "name": "Coffee Mug", "description": "Ceramic mug", "variants": [], "images": [], "inStock": True,
         "stockCount": 10, "priceMin": "10.00", "priceCurrency": "USD", "contentHash": "a", "sourceId": "11"},
        {"sku": "TEE", "name": "Logo Tee", "description": "Cotton shirt", "variants": [], "images": [], "inStock": True,
         "stockCount": None, "priceMin": "25.00", "priceCurrency": "USD", "contentHash": "b"},
        {"sku": "CAP", "name": "Baseball Cap", "description": "Hat", "variants": [], "images": [], "inStock": True,
         "stockCount": 2, "priceMin": "15.00", "priceCurrency": "USD", "contentHash": "c"}])
    return repo.get_store(store_id)


class FakeEvents:
    def __init__(self):
        self.entries = []

    def put_events(self, Entries):
        self.entries += Entries
        return {"FailedEntryCount": 0}
