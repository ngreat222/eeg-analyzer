"""启动时的环境设置：必须在导入 mne / matplotlib / neurora 之前调用 setup()。"""
import os
import sys
import warnings
from importlib.util import find_spec


def prepare_environment():
    # Qt 绑定统一用 PySide6（MNE 的 Qt 波形浏览器通过 qtpy 读取这个变量）
    os.environ.setdefault("QT_API", "pyside6")
    # This workbench hosts MNE's Qt window. A user's saved standalone MNE preference
    # for matplotlib would otherwise produce a figure without Qt window methods.
    os.environ["MNE_BROWSER_BACKEND"] = "qt" if find_spec("mne_qt_browser") is not None else "matplotlib"
    # 打包后没有控制台，tqdm 等库往 None 写会崩溃，先放一个占位流，界面启动后再接到日志面板
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    # 中文 Windows 控制台/重定向默认是 GBK，遇到 ⚠ 等字符会报错；统一成 UTF-8 并替换无法编码的字符
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass


def setup():
    prepare_environment()
    import matplotlib

    # 静态图在后台线程里用 Agg 画，再嵌进 Qt 画布；交互式波形浏览器用 mne-qt-browser
    matplotlib.use("Agg")
    from . import theme
    try:
        from PySide6.QtCore import QSettings
        mode = os.environ.get("EEG_THEME") or QSettings("EEGAnalyzer", "EEGAnalyzer").value("theme", "light")
        theme.use(str(mode))
    except Exception:  # noqa: BLE001
        theme.use("light")
    theme.apply_mpl()

    warnings.filterwarnings("ignore", category=UserWarning, module="matplotlib")
    warnings.filterwarnings("ignore", category=FutureWarning)
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    # mne-qt-browser 关闭窗口时 PySide6 的无害提示
    warnings.filterwarnings("ignore", message=".*Failed to disconnect.*", category=RuntimeWarning)

    import mne
    mne.set_log_level("INFO")
    # The selected browser is imported by MNE on its first interactive plot.


def prepare_iem():
    # inverted_encoding 0.2.3 imports a window removed from the scipy.signal namespace.
    import scipy.signal
    from scipy.signal.windows import gaussian
    if not hasattr(scipy.signal, "gaussian"):
        scipy.signal.gaussian = gaussian


def resource_path(*parts):
    """程序自带资源（示例数据等）的路径，兼容 PyInstaller 打包后的目录。"""
    base = getattr(sys, "_MEIPASS", None)
    if base is None:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)
