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


def test_clickable_launchers_contain_only_project_commands(tmp_path):
    python = tmp_path / "python.exe"
    python.write_bytes(b"")
    output = tmp_path / "desktop"
    links = install_shortcuts(python=python, destination=output)
    assert len(links) == 4
    restart = (output / "Restart-Feishu-MCP.cmd").read_text()
    assert "scripts.manage_service restart" in restart
    assert "taskkill" not in restart.lower()
