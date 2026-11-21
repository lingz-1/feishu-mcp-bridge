"""Safe Windows control of only this repository's MCP login supervisors.

Process matching requires same Windows user, repository cwd, Python executable
and exact supervisor module invocation. No broad taskkill or name-only kill.
"""
from __future__ import annotations

import os
import json
import ntpath
import subprocess
import sys
import time
from pathlib import Path

import psutil

from bridge.deployment_config import ROOT
from bridge.runtime_paths import is_frozen, command_for


class ServiceControlError(RuntimeError):
    pass


def supervisor_matches(process: psutil.Process, root: Path = ROOT) -> bool:
    """Verify identity; PID alone and pythonw.exe alone are insufficient."""
    try:
        current = psutil.Process()
        if process.pid == current.pid or process.username() != current.username():
            return False
        executable = ntpath.basename(process.exe()).lower()
        if Path(process.cwd()).resolve() != root.resolve():
            return False
        args = process.cmdline()
        if is_frozen():
            return (
                executable == ntpath.basename(sys.executable).lower()
                and any(args[i:i + 2] == ["--bridge-mode", "supervisor"]
                        for i in range(1, len(args)))
            )
        return (
            executable in ("python.exe", "pythonw.exe")
            and any(args[i:i + 2] == ["-m", "scripts.autostart_services"]
                    for i in range(1, len(args)))
        )
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError, ValueError):
        return False


def owned_supervisors(root: Path = ROOT) -> list[psutil.Process]:
    return [
        proc for proc in psutil.process_iter()
        if supervisor_matches(proc, root=root)
    ]


def stop(*, timeout: float = 15.0, root: Path = ROOT) -> int:
    """Request cooperative shutdown; never kill pythonw.exe or unrelated apps."""
    matches = owned_supervisors(root)
    if not matches:
        print("No bridge supervisor is running.")
        return 0
    state = root / ".secrets" / "supervisor_instance.json"
    request_file = root / ".secrets" / "supervisor_control.json"
    try:
        instance = json.loads(state.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ServiceControlError(
            "Existing supervisor lacks safe-stop support. No process was terminated."
        ) from exc
    if len(matches) != 1:
        raise ServiceControlError(
            "Multiple supervisors detected; refusing ambiguous shutdown."
        )
    process = matches[0]
    if (
        int(instance.get("pid", -1)) != process.pid
        or abs(float(instance.get("create_time", 0)) - process.create_time()) > 3
        or not isinstance(instance.get("nonce"), str)
        or len(instance["nonce"]) < 30
        or not supervisor_matches(process, root=root)
    ):
        raise ServiceControlError(
            "Supervisor identity mismatch; no process was terminated."
        )
    request = {
        "command": "stop",
        "pid": process.pid,
        "nonce": instance["nonce"],
        "requested_at": time.time(),
    }
    temp = root / ".secrets" / f"supervisor_control.{os.getpid()}.tmp"
    try:
        temp.write_text(json.dumps(request), encoding="utf-8")
        os.replace(temp, request_file)
    finally:
        temp.unlink(missing_ok=True)
    try:
        process.wait(timeout=timeout)
    except psutil.TimeoutExpired as exc:
        raise ServiceControlError(
            "Supervisor did not acknowledge stop; no force-kill was attempted."
        ) from exc
    print("Stopped verified Feishu MCP supervisor and its managed services.")
    return 1


def start(*, root: Path = ROOT) -> None:
    if owned_supervisors(root):
        print("Feishu MCP supervisor is already running; no duplicate started.")
        return
    if os.name != "nt":
        raise ServiceControlError("Windows is required to start.")
    if not is_frozen() and not Path(sys.executable).with_name("pythonw.exe").is_file():
        raise ServiceControlError("Windows pythonw.exe is required to start.")
    root.mkdir(parents=True, exist_ok=True)
    state_dir = root / ".secrets"
    state_dir.mkdir(parents=True, exist_ok=True)
    status = state_dir / "service_status.json"
    temp = state_dir / f"service_status.launch.{os.getpid()}.tmp"

    def record(state: str, reason: str) -> None:
        record_data = {"state": state, "reason": reason, "at": time.time()}
        try:
            temp.write_text(json.dumps(record_data, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, status)
        finally:
            temp.unlink(missing_ok=True)

    # Make a new attempt distinguishable from errors left by prior runs.
    record("starting", "正在启动后台管理进程…")
    try:
        subprocess.Popen(
        command_for("supervisor", executable=(
            str(Path(sys.executable).with_name("pythonw.exe"))
            if not is_frozen() else sys.executable
        )),
        cwd=str(root),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
        close_fds=True,
        )
    except (OSError, ValueError) as exc:
        record("launch_failed", f"后台管理进程无法启动（{type(exc).__name__}）。请查看日志。")
        raise ServiceControlError("Failed to launch Feishu MCP background service.") from exc
    print("Start requested. The supervisor will launch MCP and ngrok.")


def restart(*, root: Path = ROOT) -> None:
    stopped = stop(root=root)
    # Wait briefly after the old supervisor has reaped its owned ngrok child.
    # The remote endpoint may need a moment to become available again.
    if stopped:
        time.sleep(2)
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
            state_path = ROOT / ".secrets" / "service_status.json"
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
                age = time.time() - float(state.get("at", 0))
                if age <= 60 and found:
                    print("Last supervisor state:", state.get("state", "unknown"))
                    if state.get("reason"):
                        print("Detail:", state["reason"])
                elif found:
                    print("WARNING: supervisor heartbeat is stale.")
                else:
                    print("No active managed supervisor.")
            except (OSError, ValueError, TypeError):
                print("No fresh supervisor diagnostics available.")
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
