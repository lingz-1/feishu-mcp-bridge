"""One-command inspection of the allowed Wiki workspace, without document URLs.

Default behavior is read-only. --demo creates and updates ONE new test Wiki
page after explicit terminal approval; it never touches existing pages.
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys

from bridge.config import load_config
from bridge.doc_operations import make_service
from bridge.feishu import FeishuError
from bridge.wiki_workspace import WikiWorkspace


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true",
                        help="Create and update one NEW test page in the allowed Wiki.")
    parser.add_argument("--space", default="",
                        help="Optional space ID when multiple allowed spaces are configured.")
    args = parser.parse_args()
    config = load_config()
    if not config.enabled:
        print("STOP: set FEISHU_ENABLED=true.")
        return 2
    if not config.allowed_space_ids:
        print("STOP: set FEISHU_ALLOWED_SPACE_IDS to your allowed knowledge space ID.")
        return 2
    service = make_service(config)
    stage = "listing Wiki nodes"
    try:
        print("Checking", len(config.allowed_space_ids), "authorized Wiki space(s)...")
        print("Mode: user access token; read-only directory traversal.")
        workspace = WikiWorkspace(service)
        catalogue = workspace.tree()
        print("PASS: Wiki workspace reachable with saved Feishu user authorization.")
        print("Authorized spaces:", len(config.allowed_space_ids))
        print("Discovered pages:", catalogue["total_matches"])
        for item in catalogue["items"][:15]:
            print("  -", item["path"], "(" + item["type"] + ")")
        if catalogue["truncated"]:
            print("More pages are available via wiki_find_pages(query).")
        if not args.demo:
            print("READ ONLY: no pages were changed; no links or document IDs needed.")
            return 0
        if os.getenv("FEISHU_MCP_WRITE_ENABLED", "").lower() != "true":
            print("STOP: FEISHU_MCP_WRITE_ENABLED must be true for demo write.")
            return 2
        if not sys.stdin.isatty():
            print("STOP: --demo requires a local interactive terminal.")
            return 2
        title = "MCP Bridge 空间模式测试 " + secrets.token_hex(4)
        print("The demo will CREATE a new Wiki page in the allowed space:")
        print("Title:", title)
        print("Then append/replace one test paragraph and read it back.")
        print("Existing Wiki pages will never be modified.")
        if input("Type WRITE to create this test page: ").strip() != "WRITE":
            print("Cancelled without modification.")
            return 1

        stage = "create"
        try:
            created = workspace.create(
                title, space=args.space,
                markdown="这是一篇由 MCP Bridge 创建的独立测试页。",
            )
            print("PASS: created test page by title in Wiki.")
            stage = "append"
            workspace.append(title, "准备将这句话替换成最终内容。", space=args.space)
            print("PASS: appended a paragraph by page title.")
            stage = "replace"
            workspace.replace_text(
                title, "准备将这句话替换成最终内容。",
                "MCP Bridge 空间模式联调成功。", space=args.space,
            )
            print("PASS: replaced matching text without a block ID.")
            stage = "readback"
            checked = workspace.read(title, space=args.space)
            if "MCP Bridge 空间模式联调成功。" not in checked["content"]:
                raise FeishuError("Read-back verification did not find updated text.")
            print("PASS: final content read-back matches.")
            print("PASS: SPACE-ONLY WIKI WORKFLOW COMPLETE.")
            print("A standalone test page was left in the Wiki for visual inspection.")
            return 0
        except FeishuError as exc:
            print("FAIL at", stage + ":", exc)
            print("Do not automatically rerun --demo; a test page may already exist.")
            return 1
    except (FeishuError, ValueError) as exc:
        print(f"FAIL during {stage}: {exc}")
        message = str(exc)
        if "99991679" in message:
            print("HINT: USER authorization is missing a required Wiki API scope.")
            print("For Wiki directory listing: wiki:wiki:readonly OR wiki:wiki.")
            print("wiki:node:read alone does not authorize this endpoint.")
            print("Run python -m scripts.full_preflight to inspect saved token scopes.")
            print("After USER scope is enabled/published and added to")
            print("FEISHU_USER_SCOPES, re-run oauth_login once to authorize it.")
            print("No document IDs, Wiki links, or new Feishu app are needed.")
        elif "131006" in message:
            print("HINT: Feishu denied Wiki access. Check the signed-in user's")
            print("knowledge-space membership and parent node reading rights.")
        elif "131005" in message:
            print("HINT: Confirm FEISHU_ALLOWED_SPACE_IDS is a space_id,")
            print("not a /wiki/<node_token> from the page URL.")
        elif "999916" in message or "HTTP 403" in message:
            print("HINT: Check Wiki USER-identity API scopes, application")
            print("publication, and current user token grant.")
        elif "131002" in message:
            print("HINT: Feishu rejected the Wiki listing parameters.")
        print("No document content was modified.")
        return 1
    finally:
        service.close()


if __name__ == "__main__":
    sys.exit(main())
