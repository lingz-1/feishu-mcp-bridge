"""Approve one queued Feishu MCP write locally, never through a public API.

The pending plan contains preview content but no access token or client secret.
On Windows the plan lives under project/.secrets/ and is gitignored.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / ".secrets" / "write_plans"


def check_plan(path: Path):
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        payload = body["payload"]
        digest = body["digest"]
        if (
            payload.get("v") != 1
            or path.name != payload["plan_id"] + ".pending"
            or payload["expires_at"] <= time.time()
            or hashlib.sha256(
                json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest() != digest
        ):
            return None
        return (payload, digest)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Approve one Feishu MCP write locally.")
    parser.add_argument("--plan-id", default="", help="Plan ID when more than one is pending")
    args = parser.parse_args()
    paths = sorted(DIR.glob("*.pending")) if DIR.is_dir() else []
    valid = [(path, v) for path in paths if (v := check_plan(path)) is not None]
    if args.plan_id:
        valid = [(path, v) for path, v in valid if path.stem == args.plan_id]
    if len(valid) != 1:
        print(f"STOP: found {len(valid)} valid pending plans. Pass --plan-id if necessary.")
        print("Pending IDs:", ", ".join(p.stem for p, _ in valid) or "none")
        return 2
    if not sys.stdin.isatty():
        print("STOP: approval requires an interactive terminal.")
        return 2

    path, (payload, digest) = valid[0]
    print("=== REVIEW BEFORE APPROVING ===")
    print("Plan ID:", payload["plan_id"])
    print("Action:", payload["action"])
    print("Expires in:", max(0, int(payload["expires_at"] - time.time())), "seconds")
    print("Details:", json.dumps(payload["args"], ensure_ascii=False, indent=2))
    print("This can change a real Feishu document. No automatic rollback.")
    print("Do NOT approve a plan you did not personally request.")
    if input("Type APPROVE to allow exactly one execution: ").strip() != "APPROVE":
        print("DENIED: no approval written.")
        return 1
    if check_plan(path) is None:
        print("DENIED: plan expired or changed.")
        return 1
    marker = path.with_suffix(".approved")
    try:
        fd = os.open(str(marker), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as target:
            target.write(digest + "\n")
    except FileExistsError:
        print("This plan is already approved.")
        return 1
    print("APPROVED: return to ChatGPT and run execute_approved_write with this plan ID.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
