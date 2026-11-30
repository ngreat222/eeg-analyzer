"""BIAP 的明暗主题、组件样式及科学图表配色。

启动时 compat.setup() 按用户设置调用 use("dark" / "light")；P、C、SERIES 原地更新，
所以各模块 `from ..theme import C` 拿到的始终是当前主题的颜色。主窗口在切换外观时同步刷新现有控件。
"""
from pathlib import Path

from .compat import resource_path

DARK = dict(
    ink="#232937", base="#1a202b", raised="#2a3040", field="#303747", hover="#384257",
    line="#40495b", line2="#626f85", alt="#2d3444", text="#f1f4fb", text2="#d1d8e6",
    muted="#aab6ca", clay="#5966cd", clay_hi="#4e5dbb", clay_soft="#394467",
    clay_text="#e1e6ff", green="#78cc93", yellow="#e9bd7c", red="#ff9b95",
    danger_bg="#4d3032", blue="#78b6ef", div_lo="#47617c", div_hi="#795e4a",
    button_top="#384152", button_base="#2c3443", bevel_light="#526074", bevel_dark="#1c222e",
    primary_top="#626fd5", primary_base="#4d5abb", focus="#a2b0ff",
    icon_hover="rgba(255,255,255,0.08)",
)

LIGHT = dict(
    ink="#e5ebf3", base="#f4f6fa", raised="#ffffff", field="#fcfdff", hover="#e9edf7",
    line="#d5dde9", line2="#b9c5d6", alt="#f1f4f9", text="#28344d", text2="#475570",
    muted="#617087", clay="#5865d8", clay_hi="#4957c0", clay_soft="#e3e7fb",
    clay_text="#3e4ca9", green="#227257", yellow="#895e10", red="#a33e4f",
    danger_bg="#ffe9e7", blue="#327eaf", div_lo="#c6dcec", div_hi="#efd7c0",
    button_top="#ffffff", button_base="#e8edf5", bevel_light="#fafdff", bevel_dark="#b9c5d6",
    primary_top="#646fda", primary_base="#4d59bf", focus="#4556bf",
    icon_hover="rgba(0,0,0,0.06)",
)

SERIES_DARK = ["#71ccda", "#efb477", "#97a8ff", "#94cf9b", "#eb98ba", "#c2a6e6"]
SERIES_LIGHT = ["#146983", "#b85822", "#525ca5", "#327653", "#ac4775", "#77549b"]

MODE = "dark"
P = dict(DARK)
C = {}
SERIES = list(SERIES_DARK)
DIVERGING = []
QSS = ""
BROWSER = "dark"          # MNE 波形浏览器的主题


def use(mode):
    """切换主题：原地更新 P、C、SERIES 等，并重建 QSS。"""
    global MODE, QSS, BROWSER
    MODE = "light" if mode == "light" else "dark"
    P.clear()
    P.update(LIGHT if MODE == "light" else DARK)
    C.clear()
    C.update(
        bg=P["base"], rail=P["ink"], panel=P["base"], card=P["raised"], field=P["field"],
        field_hover=P["hover"], line=P["line"], text=P["text"], text2=P["text2"], muted=P["muted"],
        accent=P["clay"], on_accent="#ffffff", soft=P["clay_soft"], on_soft=P["clay_text"],
        section=P["muted"], ok=P["green"], warn=P["yellow"], danger=P["red"], nav_icon=P["text2"],
        log_bg=P["raised"], axis=P["line2"], sig=P["clay"], pos=P["yellow"], neg=P["blue"],
        icon_hover=P["icon_hover"],
    )
    SERIES[:] = SERIES_LIGHT if MODE == "light" else SERIES_DARK
    DIVERGING[:] = [P["blue"], P["div_lo"], C["card"], P["div_hi"], SERIES[1]]
    BROWSER = MODE
    QSS = _qss()



SANS = '"Helvetica Neue", "Segoe UI", "PingFang SC", "Microsoft YaHei UI", "Microsoft YaHei"'
MONO = '"Consolas", "Menlo", "SF Mono", "Microsoft YaHei UI", "PingFang SC"'


def _qss():
    chevron = Path(resource_path("assets", f"chevron-{MODE}.png")).as_posix()
    def gradient(top, bottom):
        return f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {P[top]}, stop:1 {P[bottom]})"

    raised = gradient("button_top", "button_base")
    pressed = gradient("line", "button_base")
    primary = gradient("primary_top", "primary_base")
    primary_down = gradient("primary_base", "primary_top")
    return f"""
    * {{ font-family: {SANS}; font-size: 13px; color: {C['text']}; }}
    QMainWindow, QWidget#Main {{ background: {C['bg']}; }}
    QWidget#Rail {{ background: {C['rail']}; }}
    QWidget#Side {{ background: {C['panel']}; border-left: 1px solid {C['line']}; }}
    QToolTip {{ background: {P['field']}; color: {C['text']}; border: 1px solid {C['line']}; padding: 5px 9px; border-radius: 6px; }}
    
    QPushButton {{ background: {raised}; border: 1px solid {C['line']}; border-top-color: {P['bevel_light']}; border-bottom-color: {P['bevel_dark']}; border-radius: 8px; padding: 6px 13px; min-height: 18px; }}
    QPushButton:hover {{ border-color: {P['line2']}; background: {raised}; }}
    QPushButton:checked, QPushButton:pressed {{ background: {pressed}; border-top-color: {P['bevel_dark']}; border-bottom-color: {P['bevel_light']}; }}
    QPushButton:disabled {{ background: {P['alt']}; color: {C['muted']}; border-color: {C['line']}; }}
    QPushButton[kind="primary"] {{ background: {primary}; border-color: {P['primary_base']}; border-top-color: {P['primary_top']}; color: {C['on_accent']}; font-weight: 600; }}
    QPushButton[kind="primary"]:hover {{ background: {P['clay_hi']}; border-color: {P['clay_hi']}; }}
    QPushButton[kind="primary"]:pressed, QPushButton[kind="primary"]:checked {{ background: {primary_down}; border-color: {P['clay_hi']}; }}
    QPushButton[kind="primary"]:disabled {{ background: {P['alt']}; color: {C['muted']}; border-color: {C['line']}; }}
    QPushButton[kind="accent"] {{ background: {raised}; }}
    QPushButton[kind="accent"]:hover {{ background: {P['hover']}; }}
    QPushButton[kind="accent"]:pressed {{ background: {pressed}; }}
    QPushButton[kind="ghost"] {{ background: transparent; border-color: transparent; color: {C['text2']}; }}
    QPushButton[kind="ghost"]:hover {{ color: {C['text']}; background: {P['hover']}; }}
    QPushButton[kind="danger"] {{ border-color: transparent; color: {C['danger']}; }}
    QPushButton[kind="danger"]:hover {{ background: {P['danger_bg']}; }}
    QPushButton[kind="nav"] {{ border: none; border-radius: 5px; text-align: left; padding: 7px 10px; color: {C['text2']}; }}
    QPushButton[kind="nav"]:hover {{ background: {P['raised']}; color: {C['text']}; }}
    QPushButton[kind="nav"]:checked {{ background: {P['field']}; color: {C['text']}; }}
    QToolButton {{ border: none; background: transparent; }}
    
    QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextBrowser {{
        background: {P['field']}; border: 1px solid {C['line']}; border-radius: 5px; padding: 6px 9px;
        selection-background-color: {C['accent']}; selection-color: {C['on_accent']}; }}
    QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {P['line2']}; }}
    QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {C['accent']}; }}
    QAbstractSpinBox, QComboBox, QLineEdit {{ min-width: 40px; }}
    QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; border: none; }}
    QComboBox {{ padding-right: 24px; }}
    QComboBox::drop-down {{ border: none; width: 24px; }}
    QComboBox::down-arrow {{ image: url("{chevron}"); width: 17px; height: 17px; }}
    QComboBox QAbstractItemView {{ background: {P['field']}; border: 1px solid {C['line']}; border-radius: 5px;
        selection-background-color: {P['hover']}; selection-color: {C['text']}; outline: none; padding: 4px; }}
    QCheckBox {{ spacing: 8px; }}
    QCheckBox::indicator {{ width: 15px; height: 15px; border-radius: 4px; border: 1px solid {P['line2']}; background: {P['field']}; }}
    QCheckBox::indicator:hover {{ border-color: {C['accent']}; }}
    QCheckBox::indicator:checked {{ background: {C['accent']}; border-color: {C['accent']}; }}
    
    QFrame#Card {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 12px; }}
    QFrame#Metric {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 6px; }}
    QLabel#H1 {{ font-size: 25px; font-weight: 700; }}
    QLabel#H2 {{ font-size: 14px; font-weight: 600; }}
    QLabel#Brand {{ color: #f1f6fa; font-family: "Segoe UI", "Helvetica Neue"; font-size: 23px; font-weight: 700; }}
    QLabel#Sub {{ color: {C['text2']}; font-size: 12px; }}
    QLabel#Muted {{ color: {C['muted']}; font-size: 12px; }}
    QLabel#Caption {{ color: {C['muted']}; font-size: 11px; }}
    QLabel#MetricValue {{ font-size: 22px; font-weight: 600; }}
    
    QScrollArea {{ background: transparent; border: none; }}
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {P['line2']}; border-radius: 4px; min-height: 30px; }}
    QScrollBar::handle:vertical:hover {{ background: {C['muted']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: {P['line2']}; border-radius: 4px; min-width: 30px; }}
    
    QTableWidget, QListWidget, QTreeWidget {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 6px;
        gridline-color: {C['line']}; alternate-background-color: {P['alt']}; outline: none; }}
    QTableWidget::item, QListWidget::item {{ padding: 4px; border-radius: 6px; }}
    QListWidget::item:hover {{ background: {P['hover']}; }}
    QTableWidget::item:selected, QListWidget::item:selected {{ background: {P['hover']}; color: {C['text']}; }}
    QListWidget#SubList {{ background: transparent; border: none; }}
    QListWidget#SubList::item {{ padding: 6px 8px; margin: 1px 0; }}
    QListWidget#SubList::item:selected {{ background: {P['field']}; }}
    QHeaderView {{ background: {C['card']}; border: none; }}
    QTableCornerButton::section {{ background: {C['card']}; border: none; }}
    QTableView::indicator, QListView::indicator {{ width: 15px; height: 15px; border-radius: 4px;
        border: 1px solid {P['line2']}; background: {P['field']}; }}
    QTableView::indicator:checked, QListView::indicator:checked {{ background: {C['accent']}; border-color: {C['accent']}; }}
    QHeaderView::section {{ background: {C['card']}; color: {C['muted']}; border: none;
        border-bottom: 1px solid {C['line']}; padding: 7px; font-weight: 600; font-size: 12px; }}
    QTabWidget::pane {{ border: none; }}
    QTabBar::tab {{ background: transparent; color: {C['text2']}; padding: 6px 14px; border-radius: 5px; margin-right: 4px; }}
    QTabBar::tab:selected {{ background: {C['card']}; color: {C['on_soft']}; border: 1px solid {C['line']}; font-weight: 600; }}
    QProgressBar {{ background: {P['field']}; border: none; border-radius: 2px; max-height: 4px; }}
    QProgressBar::chunk {{ background: {C['accent']}; border-radius: 2px; }}
    QStatusBar {{ background: {C['bg']}; color: {C['muted']}; border-top: 1px solid {C['line']}; }}
    QStatusBar QLabel {{ color: {C['muted']}; font-size: 12px; }}
    QMenu {{ background: {P['field']}; border: 1px solid {C['line']}; padding: 4px; border-radius: 5px; }}
    QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {P['hover']}; }}
    QMessageBox, QDialog {{ background: {C['bg']}; }}
    QSplitter::handle {{ background: {C['line']}; }}
    QWidget#Main {{ background: transparent; }}
    QWidget#Rail {{ background: {C['rail']}; border: 1px solid {C['line']}; border-radius: 16px; }}
    QWidget#Rail QPushButton {{ background: transparent; color: {C['text2']}; border: 1px solid transparent;
        border-radius: 8px; padding: 6px 9px; text-align: left; }}
    QWidget#Rail QPushButton:hover {{ background: {P['hover']}; }}
    QWidget#Rail QPushButton:checked {{ background: {C['soft']}; color: {C['on_soft']}; font-weight: 600; }}
    QWidget#Rail QPushButton#NavSection {{ background: {raised}; border: 1px solid {C['line']}; border-top-color: {P['bevel_light']};
        border-bottom-color: {P['bevel_dark']}; font-weight: 600; margin-top: 2px; }}
    QWidget#Rail QPushButton#NavSection:hover {{ border-color: {P['line2']}; }}
    QWidget#Rail QPushButton#NavSection:checked, QWidget#Rail QPushButton#NavSection:pressed {{
        background: {pressed}; color: {C['text']}; border-top-color: {P['bevel_dark']}; border-bottom-color: {P['bevel_light']}; }}
    QWidget#Rail QPushButton#NavPage:checked {{ background: {C['soft']}; color: {C['on_soft']}; border-left: 3px solid {C['accent']}; padding-left: 7px; }}
    QWidget#Rail QPushButton:focus, QWidget#Rail QPushButton#NavSection:focus, QWidget#Rail QPushButton#NavPage:focus {{ border: 1px solid {P['focus']}; }}
    QWidget#Rail QLabel#Brand {{ color: {C['text']}; }}
    QWidget#Side, QFrame#Card, QFrame#Metric, QFrame#EmptySheet, QFrame#SettingsSheet {{
        background: {C['card']}; border: 1px solid {C['line']}; border-radius: 12px; }}
    QLabel#EmptyIcon {{ background: {C['soft']}; border-radius: 7px; }}
    QLabel#ProjectContext {{ color: {C['muted']}; font-size: 12px; }}
    QLabel#WorkspaceTitle {{ font-size: 23px; font-weight: 600; color: {C['text']}; }}
    QFrame#StepLink {{ border: none; border-bottom: 1px solid {C['line']}; background: transparent; }}
    QFrame#StepLink:hover {{ background: {P['alt']}; }}
    QFrame#StepLink:focus {{ border: 1px solid {C['accent']}; }}
    QFrame#InlineSettings {{ background: {P['alt']}; border: 1px solid {C['line']}; border-radius: 5px; }}
    QFrame#ContextCard {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 6px; min-width: 85px; }}
    QFrame#ContextCard QLabel {{ color: {C['muted']}; }}
    QFrame#ContextCard QLabel#ContextValue {{ color: {C['text']}; font-size: 18px; font-weight: 600; }}
    QFrame#FlowHeader {{ background: {P['alt']}; border-bottom: 1px solid {C['line']}; }}
    QFrame#FlowHeader QLabel {{ color: {C['text2']}; }}
    QToolBar {{ background: {C['rail']}; border: none; border-bottom: 1px solid {C['line']}; spacing: 5px; padding: 5px 12px; }}
    QToolBar QToolButton {{ color: {C['text2']}; background: {raised}; border: 1px solid {C['line']}; border-bottom-color: {P['bevel_dark']}; padding: 4px 9px; border-radius: 8px; }}
    QToolBar QToolButton:hover, QToolBar QToolButton:checked {{ color: {C['on_soft']}; background: {C['soft']}; }}
    QHeaderView::section {{ background: {P['alt']}; color: {C['text2']}; }}
    QTableView::item:selected, QListWidget::item:selected, QListWidget#SubList::item:selected {{ background: {C['soft']}; color: {C['on_soft']}; }}
    QPushButton:focus, QPushButton[kind="primary"]:focus, QToolButton:focus, QToolBar QToolButton:focus {{ border: 1px solid {P['focus']}; }}
    QDockWidget::title {{ background: {C['card']}; color: {C['text']}; padding: 9px 12px; }}
    QSplitter::handle:horizontal {{ width: 2px; }}
    """





def apply_mpl():
    import matplotlib as mpl
    from cycler import cycler
    from matplotlib.colors import LinearSegmentedColormap
    # 名字沿用旧版，图表代码里引用的是这个名字
    mpl.colormaps.register(LinearSegmentedColormap.from_list("mocha_div", DIVERGING), force=True)
    mpl.rcParams.update({
        "figure.facecolor": C["card"], "axes.facecolor": C["card"], "savefig.facecolor": C["card"],
        "axes.edgecolor": P["line2"], "axes.labelcolor": C["text2"], "text.color": C["text"],
        "xtick.color": C["muted"], "ytick.color": C["muted"], "grid.color": C["line"],
        "legend.frameon": False, "legend.labelcolor": C["text2"],
        "axes.prop_cycle": cycler(color=SERIES), "axes.titleweight": "normal", "axes.titlesize": 12,
        "axes.spines.top": False, "axes.spines.right": False,
        "font.sans-serif": ["Microsoft YaHei", "SimHei", "PingFang SC", "Hiragino Sans GB", "Heiti SC", "STHeiti",
                            "Arial Unicode MS", "Noto Sans CJK SC", "DejaVu Sans"],
        "axes.unicode_minus": False, "figure.dpi": 100, "lines.linewidth": 1.7,
        "image.cmap": "RdBu_r",
    })


use(MODE)
