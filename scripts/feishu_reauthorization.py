"""One-click Feishu USER OAuth reauthorization for installed Windows GUI.

Reuses the original protected PKCE callback and UserTokenManager. A temporary
loopback callback server is exposed only through the configured Feishu ngrok
domain. The authorization URL/code, verifier, and tokens are NEVER written to
logs, status files, or GUI labels.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass
from http.server import HTTPServer
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv

from bridge.deployment_config import DeploymentConfig, load_deployment_config
from bridge.runtime_paths import ROOT
from bridge.user_oauth import (
    CredentialStore, OAuthConfig, OneTimeState, UserTokenManager,
    authorization_url,
)
from scripts.oauth_login import Callback, Handler


@dataclass(frozen=True)
class FeishuLoginResult:
    success: bool
    cancelled: bool = False
    has_refresh: bool = False
    message: str = ""


def describe_user_authorization(*, root: Path = ROOT, now: float | None = None) -> str:
    """Read encrypted local expiry metadata only. Never refresh on GUI polling."""
    from scripts.app_setup import read_values
    app_id = read_values(root).get("FEISHU_APP_ID", "").strip()
    if not app_id:
        return "飞书用户授权：尚未配置应用 ID。"
    try:
        record = CredentialStore(app_id).load()
    except Exception:
        return "飞书用户授权：本机密钥或加密授权文件无法读取，请检查授权。"
    if record is None:
        return "飞书用户授权：尚未登录；点击「重新授权飞书」。"
    current = time.time() if now is None else now
    if not record.refresh_token:
        if record.expires_at > current + 120:
            return "飞书用户授权：Access Token 仍有效，但无刷新授权；到期后需重新登录。"
        return "飞书用户授权：Access Token 已到期且无刷新授权，请重新登录。"
    if record.refresh_expires_at is not None and record.refresh_expires_at <= current + 120:
        return "飞书用户授权：Refresh Token 已到期，请点击「重新授权飞书」。"
    if record.expires_at > current + 120:
        return "飞书用户授权：Access Token 有效；下次需要时会自动刷新。"
    return "飞书用户授权：Access Token 已到期或临近到期，下次读取时将尝试自动刷新。"


def callback_tunnel_command(config: DeploymentConfig) -> list[str]:
    if not config.callback_url or not config.callback_domain:
        raise ValueError("请先在配置 .env 中填写飞书 OAuth 回调 HTTPS 地址。")
    if config.callback_ngrok_config is None:
        raise ValueError("请先在配置 .env 中选择飞书回调域名所属账号的 ngrok YAML 配置文件。")
    return [
        config.ngrok_bin, "http", str(config.callback_port),
        "--url=" + config.callback_domain,
        "--config=" + str(config.callback_ngrok_config),
    ]


def _managed_callback_tunnel_ready(*, root: Path = ROOT) -> bool:
    """Never presume an arbitrary ngrok process is managed by this app."""
    from scripts.manage_service import owned_supervisors
    if not owned_supervisors(root=root):
        return False
    try:
        info = json.loads((root / ".secrets" / "service_status.json").read_text(encoding="utf-8"))
        return (
            info.get("state") == "running"
            and 0 <= time.time() - float(info.get("at", 0)) <= 20
        )
    except (OSError, ValueError, TypeError):
        return False


def _tunnel_reaches_callback(config: DeploymentConfig) -> bool:
    """Unauthenticated probe must arrive at our loopback callback listener.

    A request *without* OAuth state returns the exact expected 400 response.
    No PKCE verifier, authorization code, client secret or token is sent.
    """
    request = urllib.request.Request(
        config.callback_url,
        headers={"Accept": "text/plain", "ngrok-skip-browser-warning": "1"},
    )
    try:
        urllib.request.urlopen(request, timeout=2).close()
        return False
    except urllib.error.HTTPError as exc:
        try:
            content = exc.read(96)
            return exc.code == 400 and content == b"Invalid OAuth state"
        finally:
            exc.close()
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def _terminate_owned_tunnel(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=4)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)
    except OSError:
        pass


def explain_feishu_oauth_error(reason: str, *, mode: str) -> str:
    """Provide safe, actionable errors; never display a code, verifier or token."""
    if "code=20049" in reason:
        if mode == "pkce_s256":
            return (
                "飞书错误 20049：PKCE 校验失败。授权码与 code_verifier 未通过匹配。"
                "请打开「配置 .env」核对飞书 OAuth 授权模式（默认 pkce_s256）。"
                "对于带 App Secret 的飞书机密客户端，确认应用授权配置后，"
                "可明确选择 confidential_no_pkce 再发起一次全新授权。"
                "不会自动降级，也不能重复使用这次失败的授权码。"
            )
        return (
            "飞书错误 20049：PKCE 校验失败。当前选择的是机密客户端无 PKCE 模式，"
            "请核对实际打开的是否是本次授权页面，以及应用是否仍要求 PKCE；"
            "请重新发起授权，不要刷新或重放旧回调。"
        )
    if any(f"code={code}" in reason for code in (20003, 20004, 20065)):
        return (
            "飞书授权码不存在、已过期或已使用。请重新点击「重新授权飞书」"
            "生成新的授权码，不要刷新或重用之前的浏览器回调。"
        )
    if "code=20071" in reason:
        return (
            "飞书错误 20071：授权时使用的回调地址与换取令牌时不一致。"
            "请检查 .env 的 FEISHU_OAUTH_REDIRECT_URI 和飞书开放平台的回调登记。"
        )
    return reason


def run_feishu_reauthorization(
    cancel: threading.Event,
    *,
    progress: Callable[[str], None] = lambda message: None,
    timeout_seconds: float = 300,
    startup_seconds: float = 18,
) -> FeishuLoginResult:
    """Run the full user-initiated login with an exclusive local callback.

    The GUI owns the worker thread and can signal cancel. An always-on,
    identity-checked ngrok tunnel is reused; otherwise only the ngrok process
    spawned by this function is terminated. No MCP process is stopped.
    """
    # Reload only our selected user-local config; do not rewrite it or tokens.
    load_dotenv(ROOT / ".env", override=True)
    config = load_deployment_config(require_ngrok=True)
    command = callback_tunnel_command(config)
    oauth = OAuthConfig.from_env()
    if oauth.redirect_uri != config.callback_url:
        raise ValueError("飞书 OAuth 回调地址与 ngrok 配置不一致。")
    if cancel.is_set():
        return FeishuLoginResult(False, cancelled=True, message="已取消飞书授权。")

    manager = UserTokenManager(oauth)
    server = None
    server_thread = None
    tunnel = None
    try:
        transaction = OneTimeState()
        callback = Callback(oauth, manager, transaction)

        class ActiveHandler(Handler):
            pass

        ActiveHandler.callback = callback
        try:
            server = HTTPServer(("127.0.0.1", config.callback_port), ActiveHandler)
        except OSError as exc:
            raise RuntimeError(
                "飞书 OAuth 回调端口被占用。请停止旧授权窗口或检查配置的回调端口。"
            ) from exc

        server_thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.2},
            daemon=True, name="FeishuOAuthCallback",
        )
        server_thread.start()

        if config.callback_tunnel_always_on:
            if not _managed_callback_tunnel_ready():
                raise RuntimeError(
                    "已启用回调隧道常驻，但未检测到正常运行的本项目服务。"
                    "请先启动后台，或在配置 .env 中关闭回调隧道常驻。"
                )
            progress("正在检查已启用的飞书 OAuth 回调隧道…")
        else:
            progress("正在临时启动飞书专用 ngrok 隧道…")
            try:
                tunnel = subprocess.Popen(
                    command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, ValueError) as exc:
                raise RuntimeError(
                    "无法启动飞书回调 ngrok。请检查 ngrok.exe 和飞书专用 YAML 配置。"
                ) from exc

        startup_deadline = time.monotonic() + startup_seconds
        while time.monotonic() < startup_deadline:
            if cancel.is_set():
                return FeishuLoginResult(False, cancelled=True, message="已取消飞书授权。")
            if tunnel is not None and tunnel.poll() is not None:
                raise RuntimeError(
                    "飞书回调 ngrok 启动后退出。请检查其账号是否拥有配置的固定回调域名。"
                )
            if _tunnel_reaches_callback(config):
                break
            cancel.wait(0.6)
        else:
            raise RuntimeError(
                "无法验证飞书回调隧道已连通。请检查该 ngrok 账号、域名和网络。"
            )

        if cancel.is_set():
            return FeishuLoginResult(False, cancelled=True, message="已取消飞书授权。")

        auth_url = authorization_url(oauth, transaction)
        progress("飞书授权页面正在浏览器打开；请在 5 分钟内完成授权。")
        if not webbrowser.open(auth_url, new=1):
            raise RuntimeError(
                "无法打开默认浏览器。请检查 Windows 默认浏览器设置后重试。"
            )
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            # Callback.finished becomes true *before* the token exchange;
            # only report completion after the exchange has succeeded or failed.
            if callback.finished and (callback.succeeded or callback.failure_reason is not None):
                if callback.succeeded:
                    record = manager.store.load()
                    has_refresh = bool(record and record.refresh_token)
                    detail = (
                        "飞书重新授权成功；Access/Refresh Token 已加密保存。"
                        if has_refresh else
                        "飞书授权成功，但未获得 Refresh Token。请检查 offline_access 权限。"
                    )
                    return FeishuLoginResult(
                        success=True, has_refresh=has_refresh, message=detail
                    )
                raise RuntimeError(explain_feishu_oauth_error(
                    callback.failure_reason or "飞书授权未成功，请重新尝试。",
                    mode=oauth.oauth_mode,
                ))
            if cancel.is_set():
                return FeishuLoginResult(False, cancelled=True, message="已取消飞书授权。")
            if tunnel is not None and tunnel.poll() is not None:
                raise RuntimeError("飞书回调 ngrok 已断开，请确认网络和固定域名。")
            cancel.wait(0.25)
        raise RuntimeError("飞书授权超过 5 分钟，请重新点击「重新授权飞书」。")
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if server_thread is not None:
            server_thread.join(timeout=3)
        _terminate_owned_tunnel(tunnel)
        manager.close()
