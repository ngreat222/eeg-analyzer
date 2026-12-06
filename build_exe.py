"""把BIAWWT打包成 Windows 或 macOS 程序（PyInstaller，文件夹模式）。

用法（在本文件夹里）：
    D:\\miniconda\\python.exe build_exe.py                    只打包程序文件夹
    D:\\miniconda\\python.exe build_exe.py --installer        再做成一个安装程序 BIAWWT-<版本>-Windows-x64.exe
    D:\\miniconda\\python.exe build_exe.py --installer-only   只用已打包的文件夹做安装程序

输出：D:\\BIAWWT\\BIAWWT\\BIAWWT.exe（整个文件夹一起拷贝才能运行）。
打包放在 OneDrive 外面，避免几百 MB 的程序文件被同步。

macOS（PyInstaller 不能跨平台，必须在 Mac 上打包；仓库里的 GitHub Actions 会自动做）：
    python build_exe.py --dmg      生成 dist/BIAWWT.app 和 .dmg 磁盘映像
"""
import os
import shutil
import sys

import PyInstaller.__main__

from eegapp import APP_FULL_NAME, APP_NAME, __version__

HERE = os.path.dirname(os.path.abspath(__file__))
IS_MAC = sys.platform == "darwin"
DIST = os.environ.get("EEG_DIST", os.path.join(HERE, "dist") if IS_MAC else r"D:\BIAWWT")
WORK = os.environ.get("EEG_WORK", os.path.join(HERE, "build") if IS_MAC else r"D:\BIAWWT_build")
NAME = APP_NAME

# 用不到、但会被 MNE 等库的可选导入顺带拉进来的大包
EXCLUDES = [
    "torch", "torchvision", "torchaudio", "tensorflow", "keras", "jax", "jaxlib",
    "vtk", "vtkmodules", "pyvista", "pyvistaqt", "mayavi", "numba", "llvmlite",
    "IPython", "ipykernel", "ipywidgets", "jupyter", "jupyter_client", "jupyter_core", "notebook",
    "nbformat", "nbconvert", "PyQt5", "PyQt6", "PySide2", "plotly", "pyarrow", "dask", "bokeh",
    "sympy", "cupy", "tkinter", "_tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick", "PySide6.Qt3DCore", "PySide6.QtQuick3D", "PySide6.QtMultimedia",
    "PySide6.QtPdf", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "pytest", "sphinx", "docutils", "black", "pylint",
]

COLLECT_ALL = ["mne", "mne_qt_browser", "qtawesome", "neurora", "inverted_encoding", "pyqtgraph", "edfio",
               "eeglabio", "pybv", "h5io", "lazy_loader", "picard", "mffpy", "pymatreader", "curryreader", "antio",
               "pymef", "openpyxl", "xlrd", "xmltodict"]
HIDDEN = ["sklearn.svm", "sklearn.model_selection", "sklearn.decomposition", "sklearn.preprocessing",
          "sklearn.utils._typedefs", "sklearn.neighbors._partition_nodes", "scipy.io.matlab",
          "scipy.special.cython_special", "h5py", "skimage.measure", "pingouin", "qtpy",
          "matplotlib.backends.backend_qtagg", "matplotlib.backends.backend_agg",
          "matplotlib.backends.backend_pdf", "matplotlib.backends.backend_svg"]


def _app_running():
    import subprocess
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {NAME}.exe", "/NH"], capture_output=True,
                             text=True, errors="ignore").stdout
    except OSError:
        return False
    return f"{NAME}.exe" in out


def check_windows_icu(dist):
    """Qt 使用 Windows 自带的无后缀 ICU API；部分工具链会混入另一套同名 DLL。"""
    from pathlib import Path
    import pefile
    dll = Path(dist) / "_internal" / "icuuc.dll"
    if not dll.exists():
        return
    with pefile.PE(str(dll), fast_load=True) as pe:
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXPORT"]])
        exports = {sym.name for sym in pe.DIRECTORY_ENTRY_EXPORT.symbols}
    if b"ucnv_open" not in exports:
        dll.unlink()
        print("移除与 Qt 不兼容的构建环境 ICU，使用 Windows 系统 ICU。")


def windows_version_file(directory):
    """Give Explorer the same product name and version as the desktop application."""
    from pathlib import Path
    from PyInstaller.utils.win32 import versioninfo as vi
    numbers = tuple(map(int, __version__.split("."))) + (0,)
    fields = {"CompanyName": NAME, "FileDescription": APP_FULL_NAME, "FileVersion": __version__,
              "InternalName": NAME, "OriginalFilename": NAME + ".exe", "ProductName": NAME,
              "ProductVersion": __version__}
    version = vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=numbers, prodvers=numbers, fileType=1),
        kids=[vi.StringFileInfo([vi.StringTable("040904B0", [vi.StringStruct(k, v) for k, v in fields.items()])]),
              vi.VarFileInfo([vi.VarStruct("Translation", [0x0409, 1200])])])
    path = Path(directory) / "windows-version.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(version), encoding="utf-8")
    return str(path)


def main():
    if _app_running():
        print(f"{NAME} 正在运行，请先关闭它再打包（否则旧文件被占用，打包会失败）。")
        return 1
    sep = os.pathsep
    args = [
        os.path.join(HERE, "main.py"),
        "--name", NAME,
        "--noconfirm", "--clean", "--windowed",
        "--distpath", DIST, "--workpath", WORK, "--specpath", WORK,
        "--icon", os.path.join(HERE, "assets", "icon.icns" if IS_MAC else "icon.ico"),
        "--add-data", f"{os.path.join(HERE, 'sample_data')}{sep}sample_data",
        "--add-data", f"{os.path.join(HERE, 'assets')}{sep}assets",
        "--add-data", f"{os.path.join(HERE, 'eegapp', 'core', 'braindecode_worker.py')}{sep}eegapp/core",
        "--paths", HERE,
        "--contents-directory", "_internal",
    ]
    if IS_MAC:
        args += ["--osx-bundle-identifier", "com.eeganalyzer.app"]
    if os.name == "nt":
        # Optional imageio/pyqtgraph movie export backends. BIAWWT exports plots and reports.
        args += ["--version-file", windows_version_file(WORK),
                 "--exclude-module", "cv2", "--exclude-module", "imageio_ffmpeg"]
    # PyInstaller 的 mne 钩子会漏掉部分标准电极模板（colin27 / fsaverage / spherical）和图标，显式补上
    import mne
    mne_dir = os.path.dirname(mne.__file__)
    for sub in (("channels", "data", "montages"), ("icons",)):
        args += ["--add-data", f"{os.path.join(mne_dir, *sub)}{sep}{'/'.join(('mne',) + sub)}"]
    for m in COLLECT_ALL:
        args += ["--collect-all", m]
    for m in HIDDEN:
        args += ["--hidden-import", m]
    for m in EXCLUDES:
        args += ["--exclude-module", m]
    PyInstaller.__main__.run(args)

    out = os.path.join(DIST, NAME)
    if os.name == "nt":
        check_windows_icu(out)
        from scripts.build_brain_runtime import include_windows_runtime
        include_windows_runtime(out)
    for f in ("使用说明.md",):
        src = os.path.join(HERE, f)
        if os.path.exists(src):
            shutil.copy(src, out)
    application = os.path.join(DIST, NAME + ".app") if IS_MAC else os.path.join(out, NAME + ".exe")
    print(f"\n完成：{application}")
    if "--installer" in sys.argv:
        return make_installer(out)
    if IS_MAC and "--dmg" in sys.argv:
        return make_dmg()
    return 0


def make_dmg():
    """macOS：把 .app、“应用程序”文件夹的替身和说明一起做成 .dmg 磁盘映像。"""
    import platform
    import subprocess
    import time
    app = os.path.join(DIST, NAME + ".app")
    if not os.path.isdir(app):
        print(f"没找到 {app}")
        return 1
    arch = "arm64" if platform.machine() == "arm64" else "x86_64"
    stage = os.path.join(WORK, "dmg")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    subprocess.run(["ditto", app, os.path.join(stage, NAME + ".app")], check=True)
    os.symlink("/Applications", os.path.join(stage, "应用程序"))
    for f in ("使用说明.md", "macOS 安装说明.txt"):
        src = os.path.join(HERE, f)
        if os.path.exists(src):
            shutil.copy(src, stage)
    out = os.path.join(DIST, f"{NAME}-{__version__}-macOS-{arch}.dmg")
    if os.path.exists(out):
        os.remove(out)
    command = ["hdiutil", "create", "-volname", NAME, "-srcfolder", stage, "-ov", "-format", "UDZO", out]
    for attempt in range(3):
        result = subprocess.run(command, capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
        print(result.stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
        if result.returncode == 0:
            break
        if attempt == 2 or "resource busy" not in result.stderr.lower():
            result.check_returncode()
        time.sleep(5 * (attempt + 1))
    print(f"磁盘映像：{out}")
    return 0


ISCC = [os.environ.get("ISCC", ""), r"D:\tools\InnoSetup\ISCC.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe"),
        r"C:\Program Files (x86)\Inno Setup 7\ISCC.exe", r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"]
INSTALLER_OUT = os.environ.get("EEG_SETUP_OUT", r"D:\BIAWWT_安装包")


def make_installer(dist=None):
    """把打包好的程序文件夹做成单个安装程序 BIAWWT-<版本>-Windows-x64.exe（需要 Inno Setup）。"""
    import subprocess
    dist = dist or os.path.join(DIST, NAME)
    check_windows_icu(dist)
    if not os.path.isfile(os.path.join(dist, "brain-runtime", "runtime-packages.json")):
        from scripts.build_brain_runtime import include_windows_runtime
        include_windows_runtime(dist)
    iscc = next((p for p in ISCC if p and os.path.exists(p)), None)
    if not iscc:
        print("没找到 Inno Setup 的 ISCC.exe，跳过安装包。可以从 https://jrsoftware.org 安装后再运行。")
        return 1
    r = subprocess.run([iscc, "/Q", f"/DMyAppVersion={__version__}", f"/DDistDir={dist}",
                        f"/DOutDir={INSTALLER_OUT}", os.path.join(HERE, "installer.iss")])
    if r.returncode == 0:
        print(f"安装包：{os.path.join(INSTALLER_OUT, f'{NAME}-{__version__}-Windows-x64.exe')}")
    return r.returncode


if __name__ == "__main__":
    if "--installer-only" in sys.argv:
        sys.exit(make_installer())
    sys.exit(main())
