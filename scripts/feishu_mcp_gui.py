"""Single-window Windows GUI for the already tested Feishu MCP deployment.

No new OAuth flow and no process killing by executable name: all lifecycle
operations delegate to the existing identity-checked supervisor manager.
Tkinter is imported only when launching the GUI (safe on headless CI).
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from bridge.deployment_config import ROOT, is_port_in_use, load_deployment_config
from bridge.mcp_oauth_state import PersistentOAuthStore
from scripts import install_autostart, install_service_controls, manage_service

STATE_FILE = ROOT / ".secrets" / "service_status.json"
LOG_FOLDER = ROOT / ".secrets" / "logs"


def read_status() -> dict:
    """Read local process and persisted state without revealing credentials."""
    supervisors = manage_service.owned_supervisors()
    if len(supervisors) > 1:
        return {"state": "error", "detail": "检测到多个后台管理进程，请先排查。"}
    if not supervisors:
        return {"state": "stopped", "detail": "未发现本项目的后台服务。"}
    try:
        info = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        age = time.time() - float(info.get("at", 0))
        if not 0 <= age <= 60:
            return {"state": "starting", "detail": "后台服务存在，但状态记录尚未更新。"}
        state = str(info.get("state", "unknown"))
        reason = str(info.get("reason", ""))
        labels = {
            "running": "MCP 和 ngrok 进程已启动（可点击检查连接确认公网可用）。",
            "starting": "正在启动 MCP 和 ngrok…",
            "stopping": "正在停止后台服务…",
            "port_conflict": "端口已被其他进程占用，请关闭手动启动的 MCP 窗口。",
            "process_start_failed": "进程启动失败，请查看日志。",
            "supervisor_failed": "后台管理程序异常，请查看日志。",
        }
        return {"state": state, "detail": labels.get(state, reason or "后台运行状态未知。")}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {"state": "starting", "detail": "后台服务已存在，正在等待状态记录。"}


def read_authorization() -> str:
    """Return only token counts, never token/Client ID material."""
    cfg = load_deployment_config(require_ngrok=False)
    path = ROOT / ".secrets" / "mcp_oauth.sqlite3"
    if not path.is_file():
        return "尚未发现本地 OAuth 授权数据库。"
    state = PersistentOAuthStore(cfg.mcp_url, path=path).load()
    now = int(time.time())
    clients = len(state["clients"])
    grants = sum(
        1 for g in state["refresh"].values()
        if g.get("expires_at") is None or g["expires_at"] > now
    )
    if clients and grants:
        return f"OAuth 已加密保存：{clients} 个客户端、{grants} 个有效刷新授权。"
    if clients:
        return "已保存 OAuth 客户端，但暂无有效刷新授权，可能需要重新授权。"
    return "尚无已注册的 ChatGPT OAuth 客户端。"


def check_public_connection() -> str:
    """Verify OAuth protected-resource discovery, never send stored credentials."""
    cfg = load_deployment_config(require_ngrok=False)
    base = cfg.mcp_url[:-4]
    url = base + "/.well-known/oauth-protected-resource/mcp"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            if response.status != 200:
                return f"公网检查未通过：HTTP {response.status}"
            data = json.loads(response.read(32768))
            if not isinstance(data, dict):
                return "公网元数据格式异常。"
            resource = data.get("resource", "")
            if resource != cfg.mcp_url:
                return "公网 OAuth 资源地址与本机配置不一致。"
            return "公网连接正常；OAuth 资源发现成功（HTTP 200）。"
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return f"公网连接尚不可用：{type(exc).__name__}。请检查 ngrok 和日志。"


def perform_action(action: str) -> str:
    """Operate only on this repository's verified supervisor."""
    if action not in {"start", "stop", "restart"}:
        raise ValueError("Unsupported action.")
    if action in {"start", "restart"}:
        cfg = load_deployment_config()
        if not manage_service.owned_supervisors() and is_port_in_use(cfg.mcp_port):
            return "无法启动：MCP 端口已被其他进程占用。请先关闭原来手动启动的 MCP。"
    if action == "start":
        manage_service.start()
        return "已发送启动请求，正在检查后台状态。"
    if action == "stop":
        count = manage_service.stop()
        if not count:
            return "没有可由本界面安全停止的后台服务；手动启动的 CMD 不会被结束。"
        return "已安全停止本项目的后台服务。"
    manage_service.restart()
    return "已发送重启请求；已有 OAuth 授权不会被清除。"


def main() -> None:
    if os.name != "nt":
        raise SystemExit("Feishu MCP GUI requires Windows.")
    import tkinter as tk
    from tkinter import messagebox, ttk

    window = tk.Tk()
    window.title("飞书 MCP")
    window.geometry("560x420")
    window.minsize(530, 390)
    window.configure(bg="#f7f9fc")

    style = ttk.Style(window)
    style.theme_use("clam")
    style.configure("Accent.TButton", font=("Microsoft YaHei UI", 10), padding=(14, 10))
    style.configure("TButton", font=("Microsoft YaHei UI", 10), padding=(12, 9))
    style.configure("TCheckbutton", background="#ffffff", font=("Microsoft YaHei UI", 10))
    style.configure("TFrame", background="#ffffff")

    card = tk.Frame(window, bg="#ffffff", padx=22, pady=20, highlightbackground="#dbe3eb",
                    highlightthickness=1)
    card.pack(fill="both", expand=True, padx=20, pady=20)

    tk.Label(card, text="飞书 MCP 管理", bg="#ffffff", fg="#18283b",
             font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
    tk.Label(card, text="现有 OAuth 和飞书配置保持不变", bg="#ffffff", fg="#64748b",
             font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(3, 18))

    status_text = tk.StringVar(value="正在检查…")
    auth_text = tk.StringVar(value="正在读取授权状态…")
    message_text = tk.StringVar(value="")
    auto_var = tk.BooleanVar(value=False)
    busy = {"value": False}

    tk.Label(card, text="后台服务", bg="#ffffff", fg="#475569",
             font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
    tk.Label(card, textvariable=status_text, bg="#ffffff", fg="#0f766e",
             justify="left", anchor="w", wraplength=490,
             font=("Microsoft YaHei UI", 10)).pack(anchor="w", fill="x", pady=(5, 12))
    tk.Label(card, text="授权状态", bg="#ffffff", fg="#475569",
             font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
    tk.Label(card, textvariable=auth_text, bg="#ffffff", fg="#334155",
             justify="left", anchor="w", wraplength=490,
             font=("Microsoft YaHei UI", 9)).pack(anchor="w", fill="x", pady=(5, 15))

    buttons = tk.Frame(card, bg="#ffffff")
    buttons.pack(fill="x", pady=(3, 12))
    action_buttons = []

    def apply_status():
        try:
            info = read_status()
            translations = {
                "running": "运行中", "starting": "启动中", "stopping": "停止中",
                "stopped": "未启动", "port_conflict": "端口冲突",
                "process_start_failed": "启动失败", "supervisor_failed": "后台故障",
                "error": "运行异常",
            }
            status_text.set(translations.get(info["state"], "检查中") + " · " + info["detail"])
        except Exception as exc:
            status_text.set(f"状态检查失败：{type(exc).__name__}")

    def refresh():
        apply_status()
        try:
            auth_text.set(read_authorization())
        except Exception as exc:
            auth_text.set(f"授权状态读取失败：{type(exc).__name__}")
        try:
            auto_var.set(install_autostart.startup_enabled())
        except OSError:
            pass

    def run_async(task, on_success):
        if busy["value"]:
            return
        busy["value"] = True
        for button in action_buttons:
            button.configure(state="disabled")
        def worker():
            try:
                result, failure = task(), None
            except Exception as exc:
                result, failure = None, f"{type(exc).__name__}: {exc}"
            def finish():
                busy["value"] = False
                for button in action_buttons:
                    button.configure(state="normal")
                if failure:
                    message_text.set("操作未完成：" + failure)
                    messagebox.showerror("飞书 MCP", failure)
                else:
                    on_success(result)
                refresh()
            window.after(0, finish)
        threading.Thread(target=worker, daemon=True).start()

    for label, action in [("启动", "start"), ("停止", "stop"), ("重启", "restart")]:
        button = ttk.Button(buttons, text=label, style="Accent.TButton",
                            command=lambda a=action: run_async(
                                lambda: perform_action(a), lambda result: message_text.set(result)))
        button.pack(side="left", padx=(0, 12))
        action_buttons.append(button)

    def on_auto_toggle():
        desired = bool(auto_var.get())
        try:
            if desired:
                install_autostart.install_startup_only()
            else:
                install_autostart.uninstall()
            message_text.set("已开启登录后自启动。" if desired else "已关闭登录后自启动。")
        except Exception as exc:
            auto_var.set(not desired)
            messagebox.showerror("自启动设置失败", str(exc))

    checkbox = ttk.Checkbutton(card, text="登录 Windows 后自动启动",
                               variable=auto_var, command=on_auto_toggle)
    checkbox.pack(anchor="w", pady=(0, 12))

    utility = tk.Frame(card, bg="#ffffff")
    utility.pack(fill="x", pady=(0, 8))
    btn_check = ttk.Button(utility, text="检查公网连接",
                           command=lambda: run_async(check_public_connection,
                                                     lambda result: message_text.set(result)))
    btn_check.pack(side="left", padx=(0, 8))
    action_buttons.append(btn_check)
    ttk.Button(utility, text="刷新状态", command=refresh).pack(side="left", padx=(0, 8))

    def open_logs():
        LOG_FOLDER.mkdir(parents=True, exist_ok=True)
        os.startfile(LOG_FOLDER)

    ttk.Button(utility, text="打开日志", command=open_logs).pack(side="left", padx=(0, 8))

    def create_desktop_entry():
        try:
            path = install_service_controls.install_shortcuts()[0]
            message_text.set("已创建唯一桌面入口：" + path.name)
        except Exception as exc:
            messagebox.showerror("创建桌面入口失败", str(exc))

    ttk.Button(utility, text="创建桌面入口", command=create_desktop_entry).pack(side="left")
    tk.Label(card, textvariable=message_text, bg="#ffffff", fg="#475569",
             anchor="w", justify="left", wraplength=490,
             font=("Microsoft YaHei UI", 9)).pack(fill="x", pady=(5, 0))

    def pulse():
        if window.winfo_exists():
            apply_status()
            window.after(5000, pulse)

    refresh()
    window.after(5000, pulse)
    window.mainloop()


if __name__ == "__main__":
    main()
