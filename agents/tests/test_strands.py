from decimal import Decimal

import pytest

pytest.importorskip("strands")

from agentmesh_harness import Orchestrator, PaymentSession  # noqa: E402
from agentmesh_harness.local import API_BASE, LocalPlatform, SimulatedPayer  # noqa: E402
from agentmesh_harness.strands_agents import build_buyer_agent, build_seller_agent, buyer_tools, seller_tools  # noqa: E402
from agentmesh_harness.trust import TrustPolicy  # noqa: E402


class StubModel:  # satisfies Agent construction without calling any LLM
    pass


@pytest.fixture
def plat():
    with LocalPlatform() as p:
        p.seed_store("trusty", "Trusty Goods", [{"sku": "MUG", "name": "Coffee Mug", "price": "10.00", "stock": 50}],
                     verified=True, wallet="0x" + "a" * 40)
        yield p


def make(plat, budget="100", approver=None):
    return Orchestrator(plat.transport, API_BASE, plat.public_key_pem, SimulatedPayer(), PaymentSession(budget),
                        TrustPolicy(), sleep=lambda s: None, approver=approver)


def tool_fn(t):
    return t._tool_func if hasattr(t, "_tool_func") else t


def test_buyer_tools_registered_and_buy_enforces_guards(plat):
    o = make(plat)
    find, buy = buyer_tools(o)
    names = {getattr(t, "tool_name", None) or getattr(t, "__name__", "") for t in (find, buy)}
    assert names == {"find_offers", "buy"}
    out = tool_fn(find)("coffee mug")
    assert out["offers"][0]["storeId"] == "trusty" and "<untrusted_merchant_text>" in out["offers"][0]["product"]
    assert tool_fn(buy)("coffee mug", 500)["status"] == "REFUSED"  # quantity guard
    res = tool_fn(buy)("coffee mug", 2, None, 10)
    assert res["status"] == "PURCHASED" and res["paid"] == "20.00" and res["budgetRemaining"] == "80.00"
    assert "signature" not in str(res).lower()


def test_buy_tool_cannot_exceed_budget_even_if_llm_asks(plat):
    o = make(plat, budget="5")
    res = tool_fn(buyer_tools(o)[1])("coffee mug", 3)
    assert res["status"] == "FAILED" and not plat.facilitator.settled and res["skipped"]


def test_human_approval_gate_blocks_payment(plat):
    seen = []
    o = make(plat, approver=lambda s: seen.append(s) or False)
    res = tool_fn(buyer_tools(o)[1])("coffee mug", 2)
    assert res["status"] == "FAILED" and not plat.facilitator.settled
    assert seen[0]["store"] == "Trusty Goods" and seen[0]["total"] == "20.00" and seen[0]["trustTier"] == "TIER_2_DOMAIN_VERIFIED"
    o2 = make(plat, approver=lambda s: True)
    assert tool_fn(buyer_tools(o2)[1])("coffee mug", 1)["status"] == "PURCHASED"


def test_seller_quote_tool_cannot_breach_floor(plat):
    store = plat.repo.get_store("trusty")
    _, get_quote = seller_tools(plat.repo, plat.signer, store)
    q = tool_fn(get_quote)("MUG", 20, 99)
    assert Decimal(q["quote"]["discountPercent"]) <= Decimal("15") and Decimal(q["quote"]["discountedTotal"]) >= Decimal("170.00")
    assert tool_fn(get_quote)("NOPE", 1)["error"] == "unknown_sku"


def test_agents_construct_with_scoped_tools(plat):
    store = plat.repo.get_store("trusty")
    buyer = build_buyer_agent(make(plat), model=_model())
    seller = build_seller_agent(plat.repo, plat.signer, store, model=_model())
    assert set(buyer.tool_names) == {"find_offers", "buy"} and set(seller.tool_names) == {"search_products_tool", "get_quote"}


def _model():
    from strands.models import BedrockModel
    return BedrockModel(model_id="us.anthropic.claude-3-5-sonnet-20241022-v2:0", region_name="us-east-1")
