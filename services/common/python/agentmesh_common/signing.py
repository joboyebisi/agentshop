"""ECDSA P-256 signing for agent.json manifests and quote tokens.

Production uses AWS KMS (KmsSigner). LocalSigner uses a software key for tests, the
local harness and dev. Both produce DER-encoded ECDSA-SHA256 signatures, so a buyer
agent can verify either with only the published public key (verify_with_pem).
"""
import base64
import json
from typing import Any, Protocol


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def b64u_encode(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Signer(Protocol):
    def sign(self, message: bytes) -> bytes: ...
    def verify(self, message: bytes, signature: bytes) -> bool: ...
    def public_key_pem(self) -> str: ...


class KmsSigner:
    def __init__(self, key_id: str, client=None):
        import boto3

        self.key_id = key_id
        self._kms = client or boto3.client("kms")

    def sign(self, message: bytes) -> bytes:
        r = self._kms.sign(KeyId=self.key_id, Message=message, MessageType="RAW",
                           SigningAlgorithm="ECDSA_SHA_256")
        return r["Signature"]

    def verify(self, message: bytes, signature: bytes) -> bool:
        try:
            r = self._kms.verify(KeyId=self.key_id, Message=message, MessageType="RAW",
                                 Signature=signature, SigningAlgorithm="ECDSA_SHA_256")
            return bool(r.get("SignatureValid"))
        except self._kms.exceptions.KMSInvalidSignatureException:
            return False

    def public_key_pem(self) -> str:
        der = self._kms.get_public_key(KeyId=self.key_id)["PublicKey"]
        b64 = base64.encodebytes(der).decode().replace("\n", "")
        lines = [b64[i:i + 64] for i in range(0, len(b64), 64)]
        return "-----BEGIN PUBLIC KEY-----\n" + "\n".join(lines) + "\n-----END PUBLIC KEY-----\n"


class LocalSigner:
    """Software P-256 key. Never use in production."""

    def __init__(self, private_key=None):
        from cryptography.hazmat.primitives.asymmetric import ec

        self._key = private_key or ec.generate_private_key(ec.SECP256R1())

    def sign(self, message: bytes) -> bytes:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec

        return self._key.sign(message, ec.ECDSA(hashes.SHA256()))

    def verify(self, message: bytes, signature: bytes) -> bool:
        return _verify_key(self._key.public_key(), message, signature)

    def public_key_pem(self) -> str:
        from cryptography.hazmat.primitives import serialization

        return self._key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode()


def _verify_key(public_key, message: bytes, signature: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    try:
        public_key.verify(signature, message, ec.ECDSA(hashes.SHA256()))
        return True
    except InvalidSignature:
        return False


def verify_with_pem(public_key_pem: str, message: bytes, signature: bytes) -> bool:
    """Verify using only the published public key (what a buyer agent does)."""
    from cryptography.hazmat.primitives import serialization

    key = serialization.load_pem_public_key(public_key_pem.encode())
    return _verify_key(key, message, signature)


def sign_document(doc: dict, signer: Signer, field: str = "signature") -> dict:
    body = {k: v for k, v in doc.items() if k != field}
    return {**body, field: b64u_encode(signer.sign(canonical_json(body)))}


def verify_document(doc: dict, public_key_pem: str, field: str = "signature") -> bool:
    sig = doc.get(field)
    if not isinstance(sig, str):
        return False
    body = {k: v for k, v in doc.items() if k != field}
    try:
        return verify_with_pem(public_key_pem, canonical_json(body), b64u_decode(sig))
    except Exception:  # noqa: BLE001 - malformed signature/key means invalid
        return False


def verify_document_with_signer(doc: dict, signer: Signer, field: str = "signature") -> bool:
    sig = doc.get(field)
    if not isinstance(sig, str):
        return False
    body = {k: v for k, v in doc.items() if k != field}
    try:
        return signer.verify(canonical_json(body), b64u_decode(sig))
    except Exception:  # noqa: BLE001
        return False
