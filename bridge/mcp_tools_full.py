"""Full Feishu knowledge-base MCP toolbox: scoped reads and locally approved writes.

Feishu token stays in the OS vault. Remote HTTP MUST use verified OAuth,
while the stdio mode is intended for a trusted local client only.
"""
from __future__ import annotations

import json
import os

from .doc_operations import FeishuDocService
from .feishu import FeishuError
from .markdown_blocks import markdown_to_blocks
from .user_reader import UserDocumentReader
from .write_gate import WritePlanGate


def install_document_tools(mcp, service: FeishuDocService, *, require_http_auth: bool):
    gate = WritePlanGate(service)

    def auth():
        if require_http_auth:
            from mcp.server.auth.middleware.auth_context import get_access_token
            if get_access_token() is None:
                raise FeishuError("Authenticated MCP session required.")

    def safe(action):
        try:
            auth()
            return action()
        except (FeishuError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            # Never output credentials or raw provider responses.
            if isinstance(exc, FeishuError):
                return {"error": str(exc)}
            return {"error": "Invalid tool arguments or JSON payload."}

    def parse_json(text: str):
        if not isinstance(text, str) or len(text) > 200000:
            raise FeishuError("JSON payload too large.")
        return json.loads(text)

    @mcp.tool()
    def connection_status() -> str:
        """Check authenticated/read-only or write-enabled Feishu bridge status."""
        auth()
        enabled = os.getenv("FEISHU_MCP_WRITE_ENABLED", "false").lower() == "true"
        return (
            "Feishu Knowledge MCP online. User-token read tools ready. "
            + ("Write preview/approval tools enabled." if enabled else "Writes disabled by default.")
        )

    @mcp.tool()
    def read_test_document(page_token: str = "") -> dict:
        """Read only the locally configured FEISHU_DOC_URL test document."""
        def run():
            reader = UserDocumentReader(
                service.config, service.manager, service.client,
                test_document_url=os.getenv("FEISHU_DOC_URL", ""),
            )
            return reader.read_test_document(page_token)
        return safe(run)

    @mcp.tool()
    def list_wikis(page_token: str = "") -> dict:
        """List Wiki spaces explicitly allowed in FEISHU_ALLOWED_SPACE_IDS."""
        return safe(lambda: service.list_spaces(page_token))

    @mcp.tool()
    def list_wiki_nodes(
        space_id: str, parent_node_token: str = "", page_token: str = ""
    ) -> dict:
        """List child nodes in an allowlisted Wiki space or parent."""
        return safe(lambda: service.list_nodes(space_id, parent_node_token, page_token))

    @mcp.tool()
    def search_wiki(query: str, page_token: str = "") -> dict:
        """Search readable Wiki nodes; filter results to allowlisted spaces."""
        return safe(lambda: service.search_wiki(query, page_token))

    @mcp.tool()
    def resolve_wiki_doc(node_token: str) -> dict:
        """Resolve Wiki node to Docx ID only if it is in an allowed space."""
        return safe(lambda: service.resolve_wiki_doc(node_token))

    @mcp.tool()
    def read_wiki_text(node_token: str) -> dict:
        """Read up to 50,000 characters from allowed Wiki Docx node."""
        return safe(lambda: service.read_wiki_text(node_token))

    @mcp.tool()
    def read_wiki_blocks(node_token: str, page_token: str = "") -> dict:
        """Read paginated blocks of an allowed Wiki document."""
        return safe(lambda: service.read_wiki_blocks(node_token, page_token))

    @mcp.tool()
    def get_document_info(document_id: str) -> dict:
        """Get Docx title, document ID and current revision for an allowed document."""
        return safe(lambda: service.get_meta(document_id))

    @mcp.tool()
    def read_document(document_id: str, page_token: str = "") -> dict:
        """Read paginated structured blocks of an allowlisted Docx document."""
        return safe(lambda: service.get_blocks(document_id, page_token))

    @mcp.tool()
    def read_document_text(document_id: str) -> dict:
        """Read up to 50,000 plain-text characters of an allowlisted Docx."""
        return safe(lambda: service.get_raw_text(document_id))

    @mcp.tool()
    def get_document_block(document_id: str, block_id: str) -> dict:
        """Get a block and its element structure for precise editing."""
        return safe(lambda: service.get_block(document_id, block_id))

    @mcp.tool()
    def preview_create_document(folder_token: str, title: str) -> dict:
        """Prepare creation in an ALLOWLISTED Drive folder. No mutation yet."""
        return safe(lambda: gate.prepare(
            "create_doc", {"folder_token": folder_token, "title": title}
        ))

    @mcp.tool()
    def preview_create_wiki_document(
        space_id: str, title: str, parent_node_token: str = ""
    ) -> dict:
        """Prepare a new Docx page under an allowed Wiki space and parent."""
        return safe(lambda: gate.prepare(
            "create_wiki_doc",
            {"space_id": space_id, "title": title, "parent_node_token": parent_node_token},
        ))

    @mcp.tool()
    def preview_append_blocks(
        document_id: str, blocks_json: str, expected_revision: int
    ) -> dict:
        """Prepare 1-30 Docx blocks as JSON list of {kind,text} items.

        Supported kinds: paragraph, heading1-3, bullet, ordered, quote, code.
        For code use {"kind":"code","text":"  value", "language":"yaml"}.
        Always call get_document_info first and pass its exact revision_id.
        """
        return safe(lambda: gate.prepare("append_blocks", {
            "document_id": document_id,
            "blocks": parse_json(blocks_json),
            "expected_revision": expected_revision,
        }))

    @mcp.tool()
    def preview_append_markdown(
        document_id: str, markdown: str, expected_revision: int
    ) -> dict:
        """Prepare Markdown headings, lists, quotes and fenced code (max 30 blocks).

        Fenced YAML/JSON/Python etc. become native Feishu code blocks.
        Tables remain unsupported; inline formatting is literal text.
        """
        return safe(lambda: gate.prepare("append_blocks", {
            "document_id": document_id,
            "blocks": markdown_to_blocks(markdown),
            "expected_revision": expected_revision,
        }))

    @mcp.tool()
    def preview_replace_block(
        document_id: str, block_id: str,
        expected_old_text: str, new_text: str, expected_revision: int
    ) -> dict:
        """Prepare safe text replacement, preserving one text-run's style.

        Refuses mixed rich-text elements or unexpected old text.
        """
        return safe(lambda: gate.prepare("replace_block", {
            "document_id": document_id,
            "block_id": block_id,
            "expected_old_text": expected_old_text,
            "new_text": new_text,
            "expected_revision": expected_revision,
        }))

    @mcp.tool()
    def preview_batch_replace(
        document_id: str, changes_json: str, expected_revision: int
    ) -> dict:
        """Prepare up to 20 atomic-ish plain-text block replacements.

        changes_json is a list of {block_id, expected_old_text, new_text}.
        """
        return safe(lambda: gate.prepare("batch_replace", {
            "document_id": document_id,
            "changes": parse_json(changes_json),
            "expected_revision": expected_revision,
        }))

    @mcp.tool()
    def preview_delete_blocks(
        document_id: str, block_ids_json: str, expected_revision: int
    ) -> dict:
        """Prepare deleting 1-10 consecutive top-level blocks by exact IDs."""
        return safe(lambda: gate.prepare("delete_blocks", {
            "document_id": document_id,
            "block_ids": parse_json(block_ids_json),
            "expected_revision": expected_revision,
        }))

    @mcp.tool()
    def preview_rename_wiki_node(
        space_id: str, node_token: str, title: str
    ) -> dict:
        """Prepare changing one Wiki page title in an allowed space."""
        return safe(lambda: gate.prepare("rename_wiki_node", {
            "space_id": space_id, "node_token": node_token, "title": title,
        }))

    @mcp.tool()
    def execute_approved_write(plan_id: str) -> dict:
        """Execute one write plan ONLY AFTER the owner approves it locally.

        Run python -m scripts.approve_write on the user's own PC first.
        Write approval is consumed before Feishu API mutation; never auto-retry.
        """
        return safe(lambda: gate.execute(plan_id))
