"""Minimal Feishu Wiki MCP tools: users speak in titles and paths, not IDs.

Only Wiki spaces configured in FEISHU_ALLOWED_SPACE_IDS are visible.
Normal edits execute in one authenticated MCP tool call once the operator has
enabled FEISHU_MCP_WRITE_ENABLED=true. Destructive block deletion still needs
a local one-time approval. No tool accepts arbitrary document ID or URL.
"""
from __future__ import annotations

import os

from .doc_operations import FeishuDocService
from .feishu import FeishuError
from .wiki_workspace import WikiWorkspace
from .write_gate import WritePlanGate


def install_workspace_tools(mcp, service: FeishuDocService, *, require_http_auth: bool):
    workspace = WikiWorkspace(service)
    gate = WritePlanGate(service)

    def check_auth(*, writing: bool = False):
        if require_http_auth:
            from mcp.server.auth.middleware.auth_context import get_access_token
            grant = get_access_token()
            if grant is None or "feishu:read" not in (grant.scopes or []):
                raise FeishuError("Authenticated MCP read session required.")
            if writing and "feishu:write" not in (grant.scopes or []):
                raise FeishuError(
                    "Your MCP login only grants feishu:read. "
                    "Reconnect MCP with feishu:write to enable editing."
                )
        if writing and os.getenv("FEISHU_MCP_WRITE_ENABLED", "false").lower() != "true":
            raise FeishuError("MCP writes disabled by local FEISHU_MCP_WRITE_ENABLED.")

    def safe(callback, *, writing: bool = False):
        try:
            check_auth(writing=writing)
            return callback()
        except FeishuError as exc:
            return {"error": str(exc)}
        except (ValueError, TypeError, KeyError, AttributeError):
            return {"error": "Invalid arguments. No changes were made."}

    @mcp.tool()
    def wiki_status() -> dict:
        """Show authorized Wiki-space count and available read/write capabilities."""
        return safe(lambda: {
            "connected": True,
            "authorized_space_count": len(service.config.allowed_space_ids),
            "write_enabled": os.getenv("FEISHU_MCP_WRITE_ENABLED", "false").lower() == "true",
            "instructions": "Find pages by title or path; never ask the user for internal IDs.",
        })

    @mcp.tool()
    def wiki_find_pages(query: str = "") -> dict:
        """Find Wiki pages in allowed spaces by keyword or browse the tree.

        Query can be part of a page title or folder path, e.g. 线程池 or Java/并发.
        Output includes paths that can be used directly in read/edit tools.
        """
        return safe(lambda: workspace.tree(query))

    @mcp.tool()
    def wiki_read_page(page: str, space: str = "") -> dict:
        """Read a Wiki document by page title/path, not a document ID or URL.

        If the title occurs more than once, use full Wiki path from wiki_find_pages.
        Optionally use space when there are several authorized knowledge spaces.
        """
        return safe(lambda: workspace.read(page, space=space))

    @mcp.tool()
    def wiki_read_page_blocks(page: str, space: str = "", page_token: str = "") -> dict:
        """Read structured Docx blocks by human page title/path with pagination."""
        return safe(
            lambda: workspace.read_blocks(page, space=space, page_token=page_token)
        )

    @mcp.tool()
    def wiki_create_page(
        title: str, markdown: str = "", parent_path: str = "", space: str = ""
    ) -> dict:
        """Create a page within an authorized Wiki and optionally insert its content.

        One call; no folder IDs or document URLs. Use parent_path like 'Java/并发'
        to create a child of that Wiki page. Root creation needs no parent_path
        when exactly one space is configured. Markdown supports plain paragraphs,
        headings 1-3, bullets, numbered lists and quotes (max 30 blocks).
        Refuses complex tables/code blocks rather than losing formatting.
        """
        return safe(
            lambda: workspace.create(
                title, parent_path=parent_path, space=space, markdown=markdown
            ),
            writing=True,
        )

    @mcp.tool()
    def wiki_append_page(page: str, markdown: str, space: str = "") -> dict:
        """Append 1-30 Markdown blocks to a named Wiki document in one call.

        Resolves page title/path and document revision automatically, and
        refuses ambiguous titles, out-of-space targets and version conflicts.
        """
        return safe(
            lambda: workspace.append(page, markdown, space=space), writing=True
        )

    @mcp.tool()
    def wiki_replace_text(
        page: str, old_text: str, new_text: str, space: str = ""
    ) -> dict:
        """Replace one UNIQUE occurrence of old_text within one plain text block.

        Finds the block and checks its original content and current revision
        automatically. Refuses ambiguous matches or rich multi-run formatting.
        No document ID or block ID required.
        """
        return safe(
            lambda: workspace.replace_text(page, old_text, new_text, space=space),
            writing=True,
        )

    @mcp.tool()
    def wiki_rename_page(page: str, new_title: str, space: str = "") -> dict:
        """Rename a page within an authorized Wiki, selecting by title/path."""
        return safe(
            lambda: workspace.rename(page, new_title, space=space), writing=True
        )

    @mcp.tool()
    def wiki_preview_delete_paragraph(
        page: str, exact_text: str, space: str = ""
    ) -> dict:
        """Prepare removal of ONE exact top-level paragraph from a Wiki page.

        Destructive operation: creates a plan only. The owner must approve it
        in a local terminal with python -m scripts.approve_write; no deletion
        happens until wiki_execute_approved_deletion is called afterward.
        """
        return safe(
            lambda: workspace.preview_delete_paragraph(
                page, exact_text, gate, space=space
            ),
            writing=True,
        )

    @mcp.tool()
    def wiki_execute_approved_deletion(plan_id: str) -> dict:
        """Execute a locally approved, one-time destructive deletion plan.

        Only after the owner runs python -m scripts.approve_write and types
        APPROVE on their own computer. Never automatically retry.
        """
        return safe(lambda: gate.execute(plan_id), writing=True)
