"""Safe, user-selected migration of Feishu USER OAuth into an installed EXE.

Source paths are always relative to a user-selected *old project directory*;
destination is ROOT (LOCALAPPDATA for packaged builds). No machine-specific
absolute paths, plaintext tokens, vault-key exports, or automatic overwrites.
The original Windows login must have access to its existing credential key.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

from bridge.deployment_config import is_port_in_use
from bridge.runtime_paths import ROOT
from bridge.user_oauth import CredentialStore
from scripts.app_setup import read_values


@dataclass(frozen=True)
class FeishuRecoveryPreview:
    found: bool
    target_exists: bool
    has_refresh: bool


def _source_env(selected: Path) -> Path:
    folder = selected.expanduser().resolve()
    if folder.is_file():
        if folder.name != ".env":
            raise ValueError("请选择旧项目目录，或旧项目根目录中的 .env。")
        folder = folder.parent
    env = folder / ".env"
    if not env.is_file() or env.is_symlink():
        raise ValueError("选择的旧项目目录中没有 .env 配置文件。")
    return env


def _paths(selected: Path, root: Path) -> tuple[str, Path, Path, Path]:
    env = _source_env(selected)
    target_env = root / ".env"
    if not target_env.is_file():
        raise ValueError("请先配置新版 .env，再恢复飞书用户授权。")
    if env.resolve() == target_env.resolve():
        raise ValueError("已经选择新版目录，无需迁移。")
    old = read_values(env.parent)
    current = read_values(root)
    old_app = old.get("FEISHU_APP_ID", "").strip()
    new_app = current.get("FEISHU_APP_ID", "").strip()
    if not old_app or old_app != new_app:
        raise ValueError(
            "新旧 FEISHU_APP_ID 不一致；不能把一个飞书应用的授权恢复到另一个应用。"
        )
    name = "user-oauth_" + hashlib.sha256(old_app.encode()).hexdigest()[:24] + ".enc"
    source = env.parent / ".secrets" / name
    target = root / ".secrets" / name
    if not source.is_file() or source.is_symlink():
        raise ValueError(
            "旧项目中找不到与 FEISHU_APP_ID 匹配的加密飞书授权文件。"
            "请确认选择的是实际曾登录的项目目录。"
        )
    return old_app, source, target, env.parent


def _decrypt_record(app_id: str, path: Path) -> bool:
    # Uses an existing OS vault key; create=False prevents fabricating an
    # unrelated encryption key. Never expose or persist plaintext anywhere.
    from cryptography.fernet import InvalidToken
    store = CredentialStore(app_id)
    try:
        decrypted = store._fernet(create=False).decrypt(path.read_bytes())
        value = json.loads(decrypted)
        if (
            not isinstance(value, dict) or value.get("v") != 1
            or not isinstance(value.get("access_token"), str)
            or not value["access_token"]
            or not isinstance(value.get("expires_at"), (int, float))
        ):
            raise ValueError("invalid token structure")
        return bool(value.get("refresh_token"))
    except (InvalidToken, ValueError, TypeError, UnicodeDecodeError) as exc:
        raise ValueError(
            "无法使用当前 Windows 用户的原凭据解密飞书授权文件。"
            "不同 Windows 用户或电脑需要重新进行飞书登录。"
        ) from exc


def preview_old_feishu_user(selected: Path, *, root: Path = ROOT) -> FeishuRecoveryPreview:
    app_id, source, target, _ = _paths(selected, root)
    has_refresh = _decrypt_record(app_id, source)
    return FeishuRecoveryPreview(
        found=True, target_exists=target.exists(), has_refresh=has_refresh
    )


def _assert_stopped(*, root: Path, source_root: Path) -> None:
    from scripts.manage_service import owned_supervisors

    for folder in {root.resolve(), source_root.resolve()}:
        if owned_supervisors(root=folder):
            raise ValueError("请先停止新旧两个项目的 MCP 后台服务，再恢复授权。")
        values = read_values(folder)
        try:
            port = int(values.get("MCP_PORT", "8000") or "8000")
        except ValueError as exc:
            raise ValueError("MCP_PORT 配置不正确。") from exc
        if not (1024 <= port <= 65535):
            raise ValueError("MCP_PORT 超出有效范围。")
        if is_port_in_use(port):
            raise ValueError(
                "MCP 端口仍被占用。请先安全停止新旧 MCP 服务，再恢复授权。"
            )


def restore_old_feishu_user(selected: Path, *, root: Path = ROOT) -> FeishuRecoveryPreview:
    app_id, source, target, old_root = _paths(selected, root)
    _assert_stopped(root=root, source_root=old_root)
    if target.exists() or target.is_symlink():
        raise FileExistsError(
            "新版已有飞书用户授权文件，拒绝覆盖。请先检查现有授权是否有效。"
        )
    has_refresh = _decrypt_record(app_id, source)

    # Atomic exclusive create prevents replacing a grant created in another
    # process after the initial existence check.
    _assert_stopped(root=root, source_root=old_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(str(target), flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(source.read_bytes())
            output.flush()
            os.fsync(output.fileno())
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return FeishuRecoveryPreview(found=True, target_exists=False, has_refresh=has_refresh)
