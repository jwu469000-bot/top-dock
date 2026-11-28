"""Windows shortcut resolution, icon extraction, and application launching."""

from __future__ import annotations

import ctypes
import os
import shlex
import subprocess
from pathlib import Path
from typing import Optional, Tuple

from PySide6.QtCore import QFileInfo, QSize
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QFileIconProvider

from config import ShortcutItem

_icon_provider = QFileIconProvider()


def resolve_shortcut_metadata(file_path: str) -> Tuple[str, str]:
    """Return (display_name, normalized_path) for a selected file or .lnk shortcut."""
    path_obj = Path(file_path)
    display_name = path_obj.stem or path_obj.name

    if path_obj.suffix.lower() == ".lnk":
        try:
            import win32com.client  # type: ignore

            shell = win32com.client.Dispatch("WScript.Shell")
            shortcut = shell.CreateShortCut(str(path_obj))
            target = getattr(shortcut, "Targetpath", "") or ""
            if target and not display_name:
                display_name = Path(target).stem
        except Exception:
            pass

    return display_name, str(path_obj)


def extract_app_icon(file_path: str, size: int = 40, fallback_label: str = "A") -> QIcon:
    """Extract a crisp icon for an executable, .lnk shortcut, or file."""
    path_obj = Path(file_path)
    if path_obj.exists():
        info = QFileInfo(str(path_obj))
        icon = _icon_provider.icon(info)
        if not icon.isNull():
            pixmap = icon.pixmap(QSize(size, size))
            if not pixmap.isNull():
                return QIcon(pixmap)

        # Fallback: try extracting via win32gui for .exe/.dll if QFileIconProvider returned empty
        if path_obj.suffix.lower() in {".exe", ".dll", ".ico"}:
            win_icon = _extract_win32_icon(str(path_obj), size)
            if win_icon is not None:
                return win_icon

    return _create_fallback_icon(fallback_label, size)


def _extract_win32_icon(file_path: str, size: int) -> Optional[QIcon]:
    """Extract large icon via Win32 API and convert to QIcon."""
    try:
        import win32gui  # type: ignore
        import win32ui  # type: ignore
        from PySide6.QtGui import QImage

        large, small = win32gui.ExtractIconEx(file_path, 0)
        hicon = large[0] if large else (small[0] if small else None)
        if not hicon:
            return None

        try:
            hdc = win32ui.CreateDCFromHandle(win32gui.GetDC(0))
            hbmp = win32ui.CreateBitmap()
            hbmp.CreateCompatibleBitmap(hdc, size, size)
            mem_dc = hdc.CreateCompatibleDC()
            mem_dc.SelectObject(hbmp)
            win32gui.DrawIconEx(mem_dc.GetHandleOutput(), 0, 0, hicon, size, size, 0, None, 0x0003)
            bmp_bits = hbmp.GetBitmapBits(True)
            img = QImage(bmp_bits, size, size, QImage.Format.Format_ARGB32)
            pixmap = QPixmap.fromImage(img.copy())
            mem_dc.DeleteDC()
            win32gui.DeleteObject(hbmp.GetHandle())
            return QIcon(pixmap)
        finally:
            for h in large + small:
                try:
                    win32gui.DestroyIcon(h)
                except Exception:
                    pass
    except Exception:
        return None


def _create_fallback_icon(label: str, size: int) -> QIcon:
    """Create a clean rounded badge icon when no native icon is found."""
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#3B82F6"))
    painter.setPen(QColor(255, 255, 255, 45))
    painter.drawRoundedRect(2, 2, size - 4, size - 4, 10, 10)
    painter.setPen(QColor("#FFFFFF"))
    font = QFont("Segoe UI", max(10, size // 2 - 4), QFont.Weight.Bold)
    painter.setFont(font)
    letter = (label.strip()[:1] or "A").upper()
    painter.drawText(pixmap.rect(), 0x0084, letter)  # AlignCenter
    painter.end()
    return QIcon(pixmap)


def launch_shortcut(item: ShortcutItem) -> Tuple[bool, str]:
    """Launch the target program represented by a ShortcutItem."""
    target = item.path.strip()
    if not target:
        return False, "快捷方式路径为空"

    path_obj = Path(target)
    if not path_obj.exists() and not target.startswith(("http://", "https://", "ms-")):
        return False, f"找不到目标程序：\n{target}"

    working_dir = item.working_dir.strip() or (
        str(path_obj.parent) if path_obj.exists() and path_obj.is_file() else None
    )

    try:
        if item.args.strip():
            if os.name == "nt":
                res = ctypes.windll.shell32.ShellExecuteW(
                    None,
                    "open",
                    target,
                    item.args.strip(),
                    working_dir,
                    1,
                )
                if res <= 32:
                    raise OSError(f"ShellExecuteW failed with code {res}")
            else:
                subprocess.Popen([target, *shlex.split(item.args)], cwd=working_dir)
        else:
            if os.name == "nt":
                os.startfile(target)  # type: ignore[attr-defined]
            else:
                subprocess.Popen([target], cwd=working_dir)
        return True, ""
    except Exception as exc:
        return False, f"无法启动 {item.name}：\n{exc}"
