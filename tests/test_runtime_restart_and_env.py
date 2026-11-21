"""Regression tests for saved GUI config and supervised tunnel lifecycle."""
from __future__ import annotations

import os
import subprocess

from bridge import config as app_config
from bridge import deployment_config, mcp_advanced_api, runtime_paths
from scripts import autostart_services, manage_service


def test_mcp_config_reloads_saved_env_over_stale_parent(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(
        "FEISHU_APP_ID=correct_app\\n"
        "FEISHU_APP_SECRET=dummy-secret\\n"
        "FEISHU_ENABLED=true\\n"
        "FEISHU_ADVANCED_API_ENABLED=true\\n"
        "FEISHU_USER_SCOPES=docx:document wiki:wiki offline_access bitable:app\\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(app_config, "ROOT", tmp_path)
    monkeypatch.setenv("FEISHU_APP_ID", "stale_app")
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "false")
    monkeypatch.setenv("FEISHU_USER_SCOPES", "docx:document wiki:wiki offline_access")
    result = app_config.load_config()
    assert result.app_id == "correct_app"
    assert os.getenv("FEISHU_ADVANCED_API_ENABLED") == "true"
    assert "bitable:app" in os.getenv("FEISHU_USER_SCOPES", "").split()


def test_deployment_config_reloads_env_over_stale_parent(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(
        "MCP_HOST=127.0.0.1\\n"
        "MCP_PORT=18085\\n"
        "FEISHU_ENABLED=true\\n"
        "MCP_PUBLIC_URL=https://fresh.example.ngrok-free.app/mcp\\n"
        "FEISHU_ADVANCED_API_ENABLED=true\\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(deployment_config, "ROOT", tmp_path)
    monkeypatch.setenv("MCP_PORT", "19000")
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "false")
    monkeypatch.setenv("MCP_PUBLIC_URL", "https://stale.example.ngrok-free.app/mcp")
    monkeypatch.setenv("FEISHU_CALLBACK_TUNNEL_ALWAYS_ON", "false")
    monkeypatch.setenv("FEISHU_OAUTH_REDIRECT_URI", "")
    monkeypatch.setenv("NGROK_EXECUTABLE", "")
    actual = deployment_config.load_deployment_config(require_ngrok=False)
    assert actual.mcp_port == 18085
    assert actual.mcp_domain == "fresh.example.ngrok-free.app"
    assert os.getenv("FEISHU_ADVANCED_API_ENABLED") == "true"


def test_api_capability_alignment_reports_disk_live_mismatch(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(
        "FEISHU_ADVANCED_API_ENABLED=true\\n"
        "FEISHU_ADVANCED_TENANT_ENABLED=false\\n"
        "FEISHU_USER_SCOPES=docx:document wiki:wiki offline_access bitable:app\\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(runtime_paths, "ROOT", tmp_path)
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "false")
    monkeypatch.setenv("FEISHU_ADVANCED_TENANT_ENABLED", "false")
    monkeypatch.setenv("FEISHU_USER_SCOPES", "docx:document wiki:wiki offline_access")
    result = mcp_advanced_api._config_alignment()
    assert result["config_file_found"] is True
    assert result["saved_advanced_enabled"] is True
    assert result["saved_user_scope_count"] == 4
    assert result["configuration_out_of_sync"] is True
    assert "secret" not in str(result).lower()
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "true")
    monkeypatch.setenv("FEISHU_USER_SCOPES", "docx:document wiki:wiki offline_access bitable:app")
    assert mcp_advanced_api._config_alignment()["configuration_out_of_sync"] is False


class FakeChild:
    def __init__(self, name: str, *, delayed: bool = False):
        self.name = name
        self.pid = 1000
        self.delayed = delayed
        self.events: list[str] = []

    def poll(self):
        return None

    def terminate(self):
        self.events.append("terminate")

    def wait(self, *, timeout: float):
        self.events.append("wait")
        if self.delayed:
            self.delayed = False
            raise subprocess.TimeoutExpired(self.name, timeout)

    def kill(self):
        self.events.append("kill")


def test_supervisor_waits_for_managed_tunnel_to_exit():
    tunnel = FakeChild("ngrok_mcp")
    server = FakeChild("mcp")
    autostart_services._stop_managed_children({"mcp": server, "ngrok_mcp": tunnel})
    assert tunnel.events == ["terminate", "wait"]
    assert server.events == ["terminate", "wait"]


def test_supervisor_can_force_stop_only_exact_owned_child():
    tunnel = FakeChild("ngrok_mcp", delayed=True)
    autostart_services._stop_managed_children({"ngrok_mcp": tunnel})
    assert tunnel.events == ["terminate", "wait", "kill", "wait"]


def test_restart_waits_only_after_managed_supervisor_was_stopped(tmp_path, monkeypatch):
    steps = []
    monkeypatch.setattr(manage_service, "stop", lambda **kwargs: steps.append("stop") or 1)
    monkeypatch.setattr(manage_service.time, "sleep", lambda value: steps.append(("sleep", value)))
    monkeypatch.setattr(manage_service, "start", lambda **kwargs: steps.append("start"))
    manage_service.restart(root=tmp_path)
    assert steps == ["stop", ("sleep", 2), "start"]
