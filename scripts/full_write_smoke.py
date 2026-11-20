"""One-command Feishu read/write integration smoke on a DISPOSABLE Docx.

Default DRY RUN is strictly read-only. --execute requires typing WRITE locally.
The full test appends two uniquely named blocks, reads them, edits the first,
deletes the second, and verifies the remaining content.
Nothing is automatically retried or silently rolled back after an ambiguous error.
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys

from bridge.config import load_config
from bridge.doc_operations import make_service
from bridge.feishu import FeishuError
from scripts.feishu_smoke import parse_document_url
from scripts.wiki_target import resolve_write_test_target


def read_simple_text(block: dict) -> str:
    field = "text"
    return "".join(
        (element.get("text_run") or {}).get("content", "")
        for element in (block.get(field) or {}).get("elements", [])
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Full Feishu Docx test: append/read/modify/delete")
    parser.add_argument("--execute", action="store_true",
                        help="Execute once on a disposable allowed Docx; requires typing WRITE.")
    args = parser.parse_args()
    cfg = load_config()
    if not cfg.enabled:
        print("STOP: Set FEISHU_ENABLED=true in the local .env")
        return 2
    url = os.getenv("FEISHU_WRITE_TEST_DOC_URL", "").strip()
    if not url:
        print("STOP: Set FEISHU_WRITE_TEST_DOC_URL to a disposable /wiki/ or /docx/ document.")
        return 2
    try:
        kind, link_token = parse_document_url(url)
        if kind == "docx" and link_token not in cfg.allowed_document_ids:
            raise FeishuError("Direct Docx test ID must be in FEISHU_ALLOWED_DOCUMENT_IDS.")
        if kind == "wiki" and not cfg.allowed_space_ids:
            raise FeishuError(
                "Wiki test requires FEISHU_ALLOWED_SPACE_IDS. "
                "Run python -m scripts.inspect_wiki_link to find the space ID."
            )
        print("=== End-to-end test plan ===")
        print("Target link type:", kind)
        print("Target link token:", link_token)
        print("Steps: read current revision -> append 2 unique paragraphs -> read back")
        print("       -> replace first paragraph -> verify -> delete second -> verify")
        print("Existing document blocks are never edited or deleted.")
        if not args.execute:
            print("DRY RUN PASS: no network mutation attempted. Use --execute to run.")
            return 0
        if not sys.stdin.isatty():
            print("STOP: An interactive terminal is required for real test writes.")
            return 2
        service = make_service(cfg)
        stage = "resolve document link"
        try:
            target = resolve_write_test_target(service, url)
            document_id = target["document_id"]
            print("Verified underlying Docx ID:", document_id)
            if target["kind"] == "wiki":
                print("Verified allowed Wiki space ID:", target["space_id"])
            if input("Type WRITE to perform this exact sequence: ").strip() != "WRITE":
                print("Cancelled; no changes made.")
                return 1
            stage = "initialization"
            nonce = secrets.token_hex(6)
            first = "MCP Bridge E2E " + nonce + " original"
            second = "MCP Bridge E2E " + nonce + " delete-me"
            replaced = "MCP Bridge E2E " + nonce + " updated"
            stage = "read initial revision"
            rev = service.revision(document_id)
            print(f"PASS: initial read; revision={rev}.")
            stage = "append two blocks"
            added = service.append_blocks(document_id, [
                {"kind": "paragraph", "text": first},
                {"kind": "paragraph", "text": second},
            ], rev)
            first_id, second_id = added["block_ids"]
            print("PASS: appended two test blocks.")
            stage = "read back inserted blocks"
            if read_simple_text(service.get_block(document_id, first_id)) != first:
                raise FeishuError("First added paragraph read-back mismatch.")
            if read_simple_text(service.get_block(document_id, second_id)) != second:
                raise FeishuError("Second added paragraph read-back mismatch.")
            print("PASS: new blocks were read back and match.")
            stage = "replace first block"
            rev = service.revision(document_id)
            service.replace_plain_block(document_id, first_id, first, replaced, rev)
            if read_simple_text(service.get_block(document_id, first_id)) != replaced:
                raise FeishuError("Replaced paragraph read-back mismatch.")
            print("PASS: first block was updated and read-back matches.")
            stage = "delete second test block"
            rev = service.revision(document_id)
            service.delete_root_blocks(document_id, [second_id], rev)
            root = service.get_block(document_id, document_id)
            children = root.get("children") or []
            if second_id in children or first_id not in children:
                raise FeishuError("Delete verification failed (unexpected root children).")
            print("PASS: second test block removed and first updated block preserved.")
            print("PASS: FULL FEISHU USER DOCUMENT READ/WRITE SMOKE.")
            print("The test document now contains one updated test paragraph.")
            return 0
        except (FeishuError, ValueError) as exc:
            print(f"FAIL at stage [{stage}]: {exc}")
            print("Check the document in Feishu before re-running; previous writes may have succeeded.")
            return 1
        finally:
            service.close()
    except (FeishuError, ValueError) as exc:
        print("FAIL:", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
