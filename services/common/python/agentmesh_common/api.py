"""API Gateway (REST, proxy v1 payload) helpers."""
import base64
import functools
import json
import uuid
from decimal import Decimal
from typing import Any, Callable

from .log import get_logger, log

_logger = get_logger("api")

MAX_BODY_BYTES = 256 * 1024

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type,Authorization,PAYMENT-SIGNATURE,Mcp-Session-Id",
    "Access-Control-Expose-Headers": "PAYMENT-REQUIRED,PAYMENT-RESPONSE",
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers or {}


def _default(o: Any):
    if isinstance(o, Decimal):
        return format(o, "f")
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    raise TypeError(f"not JSON serializable: {type(o)}")


def dumps(obj: Any) -> str:
    return json.dumps(obj, default=_default, separators=(",", ":"))


def respond(status: int, body: Any = None, headers: dict | None = None) -> dict:
    h = {"Content-Type": "application/json", **CORS_HEADERS, **(headers or {})}
    return {
        "statusCode": status,
        "headers": h,
        "body": "" if body is None else dumps(body),
    }


def parse_json_body(event: dict) -> dict:
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8", errors="replace")
    if len(raw.encode("utf-8")) > MAX_BODY_BYTES:
        raise ApiError(413, "body_too_large", "Request body too large")
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ApiError(400, "invalid_json", "Request body is not valid JSON")
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_json", "Request body must be a JSON object")
    return data


def header(event: dict, name: str) -> str | None:
    name = name.lower()
    for k, v in (event.get("headers") or {}).items():
        if k.lower() == name:
            return v
    return None


def path_param(event: dict, name: str) -> str:
    v = (event.get("pathParameters") or {}).get(name)
    if not v:
        raise ApiError(400, "missing_param", f"Missing path parameter {name}")
    return v


def api_handler(fn: Callable[[dict, Any], dict]) -> Callable[[dict, Any], dict]:
    """Wrap a handler so ApiError -> structured JSON and unexpected errors -> 500."""

    @functools.wraps(fn)
    def wrapper(event: dict, context: Any = None) -> dict:
        if (event.get("httpMethod") or "").upper() == "OPTIONS":
            return respond(204)
        try:
            return fn(event, context)
        except ApiError as e:
            return respond(e.status, {"error": e.code, "message": e.message}, e.headers)
        except Exception:  # noqa: BLE001 - last-resort boundary
            # errorId ties the user's report to one CloudWatch log line: search the log groups for it.
            error_id = "err_" + (getattr(context, "aws_request_id", None) or uuid.uuid4().hex)[:12]
            _logger.exception("unhandled error", extra={"ctx": {"errorId": error_id, "path": event.get("path"),
                                                                "resource": event.get("resource"), "method": event.get("httpMethod")}})
            return respond(500, {"error": "internal_error", "message": "Internal server error", "errorId": error_id})

    return wrapper
