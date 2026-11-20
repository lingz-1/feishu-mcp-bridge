"""One-time Windows Startup installer; actual configuration lives ONLY in .env."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from bridge.deployment_config import ROOT, load_deployment_config
from scripts.install_service_controls import install_shortcuts

STARTUP_NAME = "Feishu-MCP-Bridge.cmd"


def startup_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise RuntimeError("APPDATA missing. Install under your own Windows user.")
    return (Path(appdata) / "Microsoft" / "Windows" / "Start Menu"
            / "Programs" / "Startup" / STARTUP_NAME)


def install():
    if os.name != "nt":
        raise RuntimeError("Windows autostart installer requires Windows.")
    config = load_deployment_config()
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        raise RuntimeError("pythonw.exe missing in current Python installation.")
    for item in (str(ROOT), str(pythonw)):
        if '"' in item or "\n" in item or "\r" in item:
            raise ValueError("Unsupported quotes/newlines in installation paths.")
    target = startup_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        '@echo off\n'
        f'cd /d "{ROOT}"\n'
        f'start "" /min "{pythonw}" -m scripts.autostart_services\n',
        encoding="utf-8",
    )
    shortcuts = install_shortcuts(python=Path(sys.executable))
    print("PASS: Login startup installed:", target)
    print("PASS: Desktop service controls:", len(shortcuts))
    print("MCP tunnel:", config.mcp_domain, "-> localhost:", config.mcp_port)
    print("ngrok config:", str(config.mcp_ngrok_config) if config.mcp_ngrok_config else "default current-user config")
    print("Feishu callback tunnel mode:",
          "always on" if config.callback_tunnel_always_on else "on demand (future UI)")
    print("The supervisor reads .env at every new launch; no copied port snapshot.")
    print("To activate, stop older manually started MCP/ngrok processes and log in again.")


def uninstall():
    startup_path().unlink(missing_ok=True)
    print("Startup entry removed; running processes are unaffected.")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        install()
    elif len(sys.argv) == 2 and sys.argv[1] == "--uninstall":
        uninstall()
    else:
        raise SystemExit("Usage: python -m scripts.install_autostart [--uninstall]")
