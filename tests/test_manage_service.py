"""Offline tests for Windows-safe service lifecycle tools."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import autostart_services as supervisor
from scripts import manage_service as service
from scripts.install_service_controls import install_shortcuts


class StubProcess:
    pid = 22440

    def username(self):
        return "test-user"

    def exe(self):
        return r"C:\Python311\pythonw.exe"

    def cwd(self):
        return str(Path("C:/test/project"))

    def cmdline(self):
        return [r"C:\Python311\pythonw.exe", "-m", "scripts.autostart_services"]

    def create_time(self):
        return 123.0

    def wait(self, timeout):
        return 0


def test_process_identification_checks_command_and_cwd(monkeypatch):
    owner = StubProcess()
    monkeypatch.setattr(service.psutil, "Process", lambda *args: type(
        "Current", (), {"pid": 113, "username": lambda self: "test-user"}
    )() if not args else owner)
    assert service.supervisor_matches(owner, root=Path("C:/test/project"))
    owner.cmdline = lambda: [r"C:\Python311\pythonw.exe", "-m", "unrelated.program"]
    assert not service.supervisor_matches(owner, root=Path("C:/test/project"))


def test_stop_refuses_legacy_process_without_cooperative_record(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "owned_supervisors", lambda root: [StubProcess()])
    with pytest.raises(service.ServiceControlError, match="lacks safe-stop support"):
        service.stop(root=tmp_path)


def test_stop_writes_nonce_bound_control_record(tmp_path, monkeypatch):
    process = StubProcess()
    state = tmp_path / ".secrets"
    state.mkdir()
    (state / "supervisor_instance.json").write_text(json.dumps({
        "pid": process.pid, "create_time": 123.0, "nonce": "q" * 40,
    }))
    monkeypatch.setattr(service, "owned_supervisors", lambda root: [process])
    monkeypatch.setattr(service, "supervisor_matches", lambda proc, root: True)
    assert service.stop(root=tmp_path) == 1
    instruction = json.loads((state / "supervisor_control.json").read_text())
    assert instruction["command"] == "stop"
    assert instruction["pid"] == process.pid
    assert instruction["nonce"] == "q" * 40


def test_supervisor_rejects_stale_or_wrong_nonce(tmp_path, monkeypatch):
    monkeypatch.setattr(supervisor, "CONTROL_FILE", tmp_path / "control.json")
    path = tmp_path / "control.json"
    path.write_text(json.dumps({
        "command": "stop", "pid": os.getpid(), "nonce": "wrong",
        "requested_at": time.time(),
    }))
    assert not supervisor._stop_requested("correct")
    assert path.exists()
    path.write_text(json.dumps({
        "command": "stop", "pid": os.getpid(), "nonce": "correct",
        "requested_at": time.time() - 60,
    }))
    assert not supervisor._stop_requested("correct")
    path.write_text(json.dumps({
        "command": "stop", "pid": os.getpid(), "nonce": "correct",
        "requested_at": time.time(),
    }))
    assert supervisor._stop_requested("correct")
    assert not path.exists()


class FakeShortcut:
    def __init__(self, parent, path):
        self.parent = parent
        self.path = path
        values = parent.saved.get(path, {})
        self.TargetPath = values.get("target", "")
        self.Arguments = values.get("arguments", "")
        self.WorkingDirectory = values.get("cwd", "")
        self.IconLocation = values.get("icon", "")
        self.Description = ""
        self.WindowStyle = 1

    def Save(self):
        self.parent.saved[self.path] = {
            "target": self.TargetPath,
            "arguments": self.Arguments,
            "cwd": self.WorkingDirectory,
            "icon": self.IconLocation,
        }
        path = Path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test shortcut")


class FakeShell:
    def __init__(self, desktop=None, programs=None, startup=None):
        self.saved = {}
        self.paths = {"Desktop": desktop, "Programs": programs, "Startup": startup}

    def CreateShortcut(self, path):
        return FakeShortcut(self, path)

    def SpecialFolders(self, name):
        return str(self.paths[name])


def _fake_app_shortcuts(tmp_path, monkeypatch):
    from scripts import install_service_controls as app
    desktop = tmp_path / "desktop"
    startmenu = tmp_path / "startmenu"
    startup = tmp_path / "startup"
    shell = FakeShell(desktop, startmenu, startup)
    monkeypatch.setattr(app, "_windows_shell", lambda: shell)
    original_icon = app.ensure_app_icon
    monkeypatch.setattr(app, "ensure_app_icon", lambda directory=None: original_icon(tmp_path / "app_data"))
    python = tmp_path / "python.exe"
    python.write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    return app, shell, python, desktop, startmenu, startup


def app_icon(tmp_path):
    from scripts.install_service_controls import ensure_app_icon
    return ensure_app_icon(tmp_path / "app_data")


def test_native_app_shortcut_is_lnk_without_command_window(tmp_path, monkeypatch):
    app, shell, python, desktop, _, _ = _fake_app_shortcuts(tmp_path, monkeypatch)
    result = app.install_shortcuts(python=python, destination=desktop)
    assert len(result) == 1
    assert result[0].name == "Feishu MCP.lnk"
    assert result[0].exists()
    saved = shell.saved[str(result[0])]
    assert saved["arguments"] == "-m scripts.feishu_mcp_gui"
    assert saved["target"].endswith("pythonw.exe")
    assert saved["cwd"] == str(app.ROOT)
    assert saved["icon"].endswith("FeishuMCP.ico,0")
    assert list(desktop.glob("*.cmd")) == []


def test_native_app_has_desktop_and_start_menu_entries(tmp_path, monkeypatch):
    app, shell, python, desktop, startmenu, _ = _fake_app_shortcuts(tmp_path, monkeypatch)
    paths = app.install_shortcuts(python=python)
    assert len(paths) == 2
    assert paths == [desktop / "Feishu MCP.lnk", startmenu / "Feishu MCP.lnk"]
    assert all(path.is_file() for path in paths)


def test_app_shortcut_refuses_foreign_same_named_lnk(tmp_path, monkeypatch):
    app, shell, python, desktop, _, _ = _fake_app_shortcuts(tmp_path, monkeypatch)
    desktop.mkdir()
    foreign = desktop / "Feishu MCP.lnk"
    foreign.write_bytes(b"other user's shortcut")
    shell.saved[str(foreign)] = {
        "target": str(tmp_path / "other.exe"),
        "arguments": "-m unrelated",
        "cwd": str(tmp_path),
        "icon": "",
    }
    with pytest.raises(FileExistsError):
        app.install_shortcuts(python=python, destination=desktop)
    assert foreign.read_bytes() == b"other user's shortcut"


def test_app_cleanup_removes_only_recognized_legacy_cmds(tmp_path, monkeypatch):
    app, shell, python, desktop, _, _ = _fake_app_shortcuts(tmp_path, monkeypatch)
    desktop.mkdir()
    known = desktop / "Start-Feishu-MCP.cmd"
    known.write_text(
        f'@echo off\\ncd /d "{app.ROOT}"\\n"{python}" -m scripts.manage_service start\\n',
        encoding="utf-8"
    )
    prior_gui = desktop / "Feishu-MCP-管理界面.cmd"
    prior_gui.write_text(
        f'@echo off\\ncd /d "{app.ROOT}"\\nstart "" pythonw -m scripts.feishu_mcp_gui\\n',
        encoding="utf-8"
    )
    foreign = desktop / "Stop-Feishu-MCP.cmd"
    foreign.write_text("personal launcher", encoding="utf-8")
    app.install_shortcuts(python=python)
    assert not known.exists()
    assert not prior_gui.exists()
    assert foreign.exists()


def test_native_app_icon_is_valid_and_stable(tmp_path):
    from scripts.install_service_controls import ensure_app_icon
    path = ensure_app_icon(tmp_path / "app")
    raw = path.read_bytes()
    assert raw[:4] == bytes.fromhex("00000100")
    assert bytes.fromhex("89504e470d0a1a0a") in raw
    assert ensure_app_icon(tmp_path / "app").read_bytes() == raw


@pytest.mark.skipif(os.name != "nt", reason="Native COM shortcut API is Windows-only")
def test_real_windows_shortcut_roundtrip(tmp_path):
    from scripts import install_service_controls as app
    shell = app._windows_shell()
    python = tmp_path / "python.exe"
    python.write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    target = tmp_path / "shortcut" / "Feishu MCP.lnk"
    app._write_shortcut(shell=shell, target=target,
                        pythonw=tmp_path / "pythonw.exe",
                        icon=app.ensure_app_icon(tmp_path / "icon"))
    assert target.exists()
    shortcut = shell.CreateShortcut(str(target))
    assert shortcut.Arguments == "-m scripts.feishu_mcp_gui"
    assert Path(shortcut.TargetPath).name.lower() == "pythonw.exe"
