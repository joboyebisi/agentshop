"""Deterministic multi-agent purchase workflow: discover -> verify trust -> negotiate -> pay -> confirm.

Each stage is a small agent with the minimum tool scope it needs. A failure at any stage moves on to the
next-best store; a payment of unknown outcome stops everything for reconciliation (never double-spend).
"""
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable

from agentmesh_common import negotiation as neg
from agentmesh_common.signing import verify_document

from .mcp_client import McpClient, McpError, McpToolError, ScopedMcp
from .payments import (BudgetExceeded, Payer, PaymentAmbiguous, PaymentRefused, PaymentSession, X402Client)
from .transport import Transport, TransportError
from .trust import TrustPolicy, TrustVerifier

MIN_QUOTE_TTL_S = 60


class Trace:
    """Ordered spans for debugging/audit. Secrets never enter: only agent, step, outcome and small facts."""

    def __init__(self, clock=time.monotonic):
        self.spans, self._clock = [], clock

    def span(self, agent: str, step: str, fn: Callable, **facts):
        t0 = self._clock()
        try:
            out = fn()
            self.spans.append({"agent": agent, "step": step, "ok": True, "ms": round((self._clock() - t0) * 1000, 2), **facts})
            return out
        except Exception as e:
            self.spans.append({"agent": agent, "step": step, "ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}",
                               "ms": round((self._clock() - t0) * 1000, 2), **facts})
            raise


def with_retries(fn: Callable, attempts: int = 3, base: float = 0.2, sleep: Callable[[float], None] = time.sleep):
    """Retry only network-level failures; business refusals are never retried."""
    for i in range(attempts):
        try:
            return fn()
        except TransportError:
            if i == attempts - 1:
                raise
            sleep(base * 2 ** i)


@dataclass
class PurchaseTask:
    query: str
    qty: int = 1
    max_unit_price: Decimal | None = None
    ask_percent: float = 10.0
    buyer_email: str | None = None
    max_stores: int = 3


@dataclass
class PurchaseResult:
    status: str  # PURCHASED | NO_OFFERS | FAILED | NEEDS_RECONCILIATION
    order: dict | None = None
    store: dict | None = None
    paid: Decimal | None = None
    list_price: Decimal | None = None
    attempts: list = field(default_factory=list)
    trace: list = field(default_factory=list)

    @property
    def saved(self) -> Decimal:
        return (self.list_price - self.paid) if self.paid is not None and self.list_price is not None else Decimal(0)


class Orchestrator:
    def __init__(self, transport: Transport, api_base: str, public_key_pem: str, payer: Payer, session: PaymentSession,
                 trust: TrustPolicy | None = None, sleep: Callable[[float], None] = time.sleep, clock=time.time,
                 approver: Callable[[dict], bool] | None = None, approve_above: Decimal = Decimal("0")):
        self.t, self.base, self.pem, self.payer, self.session = transport, api_base.rstrip("/"), public_key_pem, payer, session
        self.policy = trust or TrustPolicy()
        self.verifier = TrustVerifier(public_key_pem, self.policy, clock)
        self.x402 = X402Client(transport, allowed_networks=self.policy.allowed_networks, sleep=sleep)
        self.sleep, self.clock = sleep, clock
        self.approver, self.approve_above = approver, approve_above  # human-in-the-loop gate before any money moves
        directory = McpClient(transport, f"{self.base}/v1/mcp")
        self.discovery = ScopedMcp(directory, {"compare_products", "discover_stores"}, "DiscoveryAgent")
        self.manifests = ScopedMcp(directory, {"get_store_manifest"}, "TrustAgent")

    # ---- stage agents ----
    def _discover(self, task: PurchaseTask, tr: Trace) -> list[dict]:
        res = tr.span("DiscoveryAgent", "compare_products", lambda: with_retries(
            lambda: self.discovery.call("compare_products", {"query": task.query, "sort": "price"}), sleep=self.sleep), query=task.query[:80])
        offers, seen = [], set()
        for o in res.get("offers", []):
            price = Decimal(str(o["price"]))
            if task.max_unit_price is not None and price > task.max_unit_price:
                continue
            if o["storeId"] in seen:
                continue
            seen.add(o["storeId"])
            offers.append({**o, "price": price})
        return offers[:task.max_stores]

    def _verify(self, offer: dict, task: PurchaseTask, tr: Trace) -> dict:
        manifest = tr.span("TrustAgent", "get_store_manifest", lambda: with_retries(
            lambda: self.manifests.call("get_store_manifest", {"storeId": offer["storeId"]}), sleep=self.sleep), storeId=offer["storeId"])
        verdict = self.verifier.verify(manifest, expected_store_id=offer["storeId"], amount_usd=offer["price"] * task.qty)
        tr.spans.append({"agent": "TrustAgent", "step": "verify_manifest", "ok": verdict.ok, "storeId": offer["storeId"],
                         "tier": verdict.tier, "reasons": verdict.reasons})
        if not verdict.ok:
            raise PaymentRefused("trust check failed: " + "; ".join(verdict.reasons))
        return manifest

    def _negotiate(self, manifest: dict, offer: dict, task: PurchaseTask, tr: Trace) -> dict:
        store_mcp = ScopedMcp(McpClient(self.t, manifest["mcpEndpoint"]), {"negotiate_quote"}, "NegotiatorAgent")
        items = [{"sku": offer["sku"], "qty": task.qty}]
        out = tr.span("NegotiatorAgent", "negotiate_quote", lambda: with_retries(
            lambda: store_mcp.call("negotiate_quote", {"items": items, "askPercent": task.ask_percent, "buyerRef": "harness"}),
            sleep=self.sleep), storeId=offer["storeId"], ask=task.ask_percent)
        q = out["quote"]
        if not verify_document(q, self.pem):
            raise PaymentRefused("quote signature invalid")
        if q["storeId"] != offer["storeId"] or [(i["sku"], i["qty"]) for i in q["items"]] != [(offer["sku"], task.qty)]:
            raise PaymentRefused("quote does not match the requested items")
        list_total = offer["price"] * task.qty
        if neg.money(q["originalTotal"]) != neg.money(list_total):
            raise PaymentRefused(f"store price changed: expected {neg.money(list_total)}, quote says {q['originalTotal']}")
        if Decimal(q["discountedTotal"]) > Decimal(q["originalTotal"]):
            raise PaymentRefused("quote is more expensive than list price")
        if int(q["expiresAt"]) - self.clock() < MIN_QUOTE_TTL_S:
            raise PaymentRefused("quote expires too soon to pay safely")
        return {"quote": q, "token": out["token"]}

    def _pay(self, manifest: dict, offer: dict, task: PurchaseTask, quote: dict, tr: Trace):
        total = Decimal(quote["quote"]["discountedTotal"])
        if self.approver and total > self.approve_above:
            summary = {"store": manifest["storeName"], "domain": manifest["domain"], "trustTier": manifest["trustTier"],
                       "sku": offer["sku"], "qty": task.qty, "total": str(total), "listTotal": quote["quote"]["originalTotal"],
                       "escrow": manifest["x402"]["escrow"]}
            if not tr.span("BuyerApproval", "approve", lambda: self.approver(summary), total=str(total)):
                raise PaymentRefused("buyer declined the purchase")
        cart = {"items": [{"sku": offer["sku"], "qty": task.qty}], "quoteToken": quote["token"]}
        if task.buyer_email:
            cart["buyerEmail"] = task.buyer_email
        return tr.span("PaymentAgent", "x402_pay", lambda: self.x402.buy(
            manifest["ordersEndpoint"], cart, expected_total=total, pay_to=manifest["x402"]["payTo"],
            session=self.session, payer=self.payer), storeId=offer["storeId"], total=str(total))

    def _confirm(self, manifest: dict, outcome, tr: Trace) -> dict:
        def get():
            r = self.t.request("GET", f"{manifest['ordersEndpoint']}/{outcome.order['orderId']}")
            if r.status != 200 or r.json().get("status") != "SETTLED":
                raise PaymentRefused(f"order not settled: {r.status} {r.text[:120]}")
            return r.json()
        return tr.span("PaymentAgent", "confirm_order", lambda: with_retries(get, sleep=self.sleep), orderId=outcome.order["orderId"])

    # ---- workflow ----
    def run(self, task: PurchaseTask) -> PurchaseResult:
        tr, res = Trace(), PurchaseResult(status="FAILED")
        try:
            offers = self._discover(task, tr)
        except (McpError, TransportError) as e:
            res.trace = tr.spans
            res.attempts.append({"stage": "discover", "reason": str(e)})
            return res
        if not offers:
            res.status, res.trace = "NO_OFFERS", tr.spans
            return res
        for offer in offers:
            attempt = {"storeId": offer["storeId"], "store": offer.get("storeName")}
            res.attempts.append(attempt)
            payment_sent = False
            try:
                manifest = self._verify(offer, task, tr)
                quote = self._negotiate(manifest, offer, task, tr)
                outcome = self._pay(manifest, offer, task, quote, tr)
                payment_sent = True  # money has moved: from here a failure must never fall through to another store
                order = self._confirm(manifest, outcome, tr)
            except (PaymentRefused, McpToolError, McpError, TransportError) as e:
                if not payment_sent:
                    attempt["outcome"], attempt["reason"] = "skipped", str(e)[:300]
                    continue
                attempt["outcome"], attempt["reason"] = "ambiguous", f"paid but not confirmed: {str(e)[:250]}"
                res.status, res.trace = "NEEDS_RECONCILIATION", tr.spans
                return res
            except PaymentAmbiguous as e:
                attempt["outcome"], attempt["reason"] = "ambiguous", str(e)
                res.status, res.trace = "NEEDS_RECONCILIATION", tr.spans
                return res
            except (PaymentRefused, McpToolError, McpError, BudgetExceeded, TransportError) as e:
                attempt["outcome"], attempt["reason"] = "skipped", str(e)[:300]
                continue
            attempt["outcome"] = "purchased"
            q = quote["quote"]
            res.status, res.order, res.store = "PURCHASED", order, manifest
            res.paid, res.list_price = Decimal(q["discountedTotal"]), Decimal(q["originalTotal"])
            res.trace = tr.spans
            return res
        res.trace = tr.spans
        return res
