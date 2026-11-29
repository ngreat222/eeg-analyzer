"""Read just the visible interval of the original recording and mark it in place."""
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QButtonGroup, QComboBox, QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..core import project as pj, reading, single
from ..theme import C
from .channel_selection import ChannelPicker
from .segment_editor import SegmentWaveform
from .widgets import btn, hbox, label


def clock(seconds):
    minutes, remainder = divmod(int(seconds), 60)
    return f"{minutes:02d}:{remainder:02d}"


@dataclass(frozen=True)
class Source:
    folder: str
    record: str
    path: str
    locs: str
    rename: bool
    excluded: tuple | None


def read_window(source, start, selected):
    with reading.read_header(source.path, log=lambda _: None) as raw:
        if source.locs and source.rename:
            single.apply_channel_setup(raw, "file", source.locs, True, None, log=lambda _: None)
        pj._auto_types(raw)
        excluded = set(source.excluded if source.excluded is not None else pj.suggest_non_eeg(raw))
        names = [n for n, kind in zip(raw.ch_names, raw.get_channel_types()) if kind == "eeg" and n not in excluded]
        if not names:
            raise ValueError("这条记录没有可显示的脑电通道，请先检查通道选择。")
        shown = names[:8] if selected is None else [n for n in selected if n in names]
        sf = float(raw.info["sfreq"])
        length = max(1, round(8 * sf))
        left = int(np.clip(round(start * sf), 0, max(0, raw.n_times - length)))
        count = int(raw.n_times)
        right = min(count, left + length)
        samples = raw.get_data(picks=shown, start=left, stop=right) * 1e6
        return names, shown, samples, sf, count/sf, left/sf, right/sf


class _WindowOutput(QObject):
    ready = Signal(int, object, str)


class _WindowRead(QRunnable):
    def __init__(self, serial, source, start, names):
        super().__init__()
        self.serial, self.args = serial, (source, start, names)
        self.output = _WindowOutput()

    def run(self):
        try:
            value = read_window(*self.args)
            self.output.ready.emit(self.serial, value, "")
        except Exception as exc:
            self.output.ready.emit(self.serial, None, str(exc))


class RecordingTimeline(QWidget):
    """Actual window placement within the source; clicking relocates the eight-second view."""
    seek = Signal(float)

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Fixed)
        self.setMinimumWidth(138)
        self.setMaximumWidth(260)
        self.setFixedHeight(64)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("记录全览，点击可移动波形窗口")
        self.duration = self.start = self.end = 0.

    def sizeHint(self):
        return QSize(220,64)

    def set_window(self,duration,start,end):
        self.duration,self.start,self.end = duration,start,end
        self.update()

    def paintEvent(self,_):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#344832"))
        p.drawRoundedRect(self.rect(),12,12)
        area = self.rect().adjusted(12,5,-12,-6)
        p.setPen(QColor("#f1f6df"))
        p.drawText(area, Qt.AlignTop | Qt.AlignLeft, "记录全览")
        p.drawText(area, Qt.AlignTop | Qt.AlignRight, clock(self.duration))
        track = QRectF(area.left(), 29, area.width(), 6)
        p.fillRect(track, QColor("#66795b"))
        if self.duration:
            x = track.left()+track.width()*self.start/self.duration
            width = max(2.,track.width()*(self.end-self.start)/self.duration)
            p.fillRect(QRectF(x,track.top(),width,track.height()),QColor("#d6ec8d"))
        p.drawText(area,Qt.AlignBottom | Qt.AlignLeft, f"视窗  {clock(self.start)} – {clock(self.end)}")

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton and self.duration:
            ratio = max(0., min(1.,(event.position().x()-12)/max(1.,self.width()-24)))
            self.seek.emit(max(0.,self.duration*ratio-4.))


class WaveTracks(SegmentWaveform):
    channel_clicked = Signal(str)

    def __init__(self):
        super().__init__()
        self.mode = "浏览"
        self.bads = set()
        self.segments = []
        self.status = "选择连续记录即可查看波形"
        self.cursor_time = None
        self.setFocusPolicy(Qt.StrongFocus)
        self.focus_row = 0
        self.setMinimumSize(180, 225)
        self.setAccessibleName("原始波形。坏导模式下点击通道或用方向键选择，空格切换标记。")

    def plot_rect(self):
        box = super().plot_rect()
        return QRectF(box.left()+5, 24, max(1, box.width()-5), max(1, self.height()-31))

    def _row(self, pos):
        box = self.plot_rect()
        if self.names and box.top() <= pos.y() < box.bottom():
            return min(len(self.names)-1, int((pos.y()-box.top()) / box.height()*len(self.names)))

    def mousePressEvent(self, e):
        row = self._row(e.position())
        if e.button() == Qt.LeftButton and row is not None and not self.status:
            self.focus_row = row
            if self.mode == "坏导":
                self.channel_clicked.emit(self.names[row])
                return
            if self.mode == "浏览":
                self.cursor_time = self.time_at(e.position().x())
                self.update()
                return
            super().mousePressEvent(e)

    def keyPressEvent(self, event):
        if self.mode == "坏导" and self.names and not self.status:
            if event.key() in (Qt.Key_Up, Qt.Key_Down):
                self.focus_row = (self.focus_row + (1 if event.key() == Qt.Key_Down else -1)) % len(self.names)
                self.update()
                return
            if event.key() == Qt.Key_Space:
                self.channel_clicked.emit(self.names[self.focus_row])
                return
        super().keyPressEvent(event)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(C["card"]))
        if self.status or not self.names:
            p.setPen(QColor(C["muted"]))
            p.drawText(self.rect().adjusted(14, 0, -14, 0), Qt.AlignCenter | Qt.TextWordWrap, self.status)
            return
        b = self.plot_rect()
        width = self.end-self.start
        band = b.height()/len(self.names)
        xpos = lambda t: b.left() + (t-self.start) / width * b.width()
        for i, name in enumerate(self.names):
            y = b.top()+band*i
            if name in self.bads:
                p.fillRect(QRectF(0,y,self.width(),band), QColor(C["soft"]))
            p.setPen(QColor(C["line"]))
            p.drawLine(QPointF(0,y), QPointF(b.right(),y))
            p.setPen(QColor(C["accent"] if name in self.bads else C["text"]))
            p.drawText(QRectF(2,y,b.left()-8,band), Qt.AlignRight | Qt.AlignVCenter, name)
            if name in self.bads or (self.mode == "坏导" and self.hasFocus() and i == self.focus_row):
                p.fillRect(QRectF(1,y+2,3,max(1,band-4)),QColor(C["accent"]))
        for i in range(9):
            x = b.left()+b.width()*i/8
            p.setPen(QColor(C["line"]))
            p.drawLine(QPointF(x,b.top()), QPointF(x,b.bottom()))
            if i in (0,8) or b.width() >= 425 or i % 2 == 0:
                t = self.start+width*i/8
                caption = clock(t) if width >= 7.9 else f"{t:.1f}s"
                tx = min(self.width()-p.fontMetrics().horizontalAdvance(caption)-2, x-9)
                p.setPen(QColor(C["muted"]))
                p.drawText(QPointF(tx,16), caption)
        p.setClipRect(b)
        shade = QColor(C["danger"])
        shade.setAlpha(53)
        for a,z in [(r[0],r[1]) for r in self.segments] + ([sorted(self.drag)] if self.drag else []):
            if z > self.start and a < self.end:
                p.fillRect(QRectF(xpos(a),b.top(),xpos(z)-xpos(a),b.height()),shade)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(C["text2"]), 1))
        for line in self.wave_lines(b):
            p.drawPolyline(line)
        if self.mode == "浏览" and self.cursor_time is not None:
            x = xpos(self.cursor_time)
            p.setPen(QPen(QColor(C["accent"]),1,Qt.DashLine))
            p.drawLine(QPointF(x,b.top()),QPointF(x,b.bottom()))


class RecordWaveform(QFrame):
    bad_clicked = Signal(str)
    segment_added = Signal(float, float)
    undo_requested = Signal()
    detect_requested = Signal()
    segment_review = Signal()
    window_changed = Signal(float, float, float)

    def __init__(self):
        super().__init__()
        self.setObjectName("Card")
        self.source = None
        self.serial = 0
        self.jobs = {}
        self.request = None
        self.names = []
        self.selected = None
        self.start = self.duration = 0.
        lay = QVBoxLayout(self)
        lay.setContentsMargins(15, 12, 15, 11)
        lay.setSpacing(7)
        self.modes = QButtonGroup(self)
        self.mode_buttons = {}
        header = hbox(label("原始波形", "H2"), "stretch", spacing=4)
        for mode in ("浏览", "坏段", "坏导"):
            b = btn(mode, None)
            b.setCheckable(True)
            b.setStyleSheet(f"QPushButton:checked {{background:{C['soft']}; color:{C['on_soft']};"
                            f"border:1px solid {C['accent']}; font-weight:600;}}")
            self.modes.addButton(b)
            header.addWidget(b)
            self.mode_buttons[mode] = b
        self.mode_buttons["浏览"].setChecked(True)
        lay.addLayout(header)
        self.channels = btn("显示通道", self.choose_channels)
        self.gain = QComboBox()
        self.gain.setAccessibleName("波形纵向量程")
        for caption, value in (("自动量程", None), ("±50 µV", 50.), ("±150 µV", 150.),
                               ("±300 µV", 300.), ("全幅", "full")):
            self.gain.addItem(caption, value)
        self.gain.currentIndexChanged.connect(self.rescale)
        self.prev = btn("‹", lambda: self.load(self.start-8))
        self.next = btn("›", lambda: self.load(self.start+8))
        self.prev.setAccessibleName("前一屏波形")
        self.next.setAccessibleName("后一屏波形")
        self.time = label("", "Sub")
        lay.addLayout(hbox(self.channels, self.gain, "stretch", self.time, self.prev, self.next, spacing=5))
        self.plot = WaveTracks()
        self.plot.channel_clicked.connect(self.bad_clicked)
        self.plot.selected.connect(self.segment_added)
        lay.addWidget(self.plot)
        self.info = label("", "Sub", wrap=True)
        lay.addWidget(self.info)
        self.status = label("", "Sub", wrap=True)
        self.detect = btn("自动检测…", lambda: self.detect_requested.emit())
        self.review = btn("复核坏段…", lambda: self.segment_review.emit())
        self.undo = btn("撤销上次标记", lambda: self.undo_requested.emit())
        self.shelf = QHBoxLayout()
        self.shelf.addWidget(self.status,1)
        for button in (self.detect,self.review,self.undo):
            self.shelf.addWidget(button)
        lay.addLayout(self.shelf)
        self.can_undo = False
        self.modes.buttonClicked.connect(lambda b: self.set_mode(b.text()))
        self.set_mode("浏览")

    def set_mode(self, mode):
        self.mode_buttons[mode].setChecked(True)
        self.plot.mode = mode
        self.plot.drag = None
        self.plot.setCursor({"浏览":Qt.ArrowCursor, "坏导":Qt.PointingHandCursor, "坏段":Qt.CrossCursor}[mode])
        self.detect.setVisible(mode == "坏导")
        self.review.setVisible(mode == "坏段")
        self.undo.setVisible(mode != "浏览")
        self.status.setVisible(mode != "浏览")
        self.update_marks(self.plot.bads, self.plot.segments, self.can_undo)

    def update_marks(self, bads, segments, can_undo):
        self.plot.bads = set(bads)
        self.plot.segments = list(segments)
        self.can_undo = can_undo
        self.undo.setEnabled(can_undo)
        if self.plot.mode == "坏导":
            self.status.setText(f"已标 {len(bads)} 个坏导 · 点击通道或波形标记，再点取消，自动保存。")
        elif self.plot.mode == "坏段":
            self.status.setText(f"已标 {len(segments)} 个坏段 · 横向拖选即保存。")
        self.plot.update()

    def bind(self, source):
        if self.source == source:
            return
        self.source = source
        self.selected = None
        self.names = []
        self.duration = self.start = 0.
        self.plot.names = []
        self.plot.cursor_time = None
        self.window_changed.emit(0.,0.,0.)
        self.set_mode("浏览")
        self.load(0)

    def load(self, start):
        self.serial += 1
        self.plot.drag = None
        self.plot.status = "正在读取原始波形…" if self.source else "选择连续记录即可查看波形"
        self.plot.update()
        for b in (self.channels,self.gain,self.prev,self.next):
            b.setEnabled(False)
        self.time.clear()
        self.info.clear()
        self.request = (self.serial,self.source,start,self.selected) if self.source else None
        self._next_request()

    def _next_request(self):
        if self.jobs or not self.request:
            return
        serial, source, start, names = self.request
        self.request = None
        job = _WindowRead(serial, source, start, names)
        job.output.ready.connect(self._ready, Qt.QueuedConnection)
        self.jobs[serial] = job
        QThreadPool.globalInstance().start(job)

    @Slot(int, object, str)
    def _ready(self, serial, data, error):
        self.jobs.pop(serial,None)
        if serial != self.serial:
            self._next_request()
            return
        if error:
            self.plot.status = f"波形读取失败 · {error}"
            self.channels.setText("重新读取")
            self.channels.setEnabled(True)
            self.plot.update()
            return
        self.names, shown, samples, sf, self.duration, self.start, end = data
        self.plot.sf, self.plot.start, self.plot.end = sf,self.start,end
        self.plot.status = ""
        self.plot.cursor_time = None
        self.plot.focus_row = min(self.plot.focus_row,len(shown)-1)
        self.plot.setMinimumHeight(max(225, 29*len(shown)+31))
        self.plot.set_samples(shown,samples)
        self.channels.setText(f"显示通道  {len(shown)} / {len(self.names)}")
        self.channels.setEnabled(True)
        self.time.setText(f"{clock(self.start)} – {clock(end)}")
        self.prev.setEnabled(self.start > 0)
        self.next.setEnabled(end < self.duration - 1e-8)
        self.gain.setEnabled(True)
        self.rescale()
        self.window_changed.emit(self.duration,self.start,end)

    def rescale(self):
        if self.plot.status or not self.plot.samples.size:
            return
        centered = np.abs(self.plot.samples - np.asarray(self.plot.centers)[:,None])
        finite = centered[np.isfinite(centered)]
        peak = float(np.max(finite)) if finite.size else 1.
        value = self.gain.currentData()
        if value is None:
            value = max(1., float(np.percentile(finite,98))) if finite.size else 1.
        self.plot.amplitude = max(1.,peak) if value == "full" else value
        self.plot.lines = None
        self.plot.update()
        clipped = " · 超量程处限幅显示" if self.plot.amplitude < peak else ""
        self.info.setText(f"原始信号  ·  {self.plot.sf:g} Hz  ·  共享量程 ±{self.plot.amplitude:.1f} µV{clipped}")

    def choose_channels(self):
        if self.source and self.plot.status:
            self.load(self.start)
            return
        if not self.names or self.plot.status:
            return
        source = self.source
        picker = ChannelPicker(self, "显示通道", "勾选当前波形中要对照的电极。", self.names,
                               ["eeg"]*len(self.names), self.plot.names)
        if picker.exec() and self.source == source:
            names = picker.selected_names()
            if names:
                self.selected = tuple(names)
                self.load(self.start)
