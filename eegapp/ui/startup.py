"""First painted window and per-user activation for interactive desktop launches."""
import hashlib
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QLockFile, QRect, QRectF, QSettings, QStandardPaths, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QSplashScreen, QWidget

from .. import APP_NAME


class DesktopInstance:
    def __init__(self, directory=None):
        location = directory or Path(QStandardPaths.writableLocation(QStandardPaths.GenericCacheLocation)) / "BIAP"
        location = Path(location).resolve()
        location.mkdir(parents=True, exist_ok=True)
        self.lock = QLockFile(str(location / "desktop.lock"))
        # QLockFile still detects a dead process, but a healthy long-running session never expires.
        self.lock.setStaleLockTime(0)
        self.name = "BIAP-desktop-" + hashlib.sha256(os.fsencode(os.path.normcase(str(location)))).hexdigest()[:24]
        self.server = QLocalServer()
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self._activate)
        self.window = None

    def start(self):
        if self.lock.tryLock(0):
            QLocalServer.removeServer(self.name)
            if not self.server.listen(self.name):
                self.lock.unlock()
                raise OSError(f"无法建立桌面窗口连接。{self.server.errorString()}")
            return True
        if self.lock.error() != QLockFile.LockFailedError:
            raise OSError(f"无法建立桌面窗口锁。{self.lock.error().name}")
        if sys.platform == "win32":
            import ctypes
            info = self.lock.getLockInfo()
            if info and info[0] > 0:
                ctypes.windll.user32.AllowSetForegroundWindow(info[0])
        # The first process can own the lock a few milliseconds before it begins listening.
        deadline = time.monotonic() + 3
        while True:
            client = QLocalSocket()
            client.connectToServer(self.name)
            if client.waitForConnected(200):
                client.disconnectFromServer()
                return False
            if time.monotonic() >= deadline:
                raise OSError(f"{APP_NAME} 的旧窗口暂时无法响应，请稍后再试。")
            time.sleep(0.05)

    def _activate(self):
        while self.server.hasPendingConnections():
            peer = self.server.nextPendingConnection()
            peer.close()
            peer.deleteLater()
        window = QApplication.activeModalWidget() or self.window
        if window is not None:
            if window.isMinimized():
                window.setWindowState(window.windowState() & ~Qt.WindowMinimized)
            window.show()
            window.raise_()
            window.activateWindow()

    def close(self):
        if self.server.isListening():
            self.server.close()
            self.lock.unlock()


class LaunchSplash(QSplashScreen):
    def __init__(self, app_icon, *, dark=None):
        scale = QApplication.primaryScreen().devicePixelRatio()
        surface = QPixmap(round(270 * scale), round(240 * scale))
        surface.setDevicePixelRatio(scale)
        surface.fill(Qt.transparent)
        super().__init__(surface, Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setWindowTitle(f"正在启动 {APP_NAME}")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self.setAutoFillBackground(False)
        self.clearMask()
        self.icon = app_icon
        if dark is None:
            selected = os.environ.get("EEG_THEME") or QSettings("EEGAnalyzer", "EEGAnalyzer").value("theme", "light")
            dark = selected == "dark"
        self.dark = dark
        self.stage_text = "正在启动"
        self.step = 1

    def event(self, event):
        # Qt 6's QSplashScreen Show handler waits up to a second before returning.
        if event.type() == QEvent.Show:
            return QWidget.event(self, event)
        return super().event(event)

    def stage(self, text, step):
        self.stage_text, self.step = text, step
        self.repaint()
        QApplication.processEvents()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        panel = QRectF(10.5, 7.5, 249, 220)
        painter.setBrush(Qt.NoBrush)
        for offset, alpha in ((6, 4), (4, 8), (2, 14)):
            painter.setPen(QPen(QColor(33, 43, 72, alpha), 2))
            painter.drawRoundedRect(panel.adjusted(-offset, 0, offset, offset+2), 27+offset, 27+offset)
        glass = QLinearGradient(panel.topLeft(), panel.bottomRight())
        glass.setColorAt(0, QColor(33, 42, 60, 224) if self.dark else QColor(255, 255, 255, 207))
        glass.setColorAt(1, QColor(22, 28, 43, 205) if self.dark else QColor(233, 239, 252, 176))
        painter.setBrush(glass)
        painter.setPen(QPen(QColor(149, 170, 202, 86) if self.dark else QColor(255, 255, 255, 178), 1))
        painter.drawRoundedRect(panel, 26, 26)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        self.icon.paint(painter, QRect(55, 21, 160, 160))
        font = QFont(QApplication.font())
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor("#d8e1f2" if self.dark else "#35465b"))
        painter.drawText(QRect(17, 188, 236, 20), Qt.AlignCenter, self.stage_text)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(173, 193, 232, 48) if self.dark else QColor(94, 110, 150, 43))
        painter.drawRoundedRect(QRectF(107, 215, 56, 2), 1, 1)
        painter.setBrush(QColor("#a4baf0" if self.dark else "#6177a4"))
        painter.drawRoundedRect(QRectF(107, 215, 56*self.step/3, 2), 1, 1)
        painter.end()
