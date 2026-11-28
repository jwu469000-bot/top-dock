"""Unit tests for TopDock configuration, launcher, and dock window."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import DockConfig, ShortcutItem  # noqa: E402
from dock_window import TopDockWindow  # noqa: E402
from launcher import extract_app_icon, launch_shortcut, resolve_shortcut_metadata  # noqa: E402


class TestDockConfig(unittest.TestCase):
    def test_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = DockConfig(
                shortcuts=[
                    ShortcutItem(name="Notepad", path=r"C:\Windows\System32\notepad.exe"),
                    ShortcutItem(name="Custom", path=r"C:\Tools\app.exe", args="--flag"),
                ],
                icon_size=44,
                pinned=True,
                hide_delay_ms=500,
                trigger_height_px=6,
            )
            cfg.save(cfg_path)

            loaded = DockConfig.load(cfg_path)
            self.assertEqual(loaded.icon_size, 44)
            self.assertTrue(loaded.pinned)
            self.assertEqual(loaded.hide_delay_ms, 500)
            self.assertEqual(loaded.trigger_height_px, 6)
            self.assertEqual(len(loaded.shortcuts), 2)
            self.assertEqual(loaded.shortcuts[1].args, "--flag")


class TestLauncher(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_resolve_metadata_and_icon(self) -> None:
        notepad = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "notepad.exe"
        name, normalized = resolve_shortcut_metadata(str(notepad))
        self.assertEqual(name.lower(), "notepad")
        self.assertEqual(Path(normalized), notepad)

        icon = extract_app_icon(str(notepad), 40, "N")
        self.assertFalse(icon.isNull())

        fallback = extract_app_icon(r"C:\nonexistent\missing_app.exe", 40, "M")
        self.assertFalse(fallback.isNull())

    def test_launch_missing_target_returns_error(self) -> None:
        ok, err = launch_shortcut(ShortcutItem(name="Missing", path=r"C:\nonexistent\missing.exe"))
        self.assertFalse(ok)
        self.assertIn("找不到目标程序", err)


class TestTopDockWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_dock_auto_hide_and_shortcut_ops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = DockConfig(
                shortcuts=[
                    ShortcutItem(name="One", path=r"C:\Windows\System32\notepad.exe"),
                    ShortcutItem(name="Two", path=r"C:\Windows\System32\calc.exe"),
                ],
                pinned=False,
            )
            # Redirect save path during test by monkeypatching CONFIG_PATH
            import config as config_mod

            orig_path = config_mod.CONFIG_PATH
            config_mod.CONFIG_PATH = Path(tmp) / "config.json"
            try:
                dock = TopDockWindow(cfg)
                self.assertFalse(dock._is_shown)
                self.assertFalse(dock.isVisible())

                dock.slide_show()
                self.assertTrue(dock._is_shown)
                self.assertTrue(dock.isVisible())

                dock._move_item(0, 1)
                self.assertEqual([s.name for s in dock.config.shortcuts], ["Two", "One"])

                dock._remove_item(0)
                self.assertEqual([s.name for s in dock.config.shortcuts], ["One"])

                dock.set_pinned(True)
                self.assertTrue(dock.config.pinned)
                dock.slide_hide()
                # Pinned dock ignores slide_hide
                self.assertTrue(dock._is_shown)

                dock.close()
            finally:
                config_mod.CONFIG_PATH = orig_path


class _FakeWin32Gui:
    def __init__(self, windows: dict, fg_hwnd: int, center_hit_hwnd: int = 0) -> None:
        self.windows = windows
        self.fg_hwnd = fg_hwnd
        self.center_hit_hwnd = center_hit_hwnd

    def GetForegroundWindow(self) -> int:
        return self.fg_hwnd

    def GetAncestor(self, hwnd: int, _flag: int) -> int:
        return self.windows.get(hwnd, {}).get("root", hwnd)

    def GetClassName(self, hwnd: int) -> str:
        return self.windows.get(hwnd, {}).get("cls", "")

    def GetWindowText(self, hwnd: int) -> str:
        return self.windows.get(hwnd, {}).get("title", "")

    def IsWindowVisible(self, hwnd: int) -> bool:
        return self.windows.get(hwnd, {}).get("visible", False)

    def IsIconic(self, hwnd: int) -> bool:
        return self.windows.get(hwnd, {}).get("iconic", False)

    def GetWindowRect(self, hwnd: int) -> tuple:
        return self.windows.get(hwnd, {}).get("rect", (0, 0, 0, 0))

    def GetWindowLong(self, hwnd: int, _idx: int) -> int:
        return self.windows.get(hwnd, {}).get("ex_style", 0)

    def GetWindow(self, hwnd: int, _cmd: int) -> int:
        return self.windows.get(hwnd, {}).get("prev", 0)

    def FindWindowEx(self, hwnd: int, _after: int, child_cls: str, _title) -> int:
        if child_cls == "SHELLDLL_DefView" and self.windows.get(hwnd, {}).get("has_defview", False):
            return 9999
        return 0

    def WindowFromPoint(self, _pt: tuple) -> int:
        return self.center_hit_hwnd


class TestDesktopDetection(unittest.TestCase):
    _FAKE_CON = SimpleNamespace(
        GA_ROOT=2,
        GWL_EXSTYLE=-20,
        WS_EX_TOOLWINDOW=0x00000080,
        GW_HWNDPREV=3,
        SM_CXSCREEN=1920,
        SM_CYSCREEN=1080,
    )
    _FAKE_API = SimpleNamespace(
        GetCursorPos=lambda: (500, 2),
        GetSystemMetrics=lambda idx: 1920 if idx == 1920 else 1080,
    )

    def _run_detection(self, fake_gui: _FakeWin32Gui, cloaked_hwnds: set[int] | None = None) -> bool:
        cloaked_hwnds = cloaked_hwnds or set()
        with patch.dict(
            sys.modules,
            {"win32gui": fake_gui, "win32con": self._FAKE_CON, "win32api": self._FAKE_API},
        ), patch.object(
            TopDockWindow,
            "_is_window_cloaked",
            staticmethod(lambda hwnd: hwnd in cloaked_hwnds),
        ), patch.object(
            TopDockWindow,
            "_get_process_basename",
            staticmethod(lambda hwnd: fake_gui.windows.get(hwnd, {}).get("proc", "")),
        ):
            return TopDockWindow._is_desktop_foreground()

    def test_desktop_foreground_allows_dock_even_with_wallpaper_overlay(self) -> None:
        windows = {
            20: {"cls": "WorkerW", "visible": True, "rect": (0, 0, 1920, 1080), "has_defview": True},
            30: {"cls": "WallpaperOverlay", "visible": True, "rect": (0, 0, 1920, 1080), "proc": "wallpaper64.exe"},
        }
        self.assertTrue(self._run_detection(_FakeWin32Gui(windows, fg_hwnd=20, center_hit_hwnd=30)))

    def test_minimized_foreground_app_allows_dock(self) -> None:
        windows = {
            10: {"cls": "Chrome_WidgetWin_1", "visible": True, "iconic": True, "rect": (0, 0, 1920, 1080)},
            20: {"cls": "WorkerW", "visible": True, "rect": (0, 0, 1920, 1080), "has_defview": True},
        }
        self.assertTrue(self._run_detection(_FakeWin32Gui(windows, fg_hwnd=10, center_hit_hwnd=20)))

    def test_cloaked_foreground_app_allows_dock(self) -> None:
        windows = {
            10: {"cls": "ApplicationFrameWindow", "visible": True, "iconic": False, "rect": (0, 0, 1920, 1080)},
            20: {"cls": "Progman", "visible": True, "rect": (0, 0, 1920, 1080), "has_defview": True},
        }
        self.assertTrue(
            self._run_detection(_FakeWin32Gui(windows, fg_hwnd=10, center_hit_hwnd=20), cloaked_hwnds={10})
        )

    def test_win_d_behind_desktop_or_wallpaper_allows_dock(self) -> None:
        windows = {
            10: {"cls": "Chrome_WidgetWin_1", "visible": True, "iconic": False, "rect": (0, 0, 1920, 1080), "prev": 20},
            20: {"cls": "WorkerW", "visible": True, "rect": (0, 0, 1920, 1080), "has_defview": True, "prev": 0},
        }
        self.assertTrue(self._run_detection(_FakeWin32Gui(windows, fg_hwnd=10, center_hit_hwnd=20)))

        windows_wp = {
            10: {"cls": "Chrome_WidgetWin_1", "visible": True, "iconic": False, "rect": (0, 0, 1920, 1080), "prev": 0},
            30: {"cls": "WallpaperWindow", "visible": True, "rect": (0, 0, 1920, 1080), "proc": "wallpaper64.exe"},
        }
        self.assertTrue(self._run_detection(_FakeWin32Gui(windows_wp, fg_hwnd=10, center_hit_hwnd=30)))

    def test_small_widget_overlay_or_wallpaper_fg_allows_dock(self) -> None:
        windows = {
            10: {"cls": "Chrome_WidgetWin_1", "visible": True, "iconic": False, "rect": (1700, 40, 1780, 120)},
            11: {"cls": "SomeTool", "visible": True, "iconic": False, "rect": (0, 0, 400, 400), "ex_style": 0x00000080},
            12: {"cls": "NoActOverlay", "visible": True, "iconic": False, "rect": (0, 0, 1920, 1080), "ex_style": 0x08000000},
            13: {"cls": "WallpaperWindow", "visible": True, "iconic": False, "rect": (0, 0, 1920, 1080), "proc": "wallpaper64.exe"},
        }
        for fg in (10, 11, 12, 13):
            self.assertTrue(self._run_detection(_FakeWin32Gui(windows, fg_hwnd=fg)))

    def test_active_normal_foreground_app_blocks_dock(self) -> None:
        windows = {
            10: {"cls": "Chrome_WidgetWin_1", "visible": True, "iconic": False, "rect": (100, 100, 1400, 900), "prev": 0},
            20: {"cls": "WorkerW", "visible": True, "rect": (0, 0, 1920, 1080), "has_defview": True},
        }
        self.assertFalse(self._run_detection(_FakeWin32Gui(windows, fg_hwnd=10, center_hit_hwnd=10)))

    def test_taskbar_foreground_checks_screen_center(self) -> None:
        windows = {
            5: {"cls": "Shell_TrayWnd", "visible": True, "rect": (0, 1032, 1920, 1080)},
            10: {"cls": "Chrome_WidgetWin_1", "visible": True, "iconic": False, "rect": (0, 0, 1920, 1032)},
            20: {"cls": "WorkerW", "visible": True, "rect": (0, 0, 1920, 1080), "has_defview": True},
            30: {"cls": "WallpaperWindow", "visible": True, "rect": (0, 0, 1920, 1080), "proc": "wallpaper64.exe"},
        }
        self.assertFalse(self._run_detection(_FakeWin32Gui(windows, fg_hwnd=5, center_hit_hwnd=10)))
        self.assertTrue(self._run_detection(_FakeWin32Gui(windows, fg_hwnd=5, center_hit_hwnd=20)))
        self.assertTrue(self._run_detection(_FakeWin32Gui(windows, fg_hwnd=5, center_hit_hwnd=30)))


if __name__ == "__main__":
    unittest.main()
