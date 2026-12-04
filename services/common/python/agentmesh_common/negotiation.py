"""Deterministic negotiation policy and signed quote tokens.

An LLM Seller Agent may *phrase* offers, but it can never go below the merchant floor:
every price comes from `evaluate()` and is clamped to `max_discount_percent`.
"""
import secrets
import time
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from .signing import Signer, b64u_decode, b64u_encode, canonical_json, sign_document, verify_document_with_signer

CENT = Decimal("0.01")
QUOTE_TTL_SECONDS = 15 * 60
MAX_LINE_QTY = 1000
MAX_LINES = 50

DEFAULT_TIERS = ((10, Decimal("12")), (5, Decimal("8")), (3, Decimal("5")))  # (min total units, pct)
BUNDLE_BONUS_PCT = Decimal("2")  # 3+ distinct SKUs


class QuoteError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def money(v) -> Decimal:
    return Decimal(str(v)).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Policy:
    max_discount_percent: Decimal = Decimal("15")
    min_order_value: Decimal = Decimal("0")
    tiers: tuple = DEFAULT_TIERS

    @classmethod
    def from_store(cls, store: dict) -> "Policy":
        pct = Decimal(str(store.get("maxDiscountPercent", 15)))
        return cls(max_discount_percent=max(Decimal(0), min(pct, Decimal(90))),
                   min_order_value=Decimal(str(store.get("minOrderValue", 0))))


@dataclass
class Decision:
    original_total: Decimal
    discounted_total: Decimal
    discount_percent: Decimal
    eligible_percent: Decimal
    reasons: list = field(default_factory=list)


def price_lines(items: list[dict], catalog: dict[str, dict]) -> list[dict]:
    """Price cart lines from the *server-side* catalog. Never trust client prices."""
    if not items or len(items) > MAX_LINES:
        raise QuoteError("invalid_cart", f"Cart must contain 1-{MAX_LINES} lines")
    seen, lines = set(), []
    for it in items:
        sku, qty = it.get("sku"), it.get("qty", it.get("quantity", 1))
        if not isinstance(sku, str) or not isinstance(qty, int) or isinstance(qty, bool) or not 1 <= qty <= MAX_LINE_QTY:
            raise QuoteError("invalid_cart", "Each line needs a sku and an integer qty between 1 and 1000")
        if sku in seen:
            raise QuoteError("invalid_cart", f"Duplicate sku {sku}")
        seen.add(sku)
        p = catalog.get(sku)
        if not p:
            raise QuoteError("unknown_sku", f"Unknown sku {sku}")
        if not p.get("inStock", True):
            raise QuoteError("out_of_stock", f"{sku} is out of stock")
        stock = p.get("stockCount")
        if stock is not None and int(stock) < qty:
            raise QuoteError("insufficient_stock", f"Only {stock} of {sku} available")
        lines.append({"sku": sku, "name": p.get("name", sku), "qty": qty,
                      "unitPrice": str(money(p["priceMin"])), "currency": p.get("priceCurrency", "USD")})
    if len({ln["currency"] for ln in lines}) != 1:
        raise QuoteError("mixed_currency", "All cart lines must share one currency")
    return lines


def total_of(lines: list[dict]) -> Decimal:
    return sum((Decimal(ln["unitPrice"]) * ln["qty"] for ln in lines), Decimal(0))


def evaluate(policy: Policy, lines: list[dict], ask_percent=None) -> Decision:
    original = money(total_of(lines))
    reasons, eligible = [], Decimal(0)
    if original < policy.min_order_value:
        reasons.append(f"Order below minimum {policy.min_order_value} for discounts")
        return Decision(original, original, Decimal(0), Decimal(0), reasons)
    units = sum(ln["qty"] for ln in lines)
    for min_units, pct in sorted(policy.tiers, reverse=True):
        if units >= min_units:
            eligible += pct
            reasons.append(f"Volume tier {min_units}+ units: {pct}%")
            break
    if len(lines) >= 3:
        eligible += BUNDLE_BONUS_PCT
        reasons.append(f"Bundle of {len(lines)} products: {BUNDLE_BONUS_PCT}%")
    eligible = min(eligible, policy.max_discount_percent)
    granted = eligible
    if ask_percent is not None:
        try:
            ask = max(Decimal(0), Decimal(str(ask_percent)))
        except Exception:
            ask = Decimal(0)
        if ask < eligible:
            granted = ask
            reasons.append(f"Buyer asked {ask}%, below eligible {eligible}%")
        elif ask > eligible:
            reasons.append(f"Buyer asked {ask}%, capped at {eligible}%")
    discounted = money(original * (Decimal(100) - granted) / Decimal(100))
    floor = money(original * (Decimal(100) - policy.max_discount_percent) / Decimal(100))
    if discounted < floor:  # defensive: unreachable, but the floor is the hard invariant
        discounted = floor
    return Decision(original, discounted, granted, eligible, reasons)


def issue_quote(*, store_id: str, lines: list[dict], decision: Decision, signer: Signer,
                buyer_ref: str = "", now: float | None = None) -> dict:
    now = int(now if now is not None else time.time())
    quote = {
        "quoteId": "q_" + secrets.token_hex(12),
        "storeId": store_id,
        "buyerRef": buyer_ref[:128],
        "items": [{"sku": ln["sku"], "qty": ln["qty"], "unitPrice": ln["unitPrice"]} for ln in lines],
        "currency": lines[0]["currency"],
        "originalTotal": str(decision.original_total),
        "discountedTotal": str(decision.discounted_total),
        "discountPercent": str(decision.discount_percent),
        "issuedAt": now,
        "expiresAt": now + QUOTE_TTL_SECONDS,
    }
    signed = sign_document(quote, signer)
    return {"quote": signed, "token": encode_token(signed)}


def encode_token(signed_quote: dict) -> str:
    return b64u_encode(canonical_json(signed_quote))


def decode_token(token: str) -> dict:
    import json

    try:
        q = json.loads(b64u_decode(token))
    except Exception:
        raise QuoteError("invalid_quote", "Quote token is malformed")
    if not isinstance(q, dict):
        raise QuoteError("invalid_quote", "Quote token is malformed")
    return q


def verify_quote(token: str, signer: Signer, *, store_id: str, now: float | None = None) -> dict:
    q = decode_token(token)
    if not verify_document_with_signer(q, signer):
        raise QuoteError("invalid_quote", "Quote signature is invalid")
    if q.get("storeId") != store_id:
        raise QuoteError("invalid_quote", "Quote belongs to a different store")
    if int(q.get("expiresAt", 0)) <= int(now if now is not None else time.time()):
        raise QuoteError("quote_expired", "Quote has expired")
    return q
