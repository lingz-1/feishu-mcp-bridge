"""Offline configuration and port-safety regression tests."""
from __future__ import annotations

import socket
from pathlib import Path

import pytest

from bridge.deployment_config import (
    commands, is_port_in_use, load_deployment_config,
)
from bridge.feishu import FeishuError


@pytest.fixture
def configured(monkeypatch, tmp_path):
    mcp = tmp_path / "mcp.yml"
    callback = tmp_path / "feishu.yml"
    mcp.write_text("version: 3\n", encoding="utf-8")
    callback.write_text("version: 3\n", encoding="utf-8")
    monkeypatch.setenv("MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("MCP_PORT", "18080")
    monkeypatch.setenv("FEISHU_OAUTH_CALLBACK_PORT", "18567")
    monkeypatch.setenv("FEISHU_ENABLED", "true")
    monkeypatch.setenv("MCP_PUBLIC_URL", "https://mcp.example.net/mcp")
    monkeypatch.setenv(
        "FEISHU_OAUTH_REDIRECT_URI",
        "https://callback.example.net/feishu/oauth/callback",
    )
    monkeypatch.setenv("NGROK_MCP_CONFIG", str(mcp))
    monkeypatch.setenv("NGROK_FEISHU_CONFIG", str(callback))
    monkeypatch.delenv("FEISHU_CALLBACK_TUNNEL_ALWAYS_ON", raising=False)
    monkeypatch.setattr(
        "bridge.deployment_config.shutil.which", lambda _: "/usr/local/bin/ngrok"
    )
    return mcp, callback


def test_commands_follow_env_ports_and_public_domains(configured):
    config = load_deployment_config()
    assert config.mcp_port == 18080
    assert config.callback_port == 18567
    assert config.mcp_domain == "mcp.example.net"
    cmd = commands(config, "python")
    assert cmd["mcp"] == ["python", "-m", "scripts.selfhosted_mcp"]
    assert "18080" in cmd["ngrok_mcp"]
    assert "--url=mcp.example.net" in cmd["ngrok_mcp"]
    assert "ngrok_feishu" not in cmd


def test_callback_tunnel_only_when_explicitly_enabled(configured, monkeypatch):
    monkeypatch.setenv("FEISHU_CALLBACK_TUNNEL_ALWAYS_ON", "true")
    config = load_deployment_config()
    cmd = commands(config, "python")
    assert "18567" in cmd["ngrok_feishu"]
    assert "--url=callback.example.net" in cmd["ngrok_feishu"]


@pytest.mark.parametrize(("key", "value"), [
    ("MCP_PORT", "0"), ("MCP_PORT", "65536"),
    ("MCP_PORT", "not-a-port"), ("FEISHU_OAUTH_CALLBACK_PORT", "18080"),
    ("MCP_HOST", "0.0.0.0"),
    ("MCP_PUBLIC_URL", "http://mcp.example.net/mcp"),
    ("MCP_PUBLIC_URL", "https://mcp.example.net/wrong"),
    ("FEISHU_OAUTH_REDIRECT_URI", "https://mcp.example.net/feishu/oauth/callback"),
])
def test_unsafe_settings_rejected(configured, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(FeishuError):
        load_deployment_config()


def test_unknown_port_owner_is_detected_without_killing(configured):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        assert is_port_in_use(port)
    assert not is_port_in_use(port)


def test_invalid_ngrok_config_is_rejected(configured, monkeypatch, tmp_path):
    monkeypatch.setenv("NGROK_MCP_CONFIG", str(tmp_path / "missing.yml"))
    with pytest.raises(FeishuError, match="missing ngrok config"):
        load_deployment_config()


def test_plain_config_never_contains_token_material(configured):
    config = load_deployment_config()
    assert not hasattr(config, "access_token")
    assert not hasattr(config, "refresh_token")
    assert config.mcp_ngrok_config == configured[0]


def test_ngrok_uses_existing_current_user_config_when_not_explicit(configured, monkeypatch):
    monkeypatch.delenv("NGROK_MCP_CONFIG", raising=False)
    cfg = load_deployment_config()
    assert cfg.mcp_ngrok_config is None
    tunnel = commands(cfg, "python")["ngrok_mcp"]
    assert "--url=mcp.example.net" in tunnel
    assert not any(v.startswith("--config=") for v in tunnel)


def test_callback_tunnel_not_required_for_everyday_wiki(configured, monkeypatch):
    monkeypatch.delenv("FEISHU_OAUTH_REDIRECT_URI", raising=False)
    monkeypatch.delenv("NGROK_FEISHU_CONFIG", raising=False)
    cfg = load_deployment_config()
    assert cfg.callback_domain == ""
    assert "ngrok_feishu" not in commands(cfg, "python")


def test_callback_tunnel_requires_real_redirect(configured, monkeypatch):
    monkeypatch.delenv("FEISHU_OAUTH_REDIRECT_URI", raising=False)
    monkeypatch.setenv("FEISHU_CALLBACK_TUNNEL_ALWAYS_ON", "true")
    with pytest.raises(FeishuError, match="requires FEISHU_OAUTH_REDIRECT_URI"):
        load_deployment_config()
