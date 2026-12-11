#!/usr/bin/env python3
"""Build the shared Lambda layer: agentmesh_common + a current boto3.

The Lambda runtime's bundled boto3 can be too old for the AgentCore payments APIs, so we vendor one.
Usage: python scripts/build_layer.py
"""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "layer" / "python"


def main() -> None:
    if OUT.parent.exists():
        shutil.rmtree(OUT.parent)
    OUT.mkdir(parents=True)
    shutil.copytree(ROOT / "services/common/python/agentmesh_common", OUT / "agentmesh_common",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                           "--target", str(OUT), "boto3>=1.40"])
    # relate (embedded graph DB) ships a native extension. The layer runs on Lambda ARM64 / Python 3.12 (Amazon Linux),
    # so fetch that wheel explicitly instead of the one for the machine building the layer. abi3 = one wheel for 3.9+.
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-deps",
                           "--only-binary=:all:", "--platform", "manylinux2014_aarch64", "--python-version", "3.12",
                           "--target", str(OUT), "relate-db>=1.6,<2"])
    assert (OUT / "relate" / "_native.abi3.so").exists(), "relate native library missing from the layer"
    for p in OUT.rglob("__pycache__"):
        shutil.rmtree(p, ignore_errors=True)
    size = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file()) / 1e6
    print(f"layer built at {OUT.parent} ({size:.0f} MB unzipped; Lambda limit is 250 MB)")


if __name__ == "__main__":
    main()
