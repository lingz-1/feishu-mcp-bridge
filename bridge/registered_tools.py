"""Register the exact same read-only tools on trusted local or authenticated MCP.

No write operations, unrestricted URL fetches, or token-returning tools exist.
"""
from __future__ import annotations

from .feishu import FeishuError
from .user_reader import UserDocumentReader


def install_read_tools(mcp, reader: UserDocumentReader, *, require_http_auth: bool):
    def require_request():
        if require_http_auth:
            from mcp.server.auth.middleware.auth_context import get_access_token
            if get_access_token() is None:
                raise FeishuError("Authenticated MCP session required.")

    def protected(operation):
        try:
            require_request()
            return operation()
        except FeishuError as exc:
            return {"error": str(exc)}

    @mcp.tool()
    def connection_status() -> str:
        """Confirm the bridge is reachable. Does not disclose credentials."""
        require_request()
        return "Feishu MCP bridge connected (read-only)"

    @mcp.tool()
    def read_test_document(page_token: str = "") -> dict:
        """Read ONLY the document URL configured locally as FEISHU_DOC_URL.

        Use page_token from the last response if the document has more blocks.
        """
        return protected(lambda: reader.read_test_document(page_token))

    @mcp.tool()
    def read_document(document_id: str, page_token: str = "") -> dict:
        """Read an explicitly allowlisted Feishu Docx object ID.

        IDs not in FEISHU_ALLOWED_DOCUMENT_IDS are denied. Does not edit.
        """
        return protected(lambda: reader.read_document(document_id, page_token))

    @mcp.tool()
    def list_wikis(page_token: str = "") -> dict:
        """List Wiki spaces that appear in FEISHU_ALLOWED_SPACE_IDS only."""
        return protected(lambda: reader.list_wikis(page_token))

    @mcp.tool()
    def list_wiki_nodes(
        space_id: str,
        parent_node_token: str = "",
        page_token: str = "",
    ) -> dict:
        """List nodes in an allowlisted Wiki space, using user identity."""
        return protected(
            lambda: reader.list_wiki_nodes(space_id, parent_node_token, page_token)
        )
