"""Minimal stateless MCP server (JSON-RPC 2.0 over HTTP POST, Streamable HTTP transport).

Implements initialize, ping, tools/list and tools/call, which is what MCP clients
(Claude, Cursor, ChatGPT connectors, Strands MCPClient) need to use our tools.
"""
import json
from typing import Any, Callable

SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


class ToolError(Exception):
    """Raised by a tool to return an MCP tool-level error (isError=true)."""


class McpServer:
    def __init__(self, name: str, version: str = "1.0.0", instructions: str = ""):
        self.name, self.version, self.instructions = name, version, instructions
        self._tools: dict[str, dict] = {}

    def tool(self, name: str, description: str, schema: dict):
        def deco(fn: Callable[[dict], Any]):
            self._tools[name] = {"fn": fn, "def": {"name": name, "description": description, "inputSchema": schema}}
            return fn
        return deco

    @staticmethod
    def _err(id_, code, message):
        return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}

    def handle(self, raw_body: str) -> tuple[int, dict | None]:
        try:
            msg = json.loads(raw_body)
        except Exception:
            return 400, self._err(None, -32700, "Parse error")
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return 400, self._err(None, -32600, "Invalid Request")
        id_, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
        if "id" not in msg:  # notification
            return 202, None
        if method == "initialize":
            req = params.get("protocolVersion")
            return 200, {"jsonrpc": "2.0", "id": id_, "result": {
                "protocolVersion": req if req in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.name, "version": self.version},
                "instructions": self.instructions}}
        if method == "ping":
            return 200, {"jsonrpc": "2.0", "id": id_, "result": {}}
        if method == "tools/list":
            return 200, {"jsonrpc": "2.0", "id": id_, "result": {"tools": [t["def"] for t in self._tools.values()]}}
        if method == "tools/call":
            t = self._tools.get(params.get("name"))
            if not t:
                return 200, self._err(id_, -32602, f"Unknown tool {params.get('name')}")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                return 200, self._err(id_, -32602, "arguments must be an object")
            missing = [r for r in t["def"]["inputSchema"].get("required", []) if r not in args]
            if missing:
                return 200, self._err(id_, -32602, f"Missing required arguments: {', '.join(missing)}")
            try:
                result = t["fn"](args)
                out = {"content": [{"type": "text", "text": json.dumps(result, default=str)}],
                       "structuredContent": json.loads(json.dumps(result, default=str)), "isError": False}
            except ToolError as e:
                out = {"content": [{"type": "text", "text": str(e)}], "isError": True}
            return 200, {"jsonrpc": "2.0", "id": id_, "result": out}
        return 200, self._err(id_, -32601, f"Method not found: {method}")
