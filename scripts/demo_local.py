#!/usr/bin/env python3
"""Offline demo: a buyer agent shops across three stores on an in-process AgentMesh (no AWS needed).

    python scripts/demo_local.py

Shows trust-based store selection, signed quote negotiation, spend caps and the full agent trace.
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "services/common/python"), str(ROOT / "agents")]

from agentmesh_harness import Orchestrator, PaymentSession, PurchaseTask  # noqa: E402
from agentmesh_harness.local import API_BASE, LocalPlatform, SimulatedPayer  # noqa: E402
from agentmesh_harness.trust import TrustPolicy  # noqa: E402

MUG = lambda price: [{"sku": "MUG", "name": "Coffee Mug", "description": "Ceramic coffee mug", "price": price, "stock": 25}]  # noqa: E731

with LocalPlatform() as p:
    p.seed_store("cheapco", "CheapCo (unverified)", MUG("8.00"))
    p.seed_store("trusty", "Trusty Goods (verified)", MUG("10.00"), verified=True, wallet="0x" + "a" * 40)
    p.seed_store("pricey", "Pricey Ltd (verified)", MUG("12.00"), verified=True, wallet="0x" + "c" * 40)
    session = PaymentSession("100", per_payment_cap="60")
    orch = Orchestrator(p.transport, API_BASE, p.public_key_pem, SimulatedPayer(), session, TrustPolicy(), sleep=lambda s: None)
    r = orch.run(PurchaseTask("coffee mug", qty=5, ask_percent=15))
    print(f"status: {r.status}")
    for a in r.attempts:
        print(f"  {a.get('store')}: {a['outcome']}" + (f" ({a['reason']})" if a.get("reason") else ""))
    if r.order:
        print(f"bought from {r.store['storeName']}: paid {r.paid} (list {r.list_price}, saved {r.saved}), order {r.order['orderId']}")
        print(f"budget left: {session.remaining}")
    print("\ntrace:")
    for s in r.trace:
        print("  " + json.dumps(s))
