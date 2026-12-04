"""AgentMesh multi-agent orchestration harness.

A deterministic, testable control layer around (optionally LLM-driven) buyer/seller agents:
least-privilege tools, cryptographic trust checks, spend-capped payment sessions, retries,
fallbacks between stores and full tracing. LLMs may plan and talk; this layer decides what
is allowed and what money can move.
"""
from .orchestrator import Orchestrator, PurchaseResult, PurchaseTask
from .payments import PaymentSession

__all__ = ["Orchestrator", "PurchaseResult", "PurchaseTask", "PaymentSession"]
