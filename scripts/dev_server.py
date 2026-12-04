#!/usr/bin/env python3
"""Run AgentMesh locally, no AWS: the real Lambda handlers on an in-memory database.

    python scripts/dev_server.py
    # API  -> http://127.0.0.1:8787     (set NEXT_PUBLIC_API_URL to this)
    # Shop -> http://127.0.0.1:8081     (a traditional test store: paste it into the chat)

Then in apps/web:  npm run dev   and open http://localhost:3000
Merchant sign-in routes (claim, connectors) need Cognito and are only available once deployed.
"""
import http.server
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "services/common/python"), str(ROOT / "agents"), str(ROOT / "scripts")]
os.environ["AGENTMESH_DEV_ALLOW_LOOPBACK"] = "1"

import tradshop  # noqa: E402
from agentmesh_harness.local import LocalPlatform  # noqa: E402

PORT = int(os.environ.get("PORT", "8787"))
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Content-Type,Authorization,Mcp-Session-Id",
        "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS"}


def main() -> None:
    _, shop = tradshop.start_background(8081)
    with LocalPlatform(public_base=f"http://127.0.0.1:{PORT}", sync_pipeline=False, step_delay=1.4) as p:
        class H(http.server.BaseHTTPRequestHandler):
            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else None
                if self.command == "OPTIONS":
                    self.send_response(204)
                    [self.send_header(k, v) for k, v in CORS.items()]
                    self.end_headers()
                    return
                r = p.transport.request(self.command, f"http://127.0.0.1:{PORT}{self.path}", dict(self.headers), body)
                self.send_response(r.status)
                for k, v in {**{k.lower(): v for k, v in r.headers.items()}, **{k.lower(): v for k, v in CORS.items()}}.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(r.body)))
                self.end_headers()
                self.wfile.write(r.body)

            do_GET = do_POST = do_PUT = do_OPTIONS = _do

            def log_message(self, fmt, *a):
                print("  ", self.command, self.path.split("?")[0], "->", a[1] if len(a) > 1 else "")

        print(f"AgentMesh dev API  http://127.0.0.1:{PORT}\nTest shop          {shop}  (paste this URL into the chat)")
        http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()


if __name__ == "__main__":
    main()
