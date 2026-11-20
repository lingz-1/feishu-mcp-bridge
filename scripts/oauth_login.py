"""One-time LOCAL OAuth callback listener; never expose your MCP server.

Run only after configuring a separately forwarded HTTPS redirect URL:
    python -m scripts.oauth_login
Forward port 8765 with a Cloudflare tunnel; do not forward MCP port 8000.
"""
from __future__ import annotations

import os
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from bridge.feishu import FeishuError
from bridge.user_oauth import (
    OAuthConfig, OneTimeState, UserTokenManager, authorization_url
)

CALLBACK_PATH = "/feishu/oauth/callback"
_MAX_QUERY = 4096
_MESSAGE = b"Feishu authorization completed. Return to your terminal. You can close this page."


class Callback:
    def __init__(self, config: OAuthConfig, manager: UserTokenManager, transaction: OneTimeState):
        self.config = config
        self.manager = manager
        self.transaction = transaction
        self.finished = False
        self.succeeded = False
        self.failure_reason: str | None = None
        self._lock = Lock()

    def accept(self, raw_path: str) -> tuple[int, bytes]:
        path = urlsplit(raw_path)
        if path.path != CALLBACK_PATH or len(raw_path) > _MAX_QUERY:
            return 404, b"Not found"
        try:
            params = parse_qs(path.query, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            return 400, b"Invalid authorization response"
        if not all(len(params.get(key, [])) == 1 for key in ("state",)):
            return 400, b"Invalid OAuth state"
        state = params["state"][0]
        # Check state before processing either success or denial.
        try:
            with self._lock:
                if self.finished:
                    raise FeishuError("OAuth transaction already completed.")
                verifier = self.transaction.consume(state)
                self.finished = True
        except FeishuError:
            return 400, b"Invalid or already used OAuth state"
        if "error" in params:
            self.failure_reason = "Feishu authorization was declined in the browser."
            return 400, b"Feishu authorization was declined. Retry from the terminal."
        if len(params.get("code", [])) != 1:
            self.failure_reason = "Callback received without exactly one authorization code."
            return 400, b"Missing authorization code"
        try:
            self.manager.exchange_code(params["code"][0], verifier)
        except FeishuError as exc:
            # Errors from the token manager contain only allowlisted protocol codes
            # and local storage stage descriptions. Never log the query, code or token.
            self.failure_reason = str(exc)
            return 400, b"Authorization exchange failed. Check terminal diagnostics and restart."
        self.succeeded = True
        return 200, _MESSAGE


class Handler(BaseHTTPRequestHandler):
    callback: Callback

    def do_GET(self):
        status, body = self.callback.accept(self.path)
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Pragma", "no-cache")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        # Deliberately never log URL paths: callback query contains authorization code.
        pass


def main() -> int:
    try:
        config = OAuthConfig.from_env()
        port = int(os.getenv("FEISHU_OAUTH_CALLBACK_PORT", "8567"))
        if port < 1024 or port > 65535:
            raise FeishuError("Set FEISHU_OAUTH_CALLBACK_PORT between 1024 and 65535.")
    except (FeishuError, ValueError) as exc:
        print(f"STOP: {exc}")
        return 2

    transaction = OneTimeState()
    manager = UserTokenManager(config)
    callback = Callback(config, manager, transaction)
    class ActiveHandler(Handler):
        pass
    ActiveHandler.callback = callback

    try:
        with HTTPServer(("127.0.0.1", port), ActiveHandler) as server:
            server.timeout = 1
            print("Local callback listener:", f"http://127.0.0.1:{port}{CALLBACK_PATH}")
            print("Registered Feishu redirect URI:", config.redirect_uri)
            print("OAuth grant mode:", config.oauth_mode)
            print("Open this authorization URL in your own browser (do not paste into chat):")
            print(authorization_url(config, transaction))
            print("Authorization expires in 5 minutes; waiting for Feishu callback...")
            deadline = time.monotonic() + 300
            while not callback.finished and time.monotonic() < deadline:
                server.handle_request()
            if callback.succeeded:
                print("PASS: Feishu user authorization. Token stored in OS credential manager.")
                # Safe diagnostics only: do not print token material.
                record = manager.store.load()
                if record is not None:
                    if record.refresh_token:
                        print("PASS: refresh_token stored; automatic renewal is available.")
                        if record.refresh_expires_at is not None:
                            days = max(0.0, (record.refresh_expires_at - time.time()) / 86400)
                            print(f"Refresh token lifetime remaining: {days:.1f} days.")
                    else:
                        print("WARN: no refresh_token granted; user login will be needed")
                        print("after access token expiry (usually about 2 hours).")
                        print("Enable/publish user scope offline_access, then reauthorize once.")
                return 0
            if callback.finished:
                print("FAIL:", callback.failure_reason or "OAuth ended without a stored user token.")
                return 1
            print("FAIL: Timed out. Restart to create a new one-time state and PKCE challenge.")
            return 1
    except OSError:
        print("FAIL: Local callback port unavailable. Check FEISHU_OAUTH_CALLBACK_PORT.")
        return 1
    finally:
        manager.close()


if __name__ == "__main__":
    sys.exit(main())
