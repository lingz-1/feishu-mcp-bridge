"""Windows login-time supervisor for MCP and named ngrok endpoints.

Run once through install_autostart; uses only existing .env and ngrok account
configs. No credentials are copied into startup commands or log files.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / ".secrets"
STATE_FILE = STATE_DIR / "autostart.json"
LOG_DIR = STATE_DIR / "logs"


def supervise():
    if os.name != "nt":
        raise RuntimeError("Windows logon supervisor is Windows-only.")
    import msvcrt

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    if not STATE_FILE.is_file():
        raise RuntimeError("Run python -m scripts.install_autostart first.")
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # A Windows file-region lock prevents two logon supervisors from racing.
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
        return

    commands = {
        "mcp": [sys.executable, "-m", "scripts.selfhosted_mcp"],
        "ngrok_mcp": [
            state["ngrok"], "http", str(state["mcp_port"]),
            "--url=" + state["mcp_domain"],
            "--config=" + state["mcp_config"],
        ],
    }
    if state.get("feishu_config") and state.get("feishu_domain"):
        commands["ngrok_feishu"] = [
            state["ngrok"], "http", str(state["feishu_port"]),
            "--url=" + state["feishu_domain"],
            "--config=" + state["feishu_config"],
        ]

    processes = {}
    # Give failed processes breathing room (e.g. when Internet is offline).
    next_start = {key: 0.0 for key in commands}
    try:
        while True:
            for name, command in commands.items():
                current = processes.get(name)
                if current is not None and current.poll() is None:
                    continue
                if time.monotonic() < next_start[name]:
                    continue
                log = open(LOG_DIR / (name + ".log"), "ab", buffering=0)
                try:
                    process = subprocess.Popen(
                        command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                        stdout=log, stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                    processes[name] = process
                except (OSError, ValueError) as exc:
                    with open(LOG_DIR / "supervisor.log", "a", encoding="utf-8") as output:
                        output.write(f"{name} failed to start: {type(exc).__name__}\n")
                finally:
                    log.close()
                next_start[name] = time.monotonic() + 30
            time.sleep(5)
    finally:
        for process in processes.values():
            if process.poll() is None:
                process.terminate()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        lock.close()


if __name__ == "__main__":
    try:
        supervise()
    except Exception as exc:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / "supervisor.log", "a", encoding="utf-8") as output:
            output.write(f"Fatal: {type(exc).__name__}: {exc}\n")
        raise
