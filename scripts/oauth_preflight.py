"""Local-only credential storage preflight. No Feishu API requests or OAuth login.

Runs encrypted-token write/read with fake text in a temporary, gitignored local file.
Never touches the real user token file and never prints credentials.
Run: python -m scripts.oauth_preflight
"""
from __future__ import annotations

import secrets
import sys
import time
from pathlib import Path

from bridge.feishu import FeishuError
from bridge.user_oauth import CredentialStore, OAuthConfig, TokenRecord


def main() -> int:
    try:
        config = OAuthConfig.from_env()
        print("PASS: OAuth environment configuration is syntactically valid.")
        store = CredentialStore(config.client_id)
        # Use the same OS-vault encryption key but a disposable synthetic record,
        # never modifying a real account's stored tokens.
        real_file = store.file
        temp_file = real_file.with_name(
            "preflight-" + secrets.token_hex(8) + ".enc"
        )
        store.file = temp_file
        try:
            test_record = TokenRecord(
                "diagnostic-" + secrets.token_urlsafe(32),
                "fake-refresh-" + secrets.token_urlsafe(32),
                time.time() + 3600, time.time() + 86400,
                "diagnostic-only",
            )
            store.save(test_record)
            assert store.load() == test_record
            if test_record.access_token.encode() in temp_file.read_bytes():
                raise FeishuError("Diagnostic token appeared unencrypted on disk.")
            print("PASS: Windows secure credential store and encrypted local file write/read.")
        finally:
            temp_file.unlink(missing_ok=True)
        print("Preflight complete. No network requests or real user tokens involved.")
        return 0
    except (FeishuError, AssertionError) as exc:
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
