"""Refresh duration checks are offline; fake token data only."""
import pytest
import httpx

from bridge.user_oauth import OAuthConfig, TokenRecord, UserTokenManager
from scripts.token_status import DESIRED_SECONDS, describe


class MemoryStore:
    def __init__(self, record):
        self.record = record
    def load(self):
        return self.record
    def save(self, record):
        self.record = record


def cfg():
    return OAuthConfig(
        client_id="cli-test",
        client_secret="fake-secret",
        redirect_uri="https://example.feishu.cn/feishu/oauth/callback",
        scopes=("docx:document", "wiki:node:read", "offline_access"),
    )


def test_five_days_without_login_refreshes_access_and_rotates_refresh():
    now = 1_000_000.0
    active_clock = {"now": now + 5 * 86400}
    store = MemoryStore(TokenRecord(
        access_token="original-access",
        refresh_token="original-refresh",
        expires_at=now + 7200,
        refresh_expires_at=now + 7 * 86400,
        scopes="docx:document wiki:node:read offline_access",
    ))
    calls = []
    def respond(req):
        from urllib.parse import parse_qs
        args = parse_qs(req.content.decode())
        calls.append(args)
        assert args["grant_type"] == ["refresh_token"]
        assert args["refresh_token"] == ["original-refresh"]
        assert args["client_secret"] == ["fake-secret"]
        return httpx.Response(200, json={
            "code": 0,
            "access_token": "refreshed-access",
            "refresh_token": "rotated-refresh",
            "expires_in": 7200,
            "refresh_token_expires_in": 604800,
            "scope": "docx:document wiki:node:read offline_access",
        })
    manager = UserTokenManager(
        cfg(), store=store,
        transport=httpx.MockTransport(respond),
        clock=lambda: active_clock["now"],
    )
    assert manager.get_access_token() == "refreshed-access"
    assert store.record.refresh_token == "rotated-refresh"
    assert store.record.refresh_expires_at == active_clock["now"] + 604800
    assert manager.get_access_token() == "refreshed-access"
    assert len(calls) == 1
    manager.close()


def test_five_day_status_based_on_real_provider_ttl():
    now = 20000.0
    rec = TokenRecord(
        "test-access", "test-refresh", now + 3600,
        now + 7 * 86400, "offline_access"
    )
    data = describe(rec, now)
    assert data["refresh_token_present"]
    assert data["five_day_status"] == (
        "can_refresh_for_at_least_5_days_if_grant_remains_valid"
    )
    assert data["refresh_seconds_remaining"] >= DESIRED_SECONDS


def test_missing_offline_access_refresh_is_detected():
    now = 20000.0
    record = TokenRecord("test-access", None, now - 10, None, "docx:document")
    result = describe(record, now)
    assert not result["refresh_token_present"]
    assert result["five_day_status"] == "no_refresh_token"


def test_less_than_five_days_to_refresh_expiry_not_misrepresented():
    now = 20000.0
    rec = TokenRecord("test-access", "test-refresh", now - 1,
                      now + 4 * 86400, "offline_access")
    assert describe(rec, now)["five_day_status"] == (
        "refresh_lifetime_too_short_for_5_days"
    )
