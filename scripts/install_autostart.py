"""One Windows login autostart entry, controlled from the GUI.

Does not modify OAuth credentials or force-stop manual MCP/ngrok processes.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from bridge.deployment_config import ROOT, load_deployment_config
from scripts.install_service_controls import install_shortcuts

STARTUP_NAME = "Feishu-MCP-Bridge.cmd"
SIGNATURE = "-m scripts.autostart_services"


def startup_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise RuntimeError("APPDATA missing. Install under your own Windows user.")
    return (Path(appdata) / "Microsoft" / "Windows" / "Start Menu"
            / "Programs" / "Startup" / STARTUP_NAME)


def startup_enabled() -> bool:
    target = startup_path()
    try:
        return target.is_file() and SIGNATURE in target.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False


def install_startup_only() -> Path:
    if os.name != "nt":
        raise RuntimeError("Windows autostart requires Windows.")
    load_deployment_config()
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        raise RuntimeError("pythonw.exe missing in current Python installation.")
    if any('"' in item or "\n" in item or "\r" in item
           for item in (str(ROOT), str(pythonw))):
        raise ValueError("Unsupported quotes/newlines in installation paths.")

    target = startup_path()
    script = (
        "@echo off\n"
        f'cd /d "{ROOT}"\n'
        f'start "" /min "{pythonw}" -m scripts.autostart_services\n'
    )
    if target.is_file():
        previous = target.read_text(encoding="utf-8")
        if SIGNATURE not in previous:
            raise FileExistsError("Startup entry belongs to another application; refusing overwrite.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(script, encoding="utf-8")
    return target


def install() -> None:
    target = install_startup_only()
    launcher = install_shortcuts(python=Path(sys.executable))[0]
    print("PASS: Login autostart configured:", target)
    print("PASS: One desktop GUI entry:", launcher)
    print("No OAuth credentials were changed. The login entry starts on next user login.")


def uninstall() -> None:
    target = startup_path()
    if target.is_file() and not startup_enabled():
        raise FileExistsError("Startup entry does not belong to this app; refusing deletion.")
    target.unlink(missing_ok=True)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        install()
    elif len(sys.argv) == 2 and sys.argv[1] == "--uninstall":
        uninstall()
    else:
        raise SystemExit("Usage: python -m scripts.install_autostart [--uninstall]")
