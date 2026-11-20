"""Explicitly recover registered ChatGPT OAuth clients from an older source install.

Unlike the first-run .env migration, this works after a user has already
configured the EXE. It does NOT replace .env, ngrok settings, Feishu OAuth,
or any nonempty target OAuth store. It requires the same public MCP URL and
the original Windows Credential Manager account to decrypt the old database.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mcp.server.auth.provider import AccessToken, RefreshToken
from mcp.shared.auth import OAuthClientInformationFull

from bridge.deployment_config import is_port_in_use
from bridge.mcp_oauth_state import PersistentOAuthStore
from bridge.runtime_paths import ROOT
from scripts.app_setup import read_values


@dataclass(frozen=True)
class RecoveryPreview:
    client_count: int
    active_refresh_count: int
    has_target_registrations: bool


def _locate(old_env: Path, root: Path) -> tuple[str, Path, Path]:
    path = old_env.expanduser().resolve()
    if path.is_dir():
        path = path / ".env"
    if not path.is_file() or path.name != ".env":
        raise ValueError("请选择旧版 Python 项目根目录中的 .env 文件。")
    current = root / ".env"
    if not current.is_file():
        raise ValueError("新版尚未配置 .env，请先完成首次配置。")
    current_url = read_values(root).get("MCP_PUBLIC_URL", "").strip()
    previous_url = read_values(path.parent).get("MCP_PUBLIC_URL", "").strip()
    if not current_url or previous_url != current_url:
        raise ValueError(
            "旧版与新版 MCP_PUBLIC_URL 不一致。"
            "为保护 OAuth 客户端及加密密钥，拒绝跨域名恢复；请核对原有固定域名。"
        )
    source = path.parent / ".secrets" / "mcp_oauth.sqlite3"
    target = root / ".secrets" / "mcp_oauth.sqlite3"
    if source.resolve() == target.resolve():
        raise ValueError("选中的已经是新版配置目录，无需恢复。")
    if not source.is_file() or source.is_symlink():
        raise ValueError("旧项目中没有找到有效的 .secrets/mcp_oauth.sqlite3。")
    return current_url, source, target


def _read_source(old_env: Path, root: Path) -> tuple[str, Path, dict]:
    url, source, target = _locate(old_env, root)
    # The store refuses to decrypt an old DB without the matching Windows
    # vault key, and never reinitializes it with a replacement key.
    record = PersistentOAuthStore(url, path=source).load()
    if not record["clients"]:
        raise ValueError("旧项目授权数据库也没有 ChatGPT 客户端注册记录。")
    return url, target, record


def preview_old_oauth(old_env: Path, *, root: Path = ROOT) -> RecoveryPreview:
    import time

    url, target, old = _read_source(old_env, root)
    has_target = False
    if target.is_file():
        current = PersistentOAuthStore(url, path=target).load()
        has_target = any(current[k] for k in ("clients", "access", "refresh"))
    now = int(time.time())
    refresh = sum(
        1 for entry in old["refresh"].values()
        if entry.get("expires_at") is None or entry["expires_at"] > now
    )
    return RecoveryPreview(len(old["clients"]), refresh, has_target)


def restore_old_oauth(old_env: Path, *, root: Path = ROOT) -> RecoveryPreview:
    """Write once, only if no local server is running and target is empty.

    Never generate clients, forge user grants, delete databases or replace
    populated records. Live MCP must be restarted to load restored clients.
    """
    from scripts.manage_service import owned_supervisors

    settings = read_values(root)
    try:
        port = int(settings.get("MCP_PORT", "8000") or "8000")
    except ValueError as exc:
        raise ValueError("当前 MCP_PORT 配置有误。") from exc
    if not (1024 <= port <= 65535):
        raise ValueError("当前 MCP_PORT 超出有效范围。")
    if owned_supervisors(root=root) or is_port_in_use(port):
        raise ValueError(
            "当前 MCP 后台或本地端口仍在运行。"
            "请先在管理窗口点击「停止」，再恢复旧授权。"
        )

    url, target, old = _read_source(old_env, root)
    # Validate the entire recovered snapshot before writing anything.
    clients = {
        k: OAuthClientInformationFull.model_validate(v)
        for k, v in old["clients"].items()
    }
    access = {
        k: AccessToken.model_validate(v)
        for k, v in old["access"].items()
    }
    refresh = {
        k: RefreshToken.model_validate(v)
        for k, v in old["refresh"].items()
    }
    target_store = PersistentOAuthStore(url, path=target)
    current = target_store.load()
    if any(current[k] for k in ("clients", "access", "refresh")):
        raise ValueError(
            "新版已有 OAuth 客户端或令牌，拒绝覆盖。"
            "请先核对两套服务，避免覆盖正常授权。"
        )

    # Port check repeated immediately before the write. A GUI won't import
    # over any running or independently launched MCP server.
    if owned_supervisors(root=root) or is_port_in_use(port):
        raise ValueError("恢复过程中检测到后台启动；未覆盖当前 OAuth 数据库。")
    target_store.save(clients=clients, access=access, refresh=refresh)
    return RecoveryPreview(
        client_count=len(clients),
        active_refresh_count=sum(
            1 for item in refresh.values()
            if item.expires_at is None or item.expires_at > __import__("time").time()
        ),
        has_target_registrations=False,
    )
