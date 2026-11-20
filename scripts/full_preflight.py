"""Single offline readiness + optional read-only live Docx preflight.

No document contents, credentials or auth codes printed.
Does not create, modify, delete or publish any Feishu resource.
"""
from __future__ import annotations

import argparse
import os
import sys

from bridge.config import load_config
from bridge.doc_operations import make_service
from bridge.feishu import FeishuError
from bridge.user_oauth import OAuthConfig, UserTokenManager
from scripts.wiki_target import resolve_write_test_target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true",
                        help="GET test document metadata to verify user API access.")
    args = parser.parse_args()
    cfg = load_config()
    if not cfg.enabled:
        print("FAIL: FEISHU_ENABLED must be true")
        return 1
    if not cfg.app_id or not cfg.app_secret:
        print("FAIL: FEISHU_APP_ID / FEISHU_APP_SECRET missing")
        return 1
    try:
        config = OAuthConfig.from_env()
        manager = UserTokenManager(config)
        try:
            record = manager.store.load()
            if record is None:
                print("FAIL: no saved user OAuth token. Run scripts.oauth_login.")
                return 1
            scopes = set((record.scopes or "").split())
            print("PASS: saved user authorization found.")
            print("Saved token scope list:", ", ".join(sorted(scopes)) or "(provider did not report scopes)")
            from scripts.token_status import describe
            lifetime = describe(record, __import__("time").time())
            print("Refresh token present:", "yes" if lifetime["refresh_token_present"] else "no")
            print("Five-day session status:", lifetime["five_day_status"])
            if not lifetime["refresh_token_present"]:
                print("ACTION: To avoid logging in every ~2h, add user scope offline_access,")
                print("publish it and reauthorize once; no cloud-doc scopes need to be reconfigured.")
            wiki_directory_scopes = {"wiki:wiki", "wiki:wiki:readonly"}
            configured_wiki = wiki_directory_scopes.intersection(config.scopes)
            granted_wiki = wiki_directory_scopes.intersection(scopes)
            if scopes:
                if not granted_wiki:
                    print("WARN: saved USER token lacks Wiki DIRECTORY scope.")
                    print("Required: wiki:wiki:readonly (read) or wiki:wiki (manage).")
                    print("wiki:node:read alone is NOT enough to list Wiki directories.")
                    if not configured_wiki:
                        print("ACTION: add the enabled Wiki scope to FEISHU_USER_SCOPES.")
                    print("ACTION: re-run python -m scripts.oauth_login once after")
                    print("confirming that USER scope is enabled and published.")
                else:
                    print("PASS: saved token contains Wiki directory scope:",
                          ", ".join(sorted(granted_wiki)))
            else:
                print("WARN: provider returned no scope string; cannot verify Wiki permissions.")
            if "wiki:wiki" not in scopes:
                print("INFO: Wiki page creation/management may require wiki:wiki;")
                print("check this before enabling direct Wiki writes.")
            if scopes and "docx:document" not in scopes:
                print("WARN: saved token does not list docx:document write scope.")
                print("After publishing new USER scopes, re-run python -m scripts.oauth_login once.")
            if cfg.allowed_document_ids:
                print("PASS: Docx allowlist configured (count:", len(cfg.allowed_document_ids), ").")
            else:
                print("INFO: no direct Docx allowlist. Wiki documents can be accessed after verifying allowed space.")
            if cfg.allowed_space_ids:
                print("PASS: Wiki spaces allowlisted (count:", len(cfg.allowed_space_ids), ").")
            else:
                print("INFO: Wiki operations require FEISHU_ALLOWED_SPACE_IDS; use inspect_wiki_link to discover it.")
            print(
                "MCP write plans:",
                "enabled (local approval required)" if os.getenv(
                    "FEISHU_MCP_WRITE_ENABLED", "false"
                ).lower() == "true" else "off (default)",
            )
            if not args.live:
                print("DRY RUN PASS: no Feishu network request made.")
                return 0
        finally:
            manager.close()

        url = os.getenv("FEISHU_WRITE_TEST_DOC_URL", "").strip()
        if not url:
            print("FAIL: --live needs FEISHU_WRITE_TEST_DOC_URL.")
            return 1
        service = make_service(cfg)
        try:
            target = resolve_write_test_target(service, url)
            doc_id = target["document_id"]
            if target["kind"] == "wiki":
                print("PASS: Wiki node belongs to allowlisted knowledge space.")
                print("Resolved space_id:", target["space_id"])
                print("Resolved underlying document_id:", doc_id)
            info = service.get_meta(doc_id)
            print("PASS: live user-authenticated metadata GET.")
            print("Document ID allowlisted:", info.get("document_id") == doc_id)
            print("Document revision:", info["revision_id"])
            return 0
        finally:
            service.close()
    except (FeishuError, ValueError) as exc:
        print("FAIL:", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
