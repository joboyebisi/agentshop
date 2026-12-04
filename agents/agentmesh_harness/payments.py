"""Spend-capped payment sessions and the buyer-side x402 flow."""
import json
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable, Protocol

from agentmesh_common import x402

from .transport import Response, Transport, TransportError


class BudgetExceeded(Exception):
    pass


class PaymentRefused(Exception):
    """The seller's payment terms failed the buyer's checks. Nothing was signed or sent."""


class PaymentAmbiguous(Exception):
    """A payment was sent but its outcome is unknown. Reconcile before paying again."""


class PaymentSession:
    """Local mirror of an AgentCore PaymentSession: hard spend cap + per-payment cap + expiry.

    Enforced here even when AgentCore enforces its own limit (defence in depth)."""

    def __init__(self, max_spend: Decimal | str, per_payment_cap: Decimal | str | None = None,
                 expires_in_s: int = 3600, clock=time.time):
        self.max_spend, self.spent = Decimal(str(max_spend)), Decimal(0)
        self.per_payment_cap = Decimal(str(per_payment_cap)) if per_payment_cap is not None else None
        self.clock, self.expires_at = clock, clock() + expires_in_s
        self.ledger: list[dict] = []

    @property
    def remaining(self) -> Decimal:
        return self.max_spend - self.spent

    def reserve(self, amount: Decimal, memo: str = "") -> None:
        if self.clock() > self.expires_at:
            raise BudgetExceeded("payment session expired")
        if self.per_payment_cap is not None and amount > self.per_payment_cap:
            raise BudgetExceeded(f"{amount} exceeds per-payment cap {self.per_payment_cap}")
        if amount > self.remaining:
            raise BudgetExceeded(f"{amount} exceeds remaining budget {self.remaining}")
        self.spent += amount
        self.ledger.append({"amount": str(amount), "memo": memo, "state": "reserved"})

    def release(self, amount: Decimal) -> None:
        self.spent -= amount
        if self.ledger:
            self.ledger[-1]["state"] = "released"

    def commit(self) -> None:
        if self.ledger:
            self.ledger[-1]["state"] = "committed"


class Payer(Protocol):
    def sign(self, payment_required: dict) -> dict:
        """Return an x402 PaymentPayload for the first accepted requirement."""


class AgentCorePayer:
    """Signs with Amazon Bedrock AgentCore `ProcessPayment` (CRYPTO_X402). Never sees private keys."""

    def __init__(self, client, manager_arn: str, session_id: str, instrument_id: str, user_id: str, agent_name: str = "agentmesh-buyer"):
        self.c, self.arn, self.session, self.instrument, self.user, self.agent = client, manager_arn, session_id, instrument_id, user_id, agent_name

    def sign(self, payment_required: dict) -> dict:
        r = self.c.process_payment(
            userId=self.user, agentName=self.agent, paymentManagerArn=self.arn, paymentSessionId=self.session,
            paymentInstrumentId=self.instrument, paymentType="CRYPTO_X402",
            paymentInput={"cryptoX402": {"version": "2", "payload": payment_required}})
        return r["paymentOutput"]["cryptoX402"]["payload"]


@dataclass
class OrderOutcome:
    status: int
    order: dict
    settlement: dict | None


class X402Client:
    def __init__(self, transport: Transport, *, allowed_networks: tuple, sleep: Callable[[float], None] = time.sleep, retries: int = 2):
        self.t, self.networks, self.sleep, self.retries = transport, allowed_networks, sleep, retries

    def _post(self, url: str, body: bytes, headers: dict) -> Response:
        return self.t.request("POST", url, {"Content-Type": "application/json", **headers}, body)

    def buy(self, url: str, cart: dict, *, expected_total: Decimal, pay_to: str, session: PaymentSession, payer: Payer) -> OrderOutcome:
        body = json.dumps(cart).encode()
        r = self._post(url, body, {})
        if r.status in (200, 201):
            raise PaymentRefused("store accepted the order without payment; refusing to continue")
        if r.status != 402:
            raise PaymentRefused(f"unexpected status {r.status}: {r.text[:200]}")
        try:
            pr = x402.b64_decode_json(r.headers.get("payment-required") or r.headers.get("PAYMENT-REQUIRED", ""))
            req = pr["accepts"][0]
        except (x402.X402Error, KeyError, IndexError):
            raise PaymentRefused("malformed payment requirements")
        # --- buyer-side checks: everything the seller says is verified against what we expect ---
        if req.get("scheme") != "exact" or req.get("network") not in self.networks:
            raise PaymentRefused(f"unsupported scheme/network {req.get('scheme')}/{req.get('network')}")
        if str(req.get("payTo", "")).lower() != pay_to.lower():
            raise PaymentRefused("payTo does not match the signed manifest")
        if str(req.get("amount")) != x402.usd_to_atomic(expected_total):
            raise PaymentRefused(f"amount {req.get('amount')} does not match agreed total {expected_total}")
        session.reserve(expected_total, memo=url)
        try:
            payload = payer.sign(pr)
        except Exception as e:  # signing failed: nothing was sent
            session.release(expected_total)
            raise PaymentRefused(f"signing failed: {e}") from e
        header = x402.b64_encode_json(payload)
        last_err: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                resp = self._post(url, body, {"PAYMENT-SIGNATURE": header})  # same header => server dedupes (idempotent)
            except TransportError as e:
                last_err = e
                self.sleep(0.2 * 2 ** attempt)
                continue
            if resp.status in (200, 201):
                session.commit()
                settle = None
                if resp.headers.get("payment-response"):
                    settle = x402.b64_decode_json(resp.headers["payment-response"])
                return OrderOutcome(resp.status, resp.json(), settle)
            if resp.status in (402, 409, 410, 422, 404):  # definite rejection: money did not move
                session.release(expected_total)
                raise PaymentRefused(f"seller rejected payment ({resp.status}): {resp.text[:200]}")
            last_err = TransportError(f"status {resp.status}")
            self.sleep(0.2 * 2 ** attempt)
        # Unknown outcome: keep the reservation so we never double spend, and surface for reconciliation.
        raise PaymentAmbiguous(f"payment outcome unknown after retries: {last_err}")


def redact(headers: dict) -> dict:
    return {k: ("<redacted>" if k.lower() in ("payment-signature", "authorization") else v) for k, v in headers.items()}

