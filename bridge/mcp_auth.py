"""MCP resource-server JWT validation (separate from Feishu user OAuth).

An external trusted OAuth issuer authenticates ChatGPT to this MCP server.
Feishu user tokens never leave the local OS vault.
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import jwt
from mcp.server.auth.provider import AccessToken, TokenVerifier

from .feishu import FeishuError


@dataclass(frozen=True)
class MCPAuthConfig:
    issuer: str
    jwks_url: str
    resource: str
    allowed_subject: str
    required_scope: str = "feishu:read"

    @classmethod
    def from_env(cls) -> "MCPAuthConfig":
        from dotenv import load_dotenv
        load_dotenv()
        out = cls(
            issuer=os.getenv("MCP_AUTH_ISSUER", "").strip(),
            jwks_url=os.getenv("MCP_AUTH_JWKS_URL", "").strip(),
            resource=os.getenv("MCP_PUBLIC_URL", "").strip(),
            allowed_subject=os.getenv("MCP_AUTH_ALLOWED_SUBJECT", "").strip(),
            required_scope=os.getenv("MCP_AUTH_REQUIRED_SCOPE", "feishu:read").strip(),
        )
        out.validate()
        return out

    def validate(self):
        urls = (
            ("MCP_AUTH_ISSUER", self.issuer),
            ("MCP_AUTH_JWKS_URL", self.jwks_url),
            ("MCP_PUBLIC_URL", self.resource),
        )
        for name, raw in urls:
            url = urlsplit(raw)
            if (
                url.scheme != "https" or not url.hostname
                or url.username or url.password or url.query or url.fragment
            ):
                raise FeishuError(f"{name} must be an HTTPS URL without credentials or query.")
        if not self.resource.endswith("/mcp"):
            raise FeishuError("MCP_PUBLIC_URL must be the exact HTTPS MCP endpoint ending in /mcp.")
        if not self.issuer.endswith("/"):
            raise FeishuError("MCP_AUTH_ISSUER must include its canonical trailing slash.")
        if urlsplit(self.jwks_url).hostname != urlsplit(self.issuer).hostname:
            raise FeishuError("JWKS URL must be hosted on the trusted issuer domain.")
        if not self.allowed_subject:
            raise FeishuError("MCP_AUTH_ALLOWED_SUBJECT must identify exactly one trusted user.")
        if not self.required_scope or any(c.isspace() for c in self.required_scope):
            raise FeishuError("MCP_AUTH_REQUIRED_SCOPE must be a single scope.")


class RestrictedJWTVerifier(TokenVerifier):
    """Verify signature, issuer, audience, expiry, scope and single-user subject.

    JWKS keys are downloaded only from the explicitly configured HTTPS issuer.
    No shared static bearer secret or unauthenticated fallback is supported.
    """

    def __init__(self, config: MCPAuthConfig):
        config.validate()
        self.config = config
        self._jwks = jwt.PyJWKClient(
            config.jwks_url, cache_jwk_set=True, lifespan=3600
        )

    def _validate(self, token: str) -> AccessToken | None:
        try:
            signing_key = self._jwks.get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token,
                signing_key,
                algorithms=["RS256"],
                issuer=self.config.issuer,
                audience=self.config.resource,
                options={"require": ["exp", "iss", "aud", "sub", "iat"]},
                leeway=30,
            )
            if claims.get("sub") != self.config.allowed_subject:
                return None
            scope_text = claims.get("scope", "")
            scopes = scope_text.split() if isinstance(scope_text, str) else []
            # Auth0 permissions may be a JSON list in access tokens.
            permissions = claims.get("permissions")
            if isinstance(permissions, list):
                scopes += [x for x in permissions if isinstance(x, str)]
            scopes = list(dict.fromkeys(scopes))
            if self.config.required_scope not in scopes:
                return None
            return AccessToken(
                token=token,
                client_id=str(claims.get("azp") or claims.get("client_id") or "oauth-client"),
                scopes=scopes,
                expires_at=int(claims["exp"]),
                resource=self.config.resource,
            )
        except (jwt.PyJWTError, jwt.PyJWKClientError, ValueError, TypeError):
            return None
        except Exception:
            # Fail closed also for JWKS HTTPS timeout/downtime or parsing errors.
            return None

    async def verify_token(self, token: str) -> AccessToken | None:
        if not isinstance(token, str) or not token or len(token) > 16000:
            return None
        return await asyncio.to_thread(self._validate, token)
