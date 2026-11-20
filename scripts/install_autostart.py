"""One-time, non-admin Windows Startup installation for Feishu MCP Bridge.

Run with the same Windows user that owns the Feishu and MCP vault keys.
Does NOT start interactive Feishu OAuth login on every boot.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / ".secrets" / "autostart.json"
STARTUP_NAME = "Feishu-MCP-Bridge.cmd"


def startup_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise RuntimeError("APPDATA not found: run this under your normal Windows account.")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / STARTUP_NAME


def install():
    if os.name != "nt":
        raise RuntimeError("Windows autostart installer requires Windows.")
    load_dotenv(ROOT / ".env")
    public_url = os.environ.get("MCP_PUBLIC_URL", "").strip()
    parsed = urlsplit(public_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.path != "/mcp":
        raise ValueError("MCP_PUBLIC_URL must be the configured HTTPS ngrok URL ending in /mcp.")
    if os.environ.get("MCP_HOST", "127.0.0.1") != "127.0.0.1":
        raise ValueError("MCP_HOST must remain 127.0.0.1.")
    if os.environ.get("FEISHU_ENABLED", "").lower() != "true":
        raise ValueError("FEISHU_ENABLED must be true.")
    ngrok = shutil.which("ngrok")
    if not ngrok:
        raise RuntimeError("ngrok not found in PATH; install ngrok before enabling autostart.")
    mcp_config = Path(os.path.expandvars(
        os.environ.get("NGROK_MCP_CONFIG", r"%USERPROFILE%\ngrok-mcp.yml")
    )).expanduser().resolve()
    if not mcp_config.is_file():
        raise FileNotFoundError(
            f"Dedicated MCP ngrok config not found: {mcp_config}. "
            "Set NGROK_MCP_CONFIG in local .env."
        )
    state = {
        "ngrok": ngrok,
        "mcp_port": int(os.environ.get("MCP_PORT", "8000")),
        "mcp_domain": parsed.hostname,
        "mcp_config": str(mcp_config),
    }
    # Optional: keep the ORIGINAL Feishu callback ngrok endpoint alive, but
    # the actual callback listener is only used during manual reauthorization.
    feishu_config = os.environ.get("NGROK_FEISHU_CONFIG", "").strip()
    if feishu_config:
        redirect = urlsplit(os.environ.get("FEISHU_OAUTH_REDIRECT_URI", ""))
        if redirect.scheme != "https" or redirect.path != "/feishu/oauth/callback":
            raise ValueError("Invalid existing Feishu OAuth redirect URI.")
        config_path = Path(os.path.expandvars(feishu_config)).expanduser().resolve()
        if not config_path.is_file():
            raise FileNotFoundError(f"Feishu ngrok config does not exist: {config_path}")
        state.update({
            "feishu_config": str(config_path),
            "feishu_domain": redirect.hostname,
            "feishu_port": int(os.environ.get("FEISHU_OAUTH_CALLBACK_PORT", "8567")),
        })
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    if not pythonw.is_file():
        raise RuntimeError("pythonw.exe missing in current Python environment.")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    target = startup_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    # No tokens on the command line. Double quotes in local paths are rejected.
    for path in (str(ROOT), str(pythonw)):
        if '"' in path or "\n" in path:
            raise ValueError("Unsupported quote/newline in local path.")
    target.write_text(
        "@echo off\n"
        f'cd /d "{ROOT}"\n'
        f'start "" /min "{pythonw}" -m scripts.autostart_services\n',
        encoding="utf-8",
    )
    print("PASS: Windows login autostart installed:", target)
    print("MCP ngrok domain:", parsed.hostname)
    print("Feishu callback tunnel:", "enabled" if feishu_config else "not required for daily use")
    print("Runs at user login; no administrator rights or repeated setup required.")
    print("First time: log out/in or run the installed Startup .cmd once.")


def uninstall():
    target = startup_path()
    target.unlink(missing_ok=True)
    print("Removed startup entry. Running processes are not terminated.")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--uninstall":
        uninstall()
    elif len(sys.argv) == 1:
        install()
    else:
        raise SystemExit("Usage: python -m scripts.install_autostart [--uninstall]")
