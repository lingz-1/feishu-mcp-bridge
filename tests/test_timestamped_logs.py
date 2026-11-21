"""Log timestamp regression tests: no user secrets, ngrok, or network."""
from __future__ import annotations

import io
import re
import subprocess
import sys

from scripts.timestamped_logs import append_log_event, capture_lines, start_capture


PREFIX = re.compile(
    r"^\[\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}[+-]\d\d:\d\d\] "
    r"\[[^]]+\] "
)


def test_each_child_output_line_gets_local_timestamp_and_source(tmp_path):
    path = tmp_path / "ngrok_mcp.log"
    stream = io.BytesIO(
        b"ERROR: domain already online\r\n"
        b"ERR_NGROK_334\n"
        b"last message without trailing newline"
    )
    capture_lines(stream, path, "ngrok_mcp", 321)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 5  # start + 3 diagnostic lines + end
    assert all(PREFIX.match(line) for line in lines)
    assert all("[ngrok_mcp pid=321]" in line for line in lines)
    assert any("ERR_NGROK_334" in line for line in lines)
    assert any("last message without trailing newline" in line for line in lines)
    assert stream.closed


def test_supervisor_exception_stack_lines_all_timestamped(tmp_path):
    path = tmp_path / "supervisor.log"
    append_log_event(
        path, "supervisor", "Supervisor failure: PermissionError\n"
        "Traceback (most recent call last):\n"
        "PermissionError: denied\n",
        pid=987,
    )
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert all(PREFIX.match(line) for line in lines)
    assert all("[supervisor pid=987]" in line for line in lines)


def test_live_process_output_is_drained_without_blocking(tmp_path):
    path = tmp_path / "mcp.log"
    child = subprocess.Popen(
        [sys.executable, "-u", "-c",
         "import sys;print('MCP ready');print('MCP stderr', file=sys.stderr)"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    assert child.stdout is not None
    worker = start_capture(child.stdout, path, "mcp", child.pid)
    assert child.wait(timeout=10) == 0
    worker.join(timeout=5)
    assert not worker.is_alive()
    content = path.read_text(encoding="utf-8")
    assert "MCP ready" in content
    assert "MCP stderr" in content
    assert all(PREFIX.match(line) for line in content.splitlines())
