"""Local-only explicit approval of exactly one pending ChatGPT OAuth login.

No network traffic. Writes a one-use approval marker in the local, ignored
.secrets/mcp_pending directory that the OAuth server checks.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from bridge.runtime_paths import ROOT

DIRECTORY = ROOT / ".secrets" / "mcp_pending"


def main() -> int:
    entries = sorted(DIRECTORY.glob("*.pending")) if DIRECTORY.is_dir() else []
    current = []
    for path in entries:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record["expires_at"] > time.time():
                current.append((path, record))
        except (OSError, ValueError, KeyError, TypeError):
            pass

    if len(current) != 1:
        print(f"STOP: expected exactly one live approval request, found {len(current)}.")
        print("Open ChatGPT plugin OAuth login, then rerun this local command.")
        return 2

    path, record = current[0]
    print("The following ChatGPT OAuth request is awaiting your local consent:")
    print("Client ID:", record["client_id"])
    print("Redirect URI:", record["redirect_uri"])
    print("MCP resource:", record["resource"])
    print("Requested scopes:", ", ".join(record["scopes"]))
    print("Expires in seconds:", max(0, int(record["expires_at"] - time.time())))
    print("Approve ONLY if YOU just started this ChatGPT plugin connection.")
    print("This is a ONE-TIME ChatGPT-to-MCP login approval, not a per-document WRITE approval.")
    print("Access includes reading and writing if feishu:write appears above.")
    if input("Type APPROVE to authorize this ChatGPT MCP connection: ").strip() != "APPROVE":
        print("No approval granted.")
        return 1
    if record["expires_at"] <= time.time():
        print("Request expired; no approval granted.")
        return 1

    marker = path.with_suffix(".approved")
    try:
        with marker.open("x", encoding="ascii") as output:
            output.write("approved\n")
        if os.name != "nt":
            os.chmod(marker, 0o600)
    except FileExistsError:
        print("This request has already been approved.")
        return 1
    print("Approved locally. The browser should return to ChatGPT.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
