"""Transparent per-scope coverage report for the Feishu MCP bridge.

An admin-enabled Scope does NOT prove active user consent or successful API
operation. Many scopes map to several endpoints; some endpoints accept
alternative scopes. These classifications are intentionally conservative.
"""
from __future__ import annotations

from collections import Counter

from .cloud_scope_profiles import CLOUD_DOC_USER_SCOPES, CLOUD_DOC_TENANT_SCOPES
from .cloud_operations_catalog import OPERATIONS


def scope_report() -> dict:
    tools_by_scope: dict[str, list[str]] = {}
    for op in OPERATIONS:
        for scope in op.scopes:
            tools_by_scope.setdefault(scope, []).append("feishu_" + op.name)

    entries = []
    for scope in CLOUD_DOC_USER_SCOPES:
        if scope in ("drive:file:upload", "drive:file:download",
                     "docs:document.media:upload", "docs:document.media:download"):
            status = "bounded_binary_tool"
            note = "Named in-memory binary tools handle small files only; real provider test required."
        elif scope in ("docs:document:import", "docs:document:export",
                       "drive:export:readonly"):
            status = "async_json_with_bounded_binary"
            note = "Async tickets and small binary transfer are exposed; full large-file workflow remains unsupported."
        elif scope.startswith("slides:"):
            status = "slides_ai_json_unverified"
            note = "Named slides_ai XML operations exist; screenshots and large XML may exceed JSON size limits."
        elif scope in tools_by_scope:
            status = "named_json_tool"
            note = "Named tool is available; real Feishu API access remains unverified."
        elif scope.startswith(("mindnote:",)):
            status = "platform_api_not_confirmed"
            note = "The Feishu cloud-doc overview excludes Mindnote APIs."
        elif scope.startswith(("docs:event.", "docs:event:")):
            status = "event_receiver_opt_in"
            note = "Signed, encrypted callback exists, but must be enabled, configured and tested live."
        elif scope.startswith(("docs:document.media:", "drive:file:download")):
            status = "limited_media_tool"
            note = "Small binary media supported; not the full upload/download protocol."
        elif scope in ("drive:file:upload", "docs:document:import", "docs:document:export", "drive:export:readonly", "ccm:html:download"):
            status = "special_transport_not_complete"
            note = "Multipart/async import/export or binary API workflow needs a dedicated adapter."
        elif scope.startswith("slides:"):
            status = "json_gateway_only"
            note = "JSON API gateway exists; no separately validated Slides workflow."
        elif scope == "offline_access":
            status = "oauth_refresh"
            note = "Handled by existing persistent user OAuth; not a business tool."
        else:
            status = "json_gateway_only"
            note = "Generic documented JSON OpenAPI path can be attempted; endpoint not certified."
        entries.append({
            "scope": scope,
            "category": scope.split(":")[0],
            "identities": (["user", "tenant"] if scope in CLOUD_DOC_TENANT_SCOPES else ["user"]),
            "status": status,
            "named_tools": tools_by_scope.get(scope, []),
            "note": note,
        })

    stats = Counter(row["status"] for row in entries)
    return {
        "user_scopes_in_preset": len(CLOUD_DOC_USER_SCOPES),
        "tenant_scopes_in_catalog": len(CLOUD_DOC_TENANT_SCOPES),
        "named_json_operations": len(OPERATIONS),
        "statuses": dict(sorted(stats.items())),
        "scopes": entries,
        "disclaimer": (
            "This is a code-coverage report, NOT a list of permissions active "
            "on the tenant or a user token. App permissions, OAuth consent, "
            "resource access, and per-endpoint live testing are independent."
        ),
    }
