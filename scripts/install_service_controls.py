"""Create double-click desktop controls with the current Python interpreter.

No manual PID/Task Manager operations. The supervisor identity is verified by
scripts.manage_service before it can be stopped.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from bridge.deployment_config import ROOT


def install_shortcuts(*, python: Path | None = None, destination: Path | None = None) -> list[Path]:
    if os.name != "nt" and destination is None:
        raise RuntimeError("Desktop controls are Windows-only.")
    interpreter = (python or Path(sys.executable)).resolve()
    folder = (destination or Path.home() / "Desktop").resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if any('"' in str(value) or '\n' in str(value) or '\r' in str(value)
           for value in (interpreter, ROOT)):
        raise ValueError("Unsafe path for Windows command launcher.")

    result = []
    for action, caption in (
        ("start", "Start-Feishu-MCP"),
        ("stop", "Stop-Feishu-MCP"),
        ("restart", "Restart-Feishu-MCP"),
        ("status", "Status-Feishu-MCP"),
        ("verify", "Verify-Feishu-OAuth"),
    ):
        target = folder / (caption + ".cmd")
        module = "scripts.verify_oauth_endpoint" if action == "verify" else "scripts.manage_service"
        target.write_text(
            "@echo off\n"
            f'cd /d "{ROOT}"\n'
            f'"{interpreter}" -m {module}{"" if action == "verify" else " " + action}\n'
            "if errorlevel 1 (\n"
            "  echo.\n"
            "  echo Service operation failed; check the message above.\n"
            "  pause\n"
            ")\n",
            encoding="utf-8",
        )
        result.append(target)
    return result


if __name__ == "__main__":
    for path in install_shortcuts():
        print("Installed:", path)
