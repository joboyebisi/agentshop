"""Buyer-side trust verification (Pillar 3, AC-3.5)."""
import time
from dataclasses import dataclass, field
from decimal import Decimal

from agentmesh_common.signing import verify_document

TIER_2 = "TIER_2_DOMAIN_VERIFIED"


@dataclass
class TrustPolicy:
    """Buyer-defined trust thresholds. Above `verified_above_usd` the store must be domain-verified."""
    verified_above_usd: Decimal = Decimal("10")
    allow_escrow: bool = True
    allowed_networks: tuple = ("eip155:84532", "eip155:8453")
    min_manifest_ttl_s: int = 60


@dataclass
class TrustVerdict:
    ok: bool
    tier: str | None = None
    reasons: list = field(default_factory=list)
    manifest: dict | None = None


class TrustVerifier:
    def __init__(self, public_key_pem: str, policy: TrustPolicy | None = None, clock=time.time):
        self.pem, self.policy, self.clock = public_key_pem, policy or TrustPolicy(), clock

    def verify(self, manifest: dict, *, expected_store_id: str, amount_usd: Decimal) -> TrustVerdict:
        v = TrustVerdict(ok=False, manifest=manifest, tier=manifest.get("trustTier"))
        if not verify_document(manifest, self.pem):
            v.reasons.append("manifest signature is invalid")
            return v
        if manifest.get("storeId") != expected_store_id:
            v.reasons.append("manifest is for a different store")
        if int(manifest.get("expiresAt", 0)) - self.clock() < self.policy.min_manifest_ttl_s:
            v.reasons.append("manifest expired")
        x = manifest.get("x402") or {}
        if "x402" not in manifest.get("paymentRails", []):
            v.reasons.append("store does not accept x402")
        if x.get("network") not in self.policy.allowed_networks:
            v.reasons.append(f"network {x.get('network')} not allowed")
        if x.get("escrow") and not self.policy.allow_escrow:
            v.reasons.append("store is paid via escrow and policy forbids it")
        if amount_usd > self.policy.verified_above_usd and manifest.get("trustTier") != TIER_2:
            v.reasons.append(f"amount {amount_usd} exceeds {self.policy.verified_above_usd} and store is not domain-verified")
        v.ok = not v.reasons
        return v


def untrusted(text: str, limit: int = 500) -> str:
    """Wrap merchant-controlled text before it can reach an LLM: bounded, delimited, and labelled as data."""
    clean = "".join(c for c in str(text) if c.isprintable() or c in "\n\t")[:limit].replace("<", "‹").replace(">", "›")
    return f"<untrusted_merchant_text>{clean}</untrusted_merchant_text>"
