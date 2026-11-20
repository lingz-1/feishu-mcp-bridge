"""Feishu user OAuth v3 with PKCE, one-time state and OS credential storage.

This module never publishes an HTTP endpoint. Only scripts/oauth_login.py receives
the short-lived callback, separate from the unauthenticated MCP service.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
from pathlib import Path
import secrets
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import httpx

from .feishu import FeishuError
from .runtime_paths import ROOT

AUTH_URL = "https://accounts.feishu.cn/open-apis/authen/v1/authorize"
TOKEN_URL = "https://accounts.feishu.cn/oauth/v3/token"
_SAFE_SCOPE = re.compile(r"^[a-zA-Z0-9:._-]+$")
_SAFE_CODE = re.compile(r"^[A-Za-z0-9._~-]{1,2048}$")
_ERROR_LABELS = {
    "invalid_request", "invalid_client", "invalid_scope", "invalid_grant",
    "access_denied", "unauthorized_client", "server_error",
    "temporarily_unavailable", "unsupported_grant_type",
}


@dataclass(frozen=True)
class OAuthConfig:
    client_id: str
    client_secret: str
    redirect_uri: str
    scopes: tuple[str, ...]
    oauth_mode: str = "pkce_s256"

    @classmethod
    def from_env(cls) -> "OAuthConfig":
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
        # No silent read-only fallback: the formal Wiki workspace needs
        # explicitly configured document + Wiki read/write user scopes.
        scopes = tuple(os.getenv("FEISHU_USER_SCOPES", "").split())
        config = cls(
            client_id=os.getenv("FEISHU_APP_ID", "").strip(),
            client_secret=os.getenv("FEISHU_APP_SECRET", "").strip(),
            redirect_uri=os.getenv("FEISHU_OAUTH_REDIRECT_URI", "").strip(),
            scopes=scopes,
            oauth_mode=os.getenv("FEISHU_USER_OAUTH_MODE", "pkce_s256").strip().lower(),
        )
        config.validate()
        return config

    def validate(self) -> None:
        if not self.client_id or not self.client_secret:
            raise FeishuError("Set FEISHU_APP_ID and FEISHU_APP_SECRET in local .env.")
        if self.oauth_mode not in ("pkce_s256", "confidential_no_pkce"):
            raise FeishuError("FEISHU_USER_OAUTH_MODE must be pkce_s256 or confidential_no_pkce.")
        uri = urlsplit(self.redirect_uri)
        if (
            uri.scheme != "https"
            or not uri.hostname
            or uri.username or uri.password
            or uri.fragment or uri.query
            or uri.path != "/feishu/oauth/callback"
        ):
            raise FeishuError(
                "FEISHU_OAUTH_REDIRECT_URI must be an exact HTTPS URL ending "
                "in /feishu/oauth/callback, with no query or fragment."
            )
        if not self.scopes or len(set(self.scopes)) != len(self.scopes) or any(
            not _SAFE_SCOPE.fullmatch(scope) for scope in self.scopes
        ):
            raise FeishuError(
                "FEISHU_USER_SCOPES must be nonempty, valid and unique. "
                "For a read-write Wiki workspace, grant and configure "
                "docx:document wiki:wiki offline_access."
            )


@dataclass(frozen=True)
class TokenRecord:
    access_token: str
    refresh_token: str | None
    expires_at: float
    refresh_expires_at: float | None
    scopes: str = ""


class CredentialStore:
    """Store the encryption key in the OS credential manager, token data encrypted.

    Feishu v3 access+refresh JWTs can exceed Windows Credential Manager's
    individual secret length limit, so a Fernet key is kept in the OS vault
    and an encrypted file is stored in a gitignored .secrets/ directory.
    """

    def __init__(self, app_id: str):
        self.service = "feishu-mcp-bridge"
        self.account = "user-oauth:" + hashlib.sha256(app_id.encode()).hexdigest()[:24]
        base = ROOT
        self.file = base / ".secrets" / (self.account.replace(":", "_") + ".enc")

    def _fernet(self, *, create: bool):
        try:
            import keyring
            from cryptography.fernet import Fernet
            backend = keyring.get_keyring()
            module = type(backend).__module__
            # Never silently use an unencrypted file/fallback keyring provider.
            allowed = (
                "keyring.backends.Windows", "keyring.backends.macOS",
                "keyring.backends.SecretService", "keyring.backends.kwallet",
            )
            if not module.startswith(allowed):
                raise FeishuError("No supported secure OS credential backend is available.")
            key = keyring.get_password(self.service, self.account)
            if not key and create:
                key = Fernet.generate_key().decode("ascii")
                keyring.set_password(self.service, self.account, key)
            if not key:
                raise FeishuError("Missing local token encryption key; reauthorize.")
            return Fernet(key.encode("ascii"))
        except FeishuError:
            raise
        except Exception as exc:
            raise FeishuError("Secure OS credential storage is unavailable.") from exc

    def load(self) -> TokenRecord | None:
        if not self.file.exists():
            return None
        try:
            payload = json.loads(self._fernet(create=False).decrypt(self.file.read_bytes()))
            if payload.get("v") != 1 or not isinstance(payload.get("access_token"), str):
                raise ValueError("invalid token schema")
            return TokenRecord(
                access_token=payload["access_token"],
                refresh_token=payload.get("refresh_token"),
                expires_at=float(payload["expires_at"]),
                refresh_expires_at=(
                    float(payload["refresh_expires_at"])
                    if payload.get("refresh_expires_at") is not None else None
                ),
                scopes=str(payload.get("scopes", "")),
            )
        except Exception as exc:
            raise FeishuError(
                "Cannot decrypt stored user token. Check this PC's credential vault or reauthorize."
            ) from exc

    def save(self, record: TokenRecord) -> None:
        payload = json.dumps({
            "v": 1,
            "access_token": record.access_token,
            "refresh_token": record.refresh_token,
            "expires_at": record.expires_at,
            "refresh_expires_at": record.refresh_expires_at,
            "scopes": record.scopes,
        }).encode("utf-8")
        try:
            ciphertext = self._fernet(create=True).encrypt(payload)
            self.file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            staging = self.file.with_suffix(".tmp")
            try:
                with open(staging, "wb") as out:
                    out.write(ciphertext)
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(staging, self.file)
                if os.name != "nt":
                    os.chmod(self.file, 0o600)
            finally:
                staging.unlink(missing_ok=True)
        except FeishuError:
            raise
        except Exception as exc:
            raise FeishuError(
                "Could not save encrypted user tokens. Reauthorize before trying refresh again."
            ) from exc


class OneTimeState:
    """Single in-memory OAuth transaction, not a persistent bearer credential."""

    def __init__(self, now: float | None = None):
        self.state = secrets.token_urlsafe(32)
        self.code_verifier = secrets.token_urlsafe(48)
        self.created_at = time.monotonic() if now is None else now
        self._used = False
        self._lock = threading.Lock()

    def consume(self, incoming: str, *, now: float | None = None) -> str:
        t = time.monotonic() if now is None else now
        with self._lock:
            if self._used or t - self.created_at > 300 or not hmac.compare_digest(
                self.state, incoming or ""
            ):
                raise FeishuError("OAuth state is invalid, expired, or already used.")
            self._used = True
            return self.code_verifier

    @property
    def used(self) -> bool:
        return self._used


def authorization_url(config: OAuthConfig, transaction: OneTimeState) -> str:
    config.validate()
    params = {
        "client_id": config.client_id,
        "response_type": "code",
        "redirect_uri": config.redirect_uri,
        "scope": " ".join(config.scopes),
        "state": transaction.state,
        "prompt": "consent",
    }
    if config.oauth_mode == "pkce_s256":
        # RFC 7636: base64url(SHA256(ASCII(code_verifier))), without '=' padding.
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(transaction.code_verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        params["code_challenge"] = challenge
        params["code_challenge_method"] = "S256"
    # Explicit diagnostic only: confidential client uses client_secret and state
    # without PKCE. Never enable this as an implicit fallback after 20049.
    return AUTH_URL + "?" + urlencode(params)


class UserTokenManager:
    """Single-user token exchange/refresh. Refresh tokens rotate after each use."""

    def __init__(
        self,
        config: OAuthConfig,
        store: CredentialStore | None = None,
        transport: httpx.BaseTransport | None = None,
        clock=None,
    ):
        config.validate()
        self.config = config
        self.store = store or CredentialStore(config.client_id)
        self.http = httpx.Client(
            timeout=20, follow_redirects=False, transport=transport
        )
        self._clock = clock or time.time
        self._lock = threading.RLock()

    def close(self) -> None:
        self.http.close()

    def _token_request(self, fields: dict[str, str]) -> dict:
        try:
            response = self.http.post(TOKEN_URL, data=fields)
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            response = exc.response
            try:
                data = response.json()
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            error = data.get("error")
            safe_error = error if isinstance(error, str) and error in _ERROR_LABELS else "unknown"
            code = data.get("code")
            safe_code = code if type(code) is int else "unavailable"
            raise FeishuError(
                f"User OAuth failed: HTTP {response.status_code}, "
                f"error={safe_error}, code={safe_code}."
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise FeishuError("User OAuth request failed due to network or invalid JSON.") from exc
        if not isinstance(payload, dict):
            raise FeishuError("User OAuth returned an invalid response.")
        if payload.get("code", 0) != 0 or not isinstance(payload.get("access_token"), str):
            code = payload.get("code")
            safe_code = code if type(code) is int else "unavailable"
            raise FeishuError(f"User OAuth rejected the request (code={safe_code}).")
        return payload

    def _save(self, payload: dict, old: TokenRecord | None = None) -> TokenRecord:
        now = self._clock()
        refresh = payload.get("refresh_token")
        # A successful refresh must return a new refresh token if refresh was used.
        if old is not None and old.refresh_token and (
            not isinstance(refresh, str) or not refresh
        ):
            raise FeishuError(
                "Refresh completed without rotated refresh_token; reauthorize."
            )
        refresh_ttl = payload.get("refresh_token_expires_in")
        refresh_exp = (
            now + float(refresh_ttl) if refresh and refresh_ttl is not None else None
        )
        record = TokenRecord(
            access_token=payload["access_token"],
            refresh_token=refresh if isinstance(refresh, str) and refresh else None,
            expires_at=now + float(payload.get("expires_in", 0)),
            refresh_expires_at=refresh_exp,
            scopes=str(payload.get("scope", "")),
        )
        if record.expires_at <= now:
            raise FeishuError("OAuth token response had no usable expiry.")
        self.store.save(record)
        return record

    def exchange_code(self, code: str, code_verifier: str) -> None:
        if not _SAFE_CODE.fullmatch(code):
            raise FeishuError("Invalid authorization code format.")
        fields = {
            "grant_type": "authorization_code",
            "client_id": self.config.client_id,
            "client_secret": self.config.client_secret,
            "code": code,
            "redirect_uri": self.config.redirect_uri,
        }
        if self.config.oauth_mode == "pkce_s256":
            if not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", code_verifier):
                raise FeishuError("Invalid PKCE verifier.")
            fields["code_verifier"] = code_verifier
        # Feishu's confidential clients still require client_secret in both modes.
        payload = self._token_request(fields)
        with self._lock:
            try:
                self._save(payload)
            except FeishuError as exc:
                # The code was exchanged successfully, but persistence failed.
                # Do not retry the same single-use authorization code.
                raise FeishuError(
                    f"Feishu token was issued, but local secure storage failed: {exc}"
                ) from exc

    def get_access_token(self) -> str:
        with self._lock:
            record = self.store.load()
            if record is None:
                raise FeishuError("No authorized Feishu user found. Run python -m scripts.oauth_login.")
            now = self._clock()
            if record.expires_at > now + 120:
                return record.access_token
            if not record.refresh_token:
                raise FeishuError(
                    "Feishu user access token expired; no refresh_token was granted. "
                    "Enable and publish the USER scope offline_access, add it to "
                    "FEISHU_USER_SCOPES. Reauthorize once."
                )
            if (
                record.refresh_expires_at is not None
                and record.refresh_expires_at <= now + 120
            ):
                raise FeishuError(
                    "Feishu refresh_token has also expired. Reauthorize once "
                    "to restore a renewable user session."
                )
            payload = self._token_request({
                "grant_type": "refresh_token",
                "client_id": self.config.client_id,
                "client_secret": self.config.client_secret,
                "refresh_token": record.refresh_token,
            })
            updated = self._save(payload, old=record)
            return updated.access_token
