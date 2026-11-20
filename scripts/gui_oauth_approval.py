"""Explicit local approval of one ChatGPT-to-MCP connection from the GUI.

Reads the same short-lived request that scripts.approve_mcp_login uses.
Never grants permission without a separate user click and confirmation.
No HTTP consent endpoint, token material, or automatic approval.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from bridge.deployment_config import ROOT, load_deployment_config
from bridge.local_oauth_provider import is_chatgpt_redirect
from bridge.mcp_oauth_state import PersistentOAuthStore

PENDING_DIR = ROOT / ".secrets" / "mcp_pending"
TICKET_NAME = re.compile(r"^[A-Za-z0-9_-]{20,120}\.pending$")


@dataclass(frozen=True)
class PendingLogin:
    ticket: str
    client_id: str
    redirect_uri: str
    resource: str
    scopes: tuple[str, ...]
    expires_at: float


def get_pending_login() -> PendingLogin | None:
    """Inspect a *single*, current, locally registered OAuth request."""
    if not PENDING_DIR.is_dir():
        return None
    config = load_deployment_config(require_ngrok=False)
    allowed = {"feishu:read"}
    if os.getenv("FEISHU_MCP_WRITE_ENABLED", "false").lower() == "true":
        allowed.add("feishu:write")

    current = []
    now = time.time()
    for path in PENDING_DIR.glob("*.pending"):
        if (not TICKET_NAME.fullmatch(path.name) or path.is_symlink()
                or not path.is_file() or path.stat().st_size > 4096):
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            expires = float(record["expires_at"])
            client = record["client_id"]
            redirect = record["redirect_uri"]
            resource = record["resource"]
            scopes = record["scopes"]
            if (not now < expires <= now + 305
                    or not isinstance(client, str) or not client
                    or not isinstance(redirect, str) or not is_chatgpt_redirect(redirect)
                    or resource != config.mcp_url
                    or not isinstance(scopes, list) or not scopes
                    or any(not isinstance(s, str) for s in scopes)
                    or len(set(scopes)) != len(scopes)
                    or "feishu:read" not in scopes
                    or not set(scopes).issubset(allowed)):
                continue
            current.append(PendingLogin(
                ticket=path.stem, client_id=client, redirect_uri=redirect,
                resource=resource, scopes=tuple(scopes), expires_at=expires
            ))
        except (OSError, ValueError, TypeError, KeyError):
            continue
    if not current:
        return None
    if len(current) != 1:
        raise RuntimeError("检测到多个待确认授权请求，已拒绝自动选择。")

    request = current[0]
    state_file = ROOT / ".secrets" / "mcp_oauth.sqlite3"
    if not state_file.is_file():
        raise RuntimeError("无法找到已加密保存的 OAuth 客户端注册信息。")
    state = PersistentOAuthStore(config.mcp_url, path=state_file).load()
    client = state["clients"].get(request.client_id)
    if not isinstance(client, dict):
        raise RuntimeError("待确认的 Client ID 未在本机注册，不允许授权。")
    if request.redirect_uri not in [str(x) for x in (client.get("redirect_uris") or [])]:
        raise RuntimeError("回调地址与本机已注册客户端不一致，不允许授权。")
    return request


def approve_pending_login(expected: PendingLogin) -> None:
    """Write the one-use local marker only after explicit GUI confirmation."""
    latest = get_pending_login()
    if latest is None or latest != expected or latest.expires_at <= time.time():
        raise RuntimeError("授权请求已过期或发生变化，请重新检查后再确认。")
    marker = PENDING_DIR / (latest.ticket + ".approved")
    with marker.open("x", encoding="ascii") as file:
        file.write("approved\n")
    if os.name != "nt":
        os.chmod(marker, 0o600)
