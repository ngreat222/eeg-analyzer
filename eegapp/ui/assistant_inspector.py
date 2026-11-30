"""Read-only native previews for the assistant's references and active work window."""
import base64
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import theme
from ..core import attachments, reading
from . import project_bridge as bridge


def caption(text):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setText(text)
    return label


class WaveSnippet(QWidget):
    """Read only the opening eight seconds of at most four actual EEG channels."""
    @staticmethod
    def read(raw):
        picks = [i for i, typ in enumerate(raw.get_channel_types()) if typ == "eeg"][:4]
        if not picks:
            raise ValueError("这条记录没有 EEG 类型的通道。")
        sfreq = raw.info["sfreq"]
        count = min(raw.n_times, int(8 * sfreq))
        if not count:
            raise ValueError("这条记录没有波形采样点。")
        names = [raw.ch_names[i] for i in picks]
        values = raw.get_data(picks=picks, start=0, stop=count) * 1e6
        values = np.nan_to_num(values - np.nanmedian(values, axis=1, keepdims=True))
        return names, count/sfreq, values, max(float(np.percentile(np.abs(values), 99)), 1.)

    def __init__(self, data):
        super().__init__()
        self.names, self.duration, self.values, self.amplitude = data
        self.setMinimumHeight(120)
        self.setMaximumHeight(170)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setAccessibleName("记录开头的 EEG 波形：" + "、".join(self.names))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.C["field"]))
        left = min(self.width()//3, max(self.fontMetrics().horizontalAdvance(n) for n in self.names)+8)
        right = max(left+1, self.width()-18)
        bottom = self.height() - 23
        band = (bottom - 7) / len(self.names)
        font = p.font()
        font.setPointSize(8)
        p.setFont(font)
        for k in range(5):
            x = left + k*(right-left)/4
            p.setPen(QColor(theme.C["line"]))
            p.drawLine(QPointF(x, 4), QPointF(x, bottom))
            p.setPen(QColor(theme.C["muted"]))
            tick = f"{self.duration*k/4:g}s"
            p.drawText(QPointF(x-p.fontMetrics().horizontalAdvance(tick)/2, bottom+15), tick)
        for i, (name, samples) in enumerate(zip(self.names, self.values)):
            mid = 7 + (i+.5)*band
            p.setPen(QColor(theme.C["text2"]))
            p.drawText(1, round(mid-band/2), left-4, round(band),
                       Qt.AlignVCenter | Qt.AlignRight, p.fontMetrics().elidedText(name, Qt.ElideRight, left-5))
            # Keep both extrema in each cell so short artefacts survive downsampling.
            stride = max(1, len(samples)//max(2, right-left))
            idx = []
            for start in range(0, len(samples), stride):
                chunk = samples[start:start+stride]
                idx.extend(sorted({start+int(chunk.argmin()), start+int(chunk.argmax())}))
            xval = np.array(idx)/max(1, len(samples)-1) * (right-left) + left
            yval = mid - np.clip(samples[idx]/self.amplitude, -1, 1) * band*.44
            p.setPen(QPen(QColor(theme.C["accent"]), 1.15))
            p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in zip(xval, yval)]))
        p.end()


class _PreviewSignal(QObject):
    ready = Signal(object)


class _ReadSnippet(QRunnable):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.signal = _PreviewSignal()

    def run(self):
        try:
            with reading.read_header(self.path) as raw:
                data = WaveSnippet.read(raw)
        except Exception:
            # The clickable reference still provides its normal error details.
            data = None
        self.signal.ready.emit(data)


class ReferenceWave(QWidget):
    """Small preview bound to a single sent reference, never to the next active record."""
    def __init__(self, path):
        super().__init__()
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.hide()
        self.task = _ReadSnippet(path)
        self.task.signal.ready.connect(self.show_sample)
        QThreadPool.globalInstance().start(self.task)

    @Slot(object)
    def show_sample(self, data):
        if data is None:
            return
        names, seconds, values, amplitude = data
        snippet = WaveSnippet((names[:2], seconds, values[:2], amplitude))
        snippet.setFixedHeight(69)
        self.box.addWidget(snippet)
        self.show()


class Inspector(QFrame):
    def __init__(self, studio, library, review):
        super().__init__()
        self.studio = studio
        self.setObjectName("AssistantInspector")
        self.setMinimumSize(145, 120)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)
        top = QHBoxLayout()
        top.addWidget(studio.heading("资料与窗口"))
        top.addStretch()
        close = QPushButton("收起")
        close.clicked.connect(studio.close_inspector)
        top.addWidget(close)
        outer.addLayout(top)
        self.tabs = QTabWidget()
        self.files = QStackedWidget()
        self.files.addWidget(library)
        self.work = QWidget()
        self.work_box = QVBoxLayout(self.work)
        self.work_box.setContentsMargins(9, 9, 9, 9)
        self.tabs.addTab(self.files, "文件")
        for widget, name in ((self.work, "工作窗口"), (review, "修改")):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidget(widget)
            self.tabs.addTab(scroll, name)
        outer.addWidget(self.tabs)
        self.tabs.currentChanged.connect(self.tab_changed)
        self.cached_wave = None

    def tab_changed(self, index):
        if index == 1:
            self.update_work()

    def show_content(self, title, widget):
        if self.files.count() > 1:
            old = self.files.widget(1)
            self.files.removeWidget(old)
            old.deleteLater()
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(caption(title))
        layout.addWidget(widget, 1)
        back = QPushButton("返回文件列表")
        back.clicked.connect(lambda: self.files.setCurrentIndex(0))
        layout.addWidget(back)
        self.files.addWidget(page)
        self.files.setCurrentWidget(page)
        self.studio.open_inspector(0)

    def attachment(self, title, info):
        path = Path(info["path"])
        if any(path.name.lower().endswith(ext) for ext in reading.RAW_EXTS):
            meta = path.stat()
            if (meta.st_mtime_ns, meta.st_size) != (info["mtime"], info["size"]):
                raise ValueError("文件内容已变化，请重新添加。")
            return self.record(title, path)
        meta, text, image = attachments.prepare(info)
        if image:
            pix = QPixmap()
            if pix.loadFromData(base64.b64decode(image.split(",", 1)[1])):
                label = QLabel()
                label.setAlignment(Qt.AlignCenter)
                label.setPixmap(pix.scaled(350, 300, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                label.setMinimumSize(0, 0)
                label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
                return self.show_content(title, label)
        lines = [f"{k}　{v}" for k, v in meta.items() if k != "开头"]
        excerpt = text[:30000]
        if len(text) > len(excerpt):
            excerpt += "\n…（已显示前 30,000 个字符）"
        self.show_content(title, self.studio.text_view("\n".join(lines) + ("\n\n"+excerpt if text else "")))

    def record(self, title, path, summary=None):
        from .assistant_panel import table_view
        with reading.read_header(path) as raw:
            data = WaveSnippet.read(raw)
            details = f"{len(raw.ch_names)} 个通道　·　{raw.info['sfreq']:g} Hz　·　{raw.n_times/raw.info['sfreq']:.1f} 秒"
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(caption(details))
        layout.addWidget(WaveSnippet(data))
        if summary:
            layout.addWidget(table_view(summary), 1)
        else:
            layout.addStretch()
        self.show_content(title, page)

    def update_work(self):
        from .record_workflow import current_record
        from .assistant_panel import table_view
        studio = self.studio
        while self.work_box.count():
            item = self.work_box.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        if not studio.bound:
            self.work_box.addWidget(caption("打开项目后可在这里核对当前记录和工作参数。"))
            self.work_box.addStretch()
            return
        page = studio.host.stack.currentWidget()
        self.work_box.addWidget(caption(f"{studio.bound.name}　/　{page.title}"))
        reveal = QPushButton("在工作区查看")
        reveal.clicked.connect(lambda: studio.host.work_action.setChecked(True))
        if hasattr(page, "assistant_summary"):
            summary = caption("")
            timer = QTimer(summary)
            def refresh_page_summary():
                text = page.assistant_summary()
                if summary.text() != text:
                    summary.setText(text)
            timer.timeout.connect(refresh_page_summary)
            timer.start(600)
            refresh_page_summary()
            self.work_box.addWidget(summary)
            self.work_box.addWidget(reveal)
            self.work_box.addStretch()
            return
        rid = current_record(studio.host)
        if rid:
            _, rec = studio.bound.get_rec(rid)
            self.work_box.addWidget(caption(rec.label))
            try:
                path = Path(rec.source)
                key = (str(path), path.stat().st_mtime_ns, path.stat().st_size)
                if not self.cached_wave or self.cached_wave[0] != key:
                    with reading.read_header(path) as raw:
                        data = WaveSnippet.read(raw)
                        detail = f"原始波形 · {len(data[0])} 个通道 · {raw.info['sfreq']:g} Hz"
                    self.cached_wave = (key, data, detail)
                self.work_box.addWidget(caption(self.cached_wave[2]))
                self.work_box.addWidget(WaveSnippet(self.cached_wave[1]))
            except Exception as exc:
                self.work_box.addWidget(caption(f"波形暂时无法打开：{exc}"))
            shortcuts = QWidget()
            row = QHBoxLayout(shortcuts)
            row.setContentsMargins(0, 0, 0, 0)
            for kind, text in (("record", "引用此记录"), ("events", "引用事件表")):
                link = QPushButton(text)
                link.clicked.connect(lambda _=False, k=kind, r=rid: studio.attach(("project", studio.bound.folder, k, r)))
                row.addWidget(link)
            self.work_box.addWidget(shortcuts)
        else:
            self.work_box.addWidget(caption("工作窗口当前未选定单条记录。"))
        try:
            saved = bridge.saved_parameters(studio.bound.json_path)
            section = next((k for k, value in studio.host.pages.items() if value is page), "")
            groups = [section] if section in bridge.ANALYSIS else ["事件分段"] if section == "事件" else ["高低通", "重采样"]
            rows = [[step, name, value] for step in groups for name, value in saved[step].items()]
            self.work_box.addWidget(caption("项目中已保存的参数"))
            table = table_view({"columns": ["步骤", "参数", "当前值"], "rows": rows})
            table.verticalHeader().hide()
            table.resizeColumnsToContents()
            table.setMaximumHeight(min(6,len(rows))*table.verticalHeader().defaultSectionSize() +
                                   table.horizontalHeader().sizeHint().height()+4)
            self.work_box.addWidget(table)
        except (OSError, KeyError, ValueError) as exc:
            self.work_box.addWidget(caption(str(exc)))
        self.work_box.addWidget(reveal)
        self.work_box.addStretch()
