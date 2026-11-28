"""Floating top-of-screen dock window with auto-hide and shortcut management."""

from __future__ import annotations

import ctypes
from pathlib import Path
from typing import List, Optional
from urllib.parse import unquote

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QIcon,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import config as config_mod
from config import DockConfig, ShortcutItem
from launcher import extract_app_icon, launch_shortcut, resolve_shortcut_metadata

_DESKTOP_LAYER_CLASSES = frozenset({"Progman", "WorkerW"})
_TASKBAR_CLASSES = frozenset(
    {
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "TopLevelWindowForOverflowXamlIsland",
        "TaskListThumbnailWnd",
    }
)
_DESKTOP_SHELL_CLASSES = _DESKTOP_LAYER_CLASSES | _TASKBAR_CLASSES
_DESKTOP_HELPER_PROCS = frozenset(
    {
        "wallpaper64.exe",
        "wallpaper32.exe",
        "wallpaperservice64.exe",
        "desktopiconlock.exe",
    }
)
_DWMWA_CLOAKED = 14


class AddShortcutDialog(QDialog):
    """Dialog for adding or editing a shortcut item."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        item: Optional[ShortcutItem] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑快捷方式" if item else "添加快捷方式")
        self.setMinimumWidth(420)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(item.path if item else "")
        self.path_edit.setPlaceholderText("选择 .exe / .lnk / .bat 或输入网址...")
        browse_btn = QPushButton("浏览...")
        browse_btn.clicked.connect(self._browse_file)
        path_row.addWidget(self.path_edit)
        path_row.addWidget(browse_btn)

        self.name_edit = QLineEdit(item.name if item else "")
        self.name_edit.setPlaceholderText("显示名称（留空则自动识别）")

        self.args_edit = QLineEdit(item.args if item else "")
        self.args_edit.setPlaceholderText("可选启动参数，例如 --incognito")

        form.addRow("程序路径:", path_row)
        form.addRow("显示名称:", self.name_edit)
        form.addRow("启动参数:", self.args_edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择要添加的程序或快捷方式",
            str(Path.home()),
            "程序与快捷方式 (*.exe *.lnk *.bat *.cmd *.url);;所有文件 (*.*)",
        )
        if not file_path:
            return
        name, normalized = resolve_shortcut_metadata(file_path)
        self.path_edit.setText(normalized)
        if not self.name_edit.text().strip():
            self.name_edit.setText(name)

    def _on_accept(self) -> None:
        path = self.path_edit.text().strip()
        if not path:
            QMessageBox.warning(self, "提示", "请选择或输入程序路径。")
            return
        if not self.name_edit.text().strip():
            name, _ = resolve_shortcut_metadata(path)
            self.name_edit.setText(name)
        self.accept()

    def to_shortcut_item(self) -> ShortcutItem:
        path = self.path_edit.text().strip()
        name = self.name_edit.text().strip() or Path(path).stem or "App"
        return ShortcutItem(
            name=name,
            path=path,
            args=self.args_edit.text().strip(),
        )


class DockIconButton(QToolButton):
    """Single application shortcut button on the floating dock."""

    def __init__(self, item: ShortcutItem, icon_size: int, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.item = item
        self._icon_size = icon_size

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.setIcon(extract_app_icon(item.path, icon_size, item.name))
        self.setIconSize(QSize(icon_size, icon_size))
        self.setFixedSize(icon_size + 16, icon_size + 16)
        self.setToolTip(item.name)
        self.setStyleSheet(
            """
            QToolButton {
                background: transparent;
                border: 1px solid transparent;
                border-radius: 12px;
                padding: 4px;
            }
            QToolButton:hover {
                background: rgba(255, 255, 255, 0.16);
                border: 1px solid rgba(255, 255, 255, 0.22);
            }
            QToolButton:pressed {
                background: rgba(255, 255, 255, 0.28);
            }
            """
        )


class TopDockWindow(QWidget):
    """Frameless, always-on-top horizontal dock that auto-hides at the top edge."""

    config_changed = Signal()
    quit_requested = Signal()

    def __init__(self, config: DockConfig) -> None:
        super().__init__(None)
        self.config = config
        self._is_shown = False
        self._is_hiding = False
        self._interaction_lock = False

        self.setWindowTitle("TopDock")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAcceptDrops(True)

        self._build_ui()
        self._rebuild_shortcuts()

        # Slide animation
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(180)
        self._anim.finished.connect(self._on_anim_finished)

        # Delayed hide timer so moving slightly off doesn't flicker
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.slide_hide)

        # Global cursor polling timer (40ms)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(40)
        self._poll_timer.timeout.connect(self._check_cursor_position)
        self._poll_timer.start()

        # Hot-reload config.json when modified externally
        self._last_config_mtime = self._get_config_mtime()
        self._config_watch_timer = QTimer(self)
        self._config_watch_timer.setInterval(1000)
        self._config_watch_timer.timeout.connect(self._check_config_reload)
        self._config_watch_timer.start()

        if self.config.pinned:
            self.slide_show()
        else:
            # Briefly show on startup so the user sees the dock is active, then auto-hide
            QTimer.singleShot(150, self._show_briefly_on_startup)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 10)

        self.container = QFrame(self)
        self.container.setObjectName("DockContainer")
        self.container.setStyleSheet(
            """
            #DockContainer {
                background-color: rgba(24, 26, 32, 228);
                border: 1px solid rgba(255, 255, 255, 42);
                border-radius: 18px;
            }
            """
        )

        self.bar_layout = QHBoxLayout(self.container)
        self.bar_layout.setContentsMargins(12, 8, 12, 8)
        self.bar_layout.setSpacing(6)

        self.shortcuts_layout = QHBoxLayout()
        self.shortcuts_layout.setContentsMargins(0, 0, 0, 0)
        self.shortcuts_layout.setSpacing(6)
        self.bar_layout.addLayout(self.shortcuts_layout)

        # Separator
        self.separator = QFrame(self.container)
        self.separator.setFrameShape(QFrame.Shape.VLine)
        self.separator.setFixedWidth(1)
        self.separator.setFixedHeight(self.config.icon_size)
        self.separator.setStyleSheet("background-color: rgba(255, 255, 255, 45);")
        self.bar_layout.addWidget(self.separator)

        # Add shortcut button
        self.add_btn = QToolButton(self.container)
        self.add_btn.setText("+")
        self.add_btn.setToolTip("添加软件快捷方式（也可直接拖入 .exe / .lnk 文件）")
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.setFixedSize(self.config.icon_size + 10, self.config.icon_size + 10)
        self.add_btn.setFont(QFont("Segoe UI", 16, QFont.Weight.DemiBold))
        self.add_btn.setStyleSheet(
            """
            QToolButton {
                color: rgba(255, 255, 255, 220);
                background: rgba(255, 255, 255, 18);
                border: 1px dashed rgba(255, 255, 255, 55);
                border-radius: 12px;
            }
            QToolButton:hover {
                background: rgba(59, 130, 246, 170);
                border: 1px solid rgba(147, 197, 253, 210);
                color: #FFFFFF;
            }
            """
        )
        self.add_btn.clicked.connect(self.open_add_dialog)
        self.bar_layout.addWidget(self.add_btn)

        # Pin toggle button
        self.pin_btn = QToolButton(self.container)
        self.pin_btn.setCheckable(True)
        self.pin_btn.setChecked(self.config.pinned)
        self.pin_btn.setText("📌")
        self.pin_btn.setToolTip("固定在顶部（取消勾选则恢复自动隐藏）")
        self.pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_btn.setFixedSize(32, self.config.icon_size + 10)
        self.pin_btn.setStyleSheet(
            """
            QToolButton {
                color: rgba(255, 255, 255, 175);
                background: transparent;
                border: 1px solid transparent;
                border-radius: 10px;
                font-size: 14px;
            }
            QToolButton:hover {
                background: rgba(255, 255, 255, 24);
            }
            QToolButton:checked {
                background: rgba(59, 130, 246, 160);
                border: 1px solid rgba(147, 197, 253, 180);
                color: #FFFFFF;
            }
            """
        )
        self.pin_btn.toggled.connect(self.set_pinned)
        self.bar_layout.addWidget(self.pin_btn)

        outer.addWidget(self.container)

    def _clear_shortcuts_layout(self) -> None:
        while self.shortcuts_layout.count():
            child = self.shortcuts_layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()

    def _rebuild_shortcuts(self) -> None:
        self._clear_shortcuts_layout()
        if not self.config.shortcuts:
            empty_label = QLabel("点击 + 或拖入软件添加快捷方式")
            empty_label.setStyleSheet("color: rgba(255, 255, 255, 160); padding: 0 8px;")
            self.shortcuts_layout.addWidget(empty_label)
        else:
            for idx, item in enumerate(self.config.shortcuts):
                btn = DockIconButton(item, self.config.icon_size, self.container)
                btn.clicked.connect(lambda _checked=False, s=item: self._launch_item(s))
                btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                btn.customContextMenuRequested.connect(
                    lambda pos, b=btn, i=idx: self._show_item_context_menu(b, i, pos)
                )
                self.shortcuts_layout.addWidget(btn)

        self.adjustSize()
        self._reposition_horizontally()

    def _target_screen_geometry(self) -> QRect:
        screen = QApplication.primaryScreen()
        if screen is None:
            return QRect(0, 0, 1920, 1080)
        return screen.geometry()

    def _shown_pos(self) -> QPoint:
        geo = self._target_screen_geometry()
        x = geo.x() + (geo.width() - self.width()) // 2
        y = geo.y()
        return QPoint(x, y)

    def _hidden_pos(self) -> QPoint:
        shown = self._shown_pos()
        return QPoint(shown.x(), shown.y() - self.height() - 4)

    def _place_hidden(self) -> None:
        self.move(self._hidden_pos())

    def _reposition_horizontally(self) -> None:
        target = self._shown_pos() if self._is_shown else self._hidden_pos()
        self.move(target)

    def _show_briefly_on_startup(self) -> None:
        self.show_from_external_trigger(2500)

    def show_from_external_trigger(self, hold_ms: int = 3000) -> None:
        """Show the dock and hold it visible briefly even if cursor is elsewhere."""
        self.slide_show()
        if not self.config.pinned:
            self._hide_timer.start(hold_ms)

    @staticmethod
    def _get_root_hwnd(hwnd: int, win32gui, win32con) -> int:
        if not hwnd:
            return 0
        return win32gui.GetAncestor(hwnd, win32con.GA_ROOT) or hwnd

    @staticmethod
    def _is_window_cloaked(hwnd: int) -> bool:
        try:
            cloaked = ctypes.c_int(0)
            ctypes.windll.dwmapi.DwmGetWindowAttribute(
                hwnd,
                _DWMWA_CLOAKED,
                ctypes.byref(cloaked),
                ctypes.sizeof(cloaked),
            )
            return cloaked.value != 0
        except Exception:
            return False

    @staticmethod
    def _get_process_basename(hwnd: int) -> str:
        try:
            import win32process  # type: ignore

            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if not pid:
                return ""
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return ""
            try:
                buf = ctypes.create_unicode_buffer(512)
                size = ctypes.c_uint(512)
                if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    return Path(buf.value).name.lower()
                return ""
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return ""

    @staticmethod
    def _is_desktop_or_shell_hwnd(hwnd: int, win32gui, win32con) -> bool:
        root = TopDockWindow._get_root_hwnd(hwnd, win32gui, win32con)
        if root == 0:
            return True
        if win32gui.GetClassName(root) in _DESKTOP_SHELL_CLASSES:
            return True
        return win32gui.GetWindowText(root) == "TopDock"

    @staticmethod
    def _is_active_normal_app_window(hwnd: int, win32gui, win32con) -> bool:
        root = TopDockWindow._get_root_hwnd(hwnd, win32gui, win32con)
        if root == 0 or TopDockWindow._is_desktop_or_shell_hwnd(root, win32gui, win32con):
            return False
        if not win32gui.IsWindowVisible(root) or win32gui.IsIconic(root):
            return False
        if TopDockWindow._is_window_cloaked(root):
            return False
        left, top, right, bottom = win32gui.GetWindowRect(root)
        w, h = right - left, bottom - top
        if w <= 0 or h <= 0:
            return False
        ex_style = win32gui.GetWindowLong(root, win32con.GWL_EXSTYLE)
        ignored_styles = 0x00000080 | 0x08000000 | 0x00000020  # TOOLWINDOW | NOACTIVATE | TRANSPARENT
        if (ex_style & ignored_styles) != 0 or (w <= 260 and h <= 260):
            return False
        if TopDockWindow._get_process_basename(root) in _DESKTOP_HELPER_PROCS:
            return False
        return True

    @staticmethod
    def _is_window_behind_desktop(hwnd: int, win32gui, win32con, win32api) -> bool:
        root = TopDockWindow._get_root_hwnd(hwnd, win32gui, win32con)
        cur = win32gui.GetWindow(root, win32con.GW_HWNDPREV)
        steps = 0
        while cur and steps < 500:
            if (
                win32gui.IsWindowVisible(cur)
                and win32gui.GetClassName(cur) in _DESKTOP_LAYER_CLASSES
                and win32gui.FindWindowEx(cur, 0, "SHELLDLL_DefView", None) != 0
            ):
                return True
            cur = win32gui.GetWindow(cur, win32con.GW_HWNDPREV)
            steps += 1

        left, top, right, bottom = win32gui.GetWindowRect(root)
        screen_w = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
        screen_h = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)
        clamped_l = max(0, left)
        clamped_t = max(0, top)
        clamped_r = min(screen_w, right)
        clamped_b = min(screen_h, bottom)
        if clamped_r > clamped_l and clamped_b > clamped_t:
            cx = (clamped_l + clamped_r) // 2
            cy = (clamped_t + clamped_b) // 2
            hit = win32gui.WindowFromPoint((cx, cy))
            hit_root = TopDockWindow._get_root_hwnd(hit, win32gui, win32con)
            if hit_root and (
                win32gui.GetClassName(hit_root) in _DESKTOP_LAYER_CLASSES
                or TopDockWindow._get_process_basename(hit_root) in _DESKTOP_HELPER_PROCS
            ):
                return True
        return False

    @staticmethod
    def _is_desktop_foreground() -> bool:
        """Return True if the user is currently viewing the desktop."""
        try:
            import win32api  # type: ignore
            import win32con  # type: ignore
            import win32gui  # type: ignore

            fg = win32gui.GetForegroundWindow()
            fg_root = TopDockWindow._get_root_hwnd(fg, win32gui, win32con)
            if (
                fg_root == 0
                or win32gui.GetClassName(fg_root) in _DESKTOP_LAYER_CLASSES
                or win32gui.GetWindowText(fg_root) == "TopDock"
            ):
                return True

            if win32gui.GetClassName(fg_root) in _TASKBAR_CLASSES:
                cx = win32api.GetSystemMetrics(win32con.SM_CXSCREEN) // 2
                cy = win32api.GetSystemMetrics(win32con.SM_CYSCREEN) // 2
                center_hit = win32gui.WindowFromPoint((cx, cy))
                return not TopDockWindow._is_active_normal_app_window(
                    center_hit, win32gui, win32con
                )

            if not TopDockWindow._is_active_normal_app_window(fg_root, win32gui, win32con):
                return True

            if TopDockWindow._is_window_behind_desktop(fg_root, win32gui, win32con, win32api):
                return True

            try:
                cls_name = win32gui.GetClassName(fg_root)
                title = win32gui.GetWindowText(fg_root)
                proc = TopDockWindow._get_process_basename(fg_root)
                rect = win32gui.GetWindowRect(fg_root)
                ex_style = hex(win32gui.GetWindowLong(fg_root, win32con.GWL_EXSTYLE))
                diag_path = Path(__file__).resolve().parent / "last_blocked_fg.txt"
                diag_path.write_text(
                    f"hwnd={fg_root} cls={cls_name!r} title={title!r} proc={proc!r} rect={rect} ex={ex_style}\n",
                    encoding="utf-8",
                )
            except Exception:
                pass
            return False
        except Exception:
            return True

    @staticmethod
    def _debug_log(message: str) -> None:
        """Append a line to debug.log next to the app (capped at ~200 KB)."""
        try:
            import datetime

            log_path = Path(__file__).resolve().parent / "debug.log"
            if log_path.exists() and log_path.stat().st_size > 200_000:
                log_path.unlink()
            stamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"{stamp} {message}\n")
        except Exception:
            pass

    @staticmethod
    def _describe_foreground() -> str:
        try:
            import win32con  # type: ignore
            import win32gui  # type: ignore

            fg = win32gui.GetForegroundWindow()
            root = TopDockWindow._get_root_hwnd(fg, win32gui, win32con)
            if not root:
                return "none"
            return (
                f"[cls={win32gui.GetClassName(root)!r} title={win32gui.GetWindowText(root)[:40]!r} "
                f"proc={TopDockWindow._get_process_basename(root)!r} "
                f"iconic={bool(win32gui.IsIconic(root))} cloaked={TopDockWindow._is_window_cloaked(root)} "
                f"rect={win32gui.GetWindowRect(root)} "
                f"ex={hex(win32gui.GetWindowLong(root, win32con.GWL_EXSTYLE))}]"
            )
        except Exception as exc:
            return f"error:{exc}"

    def _ensure_win32_topmost(self) -> None:
        try:
            import win32con  # type: ignore
            import win32gui  # type: ignore

            hwnd = int(self.winId())
            win32gui.SetWindowPos(
                hwnd,
                win32con.HWND_TOPMOST,
                0,
                0,
                0,
                0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
            )
        except Exception:
            pass

    def slide_show(self) -> None:
        self._hide_timer.stop()
        if self._is_shown and not self._is_hiding:
            return
        self._is_hiding = False
        self._is_shown = True
        if not self.isVisible():
            shown = self._shown_pos()
            self.move(shown.x(), max(0, shown.y() - 24))
            self.show()
        self.raise_()
        self._ensure_win32_topmost()
        self.update()

        self._anim.stop()
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(self._shown_pos())
        self._anim.start()

    def slide_hide(self) -> None:
        if self.config.pinned or self._interaction_lock:
            return
        if not self._is_shown or self._is_hiding:
            return
        self._is_hiding = True
        self._anim.stop()
        self._anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(self._hidden_pos())
        self._anim.start()

    def _on_anim_finished(self) -> None:
        if self._is_hiding:
            self._is_hiding = False
            self._is_shown = False
            self.hide()
        elif self._is_shown:
            self._ensure_win32_topmost()

    def _check_cursor_position(self) -> None:
        if self._interaction_lock:
            return
        if self.config.pinned:
            if not self._is_shown:
                self.slide_show()
            return

        pos = QCursor.pos()
        geo = self._target_screen_geometry()

        # Self-heal: state says shown but the window is actually hidden/minimized
        # (e.g. after Win+D / Show Desktop hid it behind our back).
        if self._is_shown and not self._is_hiding and (not self.isVisible() or self.isMinimized()):
            self._debug_log("self-heal: _is_shown=True but window not visible -> reset")
            self._anim.stop()
            self._is_shown = False
            self.hide()

        trigger_h = max(8, self.config.trigger_height_px)
        in_top_edge = geo.top() <= pos.y() <= geo.top() + trigger_h
        not_top_right_corner = pos.x() <= geo.right() - 120
        in_zone = in_top_edge and not_top_right_corner
        entered_zone = in_zone and not getattr(self, "_was_in_zone", False)
        self._was_in_zone = in_zone

        if not self._is_shown:
            if in_zone:
                is_desktop = self._is_desktop_foreground()
                if entered_zone:
                    self._debug_log(
                        f"top-edge hit pos=({pos.x()},{pos.y()}) desktop={is_desktop} "
                        f"visible={self.isVisible()} hiding={self._is_hiding} fg={self._describe_foreground()}"
                    )
                if is_desktop:
                    self.slide_show()
        else:
            # Keep visible while cursor is inside the dock (with small padding)
            dock_rect = self.frameGeometry().adjusted(-16, -8, 16, 18)
            if dock_rect.contains(pos):
                self._hide_timer.stop()
                if self._is_hiding:
                    self.slide_show()
            else:
                if not self._hide_timer.isActive() and not self._is_hiding:
                    self._hide_timer.start(self.config.hide_delay_ms)

    def _launch_item(self, item: ShortcutItem) -> None:
        ok, err = launch_shortcut(item)
        if not ok:
            self._interaction_lock = True
            try:
                QMessageBox.warning(self, "启动失败", err)
            finally:
                self._interaction_lock = False
        elif not self.config.pinned:
            self._hide_timer.start(220)

    @staticmethod
    def _get_config_mtime() -> int:
        try:
            return config_mod.CONFIG_PATH.stat().st_mtime_ns
        except OSError:
            return 0

    def _save_config(self) -> None:
        self.config.save()
        self._last_config_mtime = self._get_config_mtime()

    def _check_config_reload(self) -> None:
        if self._interaction_lock:
            return
        mtime = self._get_config_mtime()
        if mtime and mtime != self._last_config_mtime:
            self._last_config_mtime = mtime
            self.config = DockConfig.load()
            self.pin_btn.blockSignals(True)
            self.pin_btn.setChecked(self.config.pinned)
            self.pin_btn.blockSignals(False)
            self._rebuild_shortcuts()
            self.config_changed.emit()

    def set_pinned(self, pinned: bool) -> None:
        self.config.pinned = pinned
        self.pin_btn.setChecked(pinned)
        self._save_config()
        self.config_changed.emit()
        if pinned:
            self.slide_show()

    def open_add_dialog(self) -> None:
        self._interaction_lock = True
        self.slide_show()
        try:
            dlg = AddShortcutDialog(self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.config.shortcuts.append(dlg.to_shortcut_item())
                self._save_config()
                self._rebuild_shortcuts()
                self.config_changed.emit()
        finally:
            self._interaction_lock = False

    def _show_item_context_menu(self, button: QWidget, index: int, local_pos: QPoint) -> None:
        self._interaction_lock = True
        try:
            item = self.config.shortcuts[index]
            menu = QMenu(self)

            open_act = QAction("打开", menu)
            open_act.triggered.connect(lambda: self._launch_item(item))
            menu.addAction(open_act)

            menu.addSeparator()

            rename_act = QAction("重命名...", menu)
            rename_act.triggered.connect(lambda: self._rename_item(index))
            menu.addAction(rename_act)

            edit_act = QAction("编辑路径与参数...", menu)
            edit_act.triggered.connect(lambda: self._edit_item(index))
            menu.addAction(edit_act)

            if index > 0:
                left_act = QAction("向左移动", menu)
                left_act.triggered.connect(lambda: self._move_item(index, -1))
                menu.addAction(left_act)

            if index < len(self.config.shortcuts) - 1:
                right_act = QAction("向右移动", menu)
                right_act.triggered.connect(lambda: self._move_item(index, 1))
                menu.addAction(right_act)

            menu.addSeparator()

            remove_act = QAction("移除快捷方式", menu)
            remove_act.triggered.connect(lambda: self._remove_item(index))
            menu.addAction(remove_act)

            menu.exec(button.mapToGlobal(local_pos))
        finally:
            self._interaction_lock = False

    def _rename_item(self, index: int) -> None:
        item = self.config.shortcuts[index]
        new_name, ok = QInputDialog.getText(
            self, "重命名快捷方式", "输入新的显示名称:", text=item.name
        )
        if ok and new_name.strip():
            item.name = new_name.strip()
            self._save_config()
            self._rebuild_shortcuts()
            self.config_changed.emit()

    def _edit_item(self, index: int) -> None:
        item = self.config.shortcuts[index]
        dlg = AddShortcutDialog(self, item=item)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.config.shortcuts[index] = dlg.to_shortcut_item()
            self._save_config()
            self._rebuild_shortcuts()
            self.config_changed.emit()

    def _move_item(self, index: int, delta: int) -> None:
        new_index = index + delta
        if 0 <= new_index < len(self.config.shortcuts):
            items = self.config.shortcuts
            items[index], items[new_index] = items[new_index], items[index]
            self._save_config()
            self._rebuild_shortcuts()
            self.config_changed.emit()

    def _remove_item(self, index: int) -> None:
        self.config.shortcuts.pop(index)
        self._save_config()
        self._rebuild_shortcuts()
        self.config_changed.emit()

    def contextMenuEvent(self, event) -> None:
        self._interaction_lock = True
        try:
            menu = QMenu(self)
            add_act = QAction("添加快捷方式...", menu)
            add_act.triggered.connect(self.open_add_dialog)
            menu.addAction(add_act)

            pin_act = QAction("固定在顶部" if not self.config.pinned else "取消固定（自动隐藏）", menu)
            pin_act.triggered.connect(lambda: self.set_pinned(not self.config.pinned))
            menu.addAction(pin_act)

            menu.addSeparator()

            quit_act = QAction("退出 TopDock", menu)
            quit_act.triggered.connect(self.quit_requested.emit)
            menu.addAction(quit_act)

            menu.exec(event.globalPos())
        finally:
            self._interaction_lock = False

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        added = False
        for url in urls:
            local = url.toLocalFile()
            if local:
                name, normalized = resolve_shortcut_metadata(local)
                self.config.shortcuts.append(ShortcutItem(name=name, path=normalized))
                added = True
            elif url.scheme() in {"http", "https"}:
                raw_url = url.toString()
                self.config.shortcuts.append(
                    ShortcutItem(name=unquote(url.host() or raw_url), path=raw_url)
                )
                added = True
        if added:
            self._save_config()
            self._rebuild_shortcuts()
            self.config_changed.emit()
            event.acceptProposedAction()
