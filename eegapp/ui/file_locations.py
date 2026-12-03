"""Use the OS locations, including folders redirected to OneDrive."""
from pathlib import Path

from PySide6.QtCore import QStandardPaths, QUrl


def desktop_folder():
    folder = QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)
    return folder if folder and Path(folder).is_dir() else str(Path.home())


def add_sidebar_locations(dialog):
    urls = list(dialog.sidebarUrls())
    for kind in (QStandardPaths.DesktopLocation, QStandardPaths.DocumentsLocation, QStandardPaths.DownloadLocation):
        path = QStandardPaths.writableLocation(kind)
        if path and Path(path).is_dir():
            url = QUrl.fromLocalFile(path)
            if url not in urls:
                urls.append(url)
    dialog.setSidebarUrls(urls)
