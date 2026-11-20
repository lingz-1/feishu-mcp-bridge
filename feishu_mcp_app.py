"""Feishu MCP desktop application and bundled MCP background entry point.

PyInstaller builds this ONE executable. The executable runs three isolated
roles via --bridge-mode: GUI, supervisor and OAuth-protected MCP server.
Credentials live outside the executable in per-user LOCALAPPDATA.
"""
from __future__ import annotations

import multiprocessing
import sys


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()
    args = list(sys.argv[1:] if argv is None else argv)

    if args == ["--selftest"]:
        # Headless startup check used in Windows build CI. No authentication
        # store, listener, or network connection is opened.
        from bridge.runtime_paths import ROOT, command_for, is_frozen
        import scripts.feishu_mcp_gui
        import scripts.autostart_services
        import scripts.selfhosted_mcp
        import scripts.app_setup
        assert command_for("mcp")
        assert ROOT
        return 0

    if args[:1] == ["--bridge-mode"]:
        if len(args) != 2 or args[1] not in ("mcp", "supervisor", "gui"):
            return 2
        role = args[1]
    elif not args:
        role = "gui"
    else:
        return 2

    if role == "mcp":
        from scripts.selfhosted_mcp import main as run_mcp
        run_mcp()
    elif role == "supervisor":
        from scripts.autostart_services import main as run_supervisor
        run_supervisor()
    else:
        from scripts.feishu_mcp_gui import main as run_gui
        run_gui()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
