"""Packaged Windows entrypoint and local-only first-run config tests."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from bridge import runtime_paths
from scripts import app_setup


VALID = {
    "FEISHU_APP_ID": "cli_test",
    "FEISHU_APP_SECRET": "sample-not-a-real-secret",
    "FEISHU_ALLOWED_SPACE_IDS": "7709885505877347601",
    "MCP_PUBLIC_URL": "https://bridge.example.ngrok-free.app/mcp",
    "FEISHU_OAUTH_REDIRECT_URI": "https://other.example.ngrok-free.app/feishu/oauth/callback",
    "NGROK_EXECUTABLE": "",
}


def test_frozen_runtime_uses_per_user_writable_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_paths.sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert runtime_paths.project_root() == tmp_path / "FeishuMCP"
    assert runtime_paths.command_for("mcp", executable="C:/FeishuMCP.exe") == [
        "C:/FeishuMCP.exe", "--bridge-mode", "mcp",
    ]
    assert runtime_paths.command_for("supervisor", executable="C:/FeishuMCP.exe")[-1] == "supervisor"


def test_source_runtime_remains_python_module_launch(monkeypatch):
    monkeypatch.setattr(runtime_paths.sys, "frozen", False, raising=False)
    assert runtime_paths.command_for("mcp", executable="python") == [
        "python", "-m", "scripts.selfhosted_mcp",
    ]


def test_setup_detects_empty_or_wrong_domain():
    assert app_setup.config_issues({})  # First run requires setup.
    values = {**VALID, "FEISHU_ENABLED": "true"}
    assert app_setup.config_issues(values, require_ngrok=False) == []
    wrong = {**values, "MCP_PUBLIC_URL": "http://example.com/mcp"}
    assert any("https" in issue for issue in app_setup.config_issues(wrong, require_ngrok=False))
    same = {**values, "FEISHU_OAUTH_REDIRECT_URI": "https://bridge.example.ngrok-free.app/feishu/oauth/callback"}
    assert any("不能相同" in issue for issue in app_setup.config_issues(same, require_ngrok=False))


def test_config_save_preserves_custom_settings_and_comments(tmp_path, monkeypatch):
    monkeypatch.setattr(app_setup, "load_dotenv", lambda *args, **kwargs: None)
    (tmp_path / ".env").write_text(
        "# important user settings\nCUSTOM_RETAIN=keep-me\nMCP_PORT=8133\n",
        encoding="utf-8",
    )
    app_setup.update_env(VALID, root=tmp_path)
    saved = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "# important user settings" in saved
    assert "CUSTOM_RETAIN=keep-me" in saved
    assert app_setup.read_values(tmp_path)["MCP_PORT"] == "8133"
    assert app_setup.read_values(tmp_path)["FEISHU_APP_SECRET"] == VALID["FEISHU_APP_SECRET"]
    assert app_setup.read_values(tmp_path)["FEISHU_ENABLED"] == "true"


def test_configuration_invalid_does_not_overwrite_existing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(app_setup, "load_dotenv", lambda *args, **kwargs: None)
    target = tmp_path / ".env"
    target.write_text("# important\nFEISHU_APP_ID=original\n", encoding="utf-8")
    with pytest.raises(ValueError):
        app_setup.update_env({**VALID, "MCP_PUBLIC_URL": "https://bad.example/not-mcp"}, root=tmp_path)
    assert target.read_text(encoding="utf-8") == "# important\nFEISHU_APP_ID=original\n"


def test_existing_authorization_migration_is_explicit_and_non_destructive(tmp_path, monkeypatch):
    monkeypatch.setattr(app_setup, "load_dotenv", lambda *args, **kwargs: None)
    origin = tmp_path / "old"
    origin.mkdir()
    (origin / ".env").write_text(
        'FEISHU_APP_ID=cli_test\nMCP_PUBLIC_URL=https://bridge.example/mcp\n',
        encoding="utf-8",
    )
    secret_dir = origin / ".secrets"
    secret_dir.mkdir()
    (secret_dir / "mcp_oauth.sqlite3").write_bytes(b"encrypted-old-db")
    (secret_dir / "user-oauth_hash.enc").write_bytes(b"encrypted-feishu")
    (secret_dir / "service_status.json").write_text("stale status")
    dest = tmp_path / "new"
    assert "已导入" in app_setup.import_existing(origin / ".env", root=dest)
    assert (dest / ".secrets" / "mcp_oauth.sqlite3").read_bytes() == b"encrypted-old-db"
    assert (dest / ".secrets" / "user-oauth_hash.enc").read_bytes() == b"encrypted-feishu"
    assert not (dest / ".secrets" / "service_status.json").exists()
    with pytest.raises(FileExistsError):
        app_setup.import_existing(origin / ".env", root=dest)


def test_exe_entrypoint_selftest_source_mode_without_display_or_network():
    import feishu_mcp_app
    assert feishu_mcp_app.main(["--selftest"]) == 0
    assert feishu_mcp_app.main(["--bridge-mode", "bogus"]) == 2
