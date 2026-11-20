"""Headless tests for the single-window Windows management UI.

These tests do not create a real window, alter user startup settings, run ngrok,
touch the user's OAuth vault, or terminate any processes.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import feishu_mcp_gui as gui
from scripts import install_autostart


def test_gui_import_and_stopped_status_do_not_require_tk_display(monkeypatch):
    monkeypatch.setattr(gui.manage_service, "owned_supervisors", lambda: [])
    assert gui.read_status()["state"] == "stopped"


def test_gui_status_reflects_only_owned_supervisor_heartbeat(tmp_path, monkeypatch):
    path = tmp_path / "status.json"
    path.write_text(json.dumps({"state": "port_conflict", "at": time.time()}),
                    encoding="utf-8")
    monkeypatch.setattr(gui, "STATE_FILE", path)
    monkeypatch.setattr(gui.manage_service, "owned_supervisors", lambda: [object()])
    result = gui.read_status()
    assert result["state"] == "port_conflict"
    assert "端口" in result["detail"]
    path.write_text(json.dumps({"state": "running", "at": time.time() - 150}),
                    encoding="utf-8")
    assert gui.read_status()["state"] == "starting"


def test_gui_start_never_kills_or_replaces_foreign_port_owner(monkeypatch):
    called = []
    monkeypatch.setattr(gui.manage_service, "owned_supervisors", lambda: [])
    monkeypatch.setattr(gui, "load_deployment_config", lambda: SimpleNamespace(mcp_port=8000))
    monkeypatch.setattr(gui, "is_port_in_use", lambda port: True)
    monkeypatch.setattr(gui.manage_service, "start", lambda: called.append("started"))
    result = gui.perform_action("start")
    assert "端口" in result
    assert called == []


def test_gui_start_and_stop_use_verified_service_manager(monkeypatch):
    calls = []
    monkeypatch.setattr(gui.manage_service, "owned_supervisors", lambda: [object()])
    monkeypatch.setattr(gui, "load_deployment_config", lambda: SimpleNamespace(mcp_port=8000))
    monkeypatch.setattr(gui.manage_service, "start", lambda: calls.append("start"))
    monkeypatch.setattr(gui.manage_service, "stop", lambda: calls.append("stop") or 1)
    gui.perform_action("start")
    gui.perform_action("stop")
    assert calls == ["start", "stop"]


def test_gui_auth_count_does_not_expose_tokens(tmp_path, monkeypatch):
    fake_db = tmp_path / "mcp_oauth.sqlite3"
    fake_db.write_bytes(b"mock database")
    monkeypatch.setattr(gui, "ROOT", tmp_path.parent)
    (tmp_path.parent / ".secrets").mkdir(exist_ok=True)
    (tmp_path.parent / ".secrets" / "mcp_oauth.sqlite3").write_bytes(b"mock db")
    monkeypatch.setattr(gui, "load_deployment_config",
                        lambda require_ngrok=False: SimpleNamespace(mcp_url="https://mcp.example/mcp"))

    class FakeStore:
        def __init__(self, public_url, path):
            pass

        def load(self):
            return {
                "clients": {"secret-client-id": {}},
                "refresh": {"secret-refresh-token": {"expires_at": int(time.time()) + 3600}},
            }

    monkeypatch.setattr(gui, "PersistentOAuthStore", FakeStore)
    displayed = gui.read_authorization()
    assert "1 个客户端" in displayed
    assert "secret-client-id" not in displayed
    assert "secret-refresh-token" not in displayed


def test_startup_disable_refuses_to_remove_foreign_file(tmp_path, monkeypatch):
    target = tmp_path / "Feishu-MCP-Bridge.cmd"
    monkeypatch.setattr(install_autostart, "startup_path", lambda: target)
    target.write_text("foreign start command", encoding="utf-8")
    assert not install_autostart.startup_enabled()
    with pytest.raises(FileExistsError):
        install_autostart.uninstall()
    assert target.is_file()
    target.write_text('@echo off\nstart pythonw -m scripts.autostart_services\n', encoding="utf-8")
    assert install_autostart.startup_enabled()
    install_autostart.uninstall()
    assert not target.exists()
