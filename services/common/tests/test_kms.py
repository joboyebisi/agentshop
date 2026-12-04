import boto3
import pytest
from moto import mock_aws

from agentmesh_common import negotiation as neg
from agentmesh_common.signing import KmsSigner, sign_document, verify_document


@pytest.fixture
def kms_signer():
    with mock_aws():
        c = boto3.client("kms", region_name="us-east-1")
        key = c.create_key(KeySpec="ECC_NIST_P256", KeyUsage="SIGN_VERIFY")["KeyMetadata"]["KeyId"]
        yield KmsSigner(key, c)


def test_kms_signature_verifies_with_only_the_published_public_key(kms_signer):
    doc = sign_document({"storeId": "st_1", "trustTier": "TIER_2_DOMAIN_VERIFIED"}, kms_signer)
    pem = kms_signer.public_key_pem()
    assert pem.startswith("-----BEGIN PUBLIC KEY-----") and verify_document(doc, pem)
    assert not verify_document({**doc, "trustTier": "TIER_1_UNCLAIMED"}, pem)


def test_kms_verify_roundtrip_and_quote_tokens(kms_signer):
    assert kms_signer.verify(b"msg", kms_signer.sign(b"msg")) is True
    assert kms_signer.verify(b"other", kms_signer.sign(b"msg")) is False
    lines = [{"sku": "A", "qty": 3, "unitPrice": "10.00", "currency": "USD", "name": "A"}]
    out = neg.issue_quote(store_id="s1", lines=lines, decision=neg.evaluate(neg.Policy(), lines), signer=kms_signer, now=1000)
    assert neg.verify_quote(out["token"], kms_signer, store_id="s1", now=1001)["storeId"] == "s1"
    assert verify_document(out["quote"], kms_signer.public_key_pem())
