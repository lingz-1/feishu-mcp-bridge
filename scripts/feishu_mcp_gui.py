"""Single-window Windows GUI for the already tested Feishu MCP deployment.

No new OAuth flow and no process killing by executable name: all lifecycle
operations delegate to the existing identity-checked supervisor manager.
Tkinter is imported only when launching the GUI (safe on headless CI).
"""
from __future__ import annotations

import json
import os
import threading
import queue
import time
import urllib.error
import urllib.request
from pathlib import Path

from bridge.deployment_config import ROOT, is_port_in_use, load_deployment_config
from bridge.mcp_oauth_state import PersistentOAuthStore
from scripts import install_autostart, install_service_controls, manage_service
from scripts.install_service_controls import ensure_app_icon
from scripts.gui_oauth_approval import get_pending_login, approve_pending_login
from scripts.app_setup import read_values, config_issues, open_config_wizard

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
        problems = config_issues(read_values())
        if problems:
            return "配置尚未就绪，请先点击「配置 .env」：" + "；".join(problems[:2])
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


def enable_windows_dpi_awareness() -> None:
    """Avoid Windows bitmap scaling of the Tk window on HiDPI displays."""
    if os.name != "nt":
        return
    try:
        import ctypes
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError, ValueError):
        pass
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(1) == 0:
            return
    except (AttributeError, OSError, ValueError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError, ValueError):
        pass


def main() -> None:
    if os.name != "nt":
        raise SystemExit("Feishu MCP GUI requires Windows.")
    enable_windows_dpi_awareness()
    import tkinter as tk
    from tkinter import messagebox

    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "FeishuMCP.Bridge.Manager"
        )
    except (AttributeError, OSError):
        pass

    window = tk.Tk()
    window.title("飞书 MCP")
    try:
        window.iconbitmap(default=str(ensure_app_icon()))
    except (OSError, ValueError):
        pass  # Icon failures must never prevent MCP management.
    window.geometry("700x570")
    window.minsize(660, 530)
    window.configure(bg="#f3f6fa")

    FONT = "Microsoft YaHei UI"
    surface = "#ffffff"
    ink = "#172438"
    muted = "#475569"

    card = tk.Frame(window, bg=surface, padx=24, pady=20,
                    highlightbackground="#d9e2eb", highlightthickness=1)
    card.pack(fill="both", expand=True, padx=18, pady=18)

    def label(text=None, *, variable=None, size=10, bold=False, fg=ink, pady=0):
        options = {"textvariable": variable} if variable is not None else {"text": text}
        item = tk.Label(card, bg=surface, fg=fg, anchor="w", justify="left",
                        wraplength=620, font=(FONT, size, "bold" if bold else "normal"),
                        **options)
        item.pack(anchor="w", fill="x", pady=pady)
        return item

    label("飞书 MCP 管理", size=19, bold=True)
    label("不修改现有飞书与 OAuth 授权配置", size=10, fg=muted, pady=(3, 18))

    status_var = tk.StringVar(value="检查中…")
    auth_var = tk.StringVar(value="读取中…")
    pending_var = tk.StringVar(value="待确认授权：检查中…")
    message_var = tk.StringVar(value="")
    autostart_var = tk.BooleanVar(value=False)
    busy = {"value": False}
    results = queue.Queue()
    action_buttons = []

    label("首次使用：先点击「配置 .env」完成设置。", size=9, fg=muted, pady=(0, 8))
    label("后台服务", bold=True, fg=muted)
    label(variable=status_var, fg="#006b59", pady=(4, 11))
    label("OAuth 授权", bold=True, fg=muted)
    label(variable=auth_var, fg=muted, pady=(4, 8))
    label(variable=pending_var, fg=muted, pady=(1, 12))

    def make_button(parent, title, command, primary=False):
        # Explicit foreground/background avoids blank text under Windows
        # themes and high-contrast / dark-mode ttk theme combinations.
        color = "#1455a4" if primary else "#e8eef6"
        foreground = "#ffffff" if primary else "#192c43"
        button = tk.Button(
            parent, text=title, command=command,
            font=(FONT, 10, "bold" if primary else "normal"),
            fg=foreground, bg=color,
            activeforeground=foreground,
            activebackground="#0d4389" if primary else "#d9e5f2",
            disabledforeground="#6b7786", relief="flat",
            bd=0, cursor="hand2", padx=13, pady=10,
            highlightthickness=0, takefocus=True,
        )
        return button

    def apply_status():
        try:
            info = read_status()
            names = {
                "running": "运行中", "starting": "启动中", "stopping": "停止中",
                "stopped": "未启动", "port_conflict": "端口冲突",
                "process_start_failed": "启动失败", "supervisor_failed": "后台故障",
                "error": "异常",
            }
            status_var.set(names.get(info["state"], "未知") + " · " + info["detail"])
        except Exception as exc:
            status_var.set("状态检查失败：" + type(exc).__name__)

    def refresh():
        apply_status()
        try:
            auth_var.set(read_authorization())
        except Exception as exc:
            auth_var.set("授权状态读取失败：" + type(exc).__name__)
        try:
            request = get_pending_login()
            pending_var.set(
                "待确认授权：1 个新连接，请点击「确认新连接授权」。"
                if request else "待确认授权：暂无新连接（已连接时无需再次批准）。"
            )
        except Exception as exc:
            pending_var.set("待确认授权：检查失败，" + str(exc))
        try:
            autostart_var.set(install_autostart.startup_enabled())
        except OSError:
            pass

    def start_async(task, on_success):
        if busy["value"]:
            return
        busy["value"] = True
        for b in action_buttons:
            b.configure(state="disabled")

        def worker():
            try:
                results.put((on_success, task(), None))
            except Exception as exc:
                results.put((on_success, None, f"{type(exc).__name__}: {exc}"))
        threading.Thread(target=worker, daemon=True).start()

    def pump_results():
        try:
            while True:
                on_success, result, error = results.get_nowait()
                busy["value"] = False
                for b in action_buttons:
                    b.configure(state="normal")
                if error:
                    message_var.set("操作失败：" + error)
                    messagebox.showerror("飞书 MCP", error)
                else:
                    on_success(result)
                refresh()
        except queue.Empty:
            pass
        if window.winfo_exists():
            window.after(150, pump_results)

    row_main = tk.Frame(card, bg=surface)
    row_main.pack(fill="x", pady=(0, 13))
    for i, (title, action) in enumerate(
        (("启动", "start"), ("停止", "stop"), ("重启", "restart"))
    ):
        row_main.grid_columnconfigure(i, weight=1)
        b = make_button(
            row_main, title,
            lambda a=action: start_async(
                lambda: perform_action(a), lambda result: message_var.set(result)
            ),
            primary=(action == "start"),
        )
        b.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
        action_buttons.append(b)

    def toggle_autostart():
        desired = bool(autostart_var.get())
        try:
            if desired:
                install_autostart.install_startup_only()
            else:
                install_autostart.uninstall()
            message_var.set("已开启登录自启动。" if desired else "已关闭登录自启动。")
        except Exception as exc:
            autostart_var.set(not desired)
            messagebox.showerror("自启动设置失败", str(exc))

    tk.Checkbutton(
        card, text="登录 Windows 后自动启动",
        variable=autostart_var, command=toggle_autostart,
        bg=surface, fg=ink, activeforeground=ink,
        activebackground=surface, selectcolor=surface,
        font=(FONT, 10), anchor="w", highlightthickness=0,
    ).pack(anchor="w", pady=(0, 13))

    def confirm_login():
        try:
            request = get_pending_login()
            if request is None:
                messagebox.showinfo(
                    "没有待确认授权",
                    "当前没有新的 ChatGPT 连接请求。正常使用已有连接不需要再授权。"
                )
                return
            scope_text = "、".join(request.scopes)
            warning = "此连接包含知识库写入权限。" if "feishu:write" in request.scopes else "此连接只申请读取权限。"
            details = (
                "只有在你本人刚刚发起 ChatGPT MCP 连接时才确认。\n\n"
                f"客户端：{request.client_id}\n"
                f"回调地址：{request.redirect_uri}\n"
                f"MCP 地址：{request.resource}\n"
                f"权限：{scope_text}\n"
                f"剩余时间：{max(0, int(request.expires_at - time.time()))} 秒\n\n"
                f"{warning}\n\n是否允许本次连接？"
            )
            if not messagebox.askyesno("确认 ChatGPT MCP 授权", details, icon="warning"):
                message_var.set("未批准新连接。")
                return
            approve_pending_login(request)
            message_var.set("已在本机明确批准本次连接，请返回 ChatGPT 完成登录。")
            refresh()
        except Exception as exc:
            messagebox.showerror("无法确认授权", str(exc))

    def open_logs():
        LOG_FOLDER.mkdir(parents=True, exist_ok=True)
        os.startfile(LOG_FOLDER)

    def create_desktop():
        try:
            path = install_service_controls.install_shortcuts()[0]
            message_var.set("应用快捷方式已创建：" + path.name + "（桌面及开始菜单）")
        except Exception as exc:
            messagebox.showerror("创建桌面入口失败", str(exc))

    row_tools = tk.Frame(card, bg=surface)
    row_tools.pack(fill="x", pady=(0, 8))
    tools = [
        ("检查公网连接", lambda: start_async(
            check_public_connection, lambda result: message_var.set(result))),
        ("确认新连接授权", confirm_login),
        ("刷新状态", refresh),
        ("打开日志", open_logs),
        ("安装应用快捷方式", create_desktop),
        ("配置 .env", lambda: open_config_wizard(window, on_saved=refresh)),
    ]
    for i, (title, callback) in enumerate(tools):
        column = i % 3
        row = i // 3
        b = make_button(row_tools, title, callback)
        b.grid(row=row, column=column, sticky="ew",
               padx=(0 if column == 0 else 6, 0), pady=(0, 6))
        row_tools.grid_columnconfigure(column, weight=1)
        if i == 0:
            action_buttons.append(b)

    label(variable=message_var, fg=muted, size=10, pady=(4, 0))

    def pulse():
        if window.winfo_exists():
            apply_status()
            try:
                request = get_pending_login()
                pending_var.set(
                    "待确认授权：1 个新连接，请点击「确认新连接授权」。"
                    if request else "待确认授权：暂无新连接（已有连接无需重复批准）。"
                )
            except Exception as exc:
                pending_var.set("待确认授权：" + str(exc))
            window.after(4000, pulse)

    refresh()
    # A fresh installation cannot silently expose an unconfigured service.
    # Show the setup wizard only when required, never rewrite .env automatically.
    if config_issues(read_values()):
        window.after(400, lambda: open_config_wizard(window, on_saved=refresh))
    window.after(150, pump_results)
    window.after(4000, pulse)
    window.mainloop()


if __name__ == "__main__":
    main()
