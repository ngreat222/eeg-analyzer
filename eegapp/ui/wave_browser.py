"""Display the application's own splash and icon when opening an MNE browser."""
from importlib.util import find_spec

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QWidget

from .. import APP_NAME
from ..compat import resource_path
from .startup import LaunchSplash


def open_browser(label, plot, *args, **kwargs):
    if find_spec("mne_qt_browser") is None:
        raise RuntimeError(f"交互式波形窗口需要 mne-qt-browser。请安装含波形浏览器的 {APP_NAME} 后重试。")
    app = QApplication.instance()
    icon = app.windowIcon()
    if icon.isNull():
        icon = QIcon(resource_path("assets", "icon.png"))
        app.setWindowIcon(icon)
    splash = LaunchSplash(icon)
    splash.setWindowIcon(icon)
    splash.setAttribute(Qt.WA_ShowWithoutActivating)
    splash.stage_text = "正在打开" + label
    splash.show()
    splash.stage(splash.stage_text, 1)
    name, organization = app.applicationName(), app.organizationName()
    try:
        try:
            # Build offscreen so MNE never presents a default splash or window icon.
            browser = plot(*args, block=False, show=False, splash=False, **kwargs)
        finally:
            # MNE initializes its Qt app even when a host application already exists.
            app.setApplicationName(name)
            app.setOrganizationName(organization)
        if not isinstance(browser, QWidget):
            from matplotlib import pyplot as plt
            plt.close(browser)
            raise RuntimeError(f"交互式波形需要 Qt 波形浏览器，请检查 {APP_NAME} 的波形运行库。")
        browser.setWindowTitle(f"{kwargs.get('title') or label} · {APP_NAME}")
        browser.setWindowIcon(icon)
        splash.stage("正在显示" + label, 3)
        browser.show()
        splash.finish(browser)
        return browser
    finally:
        splash.close()
