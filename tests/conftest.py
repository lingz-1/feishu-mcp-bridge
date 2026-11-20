"""Isolate persistent OAuth tests from the real Windows vault and .secrets.

Each test receives a separate encrypted SQLite file and ephemeral test key.
Production keyring and file paths are never accessed by the test suite.
"""
import pytest
from cryptography.fernet import Fernet

from bridge.mcp_oauth_state import PersistentOAuthStore


@pytest.fixture(autouse=True)
def isolated_mcp_oauth_database(tmp_path, monkeypatch):
    original = PersistentOAuthStore.__init__
    key = Fernet.generate_key()

    def isolated_init(self, public_url, *, path=None):
        return original(
            self, public_url, path=path or tmp_path / "oauth-test.sqlite3"
        )

    monkeypatch.setattr(PersistentOAuthStore, "__init__", isolated_init)
    monkeypatch.setattr(
        PersistentOAuthStore, "_load_key", lambda self: Fernet(key)
    )
