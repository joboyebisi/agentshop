"""MCP (Streamable HTTP, JSON responses) client plus a least-privilege tool scope."""
import itertools
import json

from .transport import Transport, TransportError


class McpError(Exception):
    pass


class McpToolError(McpError):
    """The tool ran and reported isError=true (a business-level refusal, not a network failure)."""


class ToolNotAllowed(McpError):
    pass


class McpClient:
    def __init__(self, transport: Transport, url: str):
        self.t, self.url, self._ids, self._ready = transport, url, itertools.count(1), False

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        body = json.dumps({"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params or {}}).encode()
        r = self.t.request("POST", self.url, {"Content-Type": "application/json", "Accept": "application/json"}, body)
        if r.status >= 500:
            raise TransportError(f"MCP server error {r.status}")
        data = r.json()
        if not isinstance(data, dict):
            raise McpError("Malformed MCP response")
        if "error" in data:
            raise McpError(data["error"].get("message", "MCP error"))
        return data["result"]

    def initialize(self) -> None:
        if not self._ready:
            self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "agentmesh-harness", "version": "1.0"}})
            self._ready = True

    def list_tools(self) -> list[dict]:
        self.initialize()
        return self._rpc("tools/list")["tools"]

    def call(self, name: str, arguments: dict) -> dict:
        self.initialize()
        res = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if res.get("isError"):
            raise McpToolError(res["content"][0]["text"] if res.get("content") else "tool error")
        return res.get("structuredContent") or json.loads(res["content"][0]["text"])


class ScopedMcp:
    """Wraps a client so an agent can only call the tools it was granted."""

    def __init__(self, client: McpClient, allowed: set[str], agent: str):
        self._c, self.allowed, self.agent = client, set(allowed), agent

    def call(self, name: str, arguments: dict) -> dict:
        if name not in self.allowed:
            raise ToolNotAllowed(f"{self.agent} may not call {name}")
        return self._c.call(name, arguments)
