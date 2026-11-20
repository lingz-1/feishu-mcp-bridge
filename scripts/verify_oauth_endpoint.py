"""Check actual loopback and public OAuth discovery, without requiring credentials.

No bearer token, Feishu secret, or OAuth state is read or printed. This is a
runtime verification of the service that ngrok is truly forwarding to.
"""
from __future__ import annotations

import json
import sys

import httpx

from bridge.deployment_config import load_deployment_config

PATH = "/.well-known/oauth-authorization-server"
EXPECTED_HEADER = "public-pkce-v2"


def probe(url: str) -> tuple[bool, str]:
    try:
        with httpx.Client(timeout=6, follow_redirects=False, trust_env=False) as client:
            response = client.get(url, headers={"Cache-Control": "no-cache"})
        if response.status_code != 200:
            return False, f"HTTP {response.status_code}"
        payload = response.json()
        methods = payload.get("token_endpoint_auth_methods_supported")
        marker = response.headers.get("X-Feishu-Bridge-Metadata", "")
        ok = methods == ["none"] and marker == EXPECTED_HEADER
        return ok, f"methods={methods!r}, bridge_marker={marker or 'missing'}"
    except (httpx.HTTPError, ValueError) as exc:
        return False, type(exc).__name__


def verify(*, local_url: str, public_url: str) -> bool:
    local_ok, local_result = probe(local_url)
    public_ok, public_result = probe(public_url)
    print(f"Local MCP:  {'PASS' if local_ok else 'FAIL'} - {local_result}")
    print(f"Public MCP: {'PASS' if public_ok else 'FAIL'} - {public_result}")
    if local_ok and not public_ok:
        print("Local code is updated; ngrok points at a different/old server or public routing is stale.")
    elif not local_ok:
        print("The local MCP serving this port is not running the patched OAuth route.")
    else:
        print("OAuth public-client metadata patch is active on both endpoints.")
    return local_ok and public_ok


def main() -> int:
    config = load_deployment_config(require_ngrok=False)
    ok = verify(
        local_url=f"http://127.0.0.1:{config.mcp_port}{PATH}",
        public_url=config.mcp_url[:-4] + PATH,
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
