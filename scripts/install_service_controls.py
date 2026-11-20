"""Install an app-like Windows GUI entry: real .lnk shortcuts, no .cmd window.

Desktop and current-user Start Menu entries launch pythonw.exe directly.
No admin rights, packaged executable, shell command, or OAuth changes.
"""
from __future__ import annotations

import os
import struct
import sys
import zlib
from pathlib import Path

from bridge.deployment_config import ROOT
from bridge.runtime_paths import is_frozen

APP_NAME = "Feishu MCP"
LAUNCHER_NAME = APP_NAME + ".lnk"
OLD_GUI_LAUNCHER = "Feishu-MCP-管理界面.cmd"
LEGACY = ("Start-Feishu-MCP", "Stop-Feishu-MCP",
          "Restart-Feishu-MCP", "Status-Feishu-MCP")
ENTRYPOINT = "-m scripts.feishu_mcp_gui"


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data)) + tag + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def _app_icon_bytes() -> bytes:
    """Small native ICO with an original linked-node symbol; no third-party assets."""
    size = 64
    rows = bytearray()
    nodes = ((18, 37), (32, 18), (46, 37), (32, 49))
    edges = ((0, 1), (1, 2), (2, 3), (3, 0), (0, 2))
    for y in range(size):
        rows.append(0)  # PNG filter method: none
        for x in range(size):
            # Round-corner blue square.
            inset_x = max(9 - x, 0, x - 54)
            inset_y = max(9 - y, 0, y - 54)
            radius_sq = inset_x * inset_x + inset_y * inset_y
            if radius_sq > 64:
                rgba = (0, 0, 0, 0)
            else:
                rgba = (31, 92, 186, 255)
                for a, b in edges:
                    ax, ay = nodes[a]
                    bx, by = nodes[b]
                    dx, dy = bx - ax, by - ay
                    t = max(0., min(1., ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
                    px, py = ax + t * dx, ay + t * dy
                    if (x - px) ** 2 + (y - py) ** 2 <= 2.6 ** 2:
                        rgba = (204, 227, 255, 255)
                for nx, ny in nodes:
                    if (x - nx) ** 2 + (y - ny) ** 2 <= 5.1 ** 2:
                        rgba = (255, 255, 255, 255)
            rows.extend(rgba)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + _png_chunk(b"IDAT", zlib.compress(bytes(rows), level=9))
        + _png_chunk(b"IEND", b"")
    )
    ico_header = struct.pack("<HHH", 0, 1, 1)
    ico_entry = struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(png), 22)
    return ico_header + ico_entry + png


def ensure_app_icon(directory: Path | None = None) -> Path:
    """Install non-sensitive icon alongside local app settings, not on desktop."""
    directory = directory or ROOT / ".secrets"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "FeishuMCP.ico"
    if not target.exists():
        with target.open("xb") as output:
            output.write(_app_icon_bytes())
    return target


def _windows_shell():
    if os.name != "nt":
        raise RuntimeError("Windows shortcuts require Windows.")
    try:
        import win32com.client
    except ImportError as exc:
        raise RuntimeError("Windows shortcut support requires pywin32; reinstall requirements.txt.") from exc
    return win32com.client.Dispatch("WScript.Shell")


def _write_shortcut(*, shell, target: Path, pythonw: Path, icon: Path,
                    arguments: str = ENTRYPOINT) -> None:
    if target.exists():
        try:
            previous = shell.CreateShortcut(str(target))
            # Never overwrite a same-named user shortcut to another program.
            if (previous.Arguments.strip() != arguments
                    or Path(previous.WorkingDirectory).resolve() != ROOT.resolve()
                    or Path(previous.TargetPath).resolve() != pythonw.resolve()):
                raise FileExistsError(
                    f"Existing shortcut is not this project's entry: {target}"
                )
        except FileExistsError:
            raise
        except Exception as exc:
            raise FileExistsError(f"Cannot verify existing shortcut: {target}") from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    item = shell.CreateShortcut(str(target))
    item.TargetPath = str(pythonw)
    item.Arguments = arguments
    item.WorkingDirectory = str(ROOT)
    item.IconLocation = str(icon) + ",0"
    item.Description = "飞书 MCP 桌面管理应用"
    item.WindowStyle = 1
    item.Save()


def _remove_known_cmds(folder: Path) -> None:
    """Remove only old shortcuts whose contents identify this exact project."""
    names = ((OLD_GUI_LAUNCHER, "scripts.feishu_mcp_gui"),) + tuple(
        (stem + ".cmd", "scripts.manage_service " + stem.split("-")[0].lower())
        for stem in LEGACY
    )
    for name, module_command in names:
        old = folder / name
        if not old.is_file():
            continue
        try:
            previous = old.read_text(encoding="utf-8")
        except (UnicodeError, OSError):
            continue
        if f'cd /d "{ROOT}"' in previous and module_command in previous:
            old.unlink()


def install_shortcuts(*, python: Path | None = None,
                      destination: Path | None = None) -> list[Path]:
    """Create one desktop shortcut and, by default, one Start Menu shortcut.

    Explicit destination is a single-directory test/custom installation. The
    default uses Windows shell known folders (works with OneDrive Desktop).
    """
    shell = _windows_shell()
    interpreter = (python or Path(sys.executable)).resolve()
    launcher = interpreter if is_frozen() else interpreter.with_name("pythonw.exe")
    arguments = "" if is_frozen() else ENTRYPOINT
    if not launcher.is_file():
        raise RuntimeError("Feishu MCP executable or pythonw.exe is missing.")
    if any('"' in str(value) or "\n" in str(value) or "\r" in str(value)
           for value in (launcher, ROOT)):
        raise ValueError("Unsafe Windows launcher path.")

    icon = ensure_app_icon()
    folders = ([destination.resolve()] if destination is not None else [
        Path(shell.SpecialFolders("Desktop")),
        Path(shell.SpecialFolders("Programs")),
    ])
    result: list[Path] = []
    for folder in folders:
        target = folder / LAUNCHER_NAME
        _write_shortcut(shell=shell, target=target, pythonw=launcher,
                        icon=icon, arguments=arguments)
        result.append(target)

    # Cleanup happens only after the new native shortcut(s) were saved.
    if destination is None:
        _remove_known_cmds(folders[0])
    return result


if __name__ == "__main__":
    for path in install_shortcuts():
        print("Installed:", path)
