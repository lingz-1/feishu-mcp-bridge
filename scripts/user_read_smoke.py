"""Test user_access_token on one authorized Feishu document, without an MCP tunnel.

Run: python -m scripts.user_read_smoke
No document contents, tokens, or authorization codes are printed.
"""
from __future__ import annotations

import os
import sys

from bridge.config import load_config
from bridge.feishu import FeishuClient, FeishuError
from bridge.user_oauth import OAuthConfig, UserTokenManager
from scripts.feishu_smoke import parse_document_url


def main() -> int:
    cfg = load_config()
    if not cfg.enabled:
        print("STOP: set FEISHU_ENABLED=true for this outbound-only local test.")
        return 2
    raw_url = os.getenv("FEISHU_DOC_URL", "").strip()
    if not raw_url:
        print("STOP: configure FEISHU_DOC_URL in local .env.")
        return 2

    try:
        kind, source_token = parse_document_url(raw_url)
        manager = UserTokenManager(OAuthConfig.from_env())
        client = FeishuClient(cfg)
        try:
            access_token = manager.get_access_token()
            print("PASS: authorized user token loaded/refreshed.")
            if kind == "wiki":
                result = client.get(
                    "/wiki/v2/spaces/get_node",
                    params={"token": source_token},
                    user_access_token=access_token,
                )
                node = result.get("node") or {}
                if node.get("obj_type") != "docx" or not node.get("obj_token"):
                    raise FeishuError("Wiki node is not a modern Docx document.")
                document_id = node["obj_token"]
            else:
                document_id = source_token
            # Read only the explicitly configured document: no broad directory listing.
            result = client.get(
                f"/docx/v1/documents/{document_id}/blocks",
                params={"page_size": 100},
                user_access_token=access_token,
            )
            count = len(result.get("items") or [])
            print(f"PASS: User-authorized Docx read; first page has {count} blocks.")
            print("Has more pages:", "yes" if result.get("has_more") else "no")
            print("No document content, codes, or tokens printed.")
            return 0
        finally:
            manager.close()
            client.close()
    except (FeishuError, ValueError) as exc:
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
