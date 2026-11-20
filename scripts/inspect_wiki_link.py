"""Inspect the IDs behind a single explicit Wiki/Docx link, read-only.

Run after the previously successful Feishu user OAuth:
    python -m scripts.inspect_wiki_link

Uses FEISHU_WRITE_TEST_DOC_URL, falling back to FEISHU_DOC_URL.
No Feishu document contents, secrets, or access tokens are printed.
"""
from __future__ import annotations

import argparse
import os
import sys

from bridge.config import load_config
from bridge.feishu import FeishuClient, FeishuError
from bridge.user_oauth import OAuthConfig, UserTokenManager
from scripts.feishu_smoke import parse_document_url


def inspect_link(client: FeishuClient, user_token: str, url: str) -> dict:
    kind, link_token = parse_document_url(url)
    if kind == "docx":
        return {
            "type": "docx",
            "document_id": link_token,
            "space_id": None,
            "node_token": None,
        }
    response = client.get(
        "/wiki/v2/spaces/get_node",
        params={"token": link_token},
        user_access_token=user_token,
    )
    node = response.get("node") or {}
    space = node.get("space_id")
    doc_type = node.get("obj_type")
    doc_id = node.get("obj_token")
    if not isinstance(space, str) or not space:
        raise FeishuError("Wiki metadata has no space_id; check Wiki user permissions.")
    if doc_type != "docx" or not isinstance(doc_id, str) or not doc_id:
        raise FeishuError(
            f"Wiki node type is {doc_type if isinstance(doc_type,str) else 'unknown'}, "
            "not a modern Docx. Full Docx write smoke cannot target it."
        )
    return {
        "type": "wiki",
        "document_id": doc_id,
        "space_id": space,
        "node_token": link_token,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspect space ID and Docx ID of an explicitly configured Feishu link."
    )
    parser.add_argument("--url", default="", help="Optional explicit Feishu URL")
    args = parser.parse_args()
    cfg = load_config()
    if not cfg.enabled:
        print("STOP: FEISHU_ENABLED must be true.")
        return 2
    url = args.url.strip() or os.getenv(
        "FEISHU_WRITE_TEST_DOC_URL", ""
    ).strip() or os.getenv("FEISHU_DOC_URL", "").strip()
    if not url:
        print("STOP: Set FEISHU_WRITE_TEST_DOC_URL (Wiki or Docx link) in .env.")
        return 2
    try:
        kind, _ = parse_document_url(url)
        if kind == "docx":
            info = {"type": "docx", "document_id": parse_document_url(url)[1],
                    "space_id": None, "node_token": None}
        else:
            manager = UserTokenManager(OAuthConfig.from_env())
            client = FeishuClient(cfg)
            try:
                info = inspect_link(client, manager.get_access_token(), url)
            finally:
                client.close()
                manager.close()
        print("PASS: Feishu link identified without modifying any document.")
        print("Link type:", info["type"])
        if info["node_token"]:
            print("Wiki node_token:", info["node_token"])
        if info["space_id"]:
            print("Wiki space_id:", info["space_id"])
        print("Underlying Docx document_id:", info["document_id"])
        print("No document contents or credentials printed.")
        return 0
    except (FeishuError, ValueError) as exc:
        print("FAIL:", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
