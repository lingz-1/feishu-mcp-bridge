"""First-run configuration for both source and frozen Windows GUI.

Credentials remain local only. The wizard never sends secrets to OpenAI, GitHub
or Feishu and never overwrites an existing .env with a template.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values, load_dotenv

from bridge.runtime_paths import ROOT
from bridge.cloud_scope_profiles import full_document_user_scopes

FIELDS = (
    ("FEISHU_APP_ID", "飞书应用 ID", False),
    ("FEISHU_APP_SECRET", "飞书应用 Secret", True),
    ("FEISHU_ALLOWED_SPACE_IDS", "允许访问的知识空间 ID（逗号分隔）", False),
    ("MCP_PUBLIC_URL", "固定 MCP 公网地址（https://域名/mcp）", False),
    ("FEISHU_OAUTH_REDIRECT_URI", "飞书 OAuth 回调地址（可选）", False),
    ("NGROK_EXECUTABLE", "ngrok.exe 路径（已加 PATH 可留空）", False),
    ("NGROK_MCP_CONFIG", "MCP 域名对应的 ngrok 配置文件（必填）", False),
    ("NGROK_FEISHU_CONFIG", "飞书回调域名对应的 ngrok 配置文件（按需）", False),
    ("FEISHU_USER_OAUTH_MODE", "飞书 OAuth 授权模式（可选）", False),
    ("FEISHU_USER_SCOPES", "飞书用户 OAuth Scope（修改后需重新授权）", False),
    ("FEISHU_EVENT_ENCRYPT_KEY", "飞书事件回调 Encrypt Key（可选）", True),
    ("FEISHU_EVENT_VERIFICATION_TOKEN", "飞书事件回调 Verification Token（可选）", True),
)

DEFAULTS = {
    "FEISHU_USER_SCOPES": "docx:document wiki:wiki offline_access",
    "FEISHU_MCP_WRITE_ENABLED": "true",
    "FEISHU_ENABLED": "true",
    "MCP_HOST": "127.0.0.1",
    "MCP_PORT": "8000",
    "FEISHU_OAUTH_CALLBACK_PORT": "8765",
    "FEISHU_CALLBACK_TUNNEL_ALWAYS_ON": "false",
    "FEISHU_USER_OAUTH_MODE": "pkce_s256",
    "FEISHU_ADVANCED_API_ENABLED": "false",
    "FEISHU_ADVANCED_TENANT_ENABLED": "false",
    "FEISHU_EVENT_RECEIVER_ENABLED": "false",
}


def env_path(root: Path = ROOT) -> Path:
    return root / ".env"


def read_values(root: Path = ROOT) -> dict[str, str]:
    source = env_path(root)
    if not source.is_file():
        return {}
    values = dotenv_values(source)
    return {str(k): (v or "") for k, v in values.items()}


def _valid_https_url(url: str, path: str) -> bool:
    try:
        parts = urlsplit(url)
        return bool(parts.scheme == "https" and parts.hostname
                    and parts.path == path and parts.port is None
                    and not parts.username and not parts.password
                    and not parts.query and not parts.fragment)
    except ValueError:
        return False


def config_issues(values: dict[str, str], *, require_ngrok: bool = True) -> list[str]:
    issues = []
    for key, label, _ in FIELDS[:4]:
        if not values.get(key, "").strip():
            issues.append(f"请填写{label}。")
    public_url = values.get("MCP_PUBLIC_URL", "")
    if public_url and not _valid_https_url(public_url, "/mcp"):
        issues.append("MCP 公网地址必须是 https://域名/mcp。")
    redirect = values.get("FEISHU_OAUTH_REDIRECT_URI", "")
    if redirect and not _valid_https_url(redirect, "/feishu/oauth/callback"):
        issues.append("飞书 OAuth 回调地址必须以 /feishu/oauth/callback 结尾。")
    spaces = [x.strip() for x in values.get("FEISHU_ALLOWED_SPACE_IDS", "").split(",")]
    if any(x and not re.fullmatch(r"[0-9A-Za-z_-]{4,100}", x) for x in spaces):
        issues.append("知识空间 ID 仅允许字母、数字、下划线和连字符。")
    if public_url and redirect and urlsplit(public_url).hostname == urlsplit(redirect).hostname:
        issues.append("MCP 域名和飞书授权回调域名不能相同。")
    if values.get("FEISHU_ENABLED", "false").lower() != "true":
        issues.append("需要启用 FEISHU_ENABLED=true。")
    if values.get("MCP_HOST", "127.0.0.1") != "127.0.0.1":
        issues.append("MCP 只允许绑定 127.0.0.1。")
    oauth_mode = values.get("FEISHU_USER_OAUTH_MODE", "pkce_s256").strip().lower()
    if oauth_mode not in ("pkce_s256", "confidential_no_pkce"):
        issues.append("飞书 OAuth 模式无效：请使用 PKCE S256 或机密客户端（无 PKCE）。")
    for flag in ("FEISHU_ADVANCED_API_ENABLED", "FEISHU_ADVANCED_TENANT_ENABLED"):
        if values.get(flag, "false").lower() not in ("true", "false"):
            issues.append(f"{flag} 必须是 true/false。")
    if (values.get("FEISHU_ADVANCED_TENANT_ENABLED", "false").lower() == "true"
            and values.get("FEISHU_ADVANCED_API_ENABLED", "false").lower() != "true"):
        issues.append("启用应用身份扩展 API 前，必须先启用扩展 API。")
    user_scopes = values.get("FEISHU_USER_SCOPES", DEFAULTS["FEISHU_USER_SCOPES"]).split()
    if not user_scopes or len(user_scopes) != len(set(user_scopes)) or any(
        not re.fullmatch(r"[A-Za-z0-9:._-]+", scope) for scope in user_scopes
    ):
        issues.append("飞书用户 Scope 列表不能为空、重复或包含无效字符。")
    if "offline_access" not in user_scopes:
        issues.append("用户 OAuth Scope 应包含 offline_access 以支持自动刷新。")
    event_setting = values.get("FEISHU_EVENT_RECEIVER_ENABLED", "false").lower()
    if event_setting not in ("true", "false"):
        issues.append("飞书事件回调开关只能设为 true/false。")
    if event_setting == "true" and (
        not values.get("FEISHU_EVENT_ENCRYPT_KEY", "").strip()
        or not values.get("FEISHU_EVENT_VERIFICATION_TOKEN", "").strip()
    ):
        issues.append("开启飞书事件回调必须配置 Encrypt Key 和 Verification Token。")
    callback_setting = values.get("FEISHU_CALLBACK_TUNNEL_ALWAYS_ON", "false").lower()
    if callback_setting not in ("true", "false"):
        issues.append("飞书回调隧道开关只能设为 true 或 false。")
    callback_active = callback_setting == "true"
    if callback_active and not redirect:
        issues.append("要常驻启动飞书回调隧道，必须先配置飞书 OAuth 回调地址。")
    for key, caption in (
        ("NGROK_MCP_CONFIG", "MCP ngrok 配置文件"),
        ("NGROK_FEISHU_CONFIG", "飞书回调 ngrok 配置文件"),
    ):
        config = values.get(key, "").strip()
        if config:
            conf_path = Path(os.path.expandvars(config)).expanduser()
            if not conf_path.is_file():
                issues.append(f"{caption}不存在：请在配置窗口重新选择文件。")
    if callback_active and not values.get("NGROK_FEISHU_CONFIG", "").strip():
        issues.append("常驻启动飞书回调隧道需要填写其 ngrok 配置文件。")
    if require_ngrok and not values.get("NGROK_MCP_CONFIG", "").strip():
        issues.append("请指定 MCP 域名所属账号的 ngrok 配置文件，避免错误使用默认账号。")
    if require_ngrok:
        ngrok = values.get("NGROK_EXECUTABLE", "").strip()
        if ngrok:
            if not Path(os.path.expandvars(ngrok)).expanduser().is_file():
                issues.append("未找到指定路径的 ngrok.exe。")
        elif not shutil.which("ngrok"):
            issues.append("未检测到 ngrok，请安装 ngrok 或选择 ngrok.exe 文件。")
    return issues


def update_env(values: dict[str, str], *, root: Path = ROOT) -> Path:
    """Preserve unrelated keys/comments. Reject duplicate keys and malformed input."""
    allowed = {f[0] for f in FIELDS} | {
        "FEISHU_CALLBACK_TUNNEL_ALWAYS_ON",
        "FEISHU_ADVANCED_API_ENABLED", "FEISHU_ADVANCED_TENANT_ENABLED",
        "FEISHU_EVENT_RECEIVER_ENABLED",
    }
    if not set(values).issubset(allowed):
        raise ValueError("Unsupported configuration field.")
    for key, val in values.items():
        if not isinstance(val, str) or "\r" in val or "\n" in val:
            raise ValueError("Configuration values must be single-line strings.")
        if val and "\0" in val:
            raise ValueError("Configuration cannot contain NUL.")
    previous = read_values(root)
    desired = {**previous, **values}
    for k, default in DEFAULTS.items():
        desired[k] = values.get(k, previous.get(k, default)) or default
    # Explicit user action to save the setup enables the configured MCP.
    desired["FEISHU_ENABLED"] = "true"
    problems = config_issues(desired, require_ngrok=False)
    if problems:
        raise ValueError("\n".join(problems))

    path = env_path(root)
    original = path.read_text(encoding="utf-8-sig") if path.exists() else (
        "# Feishu MCP user-local configuration; do not publish this file.\n"
    )
    updates = {**values, **{k: desired[k] for k in DEFAULTS}}
    lines = original.splitlines(keepends=True)
    seen: set[str] = set()
    updated_lines = []
    for line in lines:
        match = re.match(r"^\s*([A-Z][A-Z0-9_]*)\s*=", line)
        if match and match.group(1) in updates:
            key = match.group(1)
            if key in seen:
                raise ValueError(f"Duplicate configuration key: {key}")
            seen.add(key)
            updated_lines.append(f"{key}={_quote(updates[key])}\n")
        else:
            updated_lines.append(line)
    for key, val in updates.items():
        if key not in seen:
            if updated_lines and not updated_lines[-1].endswith("\n"):
                updated_lines.append("\n")
            updated_lines.append(f"{key}={_quote(val)}\n")
    root.mkdir(parents=True, exist_ok=True)
    temp = root / ".env.tmp"
    with temp.open("x", encoding="utf-8") as output:
        output.writelines(updated_lines)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    if os.name != "nt":
        os.chmod(path, 0o600)
    # Reload explicit values into the current GUI process.
    load_dotenv(path, override=True)
    return path


def _quote(value: str) -> str:
    """Use dotenv-compatible quoted strings, never executable shell syntax."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def import_existing(source: Path, *, root: Path = ROOT) -> str:
    """Opt-in migration of existing project config + encrypted credentials.

    Never replace existing target config or grants. Windows vault key still
    needs the same OS account; no credential material is decrypted here.
    """
    source = source.resolve()
    if source.is_dir():
        source = source / ".env"
    if not source.is_file() or source.name != ".env":
        raise ValueError("请选择原项目中的 .env 文件。")
    if source.resolve() == env_path(root).resolve():
        return "当前已使用这份配置，无需导入。"
    if env_path(root).exists():
        raise FileExistsError("当前应用已有 .env；不会覆盖或合并，请手动修改。")
    values = read_values(source.parent)
    if not values.get("FEISHU_APP_ID") or not values.get("MCP_PUBLIC_URL"):
        raise ValueError("原 .env 缺少飞书应用 ID 或 MCP 公网地址。")
    root.mkdir(parents=True, exist_ok=True)
    source_secrets = source.parent / ".secrets"
    target_secrets = root / ".secrets"
    # Check all destinations before copying a single file, so existing OAuth
    # files cannot be overwritten by accident.
    secure_files = []
    if source_secrets.is_dir():
        secure_files = [
            p for p in source_secrets.iterdir()
            if p.is_file() and not p.is_symlink()
            and (p.name == "mcp_oauth.sqlite3"
                 or (p.name.startswith("user-oauth_") and p.name.endswith(".enc")))
        ]
    if any((target_secrets / p.name).exists() for p in secure_files):
        raise FileExistsError("目标目录已有 OAuth 文件，拒绝覆盖。")
    if secure_files:
        target_secrets.mkdir(parents=True, exist_ok=True)
        for item in secure_files:
            shutil.copy2(item, target_secrets / item.name)
    shutil.copy2(source, env_path(root))
    load_dotenv(env_path(root), override=True)
    return "已导入配置与加密授权文件。请先停止旧版后台服务，再启动安装版。"


def open_config_wizard(parent, *, on_saved=lambda: None) -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    from scripts.gui_scrolling import ScrollablePane, window_height_for_content

    current = read_values()
    win = tk.Toplevel(parent)
    win.title("飞书 MCP · 配置 .env")
    win.geometry("760x680")
    win.minsize(560, 420)
    win.configure(bg="#f7fafc")
    win.transient(parent)
    win.grab_set()

    tk.Label(win, text="配置飞书 MCP", bg="#f7fafc", fg="#1e293b",
             font=("Microsoft YaHei UI", 17, "bold")).pack(
                 anchor="w", padx=24, pady=(16, 3))
    tk.Label(
        win, text="选择对应账号的两份 ngrok 配置文件；敏感信息只保存在本机。",
        bg="#f7fafc", fg="#475569", font=("Microsoft YaHei UI", 10),
        wraplength=680, anchor="w", justify="left",
    ).pack(fill="x", padx=24, pady=(0, 8))

    # Keep Save/Cancel accessible at every window size. Scroll only the fields.
    footer = tk.Frame(win, bg="#f7fafc")
    footer.pack(side="bottom", fill="x", padx=22, pady=(9, 14))
    scroll = ScrollablePane(win, background="#f7fafc")
    scroll.pack(side="top", fill="both", expand=True, padx=(17, 6))
    body = tk.Frame(scroll.content, bg="#f7fafc", padx=6, pady=5)
    body.pack(fill="both", expand=True)

    entries = {}
    browse_keys = {"NGROK_EXECUTABLE", "NGROK_MCP_CONFIG", "NGROK_FEISHU_CONFIG"}
    for i, (key, title, secret) in enumerate(FIELDS):
        tk.Label(body, text=title, bg="#f7fafc", anchor="w",
                 font=("Microsoft YaHei UI", 10)).grid(
                     row=i * 2, column=0, sticky="w", pady=(7, 0))
        if key == "FEISHU_USER_OAUTH_MODE":
            entry = ttk.Combobox(
                body, values=("pkce_s256", "confidential_no_pkce"),
                state="readonly", font=("Microsoft YaHei UI", 10),
            )
            entry.grid(row=i * 2 + 1, column=0, sticky="ew", pady=(1, 5), ipady=5)
            entry.set(current.get(key, DEFAULTS[key]) or DEFAULTS[key])
        else:
            entry = tk.Entry(body, font=("Microsoft YaHei UI", 10),
                             show="*" if secret else "", relief="solid", bd=1)
            entry.grid(row=i * 2 + 1, column=0, sticky="ew", pady=(1, 5), ipady=5)
            entry.insert(0, current.get(key, DEFAULTS.get(key, "")))
        entries[key] = entry
        if key == "FEISHU_USER_SCOPES":
            def fill_user_scopes(target=entry):
                if messagebox.askyesno(
                    "使用完整云文档用户权限",
                    "将填写所列全部用户身份云文档 Scope（包含共享、删除和权限管理）。\n"
                    "确认这些权限都已在飞书开放平台发布，并且只在你自己的"
                    "可信 MCP 服务器上开启。保存后需重新授权飞书。\n\n继续吗？",
                    parent=win,
                ):
                    target.delete(0, "end")
                    target.insert(0, full_document_user_scopes())
            tk.Button(
                body, text="填入完整权限", command=fill_user_scopes,
                font=("Microsoft YaHei UI", 9),
            ).grid(row=i * 2 + 1, column=1, padx=7, sticky="ew")
        if key in browse_keys:
            kinds = (("ngrok.exe", "ngrok.exe"), ("所有文件", "*.*")) if key == "NGROK_EXECUTABLE" else (
                ("ngrok 配置", "*.yml *.yaml"), ("所有文件", "*.*")
            )
            tk.Button(
                body, text="浏览…",
                command=lambda e=entry, formats=kinds: _pick_file(e, filedialog, formats),
                font=("Microsoft YaHei UI", 9),
            ).grid(row=i * 2 + 1, column=1, padx=7, sticky="ew")
    body.grid_columnconfigure(0, weight=1)
    tk.Label(
        body, text="默认 PKCE S256（推荐）。若飞书明确返回 20049，"
             "且使用带 App Secret 的机密客户端，可手动选择 confidential_no_pkce。"
             "保存后必须发起一轮全新的授权；程序不会自动降级或重试旧授权码。",
        bg="#f7fafc", fg="#475569", font=("Microsoft YaHei UI", 9),
        wraplength=620, justify="left",
    ).grid(row=len(FIELDS) * 2, column=0, columnspan=2, sticky="w", pady=(9, 5))

    callback_var = tk.BooleanVar(
        value=current.get("FEISHU_CALLBACK_TUNNEL_ALWAYS_ON", "false").lower() == "true"
    )
    tk.Checkbutton(
        body, text="需要时：让飞书 OAuth 回调隧道与 MCP 一起常驻启动",
        variable=callback_var, bg="#f7fafc", fg="#1e293b",
        activebackground="#f7fafc", font=("Microsoft YaHei UI", 10),
        selectcolor="#f7fafc", anchor="w",
    ).grid(row=len(FIELDS) * 2 + 1, column=0, columnspan=2, sticky="w", pady=(12, 5))
    advanced_var = tk.BooleanVar(
        value=current.get("FEISHU_ADVANCED_API_ENABLED", "false").lower() == "true"
    )
    tenant_var = tk.BooleanVar(
        value=current.get("FEISHU_ADVANCED_TENANT_ENABLED", "false").lower() == "true"
    )
    tk.Checkbutton(
        body, text="允许 GPT 使用扩展云文档 API（可访问已获授权的云文档资源）",
        variable=advanced_var, bg="#f7fafc", fg="#1e293b",
        activebackground="#f7fafc", font=("Microsoft YaHei UI", 10),
        selectcolor="#f7fafc", anchor="w",
    ).grid(row=len(FIELDS) * 2 + 2, column=0, columnspan=2, sticky="w", pady=(4, 4))
    tk.Checkbutton(
        body, text="高级选项：允许应用身份 tenant Token 访问扩展 API（范围可能更广）",
        variable=tenant_var, bg="#f7fafc", fg="#1e293b",
        activebackground="#f7fafc", font=("Microsoft YaHei UI", 10),
        selectcolor="#f7fafc", anchor="w",
    ).grid(row=len(FIELDS) * 2 + 3, column=0, columnspan=2, sticky="w", pady=(4, 4))
    tk.Label(
        body, text="扩展 API 默认关闭。开启后 GPT 可按已获授权的"
             "用户或应用身份 API 权限访问更广的云文档资源；"
             "所有非 GET 请求必须在对话中单独预览并确认。"
             "请勿在不可信的多人环境中开启。",
        bg="#f7fafc", fg="#945428", font=("Microsoft YaHei UI", 9),
        wraplength=620, justify="left",
    ).grid(row=len(FIELDS) * 2 + 4, column=0, columnspan=2, sticky="w", pady=(4, 9))
    events_var = tk.BooleanVar(
        value=current.get("FEISHU_EVENT_RECEIVER_ENABLED", "false").lower() == "true"
    )
    tk.Checkbutton(
        body, text="启用飞书云文档事件回调（需要在飞书开放平台登记公网地址）",
        variable=events_var, bg="#f7fafc", fg="#1e293b",
        activebackground="#f7fafc", font=("Microsoft YaHei UI", 10),
        selectcolor="#f7fafc", anchor="w",
    ).grid(row=len(FIELDS) * 2 + 5, column=0, columnspan=2, sticky="w", pady=(5, 4))
    tk.Label(
        body, text="回调地址为 MCP 公网域名下的 /feishu/events，"
             "不是飞书 OAuth 回调地址。必须在飞书后台配置 Encrypt Key。"
             "事件只保存在本次运行的内存中，不会自动触发写操作。",
        bg="#f7fafc", fg="#475569", font=("Microsoft YaHei UI", 9),
        wraplength=620, justify="left",
    ).grid(row=len(FIELDS) * 2 + 6, column=0, columnspan=2, sticky="w", pady=(2, 8))
    tk.Label(
        body, bg="#f7fafc", fg="#475569", justify="left",
        text="两份配置文件可以对应不同的 ngrok 账号。"
             "MCP 配置必须填写；飞书回调隧道无需日常常驻，可按需启用。",
        font=("Microsoft YaHei UI", 9), wraplength=620,
    ).grid(row=len(FIELDS) * 2 + 7, column=0, columnspan=2, sticky="w", pady=(3, 14))

    def save():
        data = {k: entry.get().strip() for k, entry in entries.items()}
        data["FEISHU_CALLBACK_TUNNEL_ALWAYS_ON"] = (
            "true" if callback_var.get() else "false"
        )
        data["FEISHU_ADVANCED_API_ENABLED"] = (
            "true" if advanced_var.get() else "false"
        )
        data["FEISHU_ADVANCED_TENANT_ENABLED"] = (
            "true" if tenant_var.get() else "false"
        )
        data["FEISHU_EVENT_RECEIVER_ENABLED"] = (
            "true" if events_var.get() else "false"
        )
        try:
            problems = config_issues({**read_values(), **data, "FEISHU_ENABLED": "true"})
            if problems:
                messagebox.showerror("配置尚未就绪", "\n".join(problems), parent=win)
                return
            if (data["FEISHU_USER_OAUTH_MODE"] == "confidential_no_pkce"
                    and current.get("FEISHU_USER_OAUTH_MODE", "pkce_s256") != "confidential_no_pkce"):
                if not messagebox.askyesno(
                    "确认飞书 OAuth 模式",
                    "已选择机密客户端授权模式（无 PKCE）。只有在你使用"
                    "带 App Secret 的飞书机密客户端，并明确确认此模式时才应使用。\n\n"
                    "保存后请重新点击「重新授权飞书」，生成新的授权码。"
                    "不会重试或复用之前失败的授权码。\n\n确定保存吗？",
                    parent=win,
                ):
                    return
            update_env(data)
            messagebox.showinfo(
                "配置完成",
                "配置已保存在本机。若修改用户 OAuth Scope，请点击「重新授权飞书」"
                "使新增权限生效；MCP 工具变更需重启服务并刷新 ChatGPT 插件。",
                parent=win,
            )
            win.destroy()
            on_saved()
        except (OSError, ValueError) as exc:
            messagebox.showerror("配置未保存", str(exc), parent=win)

    def import_old():
        picked = filedialog.askdirectory(
            parent=win, title="选择原项目文件夹（包含 .env 和 .secrets）",
            mustexist=True,
        )
        if not picked:
            return
        if not messagebox.askyesno(
            "导入旧版授权",
            "请先关闭旧版 MCP/ngrok 进程。\n"
            "将导入旧项目 .env 和加密授权文件，不解密、不上传、不覆盖已有配置。\n\n"
            "确认要导入吗？", parent=win
        ):
            return
        try:
            result = import_existing(Path(picked))
            messagebox.showinfo("配置导入", result, parent=win)
            win.destroy()
            on_saved()
        except (OSError, ValueError) as exc:
            messagebox.showerror("导入失败", str(exc), parent=win)

    tk.Button(
        footer, text="导入原项目配置", command=import_old,
        font=("Microsoft YaHei UI", 10), padx=10, pady=7,
    ).pack(side="left")
    tk.Button(
        footer, text="保存配置", command=save, bg="#1455a4", fg="white",
        font=("Microsoft YaHei UI", 10, "bold"), padx=18, pady=7,
    ).pack(side="right")
    tk.Button(
        footer, text="取消", command=win.destroy,
        font=("Microsoft YaHei UI", 10), padx=14, pady=7,
    ).pack(side="right", padx=(0, 10))
    win.update_idletasks()
    desired = body.winfo_reqheight() + footer.winfo_reqheight() + 120
    win.geometry(
        f"{min(820, max(580, win.winfo_screenwidth() - 80))}x"
        f"{window_height_for_content(desired, win.winfo_screenheight())}"
    )


def _pick_file(entry, filedialog, filetypes):
    picked = filedialog.askopenfilename(
        title="选择 ngrok 可执行文件或配置文件", filetypes=filetypes
    )
    if picked:
        entry.delete(0, "end")
        entry.insert(0, picked)
