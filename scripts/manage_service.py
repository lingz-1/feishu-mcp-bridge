"""Safe Windows control of only this repository's MCP login supervisors.

Process matching requires same Windows user, repository cwd, Python executable
and exact supervisor module invocation. No broad taskkill or name-only kill.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

from bridge.deployment_config import ROOT


class ServiceControlError(RuntimeError):
    pass


def supervisor_matches(process: psutil.Process, root: Path = ROOT) -> bool:
    """Verify identity; PID alone and pythonw.exe alone are insufficient."""
    try:
        current = psutil.Process()
        if process.pid == current.pid or process.username() != current.username():
            return False
        executable = Path(process.exe()).name.lower()
        if executable not in ("python.exe", "pythonw.exe"):
            return False
        if Path(process.cwd()).resolve() != root.resolve():
            return False
        args = process.cmdline()
        return any(
            args[i:i + 3] == ["-m", "scripts.autostart_services"]
            for i in range(1, len(args))
        ) or "-m scripts.autostart_services" in args
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError, ValueError):
        return False


def owned_supervisors(root: Path = ROOT) -> list[psutil.Process]:
    return [
        proc for proc in psutil.process_iter()
        if supervisor_matches(proc, root=root)
    ]


def stop(*, timeout: float = 12.0, root: Path = ROOT) -> int:
    matches = owned_supervisors(root)
    if not matches:
        print("No bridge supervisor is running.")
        return 0
    for process in matches:
        try:
            # Reconfirm identity immediately before signaling.
            if supervisor_matches(process, root=root):
                process.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            raise ServiceControlError(
                "Cannot safely stop the verified MCP supervisor."
            ) from exc
    _, alive = psutil.wait_procs(matches, timeout=timeout)
    if alive:
        raise ServiceControlError(
            "Supervisor did not exit; refusing to force-kill or start a duplicate."
        )
    print("Stopped verified Feishu MCP supervisor(s).")
    return len(matches)


def start(*, root: Path = ROOT) -> None:
    if owned_supervisors(root):
        print("Feishu MCP supervisor is already running; no duplicate started.")
        return
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    if os.name != "nt" or not pythonw.is_file():
        raise ServiceControlError("Windows pythonw.exe is required to start.")
    subprocess.Popen(
        [str(pythonw), "-m", "scripts.autostart_services"],
        cwd=str(root),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
        close_fds=True,
    )
    print("Start requested. The supervisor will launch MCP and ngrok.")


def restart(*, root: Path = ROOT) -> None:
    stop(root=root)
    # The old supervisor's finally block must release its singleton lock.
    start(root=root)


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ("start", "stop", "restart", "status"):
        print("Usage: python -m scripts.manage_service [start|stop|restart|status]")
        return 2
    try:
        action = sys.argv[1]
        if action == "status":
            found = owned_supervisors()
            print(f"Feishu MCP supervisors: {len(found)}")
            return 0
        if action == "start":
            start()
        elif action == "stop":
            stop()
        else:
            restart()
        return 0
    except (OSError, ServiceControlError) as exc:
        print("Cannot manage Feishu MCP:", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
