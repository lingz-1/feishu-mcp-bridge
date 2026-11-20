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

FIELDS = (
    ("FEISHU_APP_ID", "飞书应用 ID", False),
    ("FEISHU_APP_SECRET", "飞书应用 Secret", True),
    ("FEISHU_ALLOWED_SPACE_IDS", "允许访问的知识空间 ID（逗号分隔）", False),
    ("MCP_PUBLIC_URL", "固定 MCP 公网地址（https://域名/mcp）", False),
    ("FEISHU_OAUTH_REDIRECT_URI", "飞书 OAuth 回调地址（可选）", False),
    ("NGROK_EXECUTABLE", "ngrok.exe 路径（已加 PATH 可留空）", False),
)

DEFAULTS = {
    "FEISHU_USER_SCOPES": "docx:document wiki:wiki offline_access",
    "FEISHU_MCP_WRITE_ENABLED": "true",
    "FEISHU_ENABLED": "true",
    "MCP_HOST": "127.0.0.1",
    "MCP_PORT": "8000",
    "FEISHU_OAUTH_CALLBACK_PORT": "8765",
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
    allowed = {f[0] for f in FIELDS}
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
        desired[k] = previous.get(k, default) or default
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
    from tkinter import filedialog, messagebox

    current = read_values()
    win = tk.Toplevel(parent)
    win.title("飞书 MCP · 首次配置")
    win.geometry("740x640")
    win.minsize(680, 580)
    win.configure(bg="#f7fafc")
    win.transient(parent)
    win.grab_set()

    tk.Label(win, text="配置飞书 MCP", bg="#f7fafc", fg="#1e293b",
             font=("Microsoft YaHei UI", 18, "bold")).pack(anchor="w", padx=24, pady=(20, 6))
    tk.Label(win, text="配置仅保存在本机 .env，不会上传。已有配置不会被模板覆盖。",
             bg="#f7fafc", fg="#475569", font=("Microsoft YaHei UI", 10)
             ).pack(anchor="w", padx=24, pady=(0, 18))

    body = tk.Frame(win, bg="#f7fafc")
    body.pack(fill="x", padx=24)
    entries = {}
    for i, (key, title, secret) in enumerate(FIELDS):
        tk.Label(body, text=title, bg="#f7fafc", anchor="w",
                 font=("Microsoft YaHei UI", 10)).grid(row=i * 2, column=0, sticky="w", pady=(5, 0))
        entry = tk.Entry(body, font=("Microsoft YaHei UI", 10),
                         show="*" if secret else "", relief="solid", bd=1)
        entry.grid(row=i * 2 + 1, column=0, sticky="ew", pady=(1, 8), ipady=5)
        entry.insert(0, current.get(key, ""))
        entries[key] = entry
        if key == "NGROK_EXECUTABLE":
            tk.Button(body, text="浏览…", command=lambda e=entry: _pick_ngrok(e, filedialog),
                      font=("Microsoft YaHei UI", 9)).grid(row=i * 2 + 1, column=1, padx=8)
    body.grid_columnconfigure(0, weight=1)

    tk.Label(win, text="还需要在飞书开放平台授予读写权限；ngrok 账号需配置固定域名。",
             bg="#f7fafc", fg="#475569", font=("Microsoft YaHei UI", 9)
             ).pack(anchor="w", padx=24, pady=(8, 10))

    footer = tk.Frame(win, bg="#f7fafc")
    footer.pack(fill="x", side="bottom", padx=24, pady=22)

    def save():
        data = {k: e.get().strip() for k, e in entries.items()}
        try:
            update_env(data)
            problems = config_issues(read_values())
            if problems:
                messagebox.showwarning(
                    "已保存，但尚未就绪", "\n".join(problems), parent=win
                )
            else:
                messagebox.showinfo("配置完成", "已保存到当前用户目录，可以启动服务。", parent=win)
            win.destroy()
            on_saved()
        except (OSError, ValueError) as exc:
            messagebox.showerror("配置未保存", str(exc), parent=win)

    def import_old():
        picked = filedialog.askopenfilename(
            parent=win, title="选择原项目中的 .env",
            filetypes=[("环境配置", ".env"), ("所有文件", "*.*")]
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

    tk.Button(footer, text="导入原项目配置", command=import_old,
              font=("Microsoft YaHei UI", 10), padx=10, pady=8
              ).pack(side="left")
    tk.Button(footer, text="保存配置", command=save,
              bg="#1455a4", fg="white", font=("Microsoft YaHei UI", 10, "bold"),
              padx=18, pady=8).pack(side="right")
    tk.Button(footer, text="取消", command=win.destroy,
              font=("Microsoft YaHei UI", 10), padx=14, pady=8
              ).pack(side="right", padx=(0, 12))


def _pick_ngrok(entry, filedialog):
    picked = filedialog.askopenfilename(
        title="选择 ngrok.exe", filetypes=[("ngrok.exe", "ngrok.exe"), ("所有文件", "*.*")]
    )
    if picked:
        entry.delete(0, "end")
        entry.insert(0, picked)
