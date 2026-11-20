"""Safe preflight for ChatGPT -> OAuth-protected MCP -> Feishu Wiki.

Only public metadata and unauthorized HTTP responses are inspected; never
issues a document write, prints tokens, or requires document IDs.
"""
from __future__ import annotations

import argparse
import os
import sys
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv

from bridge.config import load_config
from bridge.feishu import FeishuError
from bridge.user_oauth import OAuthConfig, UserTokenManager


def validate_config() -> tuple[str, int]:
    load_dotenv()
    config = load_config()
    if not config.enabled:
        raise FeishuError("Set FEISHU_ENABLED=true in your local .env.")
    if not config.allowed_space_ids:
        raise FeishuError("Set FEISHU_ALLOWED_SPACE_IDS in your local .env.")
    if config.host != "127.0.0.1":
        raise FeishuError("MCP_HOST must remain 127.0.0.1.")
    if os.getenv("FEISHU_MCP_WRITE_ENABLED", "").strip().lower() != "true":
        raise FeishuError("Formal read-write mode requires FEISHU_MCP_WRITE_ENABLED=true.")
    oauth = OAuthConfig.from_env()
    missing = {"docx:document", "wiki:wiki", "offline_access"} - set(oauth.scopes)
    if missing:
        raise FeishuError(
            "FEISHU_USER_SCOPES does not request formal Wiki read/write scopes: "
            + ", ".join(sorted(missing))
            + ". Keep existing granted scopes and reauthorize only if adding new ones."
        )
    manager = UserTokenManager(oauth)
    try:
        record = manager.store.load()
    finally:
        manager.close()
    if record is None:
        raise FeishuError("No saved Feishu USER OAuth grant. Run scripts.oauth_login once.")
    reported = set(record.scopes.split()) if record.scopes else set()
    if reported and not {"docx:document", "wiki:wiki"}.issubset(reported):
        raise FeishuError(
            "Saved Feishu USER grant lacks requested read/write scopes. "
            "Enable/publish in Feishu console, then re-run scripts.oauth_login ONCE."
        )
    if not record.refresh_token:
        raise FeishuError("Saved Feishu OAuth has no refresh token; offline_access needs authorization.")
    url = os.getenv("MCP_PUBLIC_URL", "").strip()
    parts = urlsplit(url)
    if (
        parts.scheme != "https" or not parts.hostname
        or parts.path != "/mcp" or parts.query or parts.fragment
        or parts.username or parts.password
    ):
        raise FeishuError(
            "Set MCP_PUBLIC_URL=https://your-mcp-tunnel-domain/mcp; "
            "this is port 8000's MCP tunnel, NOT the Feishu OAuth callback on port 8765."
        )
    print("PASS: local Feishu USER grant available; document + Wiki write scopes configured.")
    print("PASS: approved knowledge spaces:", len(config.allowed_space_ids))
    print("PASS: MCP write tools enabled; ChatGPT OAuth grant will need feishu:read + feishu:write.")
    print("PASS: MCP endpoint is configured as HTTPS /mcp.")
    return url, config.port


def _request(client: httpx.Client, url: str, *, accept: str = "application/json"):
    try:
        response = client.get(url, headers={"Accept": accept}, timeout=6.0)
    except httpx.RequestError as exc:
        raise FeishuError(
            "Cannot reach MCP endpoint ("
            + type(exc).__name__
            + "). Confirm the server/tunnel is running."
        ) from exc
    return response


def probe(url: str, *, client: httpx.Client) -> dict:
    """Probe ONLY known OAuth endpoints without credentials, writes or redirects."""
    base = url[:-4]
    protected = _request(
        client, url, accept="application/json, text/event-stream"
    )
    print("Untrusted GET /mcp HTTP:", protected.status_code)
    if protected.status_code != 401:
        raise FeishuError(
            "MCP endpoint must return HTTP 401 to anonymous callers. "
            "Do NOT connect this publicly until authentication is fixed."
        )

    paths = [
        "/.well-known/oauth-protected-resource/mcp",
        "/.well-known/oauth-protected-resource",
    ]
    resource_metadata = None
    for path in paths:
        metadata_response = _request(client, base + path)
        print("OAuth protected-resource metadata HTTP:", metadata_response.status_code)
        if metadata_response.status_code == 200:
            try:
                value = metadata_response.json()
            except ValueError:
                continue
            if isinstance(value, dict) and value.get("resource") == url:
                resource_metadata = value
                break
    if resource_metadata is None:
        raise FeishuError(
            "MCP OAuth protected-resource discovery was not served with "
            "the exact MCP_PUBLIC_URL as its resource."
        )
    auth_resp = _request(client, base + "/.well-known/oauth-authorization-server")
    print("OAuth authorization-server metadata HTTP:", auth_resp.status_code)
    if auth_resp.status_code != 200:
        raise FeishuError("OAuth authorization-server discovery is unavailable.")
    try:
        auth_info = auth_resp.json()
    except ValueError as exc:
        raise FeishuError("OAuth authorization-server metadata is not JSON.") from exc
    if not isinstance(auth_info, dict):
        raise FeishuError("OAuth authorization-server metadata has invalid JSON structure.")
    issuer = auth_info.get("issuer")
    if issuer != base + "/":
        raise FeishuError("OAuth issuer must match the configured public HTTPS MCP domain.")
    endpoints = ("authorization_endpoint", "token_endpoint", "registration_endpoint")
    if any(not isinstance(auth_info.get(field), str) for field in endpoints):
        raise FeishuError("OAuth authorization-server metadata is missing an endpoint.")
    scopes = set(auth_info.get("scopes_supported") or [])
    if scopes and not {"feishu:read", "feishu:write"}.issubset(scopes):
        raise FeishuError(
            "ChatGPT OAuth discovery does not advertise feishu:read + feishu:write."
        )
    return {
        "authenticated": True,
        "oauth_discovery": True,
        "write_scope_advertised": "feishu:write" in scopes if scopes else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Check read/write MCP setup without touching Wiki content.")
    parser.add_argument("--config-only", action="store_true", help="Only check .env and saved OAuth.")
    parser.add_argument("--remote", action="store_true", help="Probe public HTTPS tunnel instead of localhost.")
    args = parser.parse_args()
    try:
        url, port = validate_config()
        if args.config_only:
            print("PASS: MCP config prepared. No HTTP calls made.")
            return 0
        target = url if args.remote else f"http://127.0.0.1:{port}/mcp"
        print("Mode:", "HTTPS tunnel" if args.remote else "local MCP loopback")
        # Local probe uses loopback for HTTP but the discovery metadata must
        # still advertise the public URL to ChatGPT.
        with httpx.Client(follow_redirects=False, trust_env=False) as client:
            if args.remote:
                probe(url, client=client)
            else:
                _probe_local(target, url, client=client)
        print("PASS: MCP auth is reachable. No Feishu document was modified.")
        return 0
    except (FeishuError, ValueError) as exc:
        print("FAIL:", exc)
        return 1


def _probe_local(local_url: str, public_url: str, *, client: httpx.Client):
    """Use public Host header so server Host restrictions accept loopback probe."""
    from urllib.parse import urlsplit
    public = urlsplit(public_url)
    hostname = public.netloc
    local_base = local_url[:-4]
    # Host headers are controlled by the configured exact URL, not user input.
    headers = {"Host": hostname, "Accept": "application/json, text/event-stream"}
    try:
        r = client.get(local_url, headers=headers, timeout=6.0)
    except httpx.RequestError as exc:
        raise FeishuError(
            "Local MCP is not reachable. Start python -m scripts.selfhosted_mcp "
            "and keep that terminal running."
        ) from exc
    print("Local GET /mcp HTTP:", r.status_code)
    if r.status_code != 401:
        raise FeishuError("Local MCP anonymous requests should return HTTP 401.")
    for path in (
        "/.well-known/oauth-protected-resource/mcp",
        "/.well-known/oauth-protected-resource",
    ):
        check = client.get(local_base + path, headers={"Host": hostname}, timeout=6.0)
        if check.status_code != 200:
            continue
        try:
            data = check.json()
        except ValueError:
            continue
        if data.get("resource") == public_url:
            print("PASS: protected-resource metadata points to your public MCP_URL.")
            return
    raise FeishuError(
        "MCP is running but public OAuth protected-resource discovery is missing."
    )


if __name__ == "__main__":
    sys.exit(main())
