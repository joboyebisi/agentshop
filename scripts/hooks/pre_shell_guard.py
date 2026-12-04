"""Kiro PreToolUse hook for shell commands. Blocks (exit 2) two mistakes this project has actually made:

1. `cdk deploy` with a stale Lambda layer (build/layer older than services/common): caused
   "Runtime.ImportModuleError: cannot import name 'identity' from 'agentmesh_common'" in production.
2. `git commit` / `git push` with something that looks like a secret in the staged or pushed files.

Reads the hook payload (JSON) on stdin; only the command text matters, so the parsing is deliberately tolerant.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECRET_PATTERNS = {
    "AWS access key": r"AKIA[0-9A-Z]{16}",
    "AWS secret key": r"(?i)aws_secret_access_key\s*[=:]\s*['\"]?[A-Za-z0-9/+=]{40}",
    "Private key": r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----",
    "Google OAuth secret": r"GOCSPX-[A-Za-z0-9_-]{20,}",
    "Stripe live key": r"\b(sk|rk)_live_[A-Za-z0-9]{20,}",
    "Shopify token": r"\bshp(at|ss|ca)_[a-f0-9]{32}",
    "WooCommerce secret": r"\bcs_[a-f0-9]{40}\b",
    "Generic bearer": r"(?i)authorization:\s*bearer\s+[A-Za-z0-9._-]{30,}",
}
SKIP = re.compile(r"(^|/)(node_modules|\.venv|build|cdk\.out|out|\.next)/|\.(png|jpg|ico|woff2?)$")


def command_text() -> str:
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except ValueError:
        return raw
    found = []

    def walk(v):
        if isinstance(v, dict):
            for k, x in v.items():
                if k in ("command", "cmd") and isinstance(x, str):
                    found.append(x)
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(data)
    return "\n".join(found) or raw


def newest(paths) -> float:
    return max((p.stat().st_mtime for p in paths if p.is_file()), default=0.0)


def check_layer() -> str | None:
    src = newest((ROOT / "services" / "common" / "python").rglob("*.py"))
    built = newest((ROOT / "build" / "layer" / "python" / "agentmesh_common").glob("*.py"))
    if src > built:
        return "Lambda layer is older than services/common. Run `.venv\\Scripts\\python scripts/build_layer.py` before `cdk deploy`."
    return None


def check_secrets() -> str | None:
    files = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    files += subprocess.run(["git", "ls-files", "-m", "-o", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    hits = []
    for f in dict.fromkeys(files):
        if SKIP.search(f.replace("\\", "/")):
            continue
        p = ROOT / f
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for label, pat in SECRET_PATTERNS.items():
            if re.search(pat, text):
                hits.append(f"{f}: {label}")
    if hits:
        return "Possible secrets, not committing:\n" + "\n".join(hits[:20])
    return None


def main() -> int:
    cmd = command_text()
    problems = []
    if re.search(r"\bcdk\s+deploy\b", cmd):
        problems.append(check_layer())
    if re.search(r"\bgit\s+(commit|push)\b", cmd):
        problems.append(check_secrets())
    problems = [p for p in problems if p]
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
