"""Install one desktop entry for the Feishu MCP graphical manager.

Legacy four-button launchers created by earlier versions are removed only when
their contents match our exact known module invocation; user files are never
removed by filename alone.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from bridge.deployment_config import ROOT

LAUNCHER_NAME = "Feishu-MCP-管理界面.cmd"
LEGACY = ("Start-Feishu-MCP", "Stop-Feishu-MCP",
          "Restart-Feishu-MCP", "Status-Feishu-MCP")


def install_shortcuts(*, python: Path | None = None, destination: Path | None = None) -> list[Path]:
    if os.name != "nt" and destination is None:
        raise RuntimeError("Desktop controls are Windows-only.")
    interpreter = (python or Path(sys.executable)).resolve()
    pythonw = interpreter.with_name("pythonw.exe")
    if os.name == "nt" and not pythonw.is_file():
        raise RuntimeError("pythonw.exe missing in the current Python environment.")
    if destination is None:
        folder = Path.home() / "Desktop"
    else:
        folder = destination
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if any('"' in str(value) or "\n" in str(value) or "\r" in str(value)
           for value in (pythonw, ROOT, folder)):
        raise ValueError("Unsafe path for Windows command launcher.")

    target = folder / LAUNCHER_NAME
    new_contents = (
        "@echo off\n"
        f'cd /d "{ROOT}"\n'
        f'start "" "{pythonw}" -m scripts.feishu_mcp_gui\n'
    )
    if target.exists() and target.read_text(encoding="utf-8") != new_contents:
        raise FileExistsError("Existing desktop launcher was changed; refusing to overwrite it.")
    target.write_text(new_contents, encoding="utf-8")

    # Remove only verifiably generated old project launchers, never arbitrary
    # same-named user files or unrelated process control shortcuts.
    for stem in LEGACY:
        old = folder / (stem + ".cmd")
        if not old.is_file():
            continue
        try:
            previous = old.read_text(encoding="utf-8")
        except (UnicodeError, OSError):
            continue
        if f" -m scripts.manage_service {stem.split('-')[0].lower()}" in previous:
            old.unlink()
    return [target]


if __name__ == "__main__":
    for path in install_shortcuts():
        print("Installed:", path)
