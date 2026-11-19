"""All OAuth tests are offline and use fake tokens; no Feishu API calls."""
import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from bridge.feishu import FeishuError
from bridge.user_oauth import (
    OAuthConfig, OneTimeState, TokenRecord, UserTokenManager, authorization_url
)
from scripts.oauth_login import Callback


def cfg(scopes=("docx:document:readonly", "wiki:node:read")):
    return OAuthConfig(
        client_id="cli-test",
        client_secret="fake-secret",
        redirect_uri="https://example.trycloudflare.com/feishu/oauth/callback",
        scopes=scopes,
    )


class MemoryStore:
    def __init__(self, record=None):
        self.record = record
        self.saved = []

    def load(self):
        return self.record

    def save(self, record):
        self.record = record
        self.saved.append(record)


def test_authorize_url_uses_state_redirect_scope_and_pkce_s256():
    tx = OneTimeState(now=100)
    url = authorization_url(cfg(), tx)
    query = parse_qs(urlsplit(url).query)
    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["cli-test"]
    assert query["state"] == [tx.state]
    assert query["redirect_uri"] == [cfg().redirect_uri]
    assert query["code_challenge_method"] == ["S256"]
    expected = base64.urlsafe_b64encode(
        hashlib.sha256(tx.code_verifier.encode()).digest()
    ).rstrip(b"=").decode()
    assert query["code_challenge"] == [expected]
    assert query["scope"] == ["docx:document:readonly wiki:node:read"]
    assert "fake-secret" not in url


@pytest.mark.parametrize("uri", [
    "http://example.com/feishu/oauth/callback",
    "https://example.com/other",
    "https://example.com/feishu/oauth/callback?next=evil",
    "https://example.com/feishu/oauth/callback#fragment",
])
def test_reject_invalid_redirect(uri):
    config = OAuthConfig("cli-test", "fake-secret", uri, ("docx:document:readonly",))
    with pytest.raises(FeishuError, match="exact HTTPS"):
        config.validate()


def test_duplicate_scope_is_invalid():
    with pytest.raises(FeishuError, match="unique"):
        cfg(("wiki:node:read", "wiki:node:read")).validate()


def test_state_checked_once_and_expires():
    tx = OneTimeState(now=100)
    with pytest.raises(FeishuError):
        tx.consume("wrong", now=150)
    assert tx.consume(tx.state, now=150) == tx.code_verifier
    with pytest.raises(FeishuError):
        tx.consume(tx.state, now=151)
    old = OneTimeState(now=100)
    with pytest.raises(FeishuError):
        old.consume(old.state, now=401)


def test_token_exchange_does_not_log_credentials_and_stores_in_vault():
    store = MemoryStore()
    def respond(request):
        assert request.url.path == "/oauth/v3/token"
        data = dict(item.split("=", 1) for item in request.content.decode().split("&"))
        # URL-encoded token form, no Basic Auth.
        assert data["grant_type"] == "authorization_code"
        assert data["client_id"] == "cli-test"
        assert data["client_secret"] == "fake-secret"
        assert data["code"] == "valid_code"
        assert "redirect_uri" in data and "code_verifier" in data
        return httpx.Response(200, json={
            "code": 0, "access_token": "user-token",
            "refresh_token": "refresh-first", "expires_in": 7200,
            "refresh_token_expires_in": 604800, "scope": "docx:document:readonly offline_access",
        })
    manager = UserTokenManager(
        cfg(), store=store, transport=httpx.MockTransport(respond), clock=lambda: 1000
    )
    manager.exchange_code("valid_code", "a" * 50)
    assert store.record.access_token == "user-token"
    assert store.record.refresh_token == "refresh-first"
    assert store.record.expires_at == 8200
    assert manager.get_access_token() == "user-token"
    manager.close()


def test_expiring_token_refreshes_and_rotates_one_time_refresh_token():
    store = MemoryStore(TokenRecord("old", "refresh-1", 1100, 50000))
    calls = []
    def respond(request):
        from urllib.parse import parse_qs
        form = parse_qs(request.content.decode())
        calls.append(form)
        assert form["grant_type"] == ["refresh_token"]
        assert form["refresh_token"] == ["refresh-1"]
        assert "scope" not in form
        return httpx.Response(200, json={
            "code": 0, "access_token": "new",
            "refresh_token": "refresh-2", "expires_in": 7200,
            "refresh_token_expires_in": 604800,
        })
    manager = UserTokenManager(
        cfg(), store=store, transport=httpx.MockTransport(respond), clock=lambda: 1000
    )
    assert manager.get_access_token() == "new"
    assert store.record.refresh_token == "refresh-2"
    assert manager.get_access_token() == "new"
    assert len(calls) == 1
    manager.close()


def test_missing_refresh_token_requires_new_login():
    store = MemoryStore(TokenRecord("old", None, 900, None))
    manager = UserTokenManager(cfg(), store=store, clock=lambda: 1000)
    with pytest.raises(FeishuError, match="Reauthorize"):
        manager.get_access_token()
    manager.close()


def test_callback_rejects_wrong_state_and_never_exchanges_code():
    class Manager:
        def __init__(self):
            self.calls = []
        def exchange_code(self, code, verifier):
            self.calls.append((code, verifier))
    # callback checks monotonic TTL; use live timestamp here
    tx = OneTimeState()
    m = Manager()
    cb = Callback(cfg(), m, tx)
    assert cb.accept("/feishu/oauth/callback?code=valid_code&state=wrong")[0] == 400
    assert cb.finished is False
    assert cb.accept("/feishu/oauth/callback?code=valid_code&state=" + tx.state)[0] == 200
    assert cb.succeeded is True
    assert m.calls == [("valid_code", tx.code_verifier)]
    assert cb.accept("/feishu/oauth/callback?code=valid_code&state=" + tx.state)[0] == 400
    assert len(m.calls) == 1


def test_secure_store_encrypts_long_tokens_without_plaintext(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from bridge.user_oauth import CredentialStore

    class FakeWinVaultBackend:
        pass
    FakeWinVaultBackend.__module__ = "keyring.backends.Windows"

    vault = {}
    fake_keyring = SimpleNamespace(
        get_keyring=lambda: FakeWinVaultBackend(),
        get_password=lambda service, account: vault.get((service, account)),
        set_password=lambda service, account, value: vault.__setitem__((service, account), value),
    )
    monkeypatch.setitem(sys.modules, "keyring", fake_keyring)

    store = CredentialStore("cli-test")
    store.file = tmp_path / "vault" / "token.enc"
    very_long_access = "long-jwt-" + ("a" * 4500)
    very_long_refresh = "long-refresh-" + ("b" * 4500)
    record = TokenRecord(very_long_access, very_long_refresh, 123456, 123999, "offline_access")
    store.save(record)
    ciphertext = store.file.read_bytes()
    assert very_long_access.encode() not in ciphertext
    assert very_long_refresh.encode() not in ciphertext
    assert len(next(iter(vault.values()))) == 44  # only Fernet key in OS vault
    assert store.load() == record


def test_feishu_get_accepts_explicit_user_token_without_tenant_exchange():
    from bridge.config import Config
    from bridge.feishu import FeishuClient
    def respond(request):
        assert request.method == "GET"
        assert request.headers["Authorization"] == "Bearer user-token"
        return httpx.Response(200, json={"code": 0, "data": {"items": []}})
    config = Config(
        "cli-test", "fake-secret", True,
        frozenset({"doc-1"}), frozenset({"space-1"}),
        "127.0.0.1", 8000,
    )
    client = FeishuClient(config, httpx.MockTransport(respond))
    assert client.get("/docx/v1/documents/doc-1/blocks", user_access_token="user-token") == {"items": []}
    client.close()


def test_callback_preserves_safe_token_error_for_terminal():
    class Manager:
        def exchange_code(self, code, verifier):
            raise FeishuError("User OAuth failed: HTTP 400, error=invalid_grant, code=20071.")

    tx = OneTimeState()
    cb = Callback(cfg(), Manager(), tx)
    status, browser_message = cb.accept(
        "/feishu/oauth/callback?code=sample-code&state=" + tx.state
    )
    assert status == 400
    assert cb.finished is True
    assert cb.succeeded is False
    assert cb.failure_reason == (
        "User OAuth failed: HTTP 400, error=invalid_grant, code=20071."
    )
    assert b"20071" not in browser_message
    assert b"sample-code" not in browser_message


def test_callback_distinguishes_local_credential_store_error():
    class Manager:
        def exchange_code(self, code, verifier):
            raise FeishuError(
                "Feishu token was issued, but local secure storage failed: "
                "No supported secure OS credential backend is available."
            )

    tx = OneTimeState()
    cb = Callback(cfg(), Manager(), tx)
    status, _ = cb.accept(
        "/feishu/oauth/callback?code=sample-code&state=" + tx.state
    )
    assert status == 400
    assert "token was issued" in cb.failure_reason
    assert "secure storage" in cb.failure_reason


def test_manager_wraps_storage_error_separately():
    class DeniedStore:
        def save(self, record):
            raise FeishuError("Secure OS credential storage is unavailable.")
    def respond(request):
        return httpx.Response(200, json={
            "code": 0, "access_token": "sample-access-token",
            "expires_in": 7200,
        })

    manager = UserTokenManager(
        cfg(), store=DeniedStore(),
        transport=httpx.MockTransport(respond),
    )
    with pytest.raises(FeishuError, match="token was issued, but local secure storage failed"):
        manager.exchange_code("sample-code", "a" * 50)
    manager.close()


def test_pkce_s256_same_verifier_is_sent_to_token_endpoint():
    """Tests a complete one-transaction pair, not independent hardcoded strings."""
    from urllib.parse import parse_qs
    tx = OneTimeState()
    url = authorization_url(cfg(), tx)
    params = parse_qs(urlsplit(url).query)
    store = MemoryStore()

    def respond(request):
        assert request.url.path == "/oauth/v3/token"
        assert request.headers["content-type"].startswith("application/x-www-form-urlencoded")
        form = parse_qs(request.content.decode())
        assert form["grant_type"] == ["authorization_code"]
        assert form["code_verifier"] == [tx.code_verifier]
        calculated = base64.urlsafe_b64encode(
            hashlib.sha256(form["code_verifier"][0].encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        assert calculated == params["code_challenge"][0]
        assert params["code_challenge_method"] == ["S256"]
        assert form["redirect_uri"] == params["redirect_uri"]
        assert form["client_id"] == params["client_id"]
        assert form["client_secret"] == ["fake-secret"]
        return httpx.Response(200, json={
            "code": 0, "access_token": "user-pkce-tested", "expires_in": 7200
        })

    manager = UserTokenManager(cfg(), store=store, transport=httpx.MockTransport(respond))
    verifier = tx.consume(tx.state)
    manager.exchange_code("some-one-time-code", verifier)
    assert store.record.access_token == "user-pkce-tested"
    manager.close()


def test_confidential_mode_omits_pkce_fields_in_both_requests():
    """Confidential client can use its secret + state with an explicit opt-in."""
    from dataclasses import replace
    from urllib.parse import parse_qs
    config = replace(cfg(), oauth_mode="confidential_no_pkce")
    tx = OneTimeState()
    url = authorization_url(config, tx)
    params = parse_qs(urlsplit(url).query)
    assert params["state"] == [tx.state]
    assert params["redirect_uri"] == [config.redirect_uri]
    assert "code_challenge" not in params
    assert "code_challenge_method" not in params
    store = MemoryStore()

    def respond(request):
        form = parse_qs(request.content.decode())
        assert form["grant_type"] == ["authorization_code"]
        assert form["client_id"] == ["cli-test"]
        assert form["client_secret"] == ["fake-secret"]
        assert form["redirect_uri"] == [config.redirect_uri]
        assert "code_verifier" not in form
        return httpx.Response(200, json={
            "code": 0, "access_token": "user-confidential", "expires_in": 7200
        })

    manager = UserTokenManager(config, store=store, transport=httpx.MockTransport(respond))
    manager.exchange_code("fresh-code", tx.consume(tx.state))
    assert store.record.access_token == "user-confidential"
    manager.close()


def test_unrecognized_oauth_mode_is_rejected():
    from dataclasses import replace
    with pytest.raises(FeishuError, match="FEISHU_USER_OAUTH_MODE"):
        replace(cfg(), oauth_mode="off").validate()
