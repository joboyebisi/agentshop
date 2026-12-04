#!/usr/bin/env python3
"""Show the raw evidence platform detection sees for a URL (for debugging misdetections)."""
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "services/common/python"))
from agentmesh_common.detect import detect_platform  # noqa: E402
from agentmesh_common.ssrf import normalize_store_url, safe_fetch  # noqa: E402

origin = normalize_store_url(sys.argv[1])
print("origin:", origin)
for path in ("/wp-json/wc/store/v1/products?per_page=1", "/products.json?limit=1", "/"):
    try:
        r = safe_fetch(origin + path, max_bytes=300_000)
        body = r.text
        print(f"{path} -> {r.status} {r.headers.get('content-type', '')[:40]} server={r.headers.get('server', '')} "
              f"powered={r.headers.get('x-powered-by', '')} shopid={r.headers.get('x-shopid', '')}")
        if path == "/":
            for sig in ("cdn.shopify.com", "Shopify.theme", "myshopify.com", "wp-content", "woocommerce", "wix", "squarespace",
                        "bigcommerce", "magento", "prestashop", "opencart", "ecwid", "webflow", "x-shopify"):
                n = len(re.findall(re.escape(sig), body, re.I))
                if n:
                    print(f"   homepage mentions {sig!r} x{n}")
            gen = re.findall(r'<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)', body, re.I)
            print("   generator:", gen)
        elif r.status == 200:
            d = json.loads(body)
            print("   json:", type(d).__name__, (list(d)[:3] if isinstance(d, dict) else len(d)))
    except Exception as e:  # noqa: BLE001
        print(path, "ERR", e)
print("detect_platform:", detect_platform(origin))
