"""Project choosers shared by the welcome window and the workbench."""
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

PROJECTS_ROOT = str(Path.home() / "Documents" / "脑电分析项目")


def choose_new_folder(parent, root):
    name, ok = QInputDialog.getText(parent, "新建项目", "项目名称：", text=f"项目_{datetime.now():%Y%m%d}")
    name = name.strip()
    if not ok or not name:
        return None
    if name in (".", "..") or Path(name).name != name or "/" in name or "\\" in name:
        QMessageBox.warning(parent, "项目名称", "请使用一个文件夹名称。")
        return None
    Path(root).mkdir(parents=True, exist_ok=True)
    directory = QFileDialog.getExistingDirectory(parent, "项目保存在哪个文件夹（会在里面新建一个同名文件夹）", str(root))
    if not directory:
        return None
    folder = Path(directory) / name
    if (folder / "project.json").exists():
        QMessageBox.warning(parent, "已存在", f"{folder} 已经是一个项目，请换个名字或直接打开它。")
        return None
    return folder


def choose_existing_folder(parent, root):
    directory = QFileDialog.getExistingDirectory(parent, "选择项目文件夹（里面有 project.json）", str(root))
    if not directory:
        return None
    folder = Path(directory)
    if not (folder / "project.json").is_file():
        QMessageBox.warning(parent, "不是项目文件夹", "这个文件夹里没有 project.json。")
        return None
    return folder
