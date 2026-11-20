"""Stable writable state directory and subprocess entry points.

Source mode keeps the original repository's .env/.secrets exactly where they
were. Frozen Windows builds store user data in LOCALAPPDATA (never Program
Files or PyInstaller's temporary _internal path).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    if is_frozen():
        local = os.environ.get("LOCALAPPDATA")
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "FeishuMCP"
    return Path(__file__).resolve().parent.parent


ROOT = project_root()


def command_for(mode: str, *, executable: str | None = None) -> list[str]:
    modules = {
        "mcp": "scripts.selfhosted_mcp",
        "supervisor": "scripts.autostart_services",
        "gui": "scripts.feishu_mcp_gui",
    }
    if mode not in modules:
        raise ValueError("Unsupported Feishu MCP application mode.")
    exe = executable or sys.executable
    if is_frozen():
        return [exe, "--bridge-mode", mode]
    return [exe, "-m", modules[mode]]
