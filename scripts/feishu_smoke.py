"""Local Feishu authentication + single-document READ diagnostic.

Run: python -m scripts.feishu_smoke
This is outbound-only. It DOES NOT start an MCP server or expose any content.
"""
from __future__ import annotations

import os
import re
import sys
from urllib.parse import urlsplit

from bridge.config import load_config
from bridge.feishu import FeishuClient, FeishuError

_TOKEN = re.compile(r"^[A-Za-z0-9_-]+$")
_ALLOWED_HOSTS = ("feishu.cn", "larksuite.com", "larkoffice.com")


def parse_document_url(url: str) -> tuple[str, str]:
    """Return ('docx'|'wiki', token) for an explicit Feishu URL."""
    parsed = urlsplit(url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not any(
        host == suffix or host.endswith("." + suffix) for suffix in _ALLOWED_HOSTS
    ):
        raise ValueError("Expected an HTTPS Feishu/Lark document URL.")
    segments = [s for s in parsed.path.split("/") if s]
    if len(segments) < 2 or segments[0] not in ("docx", "wiki"):
        raise ValueError("Only /docx/<token> and /wiki/<token> links are supported.")
    token = segments[1]
    if not _TOKEN.fullmatch(token):
        raise ValueError("Invalid document token in URL.")
    return segments[0], token


def resolve_docx_id(client: FeishuClient, kind: str, token: str) -> str:
    if kind == "docx":
        return token
    data = client.get("/wiki/v2/spaces/get_node", params={"token": token})
    node = data.get("node") or {}
    if node.get("obj_type") != "docx" or not node.get("obj_token"):
        raise FeishuError("This Wiki node is not a Docx document, or its object token is unavailable.")
    return node["obj_token"]


def main() -> int:
    cfg = load_config()
    if not cfg.enabled:
        print("STOP: set FEISHU_ENABLED=true in local .env after closing any public tunnel.")
        return 2
    raw_url = os.getenv("FEISHU_DOC_URL", "").strip()
    if not raw_url:
        print("STOP: set FEISHU_DOC_URL to one authorized test document URL in local .env.")
        return 2

    try:
        kind, token = parse_document_url(raw_url)
        client = FeishuClient(cfg)
        try:
            client._access_token()
            print("PASS: Feishu app authentication.")
            docx_id = resolve_docx_id(client, kind, token)
            data = client.get(
                f"/docx/v1/documents/{docx_id}/blocks",
                params={"page_size": 100},
            )
            blocks = data.get("items") or []
            print(f"PASS: Docx read. First page contains {len(blocks)} blocks.")
            print("Additional pages:", "yes" if data.get("has_more", False) else "no")
            print("No document content or tokens printed.")
            return 0
        finally:
            client.close()
    except (FeishuError, ValueError) as exc:
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
