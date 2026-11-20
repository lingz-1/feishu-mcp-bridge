"""Windows login supervisor for MCP plus ngrok using only .env configuration.

A duplicate or foreign owner of the configured MCP port is NEVER killed,
replaced, or silently trusted. Port conflicts are written to a local status
file; future tray UI can surface these actionable diagnostics.
"""
from __future__ import annotations

import json
import secrets
import os
import psutil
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
INSTANCE_FILE = STATE_DIR / "supervisor_instance.json"
CONTROL_FILE = STATE_DIR / "supervisor_control.json"


def _stop_requested(nonce: str) -> bool:
    try:
        record = json.loads(CONTROL_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if (record.get("command") != "stop" or record.get("pid") != os.getpid()
            or record.get("nonce") != nonce
            or not isinstance(record.get("requested_at"), (float, int))
            or abs(time.time() - record["requested_at"]) > 30):
        return False
    CONTROL_FILE.unlink(missing_ok=True)
    return True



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
    # CRITICAL on Windows: reading the byte locked by another supervisor
    # can raise PermissionError before LK_NBLCK is attempted. Inspect the
    # file length instead and never read a locked byte.
    lock.seek(0, os.SEEK_END)
    if lock.tell() == 0:
        lock.write(b"x")
        lock.flush()
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close()
        return

    # Only the lock owner advertises itself as controllable. The nonce is
    # local-only and prevents a stale request affecting the next instance.
    nonce = secrets.token_urlsafe(32)
    instance = {
        "pid": os.getpid(),
        "create_time": psutil.Process().create_time(),
        "nonce": nonce,
    }
    instance_tmp = INSTANCE_FILE.with_name(f"supervisor_instance.{os.getpid()}.tmp")
    instance_tmp.write_text(json.dumps(instance), encoding="utf-8")
    os.replace(instance_tmp, INSTANCE_FILE)
    processes = {}
    next_start = {name: 0.0 for name in command_map}
    last_conflict = None
    last_healthy_status = 0.0
    try:
        while True:
            if _stop_requested(nonce):
                _status(state="stopping", port=config.mcp_port)
                break
            mcp = processes.get("mcp")
            mcp_owned = mcp is not None and mcp.poll() is None
            # If some OTHER process listens on the port, refuse to launch our
            # own MCP AND refuse to point an ngrok tunnel at the unknown one.
            port_busy = is_port_in_use(config.mcp_port)
            if not mcp_owned and port_busy:
                # A previous managed tunnel must never be left forwarding to
                # an unknown program listening on the protected MCP port.
                tunnel = processes.get("ngrok_mcp")
                if tunnel is not None and tunnel.poll() is None:
                    tunnel.terminate()
                if last_conflict != "mcp_port":
                    _status(
                        state="port_conflict", reason="MCP_PORT is already in use; "
                        "identify the existing process before starting the bridge.",
                        port=config.mcp_port,
                    )
                last_conflict = "mcp_port"
                for _ in range(10):
                    if _stop_requested(nonce):
                        return
                    time.sleep(1)
                continue

            if last_conflict:
                last_conflict = None
                _status(state="starting", port=config.mcp_port)

            # If our MCP died, stop only our tunnel until a new MCP
            # instance is ready, preventing accidental forwarding during
            # an ownership transition.
            if not mcp_owned:
                tunnel = processes.get("ngrok_mcp")
                if tunnel is not None and tunnel.poll() is None:
                    tunnel.terminate()

            for name, command in command_map.items():
                current = processes.get(name)
                if current is not None and current.poll() is None:
                    continue
                # Avoid tunneling to an unrelated application if the MCP
                # process is not ours. Start MCP first; it should be alive
                # before starting its ngrok tunnel.
                if name != "mcp":
                    owned_mcp = processes.get("mcp")
                    if owned_mcp is None or owned_mcp.poll() is not None or not is_port_in_use(config.mcp_port):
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
            if time.monotonic() - last_healthy_status >= 20:
                running = all(p.poll() is None for p in processes.values()) and len(processes) == len(command_map)
                _status(state="running" if running else "starting", port=config.mcp_port)
                last_healthy_status = time.monotonic()
            time.sleep(5)
    finally:
        for proc in processes.values():
            if proc.poll() is None:
                proc.terminate()
        try:
            saved = json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
            if saved.get("pid") == os.getpid() and saved.get("nonce") == nonce:
                INSTANCE_FILE.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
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
