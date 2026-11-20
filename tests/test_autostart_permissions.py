"""Windows supervisor diagnostic-file failures must not terminate the bridge."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from scripts import autostart_services as supervisor


def test_status_write_failure_is_nonfatal(tmp_path, monkeypatch):
    monkeypatch.setattr(supervisor, "STATE_DIR", tmp_path)
    monkeypatch.setattr(supervisor, "STATUS_FILE", tmp_path / "service_status.json")
    original = Path.write_text

    def deny_temp(self, *args, **kwargs):
        if self.name.startswith("service_status.") and self.suffix == ".tmp":
            raise PermissionError(13, "Windows file access temporarily denied")
        return original(self, *args, **kwargs)

    with patch.object(Path, "write_text", deny_temp):
        supervisor._status(state="port_conflict", reason="port busy", port=8000)


def test_status_diagnostic_file_written(tmp_path, monkeypatch):
    monkeypatch.setattr(supervisor, "STATE_DIR", tmp_path)
    monkeypatch.setattr(supervisor, "STATUS_FILE", tmp_path / "service_status.json")
    supervisor._status(state="port_conflict", reason="port busy", port=8000)
    record = json.loads((tmp_path / "service_status.json").read_text())
    assert record["state"] == "port_conflict"
    assert record["port"] == 8000


def test_log_rotation_permission_denied_is_nonfatal(tmp_path):
    path = tmp_path / "mcp.log"
    path.write_bytes(b"previous log")
    with patch.object(Path, "replace", side_effect=PermissionError("locked")):
        supervisor._rotate(path, max_size=1)
    assert path.read_bytes() == b"previous log"
