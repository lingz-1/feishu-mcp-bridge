"""Offline tests for external OAuth JWT verification, no JWKS network requests."""
import asyncio
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from bridge.feishu import FeishuError
from bridge.mcp_auth import MCPAuthConfig, RestrictedJWTVerifier


def cfg():
    return MCPAuthConfig(
        issuer="https://login.example.com/",
        jwks_url="https://login.example.com/.well-known/jwks.json",
        resource="https://mcp.example.com/mcp",
        allowed_subject="auth0|one-trusted-user",
        required_scope="feishu:read",
    )


def make_verifier():
    config = cfg()
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = RestrictedJWTVerifier(config)
    # Replace network key lookup with an in-memory public RSA key.
    verifier._jwks = SimpleNamespace(
        get_signing_key_from_jwt=lambda token: SimpleNamespace(key=private.public_key())
    )
    return verifier, private


def signed(private, **overrides):
    now = int(time.time())
    claims = {
        "iss": cfg().issuer,
        "aud": cfg().resource,
        "sub": cfg().allowed_subject,
        "iat": now - 30,
        "exp": now + 3600,
        "scope": "feishu:read",
        "azp": "chatgpt-oauth-client",
    }
    claims.update(overrides)
    return jwt.encode(claims, private, algorithm="RS256", headers={"kid": "test-key"})


def test_valid_jwt_accepted_with_exact_issuer_aud_sub_scope_and_exp():
    verifier, private = make_verifier()
    token = signed(private)
    result = asyncio.run(verifier.verify_token(token))
    assert result is not None
    assert result.client_id == "chatgpt-oauth-client"
    assert result.resource == cfg().resource
    assert "feishu:read" in result.scopes


@pytest.mark.parametrize("override", [
    {"iss": "https://other.example.com/"},
    {"aud": "https://another-resource.example.com/mcp"},
    {"sub": "auth0|another-user"},
    {"scope": "profile email"},
    {"exp": 1},
])
def test_invalid_jwt_claims_denied(override):
    verifier, private = make_verifier()
    assert asyncio.run(verifier.verify_token(signed(private, **override))) is None


def test_unsigned_token_denied():
    verifier, _ = make_verifier()
    assert asyncio.run(verifier.verify_token("not-a-valid-jwt")) is None
    assert asyncio.run(verifier.verify_token("")) is None


@pytest.mark.parametrize("change", [
    {"issuer": "http://login.example.com/"},
    {"jwks_url": "https://attacker.invalid/.well-known/jwks.json"},
    {"resource": "https://mcp.example.com/other"},
    {"allowed_subject": ""},
])
def test_misconfigured_auth_fails_closed(change):
    values = cfg().__dict__.copy()
    values.update(change)
    with pytest.raises(FeishuError):
        MCPAuthConfig(**values).validate()
