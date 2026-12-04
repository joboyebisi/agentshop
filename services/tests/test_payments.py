import json

import pytest

from agentmesh_common import negotiation as neg, x402
from agentmesh_common.repo import ReserveConflict
from conftest import FakeEvents, load_handler, make_store

x = load_handler("payments-seller/x402-handler")
URL = "https://api.test/prod/v1/agents/st_test1/orders"
NET = "eip155:84532"


class Fac:
    def __init__(self, valid=True, settle_ok=True):
        self.valid, self.settle_ok, self.settled = valid, settle_ok, 0

    def verify(self, p, r):
        return {"isValid": self.valid, "payer": "0xBuyer", "invalidReason": "insufficient_funds"}

    def settle(self, p, r):
        self.settled += 1
        return {"success": self.settle_ok, "transaction": "0xtx", "network": NET, "errorReason": "boom", "payer": "0xBuyer"}


def deps(repo, signer, fac=None):
    return {"repo": repo, "signer": signer, "facilitator": fac or Fac(), "events": FakeEvents()}


def pay_header(challenge_header: str, tweak=None):
    pr = x402.b64_decode_json(challenge_header)
    accepted = {**pr["accepts"][0], **(tweak or {})}
    return x402.b64_encode_json({"x402Version": 2, "accepted": accepted, "payload": {"signature": "0xsig", "n": accepted["amount"]}})


def test_402_then_paid_order_decrements_stock_and_emits_event(repo, signer):
    store = make_store(repo)
    d = deps(repo, signer)
    body = {"items": [{"sku": "MUG", "qty": 2}], "buyerEmail": "b@x.com"}
    status, payload, headers = x.process(d, store, body, None, URL)
    assert status == 402
    req = x402.b64_decode_json(headers["PAYMENT-REQUIRED"])["accepts"][0]
    assert req["amount"] == "20000000" and req["network"] == NET and req["payTo"] == "0x" + "e" * 40
    status, payload, headers = x.process(d, store, body, pay_header(headers["PAYMENT-REQUIRED"]), URL)
    assert status == 201 and payload["status"] == "SETTLED" and payload["escrow"] is True
    assert "PAYMENT-RESPONSE" in headers
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 8
    assert repo.get_order("st_test1", payload["orderId"])["status"] == "SETTLED"
    assert d["events"].entries[0]["DetailType"] == "OrderConfirmed"


def test_replayed_payment_returns_same_order_without_double_decrement(repo, signer):
    store = make_store(repo)
    d = deps(repo, signer)
    body = {"items": [{"sku": "MUG", "qty": 1}]}
    _, _, h = x.process(d, store, body, None, URL)
    ph = pay_header(h["PAYMENT-REQUIRED"])
    s1, p1, _ = x.process(d, store, body, ph, URL)
    s2, p2, _ = x.process(d, store, body, ph, URL)
    assert (s1, s2) == (201, 200) and p2["duplicate"] and p2["orderId"] == p1["orderId"]
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 9
    assert d["facilitator"].settled == 1


def test_underpayment_is_rejected_with_fresh_challenge(repo, signer):
    store = make_store(repo)
    d = deps(repo, signer)
    body = {"items": [{"sku": "MUG", "qty": 2}]}
    _, _, h = x.process(d, store, body, None, URL)
    status, payload, _ = x.process(d, store, body, pay_header(h["PAYMENT-REQUIRED"], {"amount": "1"}), URL)
    assert status == 402 and "do not match" in payload["message"]
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 10


def test_invalid_payment_and_garbage_header(repo, signer):
    store = make_store(repo)
    body = {"items": [{"sku": "MUG", "qty": 1}]}
    d = deps(repo, signer, Fac(valid=False))
    _, _, h = x.process(d, store, body, None, URL)
    assert x.process(d, store, body, pay_header(h["PAYMENT-REQUIRED"]), URL)[0] == 402
    assert x.process(d, store, body, "%%%not-base64", URL)[0] == 402


def test_settlement_failure_releases_stock(repo, signer):
    store = make_store(repo)
    d = deps(repo, signer, Fac(settle_ok=False))
    body = {"items": [{"sku": "MUG", "qty": 3}]}
    _, _, h = x.process(d, store, body, None, URL)
    status, payload, _ = x.process(d, store, body, pay_header(h["PAYMENT-REQUIRED"]), URL)
    assert status == 402 and payload["error"] == "settlement_failed"
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 10
    assert not d["events"].entries


def test_insufficient_stock_and_unknown_sku(repo, signer):
    store = make_store(repo)
    d = deps(repo, signer)
    assert x.process(d, store, {"items": [{"sku": "CAP", "qty": 3}]}, None, URL)[1]["error"] == "insufficient_stock"
    assert x.process(d, store, {"items": [{"sku": "NOPE", "qty": 1}]}, None, URL)[0] == 404
    assert x.process(d, store, {"items": []}, None, URL)[0] == 422


def test_race_on_last_units_only_one_wins(repo, signer):
    store = make_store(repo)
    d = deps(repo, signer)
    body = {"items": [{"sku": "CAP", "qty": 2}]}
    _, _, h = x.process(d, store, body, None, URL)
    ph1 = pay_header(h["PAYMENT-REQUIRED"])
    ph2 = pay_header(h["PAYMENT-REQUIRED"], {"extra": {"name": "USDC", "version": "2", "salt": "2"}})
    assert x.process(d, store, body, ph1, URL)[0] == 201
    # second buyer: stock is gone, so the challenge itself is refused before any payment is taken
    s, p, _ = x.process(d, store, body, ph2, URL)
    assert s == 409 and d["facilitator"].settled == 1


def test_quote_discount_applies_once_and_cannot_be_forged(repo, signer):
    store = make_store(repo)
    d = deps(repo, signer)
    items = [{"sku": "MUG", "qty": 5}]
    from agentmesh_common.service import make_quote
    q = make_quote(repo, signer, store, items, ask_percent=50)
    assert q["quote"]["discountPercent"] == "8"
    body = {"items": items, "quoteToken": q["token"]}
    _, _, h = x.process(d, store, body, None, URL)
    assert x402.b64_decode_json(h["PAYMENT-REQUIRED"])["accepts"][0]["amount"] == "46000000"  # 50 - 8%
    ph = pay_header(h["PAYMENT-REQUIRED"])
    assert x.process(d, store, body, ph, URL)[0] == 201
    # reuse the quote with a different payment
    ph2 = pay_header(h["PAYMENT-REQUIRED"], {"extra": {"name": "USDC", "version": "2", "n": "2"}})
    s, p, _ = x.process(d, store, body, ph2, URL)
    assert s == 409 and p["error"] == "quote_used"
    # quote for a different cart is rejected
    s, p, _ = x.process(d, store, {"items": [{"sku": "MUG", "qty": 4}], "quoteToken": q["token"]}, None, URL)
    assert p["error"] == "quote_mismatch"
    # tampered quote
    forged = neg.decode_token(q["token"])
    forged["discountedTotal"] = "1.00"
    s, p, _ = x.process(d, store, {"items": items, "quoteToken": neg.encode_token(forged)}, None, URL)
    assert p["error"] == "invalid_quote"


def test_verified_store_pays_its_own_wallet(repo, signer):
    store = make_store(repo, trustTier="TIER_2_DOMAIN_VERIFIED", payoutWallet="0x" + "a" * 40)
    _, _, h = x.process(deps(repo, signer), store, {"items": [{"sku": "TEE", "qty": 1}]}, None, URL)
    assert x402.b64_decode_json(h["PAYMENT-REQUIRED"])["accepts"][0]["payTo"] == "0x" + "a" * 40


def test_unverified_store_without_escrow_wallet_is_unavailable(repo, signer, monkeypatch):
    monkeypatch.delenv("PLATFORM_ESCROW_WALLET")
    store = make_store(repo)
    with pytest.raises(Exception) as e:
        x.process(deps(repo, signer), store, {"items": [{"sku": "TEE", "qty": 1}]}, None, URL)
    assert getattr(e.value, "status", None) == 503


def test_non_usd_catalog_rejected(repo, signer):
    store = make_store(repo)
    repo.put_products("st_test1", [{"sku": "EUR1", "name": "Euro item", "description": "", "variants": [], "images": [],
                                    "inStock": True, "stockCount": None, "priceMin": "5.00", "priceCurrency": "EUR", "contentHash": "z"}])
    assert x.process(deps(repo, signer), store, {"items": [{"sku": "EUR1", "qty": 1}]}, None, URL)[1]["error"] == "unsupported_currency"


def test_release_order_restocks_and_is_not_repeatable(repo):
    make_store(repo)
    order = {"orderId": "o1", "storeId": "st_test1", "status": "PENDING", "total": "20.00",
             "items": [{"sku": "MUG", "qty": 4, "tracksStock": True}]}
    repo.reserve_order(order, idem_key="k1")
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 6
    with pytest.raises(ReserveConflict):
        repo.reserve_order({**order, "orderId": "o2"}, idem_key="k1")
    repo.release_order("st_test1", "o1", order["items"], "FAILED", "x")
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 10
    with pytest.raises(Exception):  # second release must not double-restock
        repo.release_order("st_test1", "o1", order["items"], "FAILED", "x")
    assert repo.get_products("st_test1", ["MUG"])["MUG"]["stockCount"] == 10
