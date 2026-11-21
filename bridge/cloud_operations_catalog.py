"""Named Feishu cloud-document operations for GPT discovery.

This is an audited, bounded set of documented JSON OpenAPI endpoints,
not a claim that every API sharing a scope has a wrapper. Each tool
automatically routes reads directly and mutations through the exact same
one-time chat confirmation gate as feishu_api_preview_write.

The generic feishu_api_* tools remain the escape hatch for other documented
JSON endpoints. Streaming, multipart, subscription callbacks, and interfaces
not publicly supported are tracked separately in the feature matrix.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .feishu import FeishuError

_RESOURCE = re.compile(r"^[A-Za-z0-9_!:$.,@~()+-]{1,150}$")
_KEY = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class Operation:
    name: str
    method: str
    template: str
    description: str
    scopes: tuple[str, ...]
    risk: str = "normal"

    @property
    def family(self) -> str:
        return self.template.split("/")[1]

    @property
    def placeholders(self) -> tuple[str, ...]:
        return tuple(re.findall(r"\{([a-z_]+)\}", self.template))


def _o(name: str, method: str, template: str, description: str,
       scope: str, risk: str = "normal") -> Operation:
    return Operation(name, method, template, description, (scope,), risk)


OPERATIONS = (
    # Modern Docs: blocks, structured editing, document creation and revision.
    _o("docx_get_document", "GET", "/docx/v1/documents/{document_id}",
       "Read title/revision of a modern document", "docx:document:readonly"),
    _o("docx_list_blocks", "GET", "/docx/v1/documents/{document_id}/blocks",
       "Read document blocks with page_size and page_token", "docx:document:readonly"),
    _o("docx_get_block", "GET", "/docx/v1/documents/{document_id}/blocks/{block_id}",
       "Read one structured document block", "docx:document:readonly"),
    _o("docx_create_document", "POST", "/docx/v1/documents",
       "Preview creating a modern document in a folder", "docx:document:create"),
    _o("docx_append_blocks", "POST",
       "/docx/v1/documents/{document_id}/blocks/{block_id}/children",
       "Preview appending structured children to a Docx block", "docx:document:write_only"),
    _o("docx_update_block", "PATCH",
       "/docx/v1/documents/{document_id}/blocks/{block_id}",
       "Preview updating one Docx block using an update_* body", "docx:document:write_only"),
    _o("docx_delete_child_blocks", "DELETE",
       "/docx/v1/documents/{document_id}/blocks/{block_id}/children/batch_delete",
       "Preview deleting a specified child-block range", "docx:document:write_only", "destructive"),

    # Wiki: browser, nodes and space membership.
    _o("wiki_list_spaces", "GET", "/wiki/v2/spaces",
       "List accessible Wiki spaces", "wiki:space:read"),
    _o("wiki_list_nodes", "GET", "/wiki/v2/spaces/{space_id}/nodes",
       "List Wiki nodes in a selected space or parent", "wiki:node:read"),
    _o("wiki_create_node", "POST", "/wiki/v2/spaces/{space_id}/nodes",
       "Preview creating or attaching a Wiki node", "wiki:node:create"),
    _o("wiki_update_node_title", "POST",
       "/wiki/v2/spaces/{space_id}/nodes/{node_token}/update_title",
       "Preview renaming a Wiki node", "wiki:node:update"),
    _o("wiki_list_members", "GET", "/wiki/v2/spaces/{space_id}/members",
       "List Wiki space members", "wiki:member:retrieve"),
    _o("wiki_add_member", "POST", "/wiki/v2/spaces/{space_id}/members",
       "Preview adding a Wiki member or manager", "wiki:member:create", "permissions"),

    # Base (Bitable): apps, tables, views, fields, and records.
    _o("base_create_app", "POST", "/bitable/v1/apps",
       "Preview creating a Base app", "bitable:app"),
    _o("base_list_tables", "GET", "/bitable/v1/apps/{app_token}/tables",
       "List Base tables", "bitable:app:readonly"),
    _o("base_create_table", "POST", "/bitable/v1/apps/{app_token}/tables",
       "Preview creating a Base table", "bitable:app"),
    _o("base_list_views", "GET", "/bitable/v1/apps/{app_token}/tables/{table_id}/views",
       "List views of a Base table", "bitable:app:readonly"),
    _o("base_list_fields", "GET", "/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
       "List Base field definitions", "bitable:app:readonly"),
    _o("base_create_field", "POST", "/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
       "Preview creating a Base field", "bitable:app"),
    _o("base_update_field", "PUT", "/bitable/v1/apps/{app_token}/tables/{table_id}/fields/{field_id}",
       "Preview modifying one Base field", "bitable:app"),
    _o("base_delete_field", "DELETE", "/bitable/v1/apps/{app_token}/tables/{table_id}/fields/{field_id}",
       "Preview deleting one Base field (data loss risk)", "bitable:app", "destructive"),
    _o("base_list_records", "GET", "/bitable/v1/apps/{app_token}/tables/{table_id}/records",
       "List Base table records with pagination", "bitable:app:readonly"),
    _o("base_create_record", "POST", "/bitable/v1/apps/{app_token}/tables/{table_id}/records",
       "Preview creating a Base record; body includes fields", "bitable:app"),
    _o("base_batch_create_records", "POST", "/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_create",
       "Preview bulk creation of Base records; body includes records", "bitable:app"),
    _o("base_batch_update_records", "POST", "/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_update",
       "Preview bulk update of Base records", "bitable:app"),
    _o("base_update_record", "PUT", "/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}",
       "Preview updating one Base record", "bitable:app"),
    _o("base_delete_record", "DELETE", "/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}",
       "Preview deleting one Base record", "bitable:app", "destructive"),

    # Sheets: metadata, sheet definitions, cells and filters.
    _o("sheets_create_spreadsheet", "POST", "/sheets/v3/spreadsheets",
       "Preview creating an online spreadsheet", "sheets:spreadsheet:create"),
    _o("sheets_get_spreadsheet", "GET", "/sheets/v3/spreadsheets/{spreadsheet_token}",
       "Read spreadsheet metadata", "sheets:spreadsheet:read"),
    _o("sheets_list_sheets", "GET", "/sheets/v3/spreadsheets/{spreadsheet_token}/sheets/query",
       "List worksheets and properties", "sheets:spreadsheet:read"),
    _o("sheets_get_cells", "GET", "/sheets/v2/spreadsheets/{spreadsheet_token}/values/{range}",
       "Read a cell range such as SheetId!A1:C20", "sheets:spreadsheet:read"),
    _o("sheets_set_cells", "PUT", "/sheets/v2/spreadsheets/{spreadsheet_token}/values",
       "Preview writing cells to a spreadsheet", "sheets:spreadsheet:write_only"),
    _o("sheets_batch_update_cells", "POST", "/sheets/v2/spreadsheets/{spreadsheet_token}/values_batch_update",
       "Preview updating multiple cell ranges", "sheets:spreadsheet:write_only"),
    _o("sheets_get_filter", "GET",
       "/sheets/v3/spreadsheets/{spreadsheet_token}/sheets/{sheet_id}/filter",
       "Read a worksheet filter", "sheets:spreadsheet:read"),
    _o("sheets_create_filter", "POST",
       "/sheets/v3/spreadsheets/{spreadsheet_token}/sheets/{sheet_id}/filter",
       "Preview creation of a worksheet filter", "sheets:spreadsheet:write_only"),

    # Drive: folder listing, metadata, statistics, comments and permissions.
    _o("drive_get_root_folder", "GET", "/drive/explorer/v2/root_folder/meta",
       "Read current user's or app's root folder", "drive:drive:readonly"),
    _o("drive_list_folder", "GET",
       "/drive/explorer/v2/folder/{folder_token}/children",
       "List documents and subfolders under a folder", "drive:drive:readonly"),
    _o("drive_batch_get_metadata", "POST", "/drive/v1/metas/batch_query",
       "Preview a metadata lookup (non-GET API); no document mutation", "drive:drive.metadata:readonly"),
    _o("drive_get_statistics", "GET", "/drive/v1/files/{file_token}/statistics",
       "Get file statistics with required file_type query", "drive:file:view_record:readonly"),
    _o("docs_list_comments", "GET", "/drive/v1/files/{file_token}/comments",
       "List whole-document comments", "docs:document.comment:read"),
    _o("docs_get_comment", "GET", "/drive/v1/files/{file_token}/comments/{comment_id}",
       "Read a document comment", "docs:document.comment:read"),
    _o("docs_create_comment", "POST", "/drive/v1/files/{file_token}/comments",
       "Preview adding a whole-document comment", "docs:document.comment:create"),
    _o("docs_delete_comment", "DELETE", "/drive/v1/files/{file_token}/comments/{comment_id}",
       "Preview deleting a comment", "docs:document.comment:delete", "destructive"),
    _o("docs_list_permission_members", "GET", "/drive/v1/permissions/{token}/members",
       "List file collaborators with type query", "docs:permission.member:readonly"),
    _o("docs_add_permission_member", "POST", "/drive/v1/permissions/{token}/members",
       "Preview granting document access to a user/app", "docs:permission.member:create", "permissions"),
    _o("docs_transfer_owner", "POST",
       "/drive/v1/permissions/{token}/members/transfer_owner",
       "Preview transfer of cloud-document ownership", "docs:permission.member:transfer", "critical"),
    _o("docs_get_permission_settings", "GET", "/drive/v1/permissions/{token}/public",
       "Read cloud-document sharing settings", "docs:permission.setting:read"),
    _o("docs_update_permission_settings", "PATCH", "/drive/v1/permissions/{token}/public",
       "Preview editing cloud-document sharing settings", "docs:permission.setting:write_only", "permissions"),
    # Readable comment replies and version metadata.
    _o("docs_list_comment_replies", "GET",
       "/drive/v1/files/{file_token}/comments/{comment_id}/replies",
       "Read replies to a document comment", "docs:document.comment:read"),
    _o("docs_create_comment_reply", "POST",
       "/drive/v1/files/{file_token}/comments/{comment_id}/replies",
       "Preview replying to a comment", "docs:document.comment:create"),
    _o("docs_delete_comment_reply", "DELETE",
       "/drive/v1/files/{file_token}/comments/{comment_id}/replies/{reply_id}",
       "Preview deleting a comment reply", "docs:document.comment:delete", "destructive"),
    # Two Feishu document event/notification subscription mechanisms.
    # Open Platform event callbacks must also be configured separately.
    _o("docs_subscribe_file_events", "POST",
       "/drive/v1/files/{file_token}/subscribe",
       "Preview subscription to changes for an owned cloud document",
       "docs:event:subscribe"),
    _o("docs_create_comment_subscription", "POST",
       "/drive/v1/files/{file_token}/subscriptions",
       "Preview subscription to comment notifications",
       "docs:document.subscription"),
    _o("docs_list_comment_subscriptions", "GET",
       "/drive/v1/files/{file_token}/subscriptions",
       "List existing document comment subscriptions",
       "docs:document.subscription:read"),
    # Whiteboard node API (no board-level API)
    _o("board_list_nodes", "GET", "/board/v1/whiteboards/{whiteboard_id}/nodes",
       "List whiteboard nodes", "board:whiteboard:node:read"),
    _o("board_create_nodes", "POST", "/board/v1/whiteboards/{whiteboard_id}/nodes",
       "Preview creating whiteboard nodes", "board:whiteboard:node:create"),
    _o("board_delete_nodes", "DELETE",
       "/board/v1/whiteboards/{whiteboard_id}/nodes/batch_delete",
       "Preview deleting whiteboard nodes", "board:whiteboard:node:delete", "destructive"),
)


def render_path(operation: Operation, identifiers: dict) -> str:
    if not isinstance(identifiers, dict):
        raise FeishuError("Resource identifiers must be a JSON object.")
    required = set(operation.placeholders)
    if set(identifiers) != required:
        raise FeishuError(
            "This operation needs exactly these path identifiers: "
            + ", ".join(sorted(required))
        )
    path = operation.template
    for key in operation.placeholders:
        value = identifiers[key]
        if not isinstance(value, str) or not _RESOURCE.fullmatch(value):
            raise FeishuError(f"Invalid resource identifier: {key}.")
        path = path.replace("{" + key + "}", value)
    return path


def describe_operations() -> list[dict]:
    return [
        {
            "tool": "feishu_" + op.name,
            "method": op.method,
            "path": op.template,
            "scope_hint": op.scopes[0],
            "risk": op.risk,
        }
        for op in OPERATIONS
    ]


def install_catalog_tools(mcp, api, *, caller_identity, safe):
    """Register named tools, using the *same* API and approvals as the gateway."""
    registered = set()
    for op in OPERATIONS:
        if not _KEY.fullmatch(op.name) or op.name in registered:
            raise AssertionError("Invalid/duplicate advanced Feishu operation name.")
        registered.add(op.name)

        # Factory keeps the public signature stable (no internal _op argument).
        def make_tool(selected: Operation):
            from .mcp_advanced_api import parse_json_object

            def invoke(
                identifiers_json: str = "{}",
                params_json: str = "{}",
                body_json: str = "{}",
                identity: str = "user",
            ) -> dict:
                """Operate on a verified Feishu cloud-document OpenAPI endpoint."""
                def action():
                    ids = parse_json_object(identifiers_json, label="identifiers")
                    path = render_path(selected, ids)
                    params = parse_json_object(params_json, label="params")
                    body = parse_json_object(body_json, label="body")
                    if selected.method == "GET":
                        caller_identity()
                        if body:
                            raise FeishuError("GET operation must have an empty body.")
                        return api.call("GET", path, params=params, identity=identity)
                    return api.prepare(
                        method=selected.method, path=path, params=params,
                        body=body, identity=identity,
                        owner=caller_identity(writing=True),
                    )
                return safe(action)

            invoke.__name__ = "feishu_" + selected.name
            invoke.__qualname__ = invoke.__name__
            invoke.__doc__ = (
                selected.description + "\n\n"
                + "Method: " + selected.method + " " + selected.template
                + "\nRequired path identifiers: "
                + (", ".join(selected.placeholders) if selected.placeholders else "none")
                + "\nScope hint: " + selected.scopes[0]
                + "\nRisk: " + selected.risk + ". "
                + ("Runs a read immediately." if selected.method == "GET"
                   else "PREVIEW ONLY; call feishu_api_execute_confirmed_write "
                        "after the user separately approves.")
                + "\nArguments: identifiers_json is a JSON map of path placeholders;"
                  " params_json and body_json use the exact Feishu API schema."
            )
            return invoke

        mcp.tool()(make_tool(op))
