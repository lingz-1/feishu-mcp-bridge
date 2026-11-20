"""Read-only local verification of persisted ChatGPT MCP OAuth state.

This command never prints client IDs, tokens, encryption keys, grant subjects,
or private OAuth redirects. It does not expose a public HTTP diagnostics route.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from bridge.feishu import FeishuError
from bridge.mcp_oauth_state import PersistentOAuthStore


def main() -> int:
    load_dotenv()
    public_url = os.getenv("MCP_PUBLIC_URL", "").strip()
    root = Path(__file__).resolve().parent.parent
    database = root / ".secrets" / "mcp_oauth.sqlite3"
    if not public_url.startswith("https://") or not public_url.endswith("/mcp"):
        print("FAIL: MCP_PUBLIC_URL must be the configured HTTPS /mcp address.")
        return 1
    if not database.is_file():
        print("FAIL: no persistent OAuth database yet; start the updated MCP service first.")
        return 1
    try:
        state = PersistentOAuthStore(public_url, path=database).load()
    except (FeishuError, ValueError) as exc:
        # Deliberately suppress the exception chain and any state material.
        print("FAIL:", str(exc))
        return 1

    now = int(time.time())
    clients = state["clients"]
    access = [
        grant for grant in state["access"].values()
        if grant.get("expires_at") is None or grant["expires_at"] > now
    ]
    refresh = [
        grant for grant in state["refresh"].values()
        if grant.get("expires_at") is None or grant["expires_at"] > now
    ]
    print("PASS: encrypted ChatGPT MCP OAuth database is readable.")
    print("Registered OAuth clients:", len(clients))
    print("Active access grants:", len(access))
    print("Active refresh grants:", len(refresh))
    if not clients:
        print("INFO: no saved ChatGPT clients; one new successful MCP OAuth registration is needed.")
    elif not refresh:
        print("INFO: clients exist but no active refresh grant; authorize once before restart testing.")
    else:
        print("PASS: at least one client and refresh grant are stored for process restart.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
