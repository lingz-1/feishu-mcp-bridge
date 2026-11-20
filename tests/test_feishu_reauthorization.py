"""Offline end-to-end tests of the one-click Feishu EXE login workflow.

All browser, ngrok, Feishu tokens and public HTTPS probes are fakes. A real
loopback HTTP callback exercises the same one-time PKCE/state handler used in
the source CLI, without sending credentials or making external requests.
"""
from __future__ import annotations

import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from bridge.deployment_config import DeploymentConfig
from bridge.user_oauth import OAuthConfig, TokenRecord
from scripts import feishu_reauthorization as login


def available_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def settings(tmp_path, *, always_on=False, callback_config=True):
    return DeploymentConfig(
        mcp_port=8000,
        callback_port=available_port(),
        mcp_url="https://mcp.example.ngrok-free.dev/mcp",
        mcp_domain="mcp.example.ngrok-free.dev",
        callback_url="https://callback.example.ngrok-free.dev/feishu/oauth/callback",
        callback_domain="callback.example.ngrok-free.dev",
        ngrok_bin=str(tmp_path / "ngrok.exe"),
        mcp_ngrok_config=tmp_path / "mcp.yml",
        callback_ngrok_config=(tmp_path / "callback.yml" if callback_config else None),
        callback_tunnel_always_on=always_on,
    )


class FakeNgrok:
    instances = []

    def __init__(self, command, **options):
        self.command = command
        self.options = options
        self.ended = False
        self.instances.append(self)

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True

    def wait(self, timeout=None):
        assert self.ended
        return 0

    def kill(self):
        self.ended = True


class FakeManager:
    instances = []

    def __init__(self, config):
        self.config = config
        self.exchanges = []
        self.store = self
        self.record = None
        self.closed = False
        self.instances.append(self)

    def exchange_code(self, code, verifier):
        assert code == "sample-one-time-code"
        assert len(verifier) >= 43
        self.exchanges.append((code, verifier))
        self.record = TokenRecord(
            "test-access", "test-refresh", time.time() + 3600,
            time.time() + 86400,
        )

    def load(self):
        return self.record

    def close(self):
        self.closed = True


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    config = settings(tmp_path)
    oauth = OAuthConfig(
        client_id="cli-test",
        client_secret="dummy-local-secret",
        redirect_uri=config.callback_url,
        scopes=("docx:document", "wiki:wiki", "offline_access"),
    )
    FakeNgrok.instances = []
    FakeManager.instances = []
    monkeypatch.setattr(login, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(login, "load_deployment_config", lambda **kwargs: config)
    monkeypatch.setattr(login.OAuthConfig, "from_env", classmethod(lambda cls: oauth))
    monkeypatch.setattr(login, "UserTokenManager", FakeManager)
    monkeypatch.setattr(login.subprocess, "Popen", FakeNgrok)
    monkeypatch.setattr(login, "_tunnel_reaches_callback", lambda cfg: True)
    return config


def browser_callback_for(config):
    def callback(url, new=0):
        parts = urlsplit(url)
        assert parts.hostname == "accounts.feishu.cn"
        params = parse_qs(parts.query)
        assert params["redirect_uri"] == [config.callback_url]
        assert params["code_challenge_method"] == ["S256"]
        assert "client_secret" not in parts.query
        assert params["scope"] == ["docx:document wiki:wiki offline_access"]
        state = params["state"][0]
        # The public HTTPS tunnel is mocked; callback listener is real loopback.
        target = (
            f"http://127.0.0.1:{config.callback_port}/feishu/oauth/callback"
            f"?state={state}&code=sample-one-time-code"
        )
        with urllib.request.urlopen(target, timeout=3) as response:
            assert response.status == 200
        return True
    return callback


def test_temporary_ngrok_and_pkce_login_run_inside_one_exe(prepared, monkeypatch):
    config = prepared
    monkeypatch.setattr(login.webbrowser, "open", browser_callback_for(config))
    seen = []
    result = login.run_feishu_reauthorization(
        threading.Event(), progress=seen.append, startup_seconds=1, timeout_seconds=2,
    )
    assert result.success and result.has_refresh
    assert len(FakeManager.instances) == 1
    assert len(FakeManager.instances[0].exchanges) == 1
    assert FakeManager.instances[0].closed
    assert len(FakeNgrok.instances) == 1
    process = FakeNgrok.instances[0]
    assert process.command[-1] == "--config=" + str(config.callback_ngrok_config)
    assert "--url=" + config.callback_domain in process.command
    assert str(config.callback_port) in process.command
    assert process.options["stdout"] == subprocess.DEVNULL
    assert process.options["stderr"] == subprocess.DEVNULL
    assert process.ended
    assert all("sample-one-time-code" not in item for item in seen)
    assert all("test-refresh" not in item for item in seen)


def test_always_on_tunnel_is_reused_without_starting_extra_ngrok(tmp_path, prepared, monkeypatch):
    config = settings(tmp_path, always_on=True)
    monkeypatch.setattr(login, "load_deployment_config", lambda **kwargs: config)
    monkeypatch.setattr(
        login.OAuthConfig, "from_env",
        classmethod(lambda cls: OAuthConfig(
            "cli-test", "dummy-local-secret", config.callback_url,
            ("docx:document", "wiki:wiki", "offline_access"),
        )),
    )
    monkeypatch.setattr(login, "_managed_callback_tunnel_ready", lambda: True)
    monkeypatch.setattr(login.webbrowser, "open", browser_callback_for(config))
    result = login.run_feishu_reauthorization(
        threading.Event(), startup_seconds=1, timeout_seconds=2,
    )
    assert result.success
    assert not FakeNgrok.instances


def test_cancel_before_launch_does_not_modify_any_grants(prepared):
    cancelled = threading.Event()
    cancelled.set()
    result = login.run_feishu_reauthorization(cancelled)
    assert result.cancelled
    assert not FakeNgrok.instances
    assert not FakeManager.instances


def test_cancel_during_tunnel_readiness_cleans_up(prepared, monkeypatch):
    cancelled = threading.Event()
    monkeypatch.setattr(login, "_tunnel_reaches_callback", lambda cfg: False)
    def progress(msg):
        cancelled.set()
    result = login.run_feishu_reauthorization(
        cancelled, progress=progress, startup_seconds=1,
    )
    assert result.cancelled
    assert FakeNgrok.instances[0].ended
    assert FakeManager.instances[0].closed


def test_missing_callback_account_config_fails_without_starting_ngrok(tmp_path, prepared, monkeypatch):
    config = settings(tmp_path, callback_config=False)
    monkeypatch.setattr(login, "load_deployment_config", lambda **kwargs: config)
    with pytest.raises(ValueError, match="YAML"):
        login.run_feishu_reauthorization(threading.Event())
    assert not FakeManager.instances
    assert not FakeNgrok.instances


def test_failed_default_browser_closes_temporary_tunnel(prepared, monkeypatch):
    monkeypatch.setattr(login.webbrowser, "open", lambda url, new=0: False)
    with pytest.raises(RuntimeError, match="默认浏览器"):
        login.run_feishu_reauthorization(
            threading.Event(), startup_seconds=1,
        )
    assert FakeNgrok.instances[0].ended
    assert FakeManager.instances[0].closed


def test_20049_message_distinguishes_modes_without_leaking_sensitive_fields():
    raw = "User OAuth failed: HTTP 400, error=invalid_grant, code=20049."
    pkce = login.explain_feishu_oauth_error(raw, mode="pkce_s256")
    confidential = login.explain_feishu_oauth_error(
        raw, mode="confidential_no_pkce",
    )
    assert "PKCE 校验失败" in pkce
    assert "confidential_no_pkce" in pkce
    assert "不会自动降级" in pkce
    assert "无 PKCE" in confidential
    assert "旧回调" in confidential
    assert "20049" in pkce


def test_mode_without_pkce_uses_client_secret_and_no_challenge(
    prepared, monkeypatch,
):
    config = prepared
    from bridge.user_oauth import OAuthConfig
    monkeypatch.setattr(
        login.OAuthConfig, "from_env",
        classmethod(lambda cls: OAuthConfig(
            "cli-test", "dummy-local-secret", config.callback_url,
            ("docx:document", "wiki:wiki", "offline_access"),
            oauth_mode="confidential_no_pkce",
        )),
    )
    def callback_without_pkce(url, new=0):
        params = parse_qs(urlsplit(url).query)
        assert "code_challenge" not in params
        assert "code_challenge_method" not in params
        assert params["state"] and params["redirect_uri"] == [config.callback_url]
        target = (
            f"http://127.0.0.1:{config.callback_port}/feishu/oauth/callback"
            f"?state={params['state'][0]}&code=sample-one-time-code"
        )
        with urllib.request.urlopen(target, timeout=3) as resp:
            assert resp.status == 200
        return True
    monkeypatch.setattr(login.webbrowser, "open", callback_without_pkce)
    result = login.run_feishu_reauthorization(
        threading.Event(), startup_seconds=1, timeout_seconds=2,
    )
    assert result.success
    assert len(FakeManager.instances[0].exchanges) == 1
    assert FakeNgrok.instances[0].ended


def test_failed_20049_gives_actionable_error_and_never_retries_code(
    prepared, monkeypatch,
):
    from bridge.feishu import FeishuError
    config = prepared
    calls = []
    def reject(self, code, verifier):
        calls.append(code)
        raise FeishuError(
            "User OAuth failed: HTTP 400, error=invalid_grant, code=20049."
        )
    monkeypatch.setattr(FakeManager, "exchange_code", reject)

    def deny_token_exchange(url, new=0):
        params = parse_qs(urlsplit(url).query)
        target = (
            f"http://127.0.0.1:{config.callback_port}/feishu/oauth/callback"
            f"?state={params['state'][0]}&code=sample-one-time-code"
        )
        with pytest.raises(urllib.error.HTTPError) as failure:
            urllib.request.urlopen(target, timeout=3)
        assert failure.value.code == 400
        return True

    monkeypatch.setattr(login.webbrowser, "open", deny_token_exchange)
    with pytest.raises(RuntimeError, match="PKCE 校验失败.*confidential_no_pkce"):
        login.run_feishu_reauthorization(
            threading.Event(), startup_seconds=1, timeout_seconds=2,
        )
    assert calls == ["sample-one-time-code"]
    assert FakeNgrok.instances[0].ended
    assert FakeManager.instances[0].closed


def test_expiry_message_only_reads_local_metadata(tmp_path, monkeypatch):
    from scripts import app_setup
    monkeypatch.setattr(app_setup, "read_values", lambda root: {"FEISHU_APP_ID":"cli-test"})
    class DummyStore:
        record = None
        def __init__(self, app_id):
            assert app_id == "cli-test"
        def load(self):
            return self.record
    monkeypatch.setattr(login, "CredentialStore", DummyStore)
    assert "尚未登录" in login.describe_user_authorization(root=tmp_path)
    DummyStore.record = TokenRecord("fake-access", None, 5, None)
    assert "无刷新授权" in login.describe_user_authorization(root=tmp_path, now=1000)
    DummyStore.record = TokenRecord("fake-access", None, 1500, None)
    assert "无刷新授权" in login.describe_user_authorization(root=tmp_path, now=1000)
    DummyStore.record = TokenRecord("fake-access", "expired-refresh", 1500, 1001)
    assert "Refresh Token 已到期" in login.describe_user_authorization(root=tmp_path, now=1000)
    DummyStore.record = TokenRecord("fake-access", "fake-refresh", 5, 6)
    assert "Refresh Token 已到期" in login.describe_user_authorization(root=tmp_path, now=1000)
    DummyStore.record = TokenRecord("fake-access", "fake-refresh", 1500, 50000)
    assert "Access Token 有效" in login.describe_user_authorization(root=tmp_path, now=1000)
    DummyStore.record = TokenRecord("fake-access", "fake-refresh", 1100, 50000)
    assert "尝试自动刷新" in login.describe_user_authorization(root=tmp_path, now=1000)
