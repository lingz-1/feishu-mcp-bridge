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

from scripts.timestamped_logs import append_log_event, start_capture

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




def process_health(processes: dict, expected: dict, *, port_open: bool) -> tuple[str, str]:
    """Public-safe supervisor status: surface exits instead of indefinite 'starting'."""
    for name, proc in processes.items():
        code = proc.poll()
        if code is not None:
            return (
                "process_exited",
                f"{name} 已退出（退出码 {code}），将在后台重试。请打开日志定位原因。",
            )
    mcp = processes.get("mcp")
    if mcp is None:
        return "starting", "正在启动 MCP 服务…"
    if not port_open:
        return "starting", "MCP 进程已启动，等待本地端口监听…"
    missing = [name for name in expected if name not in processes]
    if missing:
        return "starting", "MCP 已就绪，正在启动 " + "、".join(missing) + "…"
    return "running", "MCP 与 ngrok 进程已运行；公网连接可在管理窗口单独检查。"

def _stop_managed_children(processes: dict, *, timeout: float = 8.0) -> None:
    """Stop and reap only subprocesses launched by this supervisor."""
    running = [(name, p) for name, p in processes.items() if p.poll() is None]
    running.sort(key=lambda pair: 0 if pair[0].startswith("ngrok_") else 1)
    for name, p in running:
        try:
            p.terminate()
        except (OSError, ProcessLookupError):
            pass
    for name, p in running:
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                p.kill()  # This exact supervisor-owned child, not every ngrok.exe.
                p.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                append_log_event(LOG_DIR / "supervisor.log", "supervisor",
                                 f"Could not reap owned {name} (pid={p.pid})", pid=os.getpid())
        except (OSError, ProcessLookupError):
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
    log_threads = {}
    next_start = {name: 0.0 for name in command_map}
    append_log_event(LOG_DIR / "supervisor.log", "supervisor", "service supervisor started", pid=os.getpid())
    last_conflict = None
    last_healthy_status = 0.0
    latest_error: tuple[str, str] | None = None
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
                    _stop_managed_children({"ngrok_mcp": tunnel})
                # Refresh the diagnostic while waiting: a single stale
                # record previously turned into an endless GUI 'starting'.
                _status(
                    state="port_conflict",
                    reason="MCP 端口被其他进程占用。请先停止旧版 MCP，切勿强制结束无关进程。",
                    port=config.mcp_port,
                )
                if last_conflict != "mcp_port":
                    append_log_event(LOG_DIR / "supervisor.log", "supervisor",
                                     f"MCP port {config.mcp_port} is owned by another process",
                                     pid=os.getpid())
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
                    _stop_managed_children({"ngrok_mcp": tunnel})

            for name, command in command_map.items():
                current = processes.get(name)
                if current is not None:
                    code = current.poll()
                    if code is None:
                        continue
                    conflict = False
                    if name.startswith("ngrok_"):
                        try:
                            tail = (LOG_DIR / (name + ".log")).read_text(
                                encoding="utf-8", errors="replace"
                            )[-12000:]
                            conflict = "ERR_NGROK_334" in tail
                        except OSError:
                            pass
                    latest_error = (
                        "ngrok_endpoint_conflict" if conflict else "process_exited",
                        ("ngrok 固定域名已被其他隧道占用（ERR_NGROK_334）；"
                         "请停止其他设备或旧程序中占用同一域名的连接。"
                         "重启本程序无法停止外部隧道。"
                         if conflict else
                         f"{name} 已退出（退出码 {code}）。"
                         "可能存在固定域名冲突、ngrok 未登录或 MCP 初始化失败；请查看日志。"),
                    )
                    _status(state=latest_error[0], reason=latest_error[1],
                            port=config.mcp_port)
                    processes.pop(name, None)
                    reader = log_threads.pop(name, None)
                    if reader is not None:
                        reader.join(timeout=2)
                    append_log_event(LOG_DIR / (name + ".log"), name,
                                     f"process exited (code {code}); retry is rate-limited",
                                     pid=current.pid)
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
                try:
                    # Read combined stdout/stderr on a daemon thread and stamp
                    # each line when it is received, including ngrok errors.
                    # PYTHONUNBUFFERED avoids hiding Python MCP output in a pipe.
                    environment = os.environ.copy()
                    environment["PYTHONUNBUFFERED"] = "1"
                    child = subprocess.Popen(
                        command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        env=environment,
                    )
                    processes[name] = child
                    if child.stdout is not None:
                        log_threads[name] = start_capture(
                            child.stdout, log_path, name, child.pid
                        )
                except (OSError, ValueError) as exc:
                    append_log_event(log_path, name,
                                     f"process launch failed ({type(exc).__name__})")
                    latest_error = (
                        "process_start_failed",
                        f"{name} 无法启动（{type(exc).__name__}）。"
                        "请检查 ngrok.exe 路径并打开日志。",
                    )
                    _status(state=latest_error[0], reason=latest_error[1],
                            port=config.mcp_port)
                next_start[name] = time.monotonic() + 30
            # Update every loop. Failure is never flattened into 'starting'.
            # A healthy process must have a listener and all expected children.
            state, detail = process_health(
                processes, command_map, port_open=is_port_in_use(config.mcp_port),
            )
            if state == "running":
                latest_error = None
            if latest_error and state == "starting":
                state, detail = latest_error
            _status(state=state, reason=detail, port=config.mcp_port)
            last_healthy_status = time.monotonic()
            time.sleep(5)
    finally:
        # Wait for owned ngrok processes to release their cloud endpoints.
        _stop_managed_children(processes)
        # Give logger threads a chance to flush the last ngrok/MCP errors.
        for reader in log_threads.values():
            reader.join(timeout=2)
        append_log_event(LOG_DIR / "supervisor.log", "supervisor",
                         "service supervisor stopped", pid=os.getpid())
        try:
            saved = json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
            if saved.get("pid") == os.getpid() and saved.get("nonce") == nonce:
                INSTANCE_FILE.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        lock.close()


def main() -> None:
    """Same crash reporting in Python-source mode and packaged EXE mode."""
    try:
        supervise()
    except Exception as exc:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        _status(state="supervisor_failed", reason=type(exc).__name__)
        append_log_event(
            LOG_DIR / "supervisor.log", "supervisor",
            f"Supervisor failure: {type(exc).__name__}: {exc}\n"
            + traceback.format_exc(), pid=os.getpid(),
        )
        raise


if __name__ == "__main__":
    main()
