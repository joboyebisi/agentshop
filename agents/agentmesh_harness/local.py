"""In-process AgentMesh platform for tests, demos and evals (no AWS account needed).

Runs the *real* Lambda handlers against moto-mocked DynamoDB, with a software signing key and a fake
x402 facilitator that enforces on-chain style nonce replay protection. Requires dev deps: moto, cryptography.
"""
import importlib.util
import json
import os
import pathlib
import re
import secrets
import sys
import urllib.parse
from decimal import Decimal

from agentmesh_common import x402
from agentmesh_common.signing import LocalSigner

from .transport import Response

ROOT = pathlib.Path(__file__).resolve().parents[2]
API_BASE = "https://api.agentmesh.local"
NETWORK = "eip155:84532"

ROUTES = [  # (method, API Gateway resource, handler dir)
    ("POST", "/v1/stores/ingest", "ingestion/ingest-api"),
    ("GET", "/v1/stores/{storeId}", "ingestion/ingest-api"),
    ("POST", "/v1/stores/{storeId}/sandbox", "ingestion/ingest-api"),
    ("GET", "/v1/sandbox/{token}/orders", "ingestion/ingest-api"),
    ("POST", "/v1/sandbox/{token}/mcp", "trust-verifier/agent-manifest"),
    ("POST", "/v1/mcp", "trust-verifier/directory-api"),
    ("GET", "/v1/directory/search", "trust-verifier/directory-api"),
    ("GET", "/v1/.well-known/agentmesh-public-key.pem", "trust-verifier/directory-api"),
    ("GET", "/v1/agents/{storeId}/.well-known/agent.json", "trust-verifier/agent-manifest"),
    ("GET", "/v1/agents/{storeId}/catalog", "trust-verifier/agent-manifest"),
    ("GET", "/v1/agents/{storeId}/catalog/{sku}", "trust-verifier/agent-manifest"),
    ("POST", "/v1/agents/{storeId}/quote", "trust-verifier/agent-manifest"),
    ("POST", "/v1/agents/{storeId}/mcp", "trust-verifier/agent-manifest"),
    ("GET", "/v1/agents/{storeId}/orders/{orderId}", "trust-verifier/agent-manifest"),
    ("POST", "/v1/agents/{storeId}/orders", "payments-seller/x402-handler"),
]


def _load(rel: str):
    spec = importlib.util.spec_from_file_location("lp_" + rel.replace("/", "_").replace("-", "_"), ROOT / "services" / rel / "handler.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeFacilitator:
    """Verifies terms and enforces single use of each EIP-3009 style nonce (like the chain does)."""

    def __init__(self):
        self.used_nonces, self.settled = set(), []

    def verify(self, payload, reqs):
        a = payload.get("accepted", {})
        ok = all(str(a.get(k)).lower() == str(reqs[k]).lower() for k in ("scheme", "network", "amount", "asset", "payTo"))
        auth = payload.get("payload", {}).get("authorization", {})
        if not ok or auth.get("value") != reqs["amount"] or auth.get("to", "").lower() != reqs["payTo"].lower():
            return {"isValid": False, "invalidReason": "invalid_exact_evm_payload"}
        return {"isValid": True, "payer": auth.get("from")}

    def settle(self, payload, reqs):
        nonce = payload["payload"]["authorization"]["nonce"]
        if nonce in self.used_nonces:
            return {"success": False, "errorReason": "nonce_already_used", "transaction": "", "network": reqs["network"]}
        self.used_nonces.add(nonce)
        self.settled.append({"to": reqs["payTo"], "amount": reqs["amount"]})
        return {"success": True, "transaction": "0x" + secrets.token_hex(32), "network": reqs["network"],
                "payer": payload["payload"]["authorization"]["from"]}


class SimulatedPayer:
    """Stand-in for AgentCore ProcessPayment: produces a well-formed PaymentPayload with a fresh nonce."""

    def __init__(self, wallet: str = "0x" + "b" * 40):
        self.wallet, self.signed = wallet, 0

    def sign(self, payment_required: dict) -> dict:
        req = payment_required["accepts"][0]
        self.signed += 1
        return {"x402Version": 2, "resource": payment_required.get("resource"), "accepted": req,
                "payload": {"signature": "0x" + secrets.token_hex(65), "authorization": {
                    "from": self.wallet, "to": req["payTo"], "value": req["amount"], "validAfter": "0",
                    "validBefore": "9999999999", "nonce": "0x" + secrets.token_hex(32)}}}


class LocalSfn:
    """Emulates the Step Functions workflow by running the real extractor and provisioner Lambdas in order."""

    def __init__(self, platform, sync: bool, delay: float):
        self.p, self.sync, self.delay = platform, sync, delay

    def start_execution(self, **kw):
        inp = json.loads(kw["input"])
        if self.sync:
            self._run(inp)
        else:
            import threading
            threading.Thread(target=self._run, args=(inp,), daemon=True).start()

    def _run(self, inp: dict) -> None:
        import time
        ex, pv = self.p.handlers["ingestion/product-extractor"], self.p.handlers["ingestion/store-provisioner"]
        try:
            time.sleep(self.delay)
            out = ex.lambda_handler(inp, None)
            time.sleep(self.delay)
            pv.lambda_handler(out, None, repo=self.p.repo, signer=self.p.signer)
            time.sleep(self.delay)
            self.p.repo.update_store(inp["storeId"], stage="INDEXED")
        except Exception as e:  # noqa: BLE001 - mirrors the workflow Catch -> MarkFailed
            pv.lambda_handler({**inp, "action": "fail", "error": {"Error": type(e).__name__, "Cause": json.dumps({"errorMessage": str(e)})}},
                              None, repo=self.p.repo)


class FakeEvents:
    def __init__(self):
        self.entries = []

    def put_events(self, Entries):
        self.entries += Entries
        return {"FailedEntryCount": 0}


class LocalPlatform:
    """Context manager: `with LocalPlatform() as p:` gives p.transport, p.repo, p.signer, p.facilitator."""

    def __init__(self, *, public_base: str = API_BASE, sync_pipeline: bool = True, step_delay: float = 0.0):
        self.signer, self.facilitator, self.events = LocalSigner(), FakeFacilitator(), FakeEvents()
        self.escrow_wallet = "0x" + "e" * 40
        self.public_base, self.sync_pipeline, self.step_delay = public_base, sync_pipeline, step_delay

    def __enter__(self):
        import boto3
        from moto import mock_aws

        os.environ.update(AWS_DEFAULT_REGION="us-east-1", AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
                          TABLE_NAME="AgentMeshTable", EVENT_BUS_NAME="agentmesh-orders", SIGNING_KEY_ARN="local",
                          PLATFORM_ESCROW_WALLET=self.escrow_wallet, X402_NETWORK=NETWORK, ASSETS_BUCKET="assets",
                          STATE_MACHINE_ARN="local", PUBLIC_API_BASE=self.public_base, WEB_ORIGIN="http://localhost:3000")
        self._moto = mock_aws()
        self._moto.start()
        t = boto3.resource("dynamodb").create_table(
            TableName="AgentMeshTable", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": a, "AttributeType": "S"} for a in ("PK", "SK", "GSI3PK", "GSI3SK")],
            GlobalSecondaryIndexes=[{"IndexName": "GSI3-AllStores", "Projection": {"ProjectionType": "ALL"},
                                     "KeySchema": [{"AttributeName": "GSI3PK", "KeyType": "HASH"}, {"AttributeName": "GSI3SK", "KeyType": "RANGE"}]}])
        boto3.client("s3").create_bucket(Bucket="assets")
        from agentmesh_common.repo import Repo
        from agentmesh_common.directory import Directory

        self.repo = Repo(t)
        self.handlers = {rel: _load(rel) for rel in {r[2] for r in ROUTES} | {"ingestion/product-extractor", "ingestion/store-provisioner"}}
        ing = self.handlers["ingestion/ingest-api"]
        ing._repo, ing._sfn = self.repo, LocalSfn(self, self.sync_pipeline, self.step_delay)
        self.handlers["trust-verifier/directory-api"]._state.update(repo=self.repo, signer=self.signer, directory=Directory(self.repo))
        ag = self.handlers["trust-verifier/agent-manifest"]
        ag._repo, ag._signer = self.repo, self.signer
        self.handlers["payments-seller/x402-handler"]._state.update(
            repo=self.repo, signer=self.signer, facilitator=self.facilitator, events=self.events)
        self.transport = LambdaTransport(self)
        return self

    def __exit__(self, *exc):
        self._moto.stop()

    @property
    def public_key_pem(self) -> str:
        return self.signer.public_key_pem()

    def seed_store(self, store_id: str, name: str, products: list[dict], *, verified: bool = False, wallet: str | None = None,
                   max_discount: int = 15) -> dict:
        store = {"storeId": store_id, "origin": f"https://{store_id}.example.com", "domain": f"{store_id}.example.com", "name": name,
                 "platform": "woocommerce", "slug": store_id, "apiBase": API_BASE, "ingestionStatus": "COMPLETE", "productCount": len(products),
                 "trustTier": "TIER_2_DOMAIN_VERIFIED" if verified else "TIER_1_UNCLAIMED", "currency": "USD",
                 "maxDiscountPercent": max_discount, "minOrderValue": 0, "createdAt": "2025-01-01T00:00:00+00:00",
                 "GSI3PK": "STORES", "GSI3SK": f"2025-01-01T00:00:{len(store_id):02d}+00:00"}
        if wallet:
            store["payoutWallet"] = wallet
        self.repo.put_store(store)
        self.repo.put_products(store_id, [{"sku": p["sku"], "name": p["name"], "description": p.get("description", ""), "variants": [],
                                           "images": [], "inStock": True, "stockCount": p.get("stock"), "priceMin": str(p["price"]),
                                           "priceCurrency": "USD", "contentHash": p["sku"]} for p in products])
        return self.repo.get_store(store_id)

    def stock(self, store_id: str, sku: str):
        return self.repo.get_products(store_id, [sku])[sku].get("stockCount")


class LambdaTransport:
    """Routes HTTP-looking requests to in-process Lambda handlers using API Gateway proxy events."""

    def __init__(self, platform: LocalPlatform):
        self.p = platform
        self.table = [(m, re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", res) + "$"), res, rel) for m, res, rel in ROUTES]
        self.calls: list[dict] = []

    def request(self, method, url, headers=None, body=None) -> Response:
        u = urllib.parse.urlsplit(url)
        for m, rx, resource, rel in self.table:
            hit = rx.match(u.path)
            if m == method.upper() and hit:
                event = {"httpMethod": method.upper(), "resource": resource, "path": u.path, "pathParameters": hit.groupdict(),
                         "queryStringParameters": dict(urllib.parse.parse_qsl(u.query)) or None, "headers": headers or {},
                         "body": body.decode() if body else None,
                         "requestContext": {"domainName": "api.agentmesh.local", "stage": "prod"}}
                self.calls.append({"method": method, "path": u.path, "headers": dict(headers or {})})
                out = self.p.handlers[rel].lambda_handler(event, None)
                return Response(out["statusCode"], {k.lower(): v for k, v in out["headers"].items()}, (out.get("body") or "").encode())
        return Response(404, {}, b'{"error":"not_found"}')


_ = (json, Decimal, x402, sys)
