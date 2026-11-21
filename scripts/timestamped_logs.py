"""Timestamp the output of MCP/ngrok child processes without altering their args.

All lines use the Windows user's local timezone, with millisecond precision.
Capture runs on a daemon thread so MCP/ngrok stdout cannot block a service.
No token values are written by this helper; captured process output retains
the same contents as before, except for the time/source prefix.
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import BinaryIO


def _prefix(source: str, pid: int | None = None) -> str:
    local_time = datetime.now().astimezone().isoformat(timespec="milliseconds")
    origin = f"{source} pid={pid}" if pid is not None else source
    return f"[{local_time}] [{origin}] "


def append_log_event(path: Path, source: str, message: str, *, pid: int | None = None) -> None:
    """Append timestamped diagnostics; keep every traceback line searchable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab", buffering=0) as output:
        for line in message.splitlines() or [""]:
            output.write((_prefix(source, pid) + line + "\n").encode("utf-8", errors="replace"))


def capture_lines(stream: BinaryIO, path: Path, source: str, pid: int) -> None:
    """Drain a merged stdout/stderr pipe until EOF and stamp every line."""
    try:
        with path.open("ab", buffering=0) as output:
            output.write((_prefix(source, pid) + "process output started\n").encode("utf-8"))
            for raw in stream:
                # External processes may emit CRLF, carriage-return progress,
                # invalid UTF-8 bytes, or lines without a trailing newline.
                decoded = raw.decode("utf-8", errors="replace")
                for line in decoded.splitlines() or [""]:
                    output.write((_prefix(source, pid) + line + "\n").encode("utf-8"))
            output.write((_prefix(source, pid) + "process output ended\n").encode("utf-8"))
    finally:
        stream.close()


def start_capture(stream: BinaryIO, path: Path, source: str, pid: int) -> threading.Thread:
    thread = threading.Thread(
        target=capture_lines,
        args=(stream, path, source, pid),
        name=f"FeishuMCP-log-{source}-{pid}",
        daemon=True,
    )
    thread.start()
    return thread
