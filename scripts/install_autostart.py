"""Silent Windows logon autostart as an app shortcut, not a CMD batch file.

A normal .lnk in current-user Startup launches pythonw.exe without a console.
Existing encrypted OAuth state, domain, and running processes are untouched.
"""
from __future__ import annotations

import sys
from pathlib import Path

from bridge.deployment_config import ROOT, load_deployment_config
from bridge.runtime_paths import is_frozen
from scripts.install_service_controls import (
    _windows_shell, _write_shortcut, ensure_app_icon, install_shortcuts,
)

STARTUP_NAME = "Feishu MCP Service.lnk"
LEGACY_STARTUP_NAME = "Feishu-MCP-Bridge.cmd"
SIGNATURE = "--bridge-mode supervisor" if is_frozen() else "-m scripts.autostart_services"
LEGACY_SIGNATURE = "-m scripts.autostart_services"


def startup_path() -> Path:
    return Path(_windows_shell().SpecialFolders("Startup")) / STARTUP_NAME


def legacy_startup_path() -> Path:
    return startup_path().with_name(LEGACY_STARTUP_NAME)


def _owns_shortcut(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        old = _windows_shell().CreateShortcut(str(path))
        return (
            old.Arguments.strip() == SIGNATURE
            and Path(old.WorkingDirectory).resolve() == ROOT.resolve()
            and Path(old.TargetPath).resolve() == (
                Path(sys.executable).resolve() if is_frozen()
                else Path(sys.executable).with_name("pythonw.exe").resolve()
            )
        )
    except (OSError, ValueError):
        return False


def _owns_legacy_cmd(path: Path) -> bool:
    try:
        content = path.read_text(encoding="utf-8")
        return LEGACY_SIGNATURE in content and f'cd /d "{ROOT}"' in content
    except (OSError, UnicodeError):
        return False


def startup_enabled() -> bool:
    return _owns_shortcut(startup_path()) or _owns_legacy_cmd(legacy_startup_path())


def install_startup_only() -> Path:
    load_deployment_config()
    launcher = (Path(sys.executable) if is_frozen()
                else Path(sys.executable).with_name("pythonw.exe"))
    if not launcher.is_file():
        raise RuntimeError("Feishu MCP executable or pythonw.exe is missing.")
    legacy = legacy_startup_path()
    if legacy.is_file() and not _owns_legacy_cmd(legacy):
        raise FileExistsError("Existing legacy startup entry is not owned by this project.")
    target = startup_path()
    _write_shortcut(
        shell=_windows_shell(), target=target,
        pythonw=launcher, icon=ensure_app_icon(),
        arguments=SIGNATURE,
    )
    # Remove only the old project's self-identified batch startup entry,
    # after the new shortcut was successfully committed.
    if _owns_legacy_cmd(legacy):
        legacy.unlink()
    return target


def install() -> None:
    target = install_startup_only()
    shortcuts = install_shortcuts(python=Path(sys.executable))
    print("PASS: Silent Windows login startup installed:", target)
    print("PASS: Application shortcuts:", ", ".join(str(s) for s in shortcuts))
    print("OAuth authorization and existing processes were not changed.")


def uninstall() -> None:
    target = startup_path()
    legacy = legacy_startup_path()
    if target.is_file() and not _owns_shortcut(target):
        raise FileExistsError("Startup shortcut is not owned by this project; refusing deletion.")
    if legacy.is_file() and not _owns_legacy_cmd(legacy):
        raise FileExistsError("Legacy startup entry is not owned by this project; refusing deletion.")
    target.unlink(missing_ok=True)
    if legacy.is_file():
        legacy.unlink()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        install()
    elif len(sys.argv) == 2 and sys.argv[1] == "--uninstall":
        uninstall()
    else:
        raise SystemExit("Usage: python -m scripts.install_autostart [--uninstall]")
