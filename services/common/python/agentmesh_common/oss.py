"""Tiny OpenSearch Serverless client using SigV4 over urllib (no extra dependencies)."""
import json
import os
import urllib.request

INDEX = "agentmesh-products"
EMBED_DIM = 1024  # Titan Text Embeddings v2 default


class OssClient:
    def __init__(self, endpoint: str, region: str | None = None, session=None):
        import boto3

        self.endpoint = endpoint.rstrip("/")
        self.region = region or os.environ.get("AWS_REGION", "us-east-1")
        self._session = session or boto3.Session()

    def _call(self, method: str, path: str, body: dict | str | None = None, ok=(200, 201)) -> dict:
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest

        data = body if isinstance(body, str) else (json.dumps(body) if body is not None else "")
        url = f"{self.endpoint}{path}"
        import hashlib

        # OpenSearch Serverless rejects requests without a signed x-amz-content-sha256 header.
        req = AWSRequest(method=method, url=url, data=data,
                         headers={"Content-Type": "application/json" if not isinstance(body, str) else "application/x-ndjson",
                                  "x-amz-content-sha256": hashlib.sha256(data.encode()).hexdigest()})
        SigV4Auth(self._session.get_credentials(), "aoss", self.region).add_auth(req)
        r = urllib.request.Request(url, data=data.encode() if data else None, method=method, headers=dict(req.headers))
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            if e.code in ok:
                return {}
            raise RuntimeError(f"OpenSearch {method} {path} -> {e.code}: {e.read()[:300]!r}")

    def ensure_index(self) -> None:
        mapping = {"settings": {"index": {"knn": True}}, "mappings": {"properties": {
            "storeId": {"type": "keyword"}, "sku": {"type": "keyword"}, "name": {"type": "text"},
            "description": {"type": "text"}, "priceMin": {"type": "float"}, "currency": {"type": "keyword"},
            "inStock": {"type": "boolean"}, "storeName": {"type": "text"},
            "embedding": {"type": "knn_vector", "dimension": EMBED_DIM,
                          "method": {"name": "hnsw", "engine": "faiss", "space_type": "innerproduct"}}}}}
        try:
            self._call("PUT", f"/{INDEX}", mapping)
        except RuntimeError as e:
            if "resource_already_exists" not in str(e) and "400" not in str(e):
                raise

    def bulk_index(self, docs: list[dict]) -> int:
        if not docs:
            return 0
        lines = []
        for d in docs:
            lines.append(json.dumps({"index": {"_index": INDEX}}))
            lines.append(json.dumps(d))
        self._call("POST", "/_bulk", "\n".join(lines) + "\n")
        return len(docs)

    def delete_skus(self, store_id: str, skus: list[str]) -> None:
        q = {"query": {"bool": {"filter": [{"term": {"storeId": store_id}}, {"terms": {"sku": skus}}]}}}
        self._call("POST", f"/{INDEX}/_delete_by_query", q, ok=(200, 404))

    def knn(self, vector: list[float], k: int = 10, store_ids: list[str] | None = None) -> list[dict]:
        q: dict = {"size": k, "query": {"knn": {"embedding": {"vector": vector, "k": k}}},
                   "_source": {"excludes": ["embedding"]}}
        if store_ids:
            q["query"] = {"knn": {"embedding": {"vector": vector, "k": k,
                                                "filter": {"terms": {"storeId": store_ids}}}}}
        res = self._call("POST", f"/{INDEX}/_search", q)
        return [{**h["_source"], "score": h.get("_score")} for h in res.get("hits", {}).get("hits", [])]
