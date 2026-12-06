"""BIAWWT 的桌面与自检入口。"""
import multiprocessing
import sys


def main():
    multiprocessing.freeze_support()
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        from eegapp import selftest
        return selftest.run(sys.argv[2])
    from eegapp import APP_NAME, __version__, compat
    compat.prepare_environment()

    from PySide6.QtCore import QLibraryInfo, Qt, QTranslator
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox
    from eegapp.ui.startup import DesktopInstance, LaunchSplash

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(__version__)
    try:
        instance = DesktopInstance()
        if not instance.start():
            return 0
    except OSError as error:
        QMessageBox.warning(None, f"打开 {APP_NAME}", str(error))
        return 1

    try:
        icon = QIcon(compat.resource_path("assets", "icon.png"))
        app.setWindowIcon(icon)
        splash = LaunchSplash(icon)
        instance.window = splash
        splash.show()
        splash.stage("正在准备欢迎页", 1)
        translator = QTranslator(app)
        if translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            app.installTranslator(translator)

        from eegapp.ui.welcome_window import WelcomeWindow
        splash.stage("正在打开欢迎页", 3)
        window = WelcomeWindow()
        window.visible_window_changed.connect(lambda visible: setattr(instance, "window", visible))
        instance.window = window
        window.show()
        splash.finish(window)
        return app.exec()
    finally:
        instance.close()


if __name__ == "__main__":
    sys.exit(main())
