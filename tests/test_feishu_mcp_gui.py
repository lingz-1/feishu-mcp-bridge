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

class FakeShortcut:
    def __init__(self, shell, path):
        self.shell = shell
        self.path = path
        state = shell.saved.get(path, {})
        self.TargetPath = state.get("target", "")
        self.Arguments = state.get("arguments", "")
        self.WorkingDirectory = state.get("cwd", "")
        self.IconLocation = ""
        self.Description = ""
        self.WindowStyle = 1

    def Save(self):
        self.shell.saved[self.path] = {
            "target": self.TargetPath,
            "arguments": self.Arguments,
            "cwd": self.WorkingDirectory,
        }
        target = Path(self.path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"mock shortcut")


class FakeShell:
    def __init__(self, *, startup):
        self.startup = startup
        self.saved = {}

    def SpecialFolders(self, name):
        assert name == "Startup"
        return str(self.startup)

    def CreateShortcut(self, path):
        return FakeShortcut(self, path)



def test_scrollable_layout_sizing_keeps_controls_accessible():
    from scripts.gui_scrolling import window_height_for_content
    assert window_height_for_content(820, 1080) == 820
    assert window_height_for_content(820, 700) == 590
    assert window_height_for_content(580, 1080) == 580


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
    assert gui.read_status()["state"] == "error"


def test_gui_shows_recent_startup_error_even_if_supervisor_quit(tmp_path, monkeypatch):
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps({
        "state": "supervisor_failed", "reason": "配置校验失败，检查 ngrok",
        "at": time.time()
    }), encoding="utf-8")
    monkeypatch.setattr(gui, "STATE_FILE", status_file)
    monkeypatch.setattr(gui.manage_service, "owned_supervisors", lambda: [])
    result = gui.read_status()
    assert result["state"] == "supervisor_failed"
    assert "ngrok" in result["detail"]


def test_gui_process_exit_is_not_endless_starting(tmp_path, monkeypatch):
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps({
        "state": "process_exited", "reason": "ngrok_mcp 已退出（退出码 1）",
        "at": time.time()
    }), encoding="utf-8")
    monkeypatch.setattr(gui, "STATE_FILE", status_file)
    monkeypatch.setattr(gui.manage_service, "owned_supervisors", lambda: [object()])
    result = gui.read_status()
    assert result["state"] == "process_exited"
    assert "ngrok_mcp" in result["detail"]
    status_file.write_text(json.dumps({
        "state": "starting", "at": time.time() - 30
    }), encoding="utf-8")
    result = gui.read_status()
    assert result["state"] == "error"
    assert "20秒" in result["detail"]


def test_gui_start_never_kills_or_replaces_foreign_port_owner(monkeypatch):
    called = []
    monkeypatch.setattr(gui.manage_service, "owned_supervisors", lambda: [])
    monkeypatch.setattr(gui, "config_issues", lambda values: [])
    monkeypatch.setattr(gui, "load_deployment_config", lambda: SimpleNamespace(mcp_port=8000))
    monkeypatch.setattr(gui, "is_port_in_use", lambda port: True)
    monkeypatch.setattr(gui.manage_service, "start", lambda: called.append("started"))
    result = gui.perform_action("start")
    assert "端口" in result
    assert called == []


def test_gui_start_and_stop_use_verified_service_manager(monkeypatch):
    calls = []
    monkeypatch.setattr(gui.manage_service, "owned_supervisors", lambda: [object()])
    monkeypatch.setattr(gui, "config_issues", lambda values: [])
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


def test_startup_toggle_rejects_foreign_lnk_without_deleting_it(tmp_path, monkeypatch):
    target = tmp_path / "Startup" / "Feishu MCP Service.lnk"
    target.parent.mkdir()
    target.write_bytes(b"foreign shortcut")
    shell = FakeShell(startup=target.parent)
    shell.saved[str(target)] = {
        "target": str(tmp_path / "foreign.exe"),
        "arguments": "-m not.ours",
        "cwd": str(tmp_path),
    }
    monkeypatch.setattr(install_autostart, "_windows_shell", lambda: shell)
    assert not install_autostart.startup_enabled()
    with pytest.raises(FileExistsError):
        install_autostart.uninstall()
    assert target.read_bytes() == b"foreign shortcut"


def test_startup_toggle_uses_silent_lnk_and_migrates_owned_cmd(tmp_path, monkeypatch):
    target_folder = tmp_path / "Startup"
    target_folder.mkdir()
    shell = FakeShell(startup=target_folder)
    monkeypatch.setattr(install_autostart, "_windows_shell", lambda: shell)
    from bridge.deployment_config import ROOT
    legacy = target_folder / install_autostart.LEGACY_STARTUP_NAME
    legacy.write_text(
        f'@echo off\\ncd /d "{ROOT}"\\nstart "" pythonw -m scripts.autostart_services\\n',
        encoding="utf-8",
    )
    assert install_autostart.startup_enabled()
    python = tmp_path / "python.exe"
    python.write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(install_autostart.sys, "executable", str(python))
    monkeypatch.setattr(install_autostart, "load_deployment_config", lambda: None)
    from scripts.install_service_controls import ensure_app_icon
    monkeypatch.setattr(
        install_autostart, "ensure_app_icon",
        lambda: ensure_app_icon(tmp_path / "icon"),
    )
    result = install_autostart.install_startup_only()
    assert result.name.endswith(".lnk")
    assert result.is_file()
    assert not legacy.exists()
    assert install_autostart.startup_enabled()
    assert shell.saved[str(result)]["arguments"] == "-m scripts.autostart_services"
    assert shell.saved[str(result)]["target"].endswith("pythonw.exe")
    install_autostart.uninstall()
    assert not result.exists()
    assert not install_autostart.startup_enabled()
