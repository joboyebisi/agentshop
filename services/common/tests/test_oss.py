import hashlib
import json
import urllib.request

import pytest

from agentmesh_common.oss import OssClient


class Creds:
    access_key, secret_key, token = "AKIATEST", "secret", "tok"

    def get_frozen_credentials(self):
        return self


class Session:
    def get_credentials(self):
        return Creds()


def test_requests_carry_signed_content_hash_and_sigv4(monkeypatch):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(req, timeout=0):
        seen["headers"] = {k.lower(): v for k, v in req.header_items()}
        seen["data"] = req.data
        return Resp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    OssClient("https://abc.eu-west-2.aoss.amazonaws.com", "eu-west-2", Session()).bulk_index([{"storeId": "s", "sku": "a"}])
    h = seen["headers"]
    assert h["x-amz-content-sha256"] == hashlib.sha256(seen["data"]).hexdigest()
    assert h["authorization"].startswith("AWS4-HMAC-SHA256") and "/aoss/aws4_request" in h["authorization"]
    assert "x-amz-content-sha256" in h["authorization"].split("SignedHeaders=")[1].split(",")[0]
    assert b'"_index": "agentmesh-products"' in seen["data"]
    _ = (json, pytest)
