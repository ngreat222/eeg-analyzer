"""The project launcher and a three-second preview of the bundled EEGLAB recording."""
import struct
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from .. import APP_FULL_NAME, APP_NAME, __version__, theme
from ..compat import resource_path


SAMPLE_RATE = 128
START_SECOND = 12
WINDOW_SECONDS = 3
CHANNELS = ("Fz", "Cz", "Pz")
TRACE_COLORS = ("#8adfe1", "#a3bdfa", "#c6adfa")

# Only these small line drawings are needed before the scientific workspace opens.
_SYMBOLS = {
    "plus": (((5, 12), (19, 12)), ((12, 5), (12, 19))),
    "arrow-right": (((4, 12), (20, 12)), ((13, 5), (20, 12), (13, 19))),
    "arrow-left": (((20, 12), (4, 12)), ((11, 5), (4, 12), (11, 19))),
    "folder-outline": (((2, 6), (9, 6), (11, 8), (22, 8), (22, 20), (2, 20), (2, 6)),),
    "folder-open-outline": (((2, 19), (2, 5), (9, 5), (11, 7), (20, 7), (20, 10)),
                            ((2, 19), (5, 11), (23, 11), (20, 19), (2, 19))),
}


def _symbol(name, color, size, ratio):
    image = QPixmap(round(size * ratio), round(size * ratio))
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setWindow(0, 0, 24, 24)
    painter.setPen(QPen(QColor(color), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    for segment in _SYMBOLS[name]:
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in segment]))
    painter.end()
    image.setDevicePixelRatio(ratio)
    return image


def _sample_excerpt():
    """FDT stores this bundled recording as sample-major, little-endian float32 in µV."""
    folder = Path(resource_path("sample_data"))
    labels = (folder / "eeglab_chan32.locs").read_text(encoding="ascii").splitlines()
    positions = {row.split()[-1]: int(row.split()[0]) - 1 for row in labels if row.strip()}
    count = len(positions)
    picks = [positions[name] for name in CHANNELS]
    frame = struct.Struct(f"<{count}f")
    file = folder / "eeglab_data.fdt"
    if not (folder / "eeglab_data.set").is_file():
        raise OSError("示例记录缺少文件头。")
    samples = WINDOW_SECONDS * SAMPLE_RATE
    with file.open("rb") as data:
        data.seek(START_SECOND * SAMPLE_RATE * frame.size)
        block = data.read(samples * frame.size)
    if len(block) != samples * frame.size:
        raise ValueError("示例记录不完整。")
    frames = list(frame.iter_unpack(block))
    return ({name: [row[index] for row in frames] for name, index in zip(CHANNELS, picks)},
            count, file.stat().st_size / frame.size / SAMPLE_RATE)


def _label(text, name, wrap=False):
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    return label


def _button(text, callback, name):
    button = QPushButton(text)
    button.setObjectName(name)
    button.setCursor(Qt.PointingHandCursor)
    button.setMinimumHeight(42)
    button.clicked.connect(callback)
    return button


def _box(parent, margins=0, spacing=0):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(margins, margins, margins, margins)
    layout.setSpacing(spacing)
    return layout


class _NameLabel(QLabel):
    def __init__(self):
        super().__init__()
        self.full_name = ""
        self.setTextFormat(Qt.PlainText)
        self.setObjectName("ProjectName")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def set_name(self, name):
        self.full_name = name
        self.setToolTip(name)
        self.setAccessibleName(name)
        self.setText(self.fontMetrics().elidedText(name, Qt.ElideRight, max(1, self.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_name(self.full_name)


class _Wave(QWidget):
    def __init__(self, traces, height):
        super().__init__()
        self.traces = traces
        self.channel = "全部"
        self.setFixedHeight(height)
        self.setMinimumWidth(100)
        self.setAccessibleName("示例记录第 12 至 15 秒的脑电波形，单位微伏")

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont("Consolas")
        font.setPixelSize(11)
        painter.setFont(font)
        if not self.traces:
            painter.setPen(QColor("#d9e3f2"))
            painter.drawText(self.rect(), Qt.AlignCenter, "示例记录暂不可读取")
            return
        left, top = 28, 6
        width, height = self.width() - left - 6, self.height() - top - 22
        for tick in range(13):
            x = left + width * tick / 12
            major = tick % 4 == 0
            painter.setPen(QColor(164, 189, 224, 48 if major else 19))
            painter.drawLine(QPointF(x, top), QPointF(x, top + height))
            if major:
                painter.setPen(QColor("#b9cbe1"))
                label = f"{START_SECOND + tick // 4} s"
                size = painter.fontMetrics().horizontalAdvance(label)
                dx = 0 if tick == 0 else size if tick == 12 else size / 2
                painter.drawText(QPointF(x - dx, self.height() - 4), label)
        names = CHANNELS if self.channel == "全部" else [self.channel]
        band = height / len(names)
        for i, name in enumerate(names):
            y = top + (i + .5) * band
            color = QColor(TRACE_COLORS[CHANNELS.index(name)])
            painter.setPen(QColor(171, 193, 229, 40))
            painter.drawLine(QPointF(left, y), QPointF(left + width, y))
            painter.setPen(color)
            painter.drawText(QPointF(1, y + 4), name)
            path = QPainterPath()
            for j, voltage in enumerate(self.traces[name]):
                point = QPointF(left + width * j / (SAMPLE_RATE * WINDOW_SECONDS),
                                y - voltage / 100 * band * .48)
                if j:
                    path.lineTo(point)
                else:
                    path.moveTo(point)
            painter.setPen(QPen(color, 1.35))
            painter.drawPath(path)


class _Pages(QStackedWidget):
    def sizeHint(self):
        current = self.currentWidget()
        return current.sizeHint() if current is not None else super().sizeHint()

    def minimumSizeHint(self):
        current = self.currentWidget()
        return current.minimumSizeHint() if current is not None else super().minimumSizeHint()


class WelcomePage(QWidget):
    resume_requested = Signal()
    new_requested = Signal()
    open_requested = Signal()
    sample_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("WelcomePage")
        try:
            self.traces, self.channel_count, self.duration = _sample_excerpt()
        except (OSError, KeyError, IndexError, ValueError, struct.error):
            self.traces, self.channel_count, self.duration = {}, 0, 0
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.viewport().setAutoFillBackground(False)
        surface = QWidget()
        surface.setAutoFillBackground(False)
        surface.setObjectName("WelcomeSurface")
        self.scroll.setWidget(surface)
        _box(self).addWidget(self.scroll)
        body = QWidget()
        body.setMaximumWidth(1176)
        self.outer = QHBoxLayout(surface)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.outer.addWidget(body)
        self.column = _box(body)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(QIcon(resource_path("assets", "icon.png")).pixmap(QSize(46, 46), self.devicePixelRatioF()))
        brand.addWidget(logo)
        brand.addWidget(_label(APP_NAME, "BrandName"))
        brand.addWidget(_label("│", "Muted"))
        brand.addWidget(_label(APP_FULL_NAME, "Muted", wrap=True), 1)
        self.column.addLayout(brand)
        self.column.addSpacing(14)
        line = QFrame()
        line.setObjectName("WelcomeRule")
        line.setFixedHeight(1)
        self.column.addWidget(line)
        self.column.addStretch(1)
        self.column.addSpacing(25)
        self.stack = _Pages()
        self.home = self._home()
        self.sample = self._sample()
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.sample)
        self.column.addWidget(self.stack)
        self.column.addSpacing(25)
        self.column.addStretch(1)
        footer_line = QFrame()
        footer_line.setObjectName("WelcomeRule")
        footer_line.setFixedHeight(1)
        self.column.addWidget(footer_line)
        self.update_button = QPushButton(f"检查更新 · {__version__}")
        self.update_button.setObjectName("WelcomeUpdate")
        self.update_button.setCursor(Qt.PointingHandCursor)
        self.update_button.setMinimumHeight(38)
        self.column.addWidget(self.update_button, 0, Qt.AlignLeft)
        self._compact = None
        self._project_name = None
        self.set_recent(None)
        self.refresh_theme()
        self._fit_width()

    def _plot(self, detailed):
        frame = QFrame()
        frame.setObjectName("DetailPlot" if detailed else "HomePlot")
        box = _box(frame, 20, 11)
        header = QHBoxLayout()
        header.addWidget(_label("eeglab_data.set", "PlotFile"))
        header.addStretch()
        header.addWidget(_label("12–15 s · ±100 µV" if detailed else "12–15 s", "PlotTime"))
        box.addLayout(header)
        wave = _Wave(self.traces, 196 if detailed else 167)
        box.addWidget(wave)
        if detailed:
            self.sample_wave = wave
            row = QHBoxLayout()
            row.setSpacing(4)
            self.channel_buttons = {}
            self.channels = QButtonGroup(frame)
            for name in ("全部", *CHANNELS):
                button = _button(name, lambda _checked=False, n=name: self._show_channel(n), "Channel")
                button.setMinimumHeight(34)
                button.setCheckable(True)
                self.channels.addButton(button)
                self.channel_buttons[name] = button
                row.addWidget(button)
            row.addStretch()
            box.addLayout(row)
        else:
            self.home_wave = wave
        return frame

    def _home(self):
        page = QWidget()
        self.home_row = QBoxLayout(QBoxLayout.LeftToRight, page)
        self.home_row.setContentsMargins(0, 0, 0, 0)
        left = QWidget()
        left_box = _box(left)
        self.greeting = _label("", "Greeting", wrap=True)
        left_box.addWidget(self.greeting)
        left_box.addSpacing(26)
        card = QFrame()
        card.setObjectName("WelcomeCard")
        recent = _box(card, 23, 16)
        self.recent_heading = _label("", "Muted")
        recent.addWidget(self.recent_heading)
        self.summary = QWidget()
        row = QHBoxLayout(self.summary)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.folder = QLabel()
        self.folder.setAlignment(Qt.AlignCenter)
        self.folder.setFixedSize(46, 46)
        self.folder.setObjectName("FolderTile")
        row.addWidget(self.folder)
        info = QVBoxLayout()
        info.setSpacing(2)
        self.name = _NameLabel()
        self.counts = _label("", "Muted")
        info.addWidget(self.name)
        info.addWidget(self.counts)
        row.addLayout(info, 1)
        recent.addWidget(self.summary)
        self.first_note = _label("把同一项研究的被试、记录和分析结果放在一起。", "Muted", wrap=True)
        recent.addWidget(self.first_note)
        self.resume_button = _button("继续项目", self.resume_requested.emit, "Primary")
        self.resume_button.setProperty("resume", True)
        arrow_row = QHBoxLayout(self.resume_button)
        arrow_row.setContentsMargins(0, 0, 14, 0)
        arrow_row.addStretch()
        self.resume_arrow = QLabel()
        self.resume_arrow.setAttribute(Qt.WA_TransparentForMouseEvents)
        arrow_row.addWidget(self.resume_arrow)
        self.first_new = _button("新建项目", self.new_requested.emit, "Primary")
        recent.addWidget(self.resume_button)
        recent.addWidget(self.first_new)
        left_box.addWidget(card)
        left_box.addSpacing(12)
        actions = QHBoxLayout()
        actions.setSpacing(12)
        self.new_button = _button("新建项目", self.new_requested.emit, "Secondary")
        self.open_button = _button("打开项目…", self.open_requested.emit, "Secondary")
        actions.addWidget(self.new_button)
        actions.addWidget(self.open_button)
        left_box.addLayout(actions)
        self.home_row.addWidget(left, 16, Qt.AlignVCenter)
        sample_card = QFrame()
        sample_card.setObjectName("WelcomeCard")
        box = _box(sample_card)
        box.addWidget(self._plot(False))
        foot = QHBoxLayout()
        foot.setContentsMargins(17, 12, 17, 14)
        labels = QVBoxLayout()
        labels.setSpacing(2)
        labels.addWidget(_label("随附示例记录", "SmallHeading"))
        labels.addWidget(_label(f"{self.channel_count} 通道 · {SAMPLE_RATE} Hz · EEGLAB" if self.traces
                                else "请检查安装目录中的示例文件。", "Muted", wrap=True))
        foot.addLayout(labels, 1)
        self.example_button = _button("打开示例", self.show_sample, "Link")
        self.example_button.setLayoutDirection(Qt.RightToLeft)
        self.example_button.setEnabled(bool(self.traces))
        foot.addWidget(self.example_button)
        box.addLayout(foot)
        self.home_row.addWidget(sample_card, 15, Qt.AlignVCenter)
        return page

    def _sample(self):
        page = QWidget()
        box = _box(page, spacing=12)
        self.back_button = _button("返回欢迎页", self.show_home, "Link")
        box.addWidget(self.back_button, 0, Qt.AlignLeft)
        box.addWidget(_label("示例记录", "SampleTitle"))
        box.addWidget(_label("选择通道，查看同一时间段的脑电波形。", "Muted", wrap=True))
        self.detail_row = QBoxLayout(QBoxLayout.LeftToRight)
        box.addLayout(self.detail_row)
        self.detail_row.addWidget(self._plot(True), 2)
        facts = QFrame()
        facts.setObjectName("WelcomeCard")
        column = _box(facts, 18, 9)
        column.addWidget(_label("记录信息", "SmallHeading"))
        for title, value in (("通道数", str(self.channel_count)), ("采样率", f"{SAMPLE_RATE} Hz"),
                             ("总时长", f"{self.duration:.1f} s"), ("当前显示", "3 个通道")):
            row = QHBoxLayout()
            key, val = _label(title, "Muted"), _label(value, "FactValue")
            row.addWidget(key)
            row.addStretch()
            row.addWidget(val)
            column.addLayout(row)
            if title == "当前显示":
                self.stat_title, self.stat_value = key, val
        column.addStretch()
        self.start_button = _button("用此记录开始分析", self.sample_requested.emit, "Primary")
        self.start_button.setEnabled(bool(self.traces))
        column.addWidget(self.start_button)
        self.detail_row.addWidget(facts, 1)
        return page

    def _show_channel(self, name):
        self.sample_wave.channel = name
        self.channel_buttons[name].setChecked(True)
        values = self.traces.get(name)
        self.stat_title.setText("峰峰值" if values else "当前显示")
        self.stat_value.setText(f"{max(values) - min(values):.1f} µV" if values else "3 个通道")
        self.sample_wave.update()

    def set_recent(self, name, subject_count=0, record_count=0):
        self._project_name = name
        has_recent = name is not None
        self.greeting.setText("欢迎回来" if has_recent else f"欢迎使用 {APP_NAME}")
        self.recent_heading.setText("上次打开的项目" if has_recent else "开始第一个项目")
        self.name.set_name(name or "")
        self.counts.setText(f"{subject_count} 名被试 · {record_count} 条记录")
        for widget in (self.summary, self.resume_button, self.new_button):
            widget.setVisible(has_recent)
        self.first_note.setVisible(not has_recent)
        self.first_new.setVisible(not has_recent)
        self.stack.updateGeometry()

    def show_home(self):
        self.stack.setCurrentWidget(self.home)
        self.stack.updateGeometry()
        self.scroll.verticalScrollBar().setValue(0)
        (self.resume_button if self._project_name is not None else self.first_new).setFocus(Qt.OtherFocusReason)

    def show_sample(self):
        if not self.traces:
            return
        self._show_channel("全部")
        self.stack.setCurrentWidget(self.sample)
        self.stack.updateGeometry()
        self.scroll.verticalScrollBar().setValue(0)
        self.back_button.setFocus(Qt.OtherFocusReason)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_width()

    def _fit_width(self):
        compact = self.width() < 730
        if compact == self._compact:
            return
        self._compact = compact
        pad = 18 if compact else 40
        self.column.setContentsMargins(pad, 16 if compact else 20, pad, 25)
        direction = QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight
        self.home_row.setDirection(direction)
        self.home_row.setSpacing(18 if compact else 42)
        self.detail_row.setDirection(direction)
        self.detail_row.setSpacing(15)
        self.home_wave.setFixedHeight(128 if compact else 167)
        self.sample_wave.setFixedHeight(145 if compact else 196)
        self.stack.updateGeometry()

    def paintEvent(self, _event):
        painter = QPainter(self)
        gradient = QLinearGradient(QPointF(0, self.height()), QPointF(self.width(), 0))
        for position, shade in zip((0, .6, 1), self.ground):
            gradient.setColorAt(position, QColor(shade))
        painter.fillRect(self.rect(), gradient)

    def refresh_theme(self):
        c, p = theme.C, theme.P
        self.ground = (("#e9f0f5", "#f5f7fa", "#e9eefb") if theme.MODE == "light"
                       else ("#1b2634", "#1a202b", "#232b40"))
        self.setStyleSheet(f"""
            QWidget#WelcomeSurface {{ background:transparent; }}
            QScrollArea {{ background:transparent; border:0; }}
            QLabel {{ color:{c['text']}; background:transparent; }}
            QLabel#BrandName {{ font-size:23px; font-weight:650; }}
            QLabel#Greeting {{ font-size:46px; font-weight:600; }}
            QLabel#SampleTitle {{ font-size:36px; font-weight:600; }}
            QLabel#ProjectName {{ font-size:24px; font-weight:600; }}
            QLabel#SmallHeading {{ font-size:18px; font-weight:600; }}
            QLabel#Muted {{ color:{c['muted']}; font-size:13px; }}
            QLabel#FolderTile {{ background:{c['soft']}; border-radius:12px; }}
            QLabel#FactValue {{ font-size:14px; }}
            QFrame#WelcomeRule {{ background:{c['line']}; }}
            QFrame#WelcomeCard {{ background:{c['card']}; border:1px solid {c['line']}; border-radius:16px; }}
            QFrame#HomePlot, QFrame#DetailPlot {{
                background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #192a45,stop:1 #213754);
                border:0; border-top-left-radius:15px; border-top-right-radius:15px; }}
            QFrame#DetailPlot {{ border-radius:15px; }}
            QLabel#PlotFile {{ color:#ecf2ff; font:600 13px {theme.MONO}; }}
            QLabel#PlotTime {{ color:#c8d5e7; font-size:11px; }}
            QPushButton {{ font-size:14px; padding:6px 11px; border-radius:8px; }}
            QPushButton#Primary {{ color:white; font-weight:600; border:1px solid {p['primary_base']};
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {p['primary_top']},stop:1 {p['primary_base']}); }}
            QPushButton#Primary:hover {{ background:{p['clay_hi']}; }}
            QPushButton#Primary[resume="true"] {{ text-align:left; padding-left:16px; }}
            QPushButton#Secondary {{ color:{c['text']}; border:1px solid {p['line2']};
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {p['button_top']},stop:1 {p['button_base']}); }}
            QPushButton#Link {{ background:transparent; border:1px solid transparent; color:{c['on_soft']}; }}
            QPushButton#WelcomeUpdate {{ background:transparent; border:1px solid transparent;
                color:{c['muted']}; font-size:12px; padding:4px 0; }}
            QPushButton#WelcomeUpdate:hover {{ color:{c['on_soft']}; }}
            QPushButton#Secondary:hover, QPushButton#Link:hover {{ background:{p['hover']}; }}
            QPushButton#Channel {{ color:#d9e4f5; background:transparent; border:1px solid transparent; padding:3px 9px; }}
            QPushButton#Channel:checked {{ background:#e4ecff; color:#273958; }}
            QPushButton#Channel:!checked:hover {{ background:#334661; }}
            QPushButton#Primary:focus, QPushButton#Secondary:focus, QPushButton#Link:focus,
            QPushButton#WelcomeUpdate:focus, QPushButton#Channel:focus {{ border:2px solid {p['focus']}; }}
        """)
        ratio = self.devicePixelRatioF()
        self.folder.setPixmap(_symbol("folder-outline", c["on_soft"], 25, ratio))
        self.resume_arrow.setPixmap(_symbol("arrow-right", "#ffffff", 15, ratio))
        for button, glyph, color in (
            (self.first_new, "plus", "#ffffff"), (self.new_button, "plus", c["text2"]),
            (self.open_button, "folder-open-outline", c["text2"]),
            (self.example_button, "arrow-right", c["on_soft"]), (self.back_button, "arrow-left", c["on_soft"]),
        ):
            button.setIcon(QIcon(_symbol(glyph, color, 20, ratio)))
        self.name.set_name(self._project_name or "")
        self.update()
