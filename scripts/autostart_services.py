"""Windows login supervisor for MCP plus ngrok using only .env configuration.

A duplicate or foreign owner of the configured MCP port is NEVER killed,
replaced, or silently trusted. Port conflicts are written to a local status
file; future tray UI can surface these actionable diagnostics.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from bridge.deployment_config import (
    ROOT, commands, is_port_in_use, load_deployment_config,
)

STATE_DIR = ROOT / ".secrets"
LOG_DIR = STATE_DIR / "logs"
STATUS_FILE = STATE_DIR / "service_status.json"


def _status(*, state: str, reason: str = "", port: int | None = None) -> None:
    """Write non-sensitive machine-readable diagnostics atomically."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    record = {"state": state, "reason": reason, "port": port, "at": time.time()}
    temporary = STATUS_FILE.with_name(f"service_status.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(record), encoding="utf-8")
        os.replace(temporary, STATUS_FILE)
    except OSError:
        # Windows may temporarily deny os.replace if a monitor or antivirus
        # has the status file open. Diagnostics must not kill the service.
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _rotate(log_path: Path, max_size: int = 2_000_000) -> None:
    try:
        if log_path.exists() and log_path.stat().st_size >= max_size:
            rotated = log_path.with_suffix(".old.log")
            rotated.unlink(missing_ok=True)
            log_path.replace(rotated)
    except PermissionError:
        # Windows denies rename/delete if the file is open in a viewer or
        # still owned by an older process. Keep writing the existing log.
        pass


def supervise():
    if os.name != "nt":
        raise RuntimeError("Windows login supervisor requires Windows.")
    import msvcrt

    config = load_deployment_config()
    command_map = commands(config, sys.executable)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(STATE_DIR / "autostart.lock", "a+b")
    lock.seek(0)
    if lock.read(1) == b"":
        lock.seek(0)
        lock.write(b"x")
        lock.flush()
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close()
        return

    processes = {}
    next_start = {name: 0.0 for name in command_map}
    last_conflict = None
    try:
        while True:
            mcp = processes.get("mcp")
            mcp_owned = mcp is not None and mcp.poll() is None
            # If some OTHER process listens on the port, refuse to launch our
            # own MCP AND refuse to point an ngrok tunnel at the unknown one.
            port_busy = is_port_in_use(config.mcp_port)
            if not mcp_owned and port_busy:
                if last_conflict != "mcp_port":
                    _status(
                        state="port_conflict", reason="MCP_PORT is already in use; "
                        "identify the existing process before starting the bridge.",
                        port=config.mcp_port,
                    )
                last_conflict = "mcp_port"
                time.sleep(10)
                continue

            if last_conflict:
                last_conflict = None
                _status(state="starting", port=config.mcp_port)

            for name, command in command_map.items():
                current = processes.get(name)
                if current is not None and current.poll() is None:
                    continue
                # Avoid tunneling to an unrelated application if the MCP
                # process is not ours. Start MCP first; it should be alive
                # before starting its ngrok tunnel.
                if name != "mcp":
                    owned_mcp = processes.get("mcp")
                    if owned_mcp is None or owned_mcp.poll() is not None:
                        continue
                if time.monotonic() < next_start[name]:
                    continue
                log_path = LOG_DIR / (name + ".log")
                _rotate(log_path)
                with open(log_path, "ab", buffering=0) as log:
                    try:
                        processes[name] = subprocess.Popen(
                            command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                        )
                    except (OSError, ValueError) as exc:
                        _status(
                            state="process_start_failed",
                            reason=f"{name}: {type(exc).__name__}",
                            port=config.mcp_port,
                        )
                next_start[name] = time.monotonic() + 30
            time.sleep(5)
    finally:
        for proc in processes.values():
            if proc.poll() is None:
                proc.terminate()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        lock.close()


if __name__ == "__main__":
    try:
        supervise()
    except Exception as exc:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        _status(state="supervisor_failed", reason=type(exc).__name__)
        with open(LOG_DIR / "supervisor.log", "a", encoding="utf-8") as log:
            log.write(f"Supervisor failure: {type(exc).__name__}: {exc}\n")
            # Full local traceback identifies the precise failing file/line.
            # No environment variables, vault values or tokens are dumped.
            log.write(traceback.format_exc())
        raise
