"""Platform directory: MCP server, REST search, and the public signing key.

  POST /v1/mcp                              Directory MCP (discover_stores, compare_products, ...)
  GET  /v1/directory/search?q=              REST wrapper over discover_stores
  GET  /v1/.well-known/agentmesh-public-key.pem   verify any manifest/quote signature (AC-3.2)
"""
import json
import os

import boto3

from agentmesh_common.api import CORS_HEADERS, ApiError, api_handler, respond
from agentmesh_common.directory import Directory, build_directory_mcp, mcp_http
from agentmesh_common.oss import OssClient
from agentmesh_common.repo import Repo
from agentmesh_common.signing import KmsSigner

_state: dict = {}


def deps():
    if not _state:
        repo = Repo()
        oss = OssClient(os.environ["OPENSEARCH_ENDPOINT"]) if os.environ.get("OPENSEARCH_ENDPOINT") else None
        bedrock = boto3.client("bedrock-runtime")

        def embed(text: str) -> list[float]:
            r = bedrock.invoke_model(modelId="amazon.titan-embed-text-v2:0", contentType="application/json",
                                     accept="application/json",
                                     body=json.dumps({"inputText": text[:8000], "dimensions": 1024, "normalize": True}))
            return json.loads(r["body"].read())["embedding"]

        _state.update(repo=repo, signer=KmsSigner(os.environ["SIGNING_KEY_ARN"]),
                      directory=Directory(repo, oss, embed))
    return _state


@api_handler
def lambda_handler(event, context):
    s = deps()
    resource, method = event.get("resource", ""), event.get("httpMethod", "").upper()
    if resource.endswith("/mcp") and method == "POST":
        return mcp_http(build_directory_mcp(s["repo"], s["signer"], s["directory"]), event.get("body") or "")
    if resource.endswith("/directory/search") and method == "GET":
        q = ((event.get("queryStringParameters") or {}).get("q") or "").strip()
        if not q:
            raise ApiError(400, "missing_query", "q is required")
        return respond(200, {"stores": s["directory"].discover_stores(q[:300])})
    if resource.endswith("/agentmesh-public-key.pem") and method == "GET":
        return {"statusCode": 200, "body": s["signer"].public_key_pem(),
                "headers": {"Content-Type": "application/x-pem-file", "Cache-Control": "public, max-age=3600",
                            **CORS_HEADERS}}
    raise ApiError(404, "not_found", "Route not found")
