"""Opt-in cloud-document OpenAPI gateway with per-request safety gates.

Not a new Feishu permission grant. OpenAPI still enforces the identity's
scopes and resource ACLs. This tool only accepts Feishu document-family
relative paths, never an arbitrary URL or hostname. Read calls run directly;
ALL non-GET calls require a separate, explicit user chat confirmation bound
to the same authenticated MCP OAuth client, with one-time short-lived plans.

Advanced access is OFF by default. This gateway is intended for a single
trusted user's own Feishu resources, NOT unreviewed tenant-wide automation.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from threading import Lock

import httpx

from .feishu import FeishuError

# A conservative allowlist of public *cloud document* API families.
# Does not expose application management, chat, people, credentials or auth.
_FAMILIES = frozenset({
    "docx", "docs", "drive", "wiki", "sheets", "bitable",
    "slides", "slides_ai", "board", "mindnote", "space", "ccm",
})
_PATH_COMPONENT = re.compile(r"^[A-Za-z0-9_!:$.,@~()+-]{1,180}$")
_QUERY_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,60}$")
_TTL = 300
_MAX_RESPONSE = 75000
_MAX_REQUEST = 50000


def _enabled(key: str) -> bool:
    return os.getenv(key, "false").strip().lower() == "true"

def _config_alignment() -> dict:
    """Safe diagnostic: compare local config flags with effective process flags."""
    from dotenv import dotenv_values
    from .runtime_paths import ROOT
    path = ROOT / ".env"
    if not path.is_file():
        return {"config_file_found": False, "configuration_out_of_sync": None}
    try:
        stored = dotenv_values(path)
    except (OSError, UnicodeError, ValueError):
        return {"config_file_found": True, "configuration_readable": False}
    keys = ("FEISHU_ADVANCED_API_ENABLED", "FEISHU_ADVANCED_TENANT_ENABLED")
    flags = {key: (stored.get(key) or "false").strip().lower() == "true"
             for key in keys}
    scopes = (stored.get("FEISHU_USER_SCOPES") or "").split()
    out_of_sync = (
        any(value != _enabled(key) for key, value in flags.items())
        or scopes != os.getenv("FEISHU_USER_SCOPES", "").split()
    )
    return {
        "config_file_found": True,
        "configuration_readable": True,
        "saved_advanced_enabled": flags["FEISHU_ADVANCED_API_ENABLED"],
        "saved_tenant_enabled": flags["FEISHU_ADVANCED_TENANT_ENABLED"],
        "saved_user_scope_count": len(scopes),
        "configuration_out_of_sync": out_of_sync,
        "action_if_out_of_sync": (
            "Restart this MCP process or check that the right installation "
            "and local Windows user were launched."
        ) if out_of_sync else "",
    }


def validate_path(path: str) -> str:
    """Accept only documented Feishu cloud-document route families."""
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 512:
        raise FeishuError("Use a relative Feishu OpenAPI document path beginning with '/'.")
    # No URL/host/query/fragment, encoded slashes, traversal or malformed segments.
    if "//" in path or "?" in path or "#" in path or "%" in path or "\\" in path:
        raise FeishuError("Invalid API path. Pass query parameters separately as JSON.")
    segments = path[1:].split("/")
    if (len(segments) < 2 or segments[0] not in _FAMILIES
        or any(part in (".", "..") or not _PATH_COMPONENT.fullmatch(part)
               for part in segments)):
        raise FeishuError("Only Feishu cloud-document API families are allowed.")
    return path


def validate_params(params: dict | None) -> dict:
    if params is None:
        return {}
    if not isinstance(params, dict) or len(params) > 30:
        raise FeishuError("API query parameters must be a small JSON object.")
    validated = {}
    for key, value in params.items():
        if not isinstance(key, str) or not _QUERY_KEY.fullmatch(key):
            raise FeishuError("Invalid API query parameter name.")
        if not isinstance(value, (str, int, float, bool)) and value is not None:
            raise FeishuError("API query values must be scalar strings/numbers/booleans.")
        if isinstance(value, str) and len(value) > 2500:
            raise FeishuError("API query value is too large.")
        validated[key] = value
    return validated


def parse_json_object(raw: str, *, label: str) -> dict:
    if not isinstance(raw, str) or len(raw) > _MAX_REQUEST:
        raise FeishuError(f"{label} JSON must be a bounded object.")
    try:
        result = json.loads(raw) if raw.strip() else {}
    except ValueError as exc:
        raise FeishuError(f"Invalid {label} JSON.") from exc
    if not isinstance(result, dict):
        raise FeishuError(f"{label} must be a JSON object.")
    return result


class AdvancedDocumentAPI:
    def __init__(self, service):
        self.service = service
        self._pending: dict[str, dict] = {}
        self._lock = Lock()

    def _require(self, *, writing: bool = False, identity: str = "user") -> None:
        if not _enabled("FEISHU_ADVANCED_API_ENABLED"):
            raise FeishuError(
                "Advanced Feishu OpenAPI tools are disabled. "
                "Enable advanced document API in the local GUI first."
            )
        if identity not in ("user", "tenant"):
            raise FeishuError("identity must be 'user' or 'tenant'.")
        if identity == "tenant" and not _enabled("FEISHU_ADVANCED_TENANT_ENABLED"):
            raise FeishuError("Tenant-identity advanced API is disabled locally.")
        if writing and not _enabled("FEISHU_MCP_WRITE_ENABLED"):
            raise FeishuError("MCP writing is disabled in local configuration.")

    def call(self, method: str, path: str, *,
             params: dict | None = None, body: dict | None = None,
             identity: str = "user") -> dict:
        writing = method != "GET"
        self._require(writing=writing, identity=identity)
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            raise FeishuError("Unsupported HTTP method.")
        path = validate_path(path)
        params = validate_params(params)
        if body is not None and not isinstance(body, dict):
            raise FeishuError("API request body must be a JSON object.")
        if method == "GET" and body:
            raise FeishuError("GET requests cannot have a body.")
        if len(json.dumps(body or {}, ensure_ascii=False)) > _MAX_REQUEST:
            raise FeishuError("API request body exceeds the size limit.")
        # USER and TENANT are intentionally independent; neither can silently
        # fall back to the other when scopes or ACLs reject an operation.
        token = (self.service.token() if identity == "user"
                 else self.service.client._access_token())
        try:
            response = self.service.client.http.request(
                method,
                self.service.client.API_URL + path,
                headers={"Authorization": "Bearer " + token},
                params=params,
                json=body if method != "GET" else None,
                timeout=25.0,
            )
        except httpx.RequestError as exc:
            raise FeishuError(
                "Feishu request transport failed; write outcome may be unknown. "
                "Inspect the target before retrying."
            ) from exc
        try:
            payload = response.json()
        except ValueError as exc:
            # A non-JSON 404 commonly means that a configured OpenAPI route
            # doesn't exist. Report metadata, NEVER the response body (which
            # could contain tokens, document content or a proxy error page).
            media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            safe_type = media_type if media_type in (
                "application/json", "text/html", "text/plain",
                "application/problem+json",
            ) else "other"
            raise FeishuError(
                f"Feishu API returned non-JSON: HTTP {response.status_code}, "
                f"content_type={safe_type}. Check the API route and method "
                "before checking document permissions."
            ) from exc
        safe_code = (payload.get("code") if isinstance(payload, dict)
                     and type(payload.get("code")) is int else "unavailable")
        if response.status_code < 200 or response.status_code >= 300 or safe_code != 0:
            raise FeishuError(
                f"Feishu API failed: HTTP {response.status_code}, code={safe_code}. "
                "Check the actual token scope, resource ACL and endpoint inputs."
            )
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        if len(json.dumps(data, ensure_ascii=False, default=str)) > _MAX_RESPONSE:
            raise FeishuError(
                "Result exceeds the safe response size; narrow your query or use pagination."
            )
        return {"ok": True, "method": method, "path": path, "data": data}

    def prepare(self, *, method: str, path: str, params: dict, body: dict,
                identity: str, owner: str) -> dict:
        self._require(writing=True, identity=identity)
        if not owner:
            raise FeishuError("Authenticated MCP caller identity is required.")
        if method not in ("POST", "PUT", "PATCH", "DELETE"):
            raise FeishuError("Only non-GET mutations need confirmation.")
        path = validate_path(path)
        params = validate_params(params)
        if not isinstance(body, dict) or len(
            json.dumps(body, ensure_ascii=False)
        ) > _MAX_REQUEST:
            raise FeishuError("Mutation body must be a bounded JSON object.")
        plan_id = secrets.token_urlsafe(32)
        record = {
            "owner": owner, "method": method, "path": path,
            "params": params, "body": body, "identity": identity,
            "expires_at": time.time() + _TTL,
        }
        with self._lock:
            self._pending = {k: v for k, v in self._pending.items()
                             if v["expires_at"] > time.time()}
            if len(self._pending) >= 10:
                raise FeishuError("Too many pending advanced API approvals.")
            self._pending[plan_id] = record
        return {
            "status": "awaiting_explicit_chat_confirmation",
            "plan_id": plan_id,
            "identity": identity, "method": method, "path": path,
            "params": params, "body": body,
            "expires_in_seconds": _TTL,
            "instruction": (
                "Show the precise endpoint, identity and JSON payload to the user. "
                "Require a NEW, affirmative message approving THIS specific write. "
                "Do not call execute from the initial request alone."
            ),
        }

    def execute(self, plan_id: str, *, confirmed: bool, owner: str) -> dict:
        if confirmed is not True or not owner or not isinstance(plan_id, str):
            raise FeishuError("Separate explicit chat confirmation is required.")
        with self._lock:
            record = self._pending.get(plan_id)
            if not record or record["owner"] != owner:
                raise FeishuError("No matching advanced API plan for this MCP client.")
            if record["expires_at"] <= time.time():
                self._pending.pop(plan_id, None)
                raise FeishuError("Advanced API plan expired; preview again.")
            self._pending.pop(plan_id)  # single-use even if API fails
        return self.call(
            record["method"], record["path"], params=record["params"],
            body=record["body"], identity=record["identity"],
        )


def install_advanced_api_tools(mcp, service, *, require_http_auth: bool):
    api = AdvancedDocumentAPI(service)

    def caller_identity(*, writing: bool = False) -> str:
        if not require_http_auth:
            # Local stdio mode; trusted operator controls physical OS session.
            return "local-stdio"
        from mcp.server.auth.middleware.auth_context import get_access_token
        grant = get_access_token()
        scope = set(getattr(grant, "scopes", None) or []) if grant else set()
        if not grant or not getattr(grant, "client_id", None) or "feishu:read" not in scope:
            raise FeishuError("Authenticated MCP read session required.")
        if writing and "feishu:write" not in scope:
            raise FeishuError("Reconnect MCP with feishu:write before editing.")
        return f"{grant.client_id}:{getattr(grant, 'subject', '')}"

    def safe(action):
        try:
            return action()
        except FeishuError as exc:
            return {"error": str(exc)}
        except (ValueError, KeyError, TypeError, AttributeError):
            return {"error": "Invalid arguments; no operation was authorized."}

    from .cloud_operations_catalog import (
        describe_operations, install_catalog_tools,
    )

    @mcp.tool()
    def feishu_api_scope_coverage() -> dict:
        """Audit every configured cloud-document user Scope against MCP support.

        Includes named JSON operation mapping, generic API-only coverage,
        bounded media support, and feature gaps such as event receivers.
        Never implies the current Feishu user/tenant token granted a scope.
        """
        from .cloud_scope_audit import scope_report
        return safe(lambda: (caller_identity(), scope_report())[1])

    @mcp.tool()
    def feishu_api_list_operations() -> dict:
        """List named Feishu cloud-document APIs, their route and scope hint.

        These are discoverable GPT tools; other JSON OpenAPI endpoints still
        need feishu_api_read or feishu_api_preview_write.
        This does not claim all scopes are currently granted.
        """
        return safe(lambda: (
            caller_identity(),
            {
                "count": len(describe_operations()),
                "operations": describe_operations(),
                "warning": "A named tool is not proof that Feishu granted access.",
            },
        )[1])

    @mcp.tool()
    def feishu_event_recent(limit: int = 20) -> dict:
        """Read recent signed Feishu document events from in-memory buffer.

        Events arrive at https://MCP-DOMAIN/feishu/events only after the
        operator enables the callback and configures the Feishu application.
        Never changes documents in response to an event.
        """
        from .cloud_events import RECEIVER
        return safe(lambda: (caller_identity(), RECEIVER.recent(limit))[1])

    @mcp.tool()
    def feishu_api_capabilities() -> dict:
        """See whether advanced cloud document APIs are opted in.

        Supported document families: docx, docs, wiki, drive, sheets, bitable,
        slides, board, mindnote, space. OpenAPI still enforces real Feishu
        user/tenant scopes. Tool availability never guarantees an API grant.
        """
        def run():
            caller_identity()
            return {
                "advanced_enabled": _enabled("FEISHU_ADVANCED_API_ENABLED"),
                "tenant_enabled": _enabled("FEISHU_ADVANCED_TENANT_ENABLED"),
                "mutation_enabled": _enabled("FEISHU_MCP_WRITE_ENABLED"),
                "api_families": sorted(_FAMILIES),
                "user_scopes_requested_in_config":
                    os.getenv("FEISHU_USER_SCOPES", "").split(),
                "config_alignment": _config_alignment(),
                "note": (
                    "Configured scopes are not proof of an active user grant. "
                    "Use the GUI's Reauthorize Feishu action after changing scopes."
                ),
            }
        return safe(run)

    @mcp.tool()
    def feishu_api_read(path: str, params_json: str = "{}",
                        identity: str = "user") -> dict:
        """Read an OpenAPI endpoint under approved cloud-document families.

        Provide relative path (e.g. /bitable/v1/apps/APP/tables);
        params_json is a JSON object. GET only. This is an explicit opt-in
        advanced feature, potentially broader than FEISHU_ALLOWED_SPACE_IDS;
        it obeys the chosen Feishu identity's own scopes and resource ACL.
        """
        return safe(lambda: (
            caller_identity(),
            api.call("GET", path,
                     params=parse_json_object(params_json, label="query"),
                     identity=identity),
        )[1])

    @mcp.tool()
    def feishu_api_preview_write(method: str, path: str,
                                 body_json: str = "{}",
                                 params_json: str = "{}",
                                 identity: str = "user") -> dict:
        """Preview an advanced cloud-document API mutation WITHOUT executing.

        POST/PUT/PATCH/DELETE only. Supply a documented Feishu relative API
        path and JSON payload. Never infer approval from this initial request.
        This is for own/authorized resources; do not use arbitrary URLs.
        """
        return safe(lambda: api.prepare(
            method=method.upper(), path=path,
            params=parse_json_object(params_json, label="query"),
            body=parse_json_object(body_json, label="body"),
            identity=identity, owner=caller_identity(writing=True),
        ))

    @mcp.tool()
    def feishu_api_execute_confirmed_write(plan_id: str,
                                            confirmed: bool = False) -> dict:
        """Execute a ONE-USE preview after NEW explicit user confirmation.

        Confirm the exact method/path/identity/body with the user in chat.
        May change/delete/share data; no automatic retries or silent fallbacks.
        """
        return safe(lambda: api.execute(
            plan_id, confirmed=confirmed, owner=caller_identity(writing=True),
        ))

    # Per-category named tools use this same authenticated and revision-safe
    # (for existing Wiki tools) API adapter and one-time mutation preview gate.
    install_catalog_tools(
        mcp, api, caller_identity=caller_identity, safe=safe,
    )

    from .cloud_media_tools import install_media_tools
    install_media_tools(
        mcp, service, caller_identity=caller_identity, safe=safe,
    )
