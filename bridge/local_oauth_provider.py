"""Experimental single-user OAuth authorization server for ChatGPT <-> MCP.

The human owner must authorize the pending request by running a separate
local command. No password, Feishu token, or OAuth access token is submitted
to the public consent page. All OAuth PKCE and token-bound resource checks
are delegated to the MCP Python SDK v2.

Client registrations and active grants are stored in encrypted SQLite;
pending browser approvals and authorization codes remain short-lived in RAM.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlencode

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from .mcp_oauth_state import PersistentOAuthStore


_STABLE_REDIRECT = "https://chatgpt.com/connector_platform_oauth_redirect"
_CALLBACK_REDIRECT = re.compile(
    r"^https://chatgpt[.]com/connector/oauth/[a-zA-Z0-9_-]{1,256}$"
)
_TICKET = re.compile(r"^[A-Za-z0-9_-]{20,120}$")
_SCOPE = "feishu:read"
_TOKEN_TTL = 3600
_REFRESH_TTL = 7 * 24 * 3600
_APPROVAL_TTL = 300


def is_chatgpt_redirect(uri: str) -> bool:
    return uri == _STABLE_REDIRECT or bool(_CALLBACK_REDIRECT.fullmatch(uri))


@dataclass
class PendingApproval:
    ticket: str
    client_id: str
    params: AuthorizationParams
    expires_at: float
    approved: bool = False


class LocalApprovalProvider(
    OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]
):
    def __init__(self, *, public_mcp_url: str, directory: Path, allow_write: bool = False):
        parsed = urlsplit(public_mcp_url)
        if (
            parsed.scheme != "https" or not parsed.hostname
            or parsed.path != "/mcp" or parsed.query or parsed.fragment
            or parsed.username or parsed.password
        ):
            raise ValueError("MCP_PUBLIC_URL must be an exact HTTPS URL ending /mcp.")
        self.allowed_scopes = (
            ["feishu:read", "feishu:write"] if allow_write else ["feishu:read"]
        )
        self.public_mcp_url = public_mcp_url
        self.base_url = public_mcp_url[:-4]
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        # Clear stale approval files from previous restarts, but not token keys.
        for item in self.directory.glob("*.pending"):
            item.unlink(missing_ok=True)
        for item in self.directory.glob("*.approved"):
            item.unlink(missing_ok=True)
        self.state_store = PersistentOAuthStore(public_mcp_url)
        restored = self.state_store.load()
        self.clients: dict[str, OAuthClientInformationFull] = {
            k: OAuthClientInformationFull.model_validate(v)
            for k, v in restored["clients"].items()
        }
        self.pending: dict[str, PendingApproval] = {}
        self.codes: dict[str, AuthorizationCode] = {}
        now = int(time.time())
        self.access: dict[str, AccessToken] = {
            k: AccessToken.model_validate(v)
            for k, v in restored["access"].items()
            if v.get("expires_at") is None or v["expires_at"] > now
        }
        self.refresh: dict[str, RefreshToken] = {
            k: RefreshToken.model_validate(v)
            for k, v in restored["refresh"].items()
            if v.get("expires_at") is None or v["expires_at"] > now
        }
        # Loading must NOT rewrite the database: a restart is read-only until
        # an actual registration/token change. This also protects on-disk
        # client records during startup diagnostics.

    def _save_state(self) -> None:
        self.state_store.save(
            clients=self.clients, access=self.access, refresh=self.refresh
        )

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self.clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        redirects = [str(x) for x in (client_info.redirect_uris or [])]
        if not redirects or len(redirects) > 5 or not all(
            is_chatgpt_redirect(x) for x in redirects
        ):
            raise RegistrationError(
                error="invalid_redirect_uri",
                error_description="Only exact ChatGPT OAuth callback URLs are accepted.",
            )
        if not client_info.client_id or client_info.client_id in self.clients:
            raise RegistrationError(error="invalid_client_metadata")
        # Public clients use PKCE and no shared client secret. Do not claim
        # \"none\" in discovery while accepting incompatible DCR methods.
        if client_info.token_endpoint_auth_method != "none" or client_info.client_secret:
            raise RegistrationError(
                error="invalid_client_metadata",
                error_description="Only public PKCE clients (none) are supported.",
            )
        # DCR clients may omit the optional scope metadata. Restrict every
        # registered client to the single read-only scope regardless.
        client_info.scope = " ".join(self.allowed_scopes)
        self.clients[client_info.client_id] = client_info
        try:
            self._save_state()
        except Exception:
            self.clients.pop(client_info.client_id, None)
            raise

    def _cleanup(self) -> None:
        now = time.time()
        changed = False
        for ticket, request in list(self.pending.items()):
            if request.expires_at <= now:
                self.pending.pop(ticket, None)
                (self.directory / (ticket + ".pending")).unlink(missing_ok=True)
                (self.directory / (ticket + ".approved")).unlink(missing_ok=True)
        for code, grant in list(self.codes.items()):
            if grant.expires_at <= now:
                self.codes.pop(code, None)
        for token, grant in list(self.access.items()):
            if grant.expires_at is not None and grant.expires_at <= int(now):
                self.access.pop(token, None)
                changed = True
        for token, grant in list(self.refresh.items()):
            if grant.expires_at is not None and grant.expires_at <= int(now):
                self.refresh.pop(token, None)
                changed = True

        if changed:
            self._save_state()

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        self._cleanup()
        if client.client_id not in self.clients:
            raise AuthorizeError(error="unauthorized_client")
        if not is_chatgpt_redirect(str(params.redirect_uri)):
            raise AuthorizeError(error="unauthorized_client")
        if str(params.redirect_uri) not in {
            str(x) for x in (client.redirect_uris or [])
        }:
            raise AuthorizeError(error="unauthorized_client")
        if params.resource != self.public_mcp_url:
            raise AuthorizeError(error="invalid_target")
        granted = params.scopes or self.allowed_scopes
        if (
            not set(granted).issubset(set(self.allowed_scopes))
            or "feishu:read" not in granted
            or len(granted) != len(set(granted))
        ):
            raise AuthorizeError(error="invalid_scope")
        if not params.code_challenge or len(params.code_challenge) < 43:
            raise AuthorizeError(error="invalid_request")

        # Limit pending authorizations to one at a time. Do not allow a
        # remote caller to flood the local operator with consent requests.
        if self.pending:
            raise AuthorizeError(
                error="temporarily_unavailable",
                error_description="A local approval is already pending.",
            )
        ticket = secrets.token_urlsafe(32)
        approval = PendingApproval(
            ticket=ticket,
            client_id=client.client_id,
            params=params,
            expires_at=time.time() + _APPROVAL_TTL,
        )
        self.pending[ticket] = approval
        record = {
            "expires_at": approval.expires_at,
            "client_id": approval.client_id,
            "redirect_uri": str(params.redirect_uri),
            "resource": params.resource,
            "scopes": granted,
        }
        # The local CLI needs no OAuth code, PKCE verifier, access or refresh token.
        path = self.directory / (ticket + ".pending")
        with open(path, "x", encoding="utf-8") as target:
            json.dump(record, target)
        if os.name != "nt":
            os.chmod(path, 0o600)
        return self.base_url + "/oauth/pending?" + urlencode({"ticket": ticket})

    def complete_approval(self, ticket: str) -> str | None:
        self._cleanup()
        if not _TICKET.fullmatch(ticket):
            return None
        approval = self.pending.get(ticket)
        if approval is None:
            return None
        marker = self.directory / (ticket + ".approved")
        if not marker.is_file():
            return "pending"
        # The marker was written by a separate LOCAL program, not the web server.
        marker.unlink(missing_ok=True)
        (self.directory / (ticket + ".pending")).unlink(missing_ok=True)
        self.pending.pop(ticket, None)
        code = secrets.token_urlsafe(32)
        params = approval.params
        self.codes[code] = AuthorizationCode(
            code=code,
            client_id=approval.client_id,
            scopes=params.scopes or self.allowed_scopes,
            expires_at=time.time() + 180,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
            subject="local-owner",
        )
        return construct_redirect_uri(
            str(params.redirect_uri),
            code=code,
            state=params.state,
            iss=self.base_url + "/",
        )

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        self._cleanup()
        code = self.codes.get(authorization_code)
        if code is None or code.client_id != client.client_id:
            return None
        return code

    def _issue(self, client_id: str, scopes: list[str], resource: str) -> OAuthToken:
        if (
            resource != self.public_mcp_url
            or "feishu:read" not in scopes
            or not set(scopes).issubset(set(self.allowed_scopes))
        ):
            raise TokenError(error="invalid_target")
        access = secrets.token_urlsafe(48)
        refresh = secrets.token_urlsafe(48)
        now = int(time.time())
        self.access[access] = AccessToken(
            token=access,
            client_id=client_id,
            scopes=scopes,
            expires_at=now + _TOKEN_TTL,
            resource=resource,
            subject="local-owner",
        )
        self.refresh[refresh] = RefreshToken(
            token=refresh,
            client_id=client_id,
            scopes=scopes,
            expires_at=now + _REFRESH_TTL,
            resource=resource,
            subject="local-owner",
        )
        try:
            self._save_state()
        except Exception:
            self.access.pop(access, None)
            self.refresh.pop(refresh, None)
            raise
        return OAuthToken(
            access_token=access,
            token_type="Bearer",
            expires_in=_TOKEN_TTL,
            refresh_token=refresh,
            scope=" ".join(scopes),
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        existing = self.codes.pop(authorization_code.code, None)
        if existing is None or existing.client_id != client.client_id:
            raise TokenError(error="invalid_grant")
        if existing.expires_at <= time.time():
            raise TokenError(error="invalid_grant")
        try:
            return self._issue(existing.client_id, existing.scopes, existing.resource or "")
        except Exception:
            # A failed persistent write must not burn a one-use auth code.
            self.codes[authorization_code.code] = existing
            raise

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        self._cleanup()
        item = self.refresh.get(refresh_token)
        if item is None or item.client_id != client.client_id:
            return None
        return item

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        item = self.refresh.get(refresh_token.token)
        if item is None or item.client_id != client.client_id:
            raise TokenError(error="invalid_grant")
        if item.expires_at is not None and item.expires_at <= int(time.time()):
            raise TokenError(error="invalid_grant")
        scope = scopes or item.scopes
        if (
            "feishu:read" not in scope
            or not set(scope).issubset(set(item.scopes))
            or not set(scope).issubset(set(self.allowed_scopes))
        ):
            raise TokenError(error="invalid_scope")
        # A single durable snapshot transitions old -> new grants. Never
        # persist consumption separately, which can strand a client if disk
        # IO fails between two saves.
        self.refresh.pop(refresh_token.token, None)
        try:
            return self._issue(item.client_id, list(scope), item.resource or "")
        except Exception:
            self.refresh[refresh_token.token] = item
            raise

    async def load_access_token(self, token: str) -> AccessToken | None:
        self._cleanup()
        item = self.access.get(token)
        if item is None or item.resource != self.public_mcp_url:
            return None
        return item

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        self.access.pop(token.token, None)
        self.refresh.pop(token.token, None)
        self._save_state()
