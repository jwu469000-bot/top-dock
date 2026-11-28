"""Application entry point and system tray integration for TopDock."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from config import DockConfig
from dock_window import TopDockWindow

INSTANCE_KEY = "TopDockSingleInstanceSocket"


def _create_tray_icon() -> QIcon:
    """Create a crisp 32x32 tray icon representing a top floating bar."""
    pixmap = QPixmap(32, 32)
    pixmap.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#1E293B"))
    painter.setPen(QColor("#60A5FA"))
    painter.drawRoundedRect(2, 2, 28, 28, 7, 7)
    painter.setBrush(QColor("#60A5FA"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(6, 7, 20, 6, 3, 3)
    painter.end()
    return QIcon(pixmap)


def _notify_running_instance() -> bool:
    """If another instance is running, signal it to show and return True."""
    socket = QLocalSocket()
    socket.connectToServer(INSTANCE_KEY)
    if socket.waitForConnected(200):
        socket.write(b"SHOW")
        socket.waitForBytesWritten(200)
        socket.disconnectFromServer()
        return True
    return False


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("TopDock")

    if _notify_running_instance():
        return 0

    QLocalServer.removeServer(INSTANCE_KEY)
    server = QLocalServer(app)
    server.listen(INSTANCE_KEY)

    config = DockConfig.load()
    dock = TopDockWindow(config)
    dock.quit_requested.connect(app.quit)

    def _on_new_connection() -> None:
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.close()
        dock.show_from_external_trigger(3000)

    server.newConnection.connect(_on_new_connection)

    tray = QSystemTrayIcon(_create_tray_icon(), app)
    tray.setToolTip("TopDock - 桌面顶部悬浮工具栏\n将鼠标移至屏幕顶部即可呼出")

    tray_menu = QMenu()
    show_act = QAction("显示工具栏", tray_menu)
    show_act.triggered.connect(dock.slide_show)
    tray_menu.addAction(show_act)

    add_act = QAction("添加快捷方式...", tray_menu)
    add_act.triggered.connect(dock.open_add_dialog)
    tray_menu.addAction(add_act)

    pin_act = QAction("固定在顶部", tray_menu)
    pin_act.setCheckable(True)
    pin_act.setChecked(config.pinned)
    pin_act.toggled.connect(dock.set_pinned)
    tray_menu.addAction(pin_act)

    dock.config_changed.connect(lambda: pin_act.setChecked(config.pinned))

    tray_menu.addSeparator()

    quit_act = QAction("退出", tray_menu)
    quit_act.triggered.connect(app.quit)
    tray_menu.addAction(quit_act)

    tray.setContextMenu(tray_menu)
    tray.activated.connect(
        lambda reason: dock.slide_show()
        if reason == QSystemTrayIcon.ActivationReason.Trigger
        else None
    )
    tray.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
