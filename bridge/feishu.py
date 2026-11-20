"""Minimal Feishu OpenAPI client (2026 OAuth v3, application identity).

No credentials or raw authentication responses are returned to MCP callers.
"""
from __future__ import annotations

import time
from threading import Lock
from typing import Any

import httpx

from .config import Config


class FeishuError(Exception):
    """Safe, user-readable API failure (never embeds tokens or secrets)."""


def _operation_name(path: str) -> str:
    """Constant operation names only: never expose internal Docx/Wiki IDs."""
    if path.startswith("/wiki/v2/spaces/") and path.endswith("/nodes"):
        return "Wiki list child nodes"
    if path == "/wiki/v2/spaces/get_node":
        return "Wiki get node"
    if path == "/wiki/v2/spaces":
        return "Wiki list spaces"
    if path.startswith("/wiki/v2/spaces/"):
        return "Wiki space operation"
    if path.startswith("/docx/v1/documents/"):
        return "Docx read"
    return "Feishu OpenAPI GET"


def _platform_code(payload: object) -> str:
    """Only numeric codes, never raw msg, request data or provider diagnostics."""
    if isinstance(payload, dict) and type(payload.get("code")) is int:
        return str(payload["code"])
    return "unavailable"


def _safe_json(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return None


class FeishuClient:
    AUTH_URL = "https://accounts.feishu.cn/oauth/v3/token"
    LEGACY_AUTH_URL = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
    API_URL = "https://open.feishu.cn/open-apis"

    def __init__(self, config: Config, transport: httpx.BaseTransport | None = None):
        self.config = config
        self.http = httpx.Client(timeout=20.0, transport=transport, follow_redirects=False)
        self._token = ""
        self._expires_at = 0.0
        self._lock = Lock()

    def close(self) -> None:
        self.http.close()

    def _verify_enabled(self) -> None:
        if not self.config.enabled:
            raise FeishuError("Feishu tools are disabled. Set FEISHU_ENABLED=true only in a trusted local environment.")
        if not self.config.app_id or not self.config.app_secret:
            raise FeishuError("Missing FEISHU_APP_ID or FEISHU_APP_SECRET in local .env.")

    def _access_token(self) -> str:
        self._verify_enabled()
        with self._lock:
            if self._token and time.monotonic() < self._expires_at:
                return self._token
            if self.config.auth_mode not in ("oauth_v3", "legacy"):
                raise FeishuError("Invalid FEISHU_AUTH_MODE: choose oauth_v3 or legacy.")
            try:
                if self.config.auth_mode == "legacy":
                    # Official compatibility endpoint for internal custom applications.
                    response = self.http.post(
                        self.LEGACY_AUTH_URL,
                        json={"app_id": self.config.app_id, "app_secret": self.config.app_secret},
                    )
                else:
                    response = self.http.post(
                        self.AUTH_URL,
                        data={"grant_type": "client_credentials"},
                        auth=(self.config.app_id, self.config.app_secret),
                    )
                response.raise_for_status()
                data = response.json()
            except httpx.HTTPStatusError as exc:
                # Do not echo response bodies: they can contain sensitive OAuth data.
                response = exc.response
                try:
                    body = response.json()
                except ValueError:
                    body = {}
                if not isinstance(body, dict):
                    body = {}
                # Only expose known OAuth error labels and numeric platform codes.
                # The server's raw error_description may contain sensitive text.
                allowed_labels = {
                    "invalid_scope", "invalid_client", "invalid_request",
                    "unauthorized_client", "unsupported_grant_type", "server_error",
                }
                error = body.get("error")
                safe_error = error if isinstance(error, str) and error in allowed_labels else "unknown"
                code = body.get("code")
                safe_code = code if type(code) is int else "unavailable"
                raise FeishuError(
                    f"Feishu OAuth returned HTTP {response.status_code}, "
                    f"error={safe_error}, code={safe_code}. "
                    "For invalid_scope, check that the app has published "
                    "application-identity scopes; no scope is explicitly requested by this bridge."
                ) from exc
            except httpx.TimeoutException as exc:
                raise FeishuError("Feishu OAuth request timed out; check your network and proxy.") from exc
            except httpx.ConnectError as exc:
                message = str(exc).lower()
                if "certificate_verify_failed" in message or "certificate verify failed" in message:
                    raise FeishuError(
                        "Feishu OAuth TLS certificate verification failed; check the proxy and CA trust."
                    ) from exc
                raise FeishuError(
                    "Feishu OAuth connection failed (ConnectError); check network, DNS, and proxy."
                ) from exc
            except httpx.RequestError as exc:
                raise FeishuError(
                    f"Feishu OAuth transport failed ({type(exc).__name__}); check proxy/network."
                ) from exc
            except ValueError as exc:
                raise FeishuError("Feishu OAuth returned invalid JSON.") from exc
            if not isinstance(data, dict):
                raise FeishuError("Feishu OAuth returned an unexpected response type.")
            token_key = "tenant_access_token" if self.config.auth_mode == "legacy" else "access_token"
            token = data.get(token_key)
            if data.get("code", 0) != 0 or not isinstance(token, str) or not token:
                # Only reveal protocol-level error codes; never return the raw body.
                error_code = data.get("code", data.get("error", "unknown"))
                safe_code = str(error_code)[:64]
                if not safe_code.replace("_", "").replace("-", "").isalnum():
                    safe_code = "unknown"
                raise FeishuError(f"Feishu authentication rejected the application (code={safe_code}).")
            self._token = token
            expiry = data.get("expire", 0) if self.config.auth_mode == "legacy" else data.get("expires_in", 0)
            try:
                ttl = int(expiry)
            except (TypeError, ValueError):
                ttl = 0
            self._expires_at = time.monotonic() + max(0, ttl - 90)
            return self._token

    def get(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        user_access_token: str | None = None,
    ) -> dict[str, Any]:
        """GET only. User access tokens must be supplied explicitly from local vault."""
        if user_access_token is None:
            token = self._access_token()
        else:
            self._verify_enabled()
            if not user_access_token:
                raise FeishuError("User token must be nonempty.")
            token = user_access_token
        operation = _operation_name(path)
        try:
            response = self.http.get(
                self.API_URL + path,
                params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.TimeoutException as exc:
            raise FeishuError(f"{operation}: network timeout. Check access to open.feishu.cn.") from exc
        except httpx.ConnectError as exc:
            detail = str(exc).lower()
            if "certificate_verify_failed" in detail or "certificate verify failed" in detail:
                raise FeishuError(f"{operation}: TLS certificate verification failed.") from exc
            raise FeishuError(f"{operation}: connection failed; check network or proxy.") from exc
        except httpx.RequestError as exc:
            raise FeishuError(
                f"{operation}: HTTP transport error ({type(exc).__name__})."
            ) from exc
        payload = _safe_json(response)
        if response.status_code >= 400:
            raise FeishuError(
                f"{operation}: HTTP {response.status_code}, "
                f"Feishu code={_platform_code(payload)}. "
                "For Wiki listing, check Wiki user scope and knowledge-space membership."
            )
        if not isinstance(payload, dict):
            raise FeishuError(f"{operation}: invalid or non-JSON API response.")
        if payload.get("code") != 0:
            raise FeishuError(
                f"{operation}: Feishu code={_platform_code(payload)}. "
                "Check the Wiki permission, space membership and authorized user."
            )
        data = payload.get("data")
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise FeishuError(f"{operation}: unexpected data response type.")
        return data

    def require_space(self, space_id: str) -> None:
        if not space_id or space_id not in self.config.allowed_space_ids:
            raise FeishuError("This knowledge-space ID is not in FEISHU_ALLOWED_SPACE_IDS.")

    def require_document(self, document_id: str) -> None:
        if not document_id or document_id not in self.config.allowed_document_ids:
            raise FeishuError("This document ID is not in FEISHU_ALLOWED_DOCUMENT_IDS.")

    def list_spaces(self, page_token: str = "") -> dict[str, Any]:
        """Space listing exposes only explicitly permitted spaces."""
        if not self.config.allowed_space_ids:
            raise FeishuError("No allowed Wiki space IDs configured.")
        params = {"page_size": 50}
        if page_token:
            params["page_token"] = page_token
        data = self.get("/wiki/v2/spaces", params=params)
        data["items"] = [
            item for item in data.get("items", [])
            if item.get("space_id") in self.config.allowed_space_ids
        ]
        return data

    def list_nodes(self, space_id: str, parent_node_token: str = "", page_token: str = "") -> dict[str, Any]:
        self.require_space(space_id)
        params = {"page_size": 50}
        if parent_node_token:
            params["parent_node_token"] = parent_node_token
        if page_token:
            params["page_token"] = page_token
        data = self.get(f"/wiki/v2/spaces/{space_id}/nodes", params=params)
        # Return safe navigation metadata only; do not return document content.
        return {
            "items": [
                {key: item.get(key) for key in ("title", "node_token", "obj_token", "obj_type", "has_child")}
                for item in data.get("items", [])
            ],
            "has_more": bool(data.get("has_more", False)),
            "page_token": data.get("page_token", ""),
        }

    def read_document(self, document_id: str, page_token: str = "") -> dict[str, Any]:
        self.require_document(document_id)
        params = {"page_size": 100}
        if page_token:
            params["page_token"] = page_token
        data = self.get(f"/docx/v1/documents/{document_id}/blocks", params=params)
        return {
            "document_id": document_id,
            "items": data.get("items", []),
            "has_more": bool(data.get("has_more", False)),
            "page_token": data.get("page_token", ""),
        }
