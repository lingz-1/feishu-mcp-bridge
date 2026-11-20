"""Inspect local Feishu OAuth lifetime without printing any tokens or secrets.

The access token's lifetime is provider-defined (often ~2h).
A 5-day login-free experience is achieved via offline_access refresh_token
rotation, not by extending access-token expiry or setting a fake date.
"""
from __future__ import annotations

import math
import sys
import time

from bridge.feishu import FeishuError
from bridge.user_oauth import OAuthConfig, UserTokenManager, TokenRecord

DESIRED_DAYS = 5
DESIRED_SECONDS = DESIRED_DAYS * 86400


def describe(record: TokenRecord, now: float) -> dict:
    access_remaining = max(0, math.ceil(record.expires_at - now))
    has_refresh = bool(record.refresh_token)
    refresh_remaining = (
        max(0, math.ceil(record.refresh_expires_at - now))
        if record.refresh_expires_at is not None else None
    )
    # The refresh TTL is issued by Feishu and may not be arbitrarily extended.
    if not has_refresh:
        status = "no_refresh_token"
    elif refresh_remaining is not None and refresh_remaining < DESIRED_SECONDS:
        status = "refresh_lifetime_too_short_for_5_days"
    elif refresh_remaining is None:
        status = "refresh_lifetime_unknown"
    else:
        status = "can_refresh_for_at_least_5_days_if_grant_remains_valid"
    return {
        "access_seconds_remaining": access_remaining,
        "refresh_token_present": has_refresh,
        "refresh_seconds_remaining": refresh_remaining,
        "five_day_status": status,
    }


def main() -> int:
    try:
        config = OAuthConfig.from_env()
        manager = UserTokenManager(config)
        try:
            record = manager.store.load()
        finally:
            manager.close()
        if record is None:
            print("STOP: no saved user OAuth grant. Run python -m scripts.oauth_login.")
            return 2
        status = describe(record, time.time())
        print("User access token remaining (minutes):",
              status["access_seconds_remaining"] // 60)
        print("Refresh token present:", "yes" if status["refresh_token_present"] else "no")
        if status["refresh_seconds_remaining"] is None:
            print("Refresh token remaining (days): unknown/not returned")
        else:
            print("Refresh token remaining (days):",
                  round(status["refresh_seconds_remaining"] / 86400, 2))
        print("Five-day session feasibility:", status["five_day_status"])
        if not status["refresh_token_present"]:
            print("ACTION: enable/publish user scope offline_access in Feishu,")
            print("        add offline_access to FEISHU_USER_SCOPES,")
            print("        and run python -m scripts.oauth_login once.")
            return 1
        print("Existing UserTokenManager automatically refreshes the access token")
        print("on next API use and persists the rotated refresh_token securely.")
        print("This cannot guarantee availability if Feishu revokes the authorization.")
        return 0
    except (FeishuError, ValueError) as exc:
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
