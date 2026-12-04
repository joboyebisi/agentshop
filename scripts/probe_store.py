#!/usr/bin/env python3
"""Probe real store URLs: detect the platform and extract the catalogue (no AWS needed).

Usage: python scripts/probe_store.py https://shop.example.com [more urls...]
"""
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "services/common/python"))

from agentmesh_common import extract  # noqa: E402
from agentmesh_common.detect import detect_platform  # noqa: E402
from agentmesh_common.ssrf import UnsafeUrlError, normalize_store_url  # noqa: E402


def probe(url: str) -> None:
    try:
        origin = normalize_store_url(url)
    except UnsafeUrlError as e:
        print(f"{url}: rejected ({e})")
        return
    t = time.time()
    d = detect_platform(origin)
    line = f"{origin}: {d['platform']} (confidence {d['confidence']}, {time.time() - t:.1f}s)"
    deadline = time.monotonic() + 40
    try:
        products = []
        if d["platform"] == "shopify":
            products = extract.extract_shopify(origin, deadline=deadline)
        elif d["platform"] == "woocommerce":
            products = extract.extract_woocommerce(origin, deadline=deadline)
        if products:
            p = products[0]
            line += f" -> {len(products)} products, e.g. {p['name'][:40]!r} {p['priceMin']} {p['priceCurrency']}"
        elif d["platform"] != "html":
            line += " -> 0 products"
    except extract.SourceBlocked as e:
        line += f" -> BLOCKED ({e})"
    print(line)


if __name__ == "__main__":
    for u in sys.argv[1:]:
        probe(u)
