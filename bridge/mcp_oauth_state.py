"""Encrypted durable ChatGPT OAuth registrations and grants.

The SQLite database contains ONLY Fernet-encrypted JSON. Its Fernet key lives
in the OS credential vault (Windows Credential Manager), never in .env/Git.
No insecure fallback is allowed. Requires the SAME logged-in OS account.
"""
from __future__ import annotations

from contextlib import closing

import hashlib
import json
import os
import sqlite3
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .feishu import FeishuError
from .runtime_paths import ROOT

class PersistentOAuthStore:
    def __init__(self, public_url: str, *, path: Path | None = None):
        root = ROOT / ".secrets"
        self.path = path or root / "mcp_oauth.sqlite3"
        self.service = "feishu-mcp-bridge"
        self.account = "mcp-oauth:" + hashlib.sha256(public_url.encode()).hexdigest()[:24]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fernet = self._load_key()
        self._initialize()

    def _load_key(self):
        try:
            import keyring
            backend = keyring.get_keyring()
            if not type(backend).__module__.startswith((
                "keyring.backends.Windows", "keyring.backends.macOS",
                "keyring.backends.SecretService", "keyring.backends.kwallet"
            )):
                raise FeishuError("Secure system keyring is required; OAuth persistence disabled.")
            secret = keyring.get_password(self.service, self.account)
            # Never create a new key for an existing database: fail closed.
            if not secret:
                if self.path.exists():
                    raise FeishuError(
                        "Stored OAuth database exists but vault key is missing. "
                        "Restore the Windows user vault; do not silently reset grants."
                    )
                secret = Fernet.generate_key().decode("ascii")
                keyring.set_password(self.service, self.account, secret)
            return Fernet(secret.encode("ascii"))
        except FeishuError:
            raise
        except Exception as exc:
            raise FeishuError("Cannot access secure OS vault for MCP OAuth.") from exc

    def _connect(self):
        connection = sqlite3.connect(str(self.path), timeout=10)
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    def _initialize(self):
        try:
            with closing(self._connect()) as db, db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS oauth_state "
                    "(id INTEGER PRIMARY KEY CHECK (id = 1), payload BLOB NOT NULL)"
                )
            if os.name != "nt":
                os.chmod(self.path, 0o600)
        except sqlite3.Error as exc:
            raise FeishuError("Cannot initialize persistent OAuth state.") from exc

    def load(self) -> dict:
        try:
            with closing(self._connect()) as db, db:
                item = db.execute("SELECT payload FROM oauth_state WHERE id=1").fetchone()
            if item is None:
                return {"v": 1, "clients": {}, "access": {}, "refresh": {}}
            data = json.loads(self._fernet.decrypt(item[0]))
            if data.get("v") != 1 or not all(
                isinstance(data.get(key), dict)
                for key in ("clients", "access", "refresh")
            ):
                raise ValueError("invalid OAuth snapshot schema")
            return data
        except (sqlite3.Error, InvalidToken, ValueError, TypeError, KeyError) as exc:
            raise FeishuError(
                "Stored MCP OAuth state cannot be decrypted or validated; "
                "refusing to reset existing credentials."
            ) from exc

    def save(self, *, clients: dict, access: dict, refresh: dict) -> None:
        data = {
            "v": 1,
            "clients": {k: v.model_dump(mode="json") for k, v in clients.items()},
            "access": {k: v.model_dump(mode="json") for k, v in access.items()},
            "refresh": {k: v.model_dump(mode="json") for k, v in refresh.items()},
        }
        try:
            blob = self._fernet.encrypt(
                json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            )
            with closing(self._connect()) as db, db:
                db.execute(
                    "INSERT INTO oauth_state (id, payload) VALUES (1, ?) "
                    "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload", (blob,)
                )
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise FeishuError(
                "Could not persist MCP OAuth state; restart/reauthorization may be required."
            ) from exc
