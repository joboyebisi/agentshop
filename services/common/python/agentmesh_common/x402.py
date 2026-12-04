"""x402 v2 seller-side helpers (HTTP transport, `exact` scheme, EVM USDC).

Spec: https://github.com/coinbase/x402/blob/main/specs/x402-specification-v2.md
 - 402 response carries base64(JSON PaymentRequired) in the PAYMENT-REQUIRED header.
 - Client retries with base64(JSON PaymentPayload) in PAYMENT-SIGNATURE.
 - Seller calls the facilitator POST /verify then POST /settle.
 - Success response carries base64(JSON SettleResponse) in PAYMENT-RESPONSE.
The *buyer* signs with AgentCore `ProcessPayment`; the seller never calls it.
"""
import base64
import json
import urllib.request
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable

X402_VERSION = 2
USDC_DECIMALS = 6
MAX_HEADER_BYTES = 16 * 1024

# CAIP-2 network -> USDC contract + EIP-712 domain info (from the x402 spec / Circle).
NETWORKS = {
    "eip155:8453": {"name": "base", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                    "extra": {"name": "USD Coin", "version": "2"}},
    "eip155:84532": {"name": "base-sepolia", "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
                     "extra": {"name": "USDC", "version": "2"}},
}


class X402Error(Exception):
    pass


def usd_to_atomic(amount: Decimal | str) -> str:
    """Convert a USD amount (1 USD == 1 USDC) to atomic USDC units."""
    d = Decimal(str(amount))
    if d <= 0:
        raise X402Error("Amount must be positive")
    atomic = (d * (10 ** USDC_DECIMALS)).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    if atomic < 1:
        raise X402Error("Amount below minimum USDC unit")
    return str(int(atomic))


def b64_encode_json(obj: dict) -> str:
    return base64.b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode()


def b64_decode_json(value: str) -> dict:
    if not value or len(value) > MAX_HEADER_BYTES:
        raise X402Error("Payment header missing or too large")
    try:
        obj = json.loads(base64.b64decode(value, validate=True))
    except Exception:
        raise X402Error("Payment header is not valid base64 JSON")
    if not isinstance(obj, dict):
        raise X402Error("Payment header must decode to an object")
    return obj


def build_requirements(*, network: str, amount_atomic: str, pay_to: str, max_timeout: int = 300) -> dict:
    net = NETWORKS.get(network)
    if not net:
        raise X402Error(f"Unsupported network {network}")
    return {"scheme": "exact", "network": network, "amount": amount_atomic, "asset": net["asset"],
            "payTo": pay_to, "maxTimeoutSeconds": max_timeout, "extra": dict(net["extra"])}


def build_payment_required(*, resource_url: str, description: str, requirements: dict,
                           error: str = "PAYMENT-SIGNATURE header is required") -> dict:
    return {"x402Version": X402_VERSION, "error": error,
            "resource": {"url": resource_url, "description": description, "mimeType": "application/json"},
            "accepts": [requirements]}


def requirements_match(payload: dict, requirements: dict) -> bool:
    """The client's `accepted` terms must equal what we require (no cheaper counter-offer)."""
    accepted = payload.get("accepted")
    if not isinstance(accepted, dict):
        return False
    for k in ("scheme", "network", "amount", "asset", "payTo"):
        if str(accepted.get(k, "")).lower() != str(requirements.get(k, "")).lower():
            return False
    return True


Post = Callable[[str, dict], dict]


def _http_post(url: str, body: dict, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # facilitator URL is trusted config
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read())
        except Exception:
            return {"isValid": False, "success": False, "invalidReason": f"facilitator_http_{e.code}",
                    "errorReason": f"facilitator_http_{e.code}"}


class FacilitatorClient:
    def __init__(self, base_url: str, post: Post | None = None):
        self.base_url = base_url.rstrip("/")
        self._post = post or _http_post

    def _body(self, payload: dict, requirements: dict) -> dict:
        return {"x402Version": X402_VERSION, "paymentPayload": payload, "paymentRequirements": requirements}

    def verify(self, payload: dict, requirements: dict) -> dict:
        return self._post(f"{self.base_url}/verify", self._body(payload, requirements))

    def settle(self, payload: dict, requirements: dict) -> dict:
        return self._post(f"{self.base_url}/settle", self._body(payload, requirements))
