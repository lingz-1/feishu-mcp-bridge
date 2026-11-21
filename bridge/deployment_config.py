"""Single source of truth for local MCP/ngrok deployment settings.

Only values explicitly stored in .env are used. The public host remains fixed
when a local port is changed. This module performs NO network calls or writes.
"""
from __future__ import annotations

import os
import shutil
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from .feishu import FeishuError
from .runtime_paths import ROOT, command_for


@dataclass(frozen=True)
class DeploymentConfig:
    mcp_port: int
    callback_port: int
    mcp_url: str
    mcp_domain: str
    callback_url: str
    callback_domain: str
    ngrok_bin: str
    mcp_ngrok_config: Path | None
    callback_ngrok_config: Path | None
    callback_tunnel_always_on: bool = False


def _port(key: str, default: int) -> int:
    value = os.getenv(key, str(default)).strip()
    try:
        number = int(value)
    except ValueError as exc:
        raise FeishuError(f"{key} must be an integer between 1024 and 65535.") from exc
    if not 1024 <= number <= 65535:
        raise FeishuError(f"{key} must be between 1024 and 65535.")
    return number


def _url(key: str, expected_path: str, *, required: bool) -> str:
    value = os.getenv(key, "").strip()
    if not value and not required:
        return ""
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname
        or parsed.path != expected_path or parsed.query or parsed.fragment
        or parsed.username or parsed.password or parsed.port is not None):
        raise FeishuError(f"{key} must be a fixed HTTPS URL ending in {expected_path}.")
    return value


def _config_path(key: str, fallback: str = "") -> Path | None:
    value = os.getenv(key, fallback).strip()
    if not value:
        return None
    # Windows expands USERPROFILE, while HOME works in CI and other platforms.
    path = Path(os.path.expandvars(value)).expanduser().resolve()
    if not path.is_file():
        raise FeishuError(f"{key} points to a missing ngrok config file: {path}")
    return path


def load_deployment_config(*, require_ngrok: bool = True) -> DeploymentConfig:
    # Saved local configuration must override stale inherited process values.
    load_dotenv(ROOT / ".env", override=True)
    mcp = _port("MCP_PORT", 8000)
    callback = _port("FEISHU_OAUTH_CALLBACK_PORT", 8567)
    if mcp == callback:
        raise FeishuError("MCP_PORT and FEISHU_OAUTH_CALLBACK_PORT must differ.")
    if os.getenv("MCP_HOST", "127.0.0.1") != "127.0.0.1":
        raise FeishuError("MCP_HOST must be 127.0.0.1.")
    mcp_url = _url("MCP_PUBLIC_URL", "/mcp", required=True)
    callback_url = _url(
        "FEISHU_OAUTH_REDIRECT_URI", "/feishu/oauth/callback", required=False
    )
    mcp_domain = urlsplit(mcp_url).hostname or ""
    callback_domain = urlsplit(callback_url).hostname or ""
    if callback_domain and mcp_domain == callback_domain:
        raise FeishuError("MCP and Feishu callback must use different ngrok domains.")
    if os.getenv("FEISHU_ENABLED", "false").lower() != "true":
        raise FeishuError("FEISHU_ENABLED must be true for a persistent MCP.")
    configured_ngrok = os.getenv("NGROK_EXECUTABLE", "").strip()
    if configured_ngrok:
        configured = Path(os.path.expandvars(configured_ngrok)).expanduser()
        if require_ngrok and not configured.is_file():
            raise FeishuError("NGROK_EXECUTABLE points to a missing ngrok.exe file.")
        ngrok_bin = str(configured.resolve())
    else:
        ngrok_bin = shutil.which("ngrok") if require_ngrok else "ngrok"
    if not ngrok_bin:
        raise FeishuError("ngrok was not found on PATH.")
    if require_ngrok:
        # Reuse the current user's default ngrok configuration unless the
        # operator explicitly specifies the MCP account configuration.
        mcp_config = _config_path("NGROK_MCP_CONFIG")
        callback_config = _config_path("NGROK_FEISHU_CONFIG")
    else:
        mcp_config = None
        callback_config = None
    always_on = os.getenv("FEISHU_CALLBACK_TUNNEL_ALWAYS_ON", "false").lower() == "true"
    if always_on and not callback_url:
        raise FeishuError(
            "FEISHU_CALLBACK_TUNNEL_ALWAYS_ON requires FEISHU_OAUTH_REDIRECT_URI."
        )
    if always_on and not callback_config:
        raise FeishuError(
            "FEISHU_CALLBACK_TUNNEL_ALWAYS_ON requires NGROK_FEISHU_CONFIG."
        )
    return DeploymentConfig(
        mcp_port=mcp, callback_port=callback, mcp_url=mcp_url,
        mcp_domain=mcp_domain, callback_url=callback_url,
        callback_domain=callback_domain, ngrok_bin=ngrok_bin,
        mcp_ngrok_config=mcp_config,
        callback_ngrok_config=callback_config,
        callback_tunnel_always_on=always_on,
    )


def is_port_in_use(port: int) -> bool:
    """Whether another process owns the TCP listener; never terminate it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return True
        return False


def commands(config: DeploymentConfig, python_executable: str) -> dict[str, list[str]]:
    result = {
        "mcp": command_for("mcp", executable=python_executable),
        "ngrok_mcp": [
            config.ngrok_bin, "http", str(config.mcp_port),
            "--url=" + config.mcp_domain,
        ],
    }
    if config.mcp_ngrok_config is not None:
        result["ngrok_mcp"].append("--config=" + str(config.mcp_ngrok_config))
    if config.callback_tunnel_always_on:
        result["ngrok_feishu"] = [
            config.ngrok_bin, "http", str(config.callback_port),
            "--url=" + config.callback_domain,
            "--config=" + str(config.callback_ngrok_config),
        ]
    return result
