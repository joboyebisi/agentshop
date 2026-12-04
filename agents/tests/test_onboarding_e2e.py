"""The whole merchant journey for a traditional (non-Shopify, non-Woo) shop, over real localhost HTTP."""
import json
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import tradshop  # noqa: E402

from agentmesh_harness import Orchestrator, PaymentSession, PurchaseTask  # noqa: E402
from agentmesh_harness.local import API_BASE, LocalPlatform, SimulatedPayer  # noqa: E402
from agentmesh_harness.mcp_client import McpClient  # noqa: E402


@pytest.fixture
def shop(monkeypatch):
    monkeypatch.setenv("AGENTMESH_DEV_ALLOW_LOOPBACK", "1")
    srv, origin = tradshop.start_background()
    yield origin
    srv.shutdown()


def post(p, path, body):
    r = p.transport.request("POST", f"{API_BASE}{path}", {"Content-Type": "application/json"}, json.dumps(body).encode())
    return r.status, r.json()


def test_enter_url_to_live_store_to_sandbox_purchase(shop):
    with LocalPlatform() as p:
        status, s = post(p, "/v1/stores/ingest", {"url": shop})
        assert status == 202 and s["platform"] == "html"
        sid = s["storeId"]
        st = p.transport.request("GET", f"{API_BASE}/v1/stores/{sid}").json()
        assert st["ingestionStatus"] == "COMPLETE" and st["stage"] == "INDEXED" and st["productCount"] == 8
        a = st["analysis"]
        assert a["products"] == 8 and a["withImages"] == 8 and a["methods"] == {"json-ld": 4, "microdata": 2, "heuristic": 2}
        assert {x["name"] for x in a["sample"]} <= {"Handwoven Leather Tote", "Slim Card Holder", "Classic Brown Belt", "Bifold Wallet", "Leather Key Fob",
                                                     "Passport Cover", "13 inch Laptop Sleeve", "Braided Dog Lead"}
        # the same URL again does not create a second store
        assert post(p, "/v1/stores/ingest", {"url": shop})[1]["storeId"] == sid

        # sandbox connector (what the merchant pastes into ChatGPT / Claude)
        _, sbx = post(p, f"/v1/stores/{sid}/sandbox", {})
        mcp = McpClient(p.transport, sbx["mcpUrl"])
        names = {t["name"] for t in mcp.list_tools()}
        assert names == {"search_catalog", "get_product", "negotiate_quote", "buy"}
        hits = mcp.call("search_catalog", {"query": "leather tote"})["products"]
        assert hits[0]["name"] == "Handwoven Leather Tote" and hits[0]["price"] == "129.00"
        q = mcp.call("negotiate_quote", {"items": [{"sku": "TOTE-BAG", "qty": 3}], "askPercent": 10})
        receipt = mcp.call("buy", {"items": [{"sku": "TOTE-BAG", "qty": 3}], "quoteToken": q["token"]})
        assert receipt["status"] == "TEST_PAID" and receipt["total"] == "367.65"  # 387.00 less the 5% volume tier
        orders = p.transport.request("GET", sbx["ordersUrl"]).json()["orders"]
        assert orders[0]["orderId"] == receipt["orderId"]


def test_agents_can_buy_from_the_imported_traditional_store(shop):
    with LocalPlatform() as p:
        sid = post(p, "/v1/stores/ingest", {"url": shop})[1]["storeId"]
        p.repo.update_store(sid, trustTier="TIER_2_DOMAIN_VERIFIED", payoutWallet="0x" + "a" * 40)
        orch = Orchestrator(p.transport, API_BASE, p.public_key_pem, SimulatedPayer(), PaymentSession("500"), sleep=lambda s: None)
        r = orch.run(PurchaseTask("classic brown belt", qty=1, ask_percent=0))
        assert r.status == "PURCHASED" and r.paid == 49 and r.order["status"] == "SETTLED"


def test_unreachable_and_private_urls_are_refused(monkeypatch):
    monkeypatch.delenv("AGENTMESH_DEV_ALLOW_LOOPBACK", raising=False)
    with LocalPlatform() as p:
        assert post(p, "/v1/stores/ingest", {"url": "http://169.254.169.254/"})[0] == 400
        assert post(p, "/v1/stores/ingest", {"url": "http://127.0.0.1:9/"})[0] == 400  # loopback blocked unless the dev flag is set


def test_dev_loopback_flag_is_ignored_inside_lambda(monkeypatch):
    from agentmesh_common import ssrf
    monkeypatch.setenv("AGENTMESH_DEV_ALLOW_LOOPBACK", "1")
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "x")
    with pytest.raises(ssrf.UnsafeUrlError):
        ssrf.validate_public_url("http://127.0.0.1:8081/")
    _ = os
