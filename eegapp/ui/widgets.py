"""深色主题下的界面组件。"""
import io

import qtawesome as qta
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QLayout, QCheckBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QScrollArea, QSizePolicy, QStyle, QStyleOptionToolButton, QStylePainter,
                               QToolButton, QVBoxLayout, QWidget)

from .. import APP_NAME
from ..figure_brand import credit_figure
from ..theme import C


ICON_SPECS = {}


def icon(name, color=None, color_on=None):
    kw = {"color_on": color_on} if color_on else {}
    value = qta.icon(name, color=color or C["text2"], **kw)
    ICON_SPECS[value.cacheKey()] = (name, color or C["text2"], color_on)
    return value


def btn(text, slot=None, kind=None, icon_name=None, tip=None):
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if icon_name:
        col = {"primary": C["on_accent"], "accent": C["on_soft"], "danger": C["danger"]}.get(kind, C["text2"])
        b.setIcon(icon(icon_name, col))
        b.setIconSize(QSize(16, 16))
    if slot:
        b.clicked.connect(slot)
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


class ToolbarMenuButton(QToolButton):
    """Keep the caption and disclosure arrow in distinct, DPI-aware layout cells."""

    def __init__(self, title):
        super().__init__()
        self.setText(title)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setPopupMode(QToolButton.InstantPopup)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 4, 10, 4)
        row.setSpacing(6)
        self.caption = QLabel(title)
        self.chevron = QLabel("▾")
        for child in (self.caption, self.chevron):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)
            child.setAlignment(Qt.AlignCenter)
            row.addWidget(child)

    def sizeHint(self):
        return self.layout().sizeHint().expandedTo(super().sizeHint())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter) and self.menu():
            self.showMenu()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = ""
        option.features &= ~QStyleOptionToolButton.HasMenu
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.CC_ToolButton, option)


class WrappedLabel(QLabel):
    """Keep the height of a wrapping Qt label in sync with its actual layout width."""

    def _fit_lines(self):
        if self.wordWrap() and self.width() > 0:
            needed = max(0, self.heightForWidth(self.width()))
            if self.minimumHeight() != needed:
                self.setMinimumHeight(needed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_lines()

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_lines()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._fit_lines()

    def setText(self, text):
        super().setText(text)
        self._fit_lines()


def label(text, obj=None, wrap=False, rich=False):
    lab = WrappedLabel(text) if wrap else QLabel(text)
    if obj:
        lab.setObjectName(obj)
    lab.setWordWrap(wrap)
    lab.setTextFormat(Qt.RichText if rich else Qt.PlainText)
    return lab


def hbox(*ws, spacing=8, margins=(0, 0, 0, 0)):
    h = QHBoxLayout()
    h.setSpacing(spacing)
    h.setContentsMargins(*margins)
    for w in ws:
        if w == "stretch":
            h.addStretch(1)
        elif isinstance(w, int):
            h.addSpacing(w)
        else:
            h.addWidget(w)
    return h


def chip(text, fg=None, bg=None, icon_name=None):
    fg, bg = fg or C["on_soft"], bg or C["soft"]
    lab = QLabel(text)
    lab.setTextFormat(Qt.PlainText)
    lab.setStyleSheet(f"background:{bg};color:{fg};border-radius:10px;padding:3px 10px;font-size:12px;")
    return lab


class FlowLayout(QLayout):
    """自动换行的横向布局（参数标签用）。"""

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self._items = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._do(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _do(self, rect, test):
        x, y, line_h = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > rect.right() and line_h > 0:
                x, y, line_h = rect.x(), y + line_h + self._sp, 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._sp
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y()


class Card(QFrame):
    def __init__(self, title=None, subtitle=None, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(16, 14, 16, 14)
        self.lay.setSpacing(8)
        if title:
            self.title = label(title, "H2")
            self.head = hbox(self.title, "stretch")
            self.lay.addLayout(self.head)
        if subtitle:
            self.lay.addWidget(label(subtitle, "Sub", wrap=True))

    def add(self, w):
        if isinstance(w, QWidget):
            self.lay.addWidget(w)
        else:
            self.lay.addLayout(w)
        return w


class Metric(QFrame):
    def __init__(self, name, value, hint=""):
        super().__init__()
        self.setObjectName("Metric")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        lay.addWidget(label(name, "Sub"))
        v = label(value, "MetricValue", wrap=True)
        lay.addWidget(v)
        if hint:
            lay.addWidget(label(hint, "Muted", wrap=True))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)


class MetricGrid(QWidget):
    def __init__(self, cols=3):
        super().__init__()
        self.cols = cols
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)

    def set(self, metrics):
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        for i, m in enumerate(metrics):
            self.grid.addWidget(Metric(*m), i // self.cols, i % self.cols)
        self.setVisible(bool(metrics))


class Section(QWidget):
    """右侧设置面板里可折叠的一组参数。"""

    def __init__(self, title, expanded=True):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.toggle = QToolButton()
        self.toggle.setText(title)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(expanded)
        self.toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle.setStyleSheet(f"QToolButton{{border:none;background:transparent;color:{C['section']};"
                                  f"font-weight:600;font-size:12px;padding:4px 0;}}")
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.toggle.toggled.connect(self._toggled)
        lay.addWidget(self.toggle)
        self.body = QWidget()
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(0, 0, 0, 6)
        self.form.setSpacing(8)
        self.form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        # 标签放在输入框上方：窄面板、高缩放比例下也不会把输入框挤出去
        self.form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self.form.setVerticalSpacing(4)
        lay.addWidget(self.body)
        self._toggled(expanded)

    def _toggled(self, on):
        self.body.setVisible(on)
        self.toggle.setIcon(icon("mdi6.chevron-down" if on else "mdi6.chevron-right", C["section"]))

    def row(self, text, w):
        if text is None:
            self.form.addRow(w)
        else:
            lab = QLabel(text)
            lab.setStyleSheet(f"color:{C['text2']};")
            self.form.addRow(lab, w)
        return w

    def widget(self, w):
        self.form.addRow(w)
        return w


class CheckList(QListWidget):
    """可勾选的列表（条件、事件、类别等）。"""
    changed = Signal()

    def __init__(self, max_h=150):
        super().__init__()
        self.max_h = max_h
        self.setMaximumHeight(max_h)
        self.itemChanged.connect(lambda _: self.changed.emit())

    def set_items(self, items, checked=None, default_all=True):
        prev = set(self.checked())
        self.blockSignals(True)
        self.clear()
        names = [str(it[0]) if isinstance(it, tuple) else str(it) for it in items]
        keep = set(checked) if checked is not None else (prev & set(names))
        for it, name in zip(items, names):
            # 条目可以是 (名称, 显示的补充说明)：界面显示“名称　说明”，checked() 仍返回名称
            li = QListWidgetItem(f"{name}　{it[1]}" if isinstance(it, tuple) and it[1] else name)
            li.setData(Qt.UserRole, name)
            li.setFlags(li.flags() | Qt.ItemIsUserCheckable)
            on = name in keep or (not keep and default_all)
            li.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self.addItem(li)
        self.blockSignals(False)
        # 高度随条目数变化，条目少时不出现滚动条
        row = self.sizeHintForRow(0) if self.count() else 28
        self.setFixedHeight(min(self.max_h, max(row, 28) * max(self.count(), 1) + 2 * self.frameWidth() + 8))
        self.changed.emit()

    def checked(self):
        return [self.item(i).data(Qt.UserRole) or self.item(i).text() for i in range(self.count())
                if self.item(i).checkState() == Qt.Checked]

    def names(self):
        return [self.item(i).data(Qt.UserRole) or self.item(i).text() for i in range(self.count())]

    def mousePressEvent(self, e):
        # 点文字也能勾选（默认只有点小方框才行）
        it = self.itemAt(e.position().toPoint())
        super().mousePressEvent(e)
        if it is not None and e.button() == Qt.LeftButton and e.position().x() > 30:
            it.setCheckState(Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)


class FigureCard(Card):
    def __init__(self, title, fig):
        super().__init__(title)
        self.fig = fig
        credit_figure(fig)
        canvas = FigureCanvasQTAgg(fig)
        w, h = fig.get_size_inches()
        canvas.setMinimumHeight(int(min(max(h / max(w, 0.1) * 640, 260), 620)))
        canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.canvas = canvas
        b1 = QToolButton()
        b1.setIcon(icon("mdi6.magnify-plus-outline"))
        b1.setToolTip("放大查看（可缩放、平移）")
        b1.clicked.connect(self.zoom)
        b2 = QToolButton()
        b2.setIcon(icon("mdi6.download-outline"))
        b2.setToolTip("保存图片")
        b2.clicked.connect(self.save)
        for b in (b1, b2):
            b.setStyleSheet("QToolButton{border:none;background:transparent;padding:4px;border-radius:8px;}"
                            f"QToolButton:hover{{background:{C['icon_hover']};}}")
            b.setCursor(Qt.PointingHandCursor)
            self.head.addWidget(b)
        self.add(canvas)
        canvas.draw_idle()

    def save(self):
        p, _ = QFileDialog.getSaveFileName(self, "保存图片", f"{self.title.text()}.png",
                                           "PNG (*.png);;SVG (*.svg);;PDF (*.pdf)")
        if p:
            self.fig.savefig(p, dpi=200, bbox_inches="tight")

    def zoom(self):
        d = QDialog(self)
        d.setWindowTitle(f"{self.title.text()} · {APP_NAME}")
        d.resize(1100, 760)
        lay = QVBoxLayout(d)
        c = FigureCanvasQTAgg(self.fig)
        lay.addWidget(NavigationToolbar2QT(c, d))
        lay.addWidget(c)
        d.finished.connect(lambda _: (self.fig.set_canvas(self.canvas), self.canvas.draw_idle()))
        d.exec()


def wrap_text(text, width=34):
    """按显示宽度断行：汉字算 1，英文数字算 0.55；尽量在标点后断开。"""
    lines, cur, w = [], "", 0.0
    for ch in text:
        cur += ch
        w += 0.55 if ord(ch) < 128 else 1.0
        if (w >= width - 6 and ch in "，。；、）」") or w >= width:
            lines.append(cur.strip())
            cur, w = "", 0.0
    if cur.strip():
        lines.append(cur.strip())
    # 行首不放标点：挪到上一行末尾
    for i in range(1, len(lines)):
        while lines[i] and lines[i][0] in "，。；、）」！？":
            lines[i - 1] += lines[i][0]
            lines[i] = lines[i][1:]
    return "\n".join(x for x in lines if x)


class EmptyState(QFrame):
    def __init__(self, icon_name, title, body, buttons=()):
        super().__init__()
        self.setObjectName("EmptySheet")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 28)
        layout.setSpacing(10)
        layout.addStretch(1)
        ic = QLabel()
        ic.setObjectName("EmptyIcon")
        ic.setFixedSize(54, 54)
        ic.setProperty("themeGlyph", [icon_name, "on_soft", "28"])
        ic.setPixmap(icon(icon_name, C["on_soft"]).pixmap(28, 28))
        ic.setAlignment(Qt.AlignCenter)
        layout.addWidget(ic, 0, Qt.AlignHCenter)
        heading = self.heading = label(title, "H2", wrap=True)
        heading.setAlignment(Qt.AlignCenter)
        layout.addWidget(heading)
        description = self.description = label(body, "Sub", wrap=True)
        description.setMaximumWidth(440)
        description.setAlignment(Qt.AlignCenter)
        text_row = QHBoxLayout()
        text_row.addStretch()
        text_row.addWidget(description, 10)
        text_row.addStretch()
        layout.addLayout(text_row)
        if buttons:
            layout.addSpacing(8)
            layout.addLayout(hbox("stretch", *buttons, "stretch"))
        layout.addStretch(2)


class ResultView(QScrollArea):
    """分析页中间的结果区：标题、参数、指标卡、说明、图。"""

    def __init__(self, empty: QWidget):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.empty = empty
        self.setWidget(empty)

    def show_result(self, res):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(2, 2, 8, 12)
        lay.setSpacing(12)
        lay.addWidget(label(res.title, "H2", wrap=True))
        figures = list(res.figures)
        if figures:
            lay.addWidget(FigureCard(*figures.pop(0)))
        if res.params:
            chips = QWidget()
            fl = FlowLayout(chips)
            for k, v in res.params.items():
                fl.addWidget(chip(f"{k} · {v}", C["text2"], C["card"]))
            lay.addWidget(chips)
        if res.metrics:
            g = MetricGrid(3)
            g.set(res.metrics)
            lay.addWidget(g)
        for n in res.notes:
            import html as _h
            lay.addWidget(label(f"<span style='color:{C['warn']}'>●</span>&nbsp; {_h.escape(n)}", "Sub", wrap=True,
                                rich=True))
        figs = figures
        i = 0
        while i < len(figs):
            t, f = figs[i]
            w_, h_ = f.get_size_inches()
            # 两张偏方的小图并排放
            if i + 1 < len(figs) and w_ / h_ < 1.4 and figs[i + 1][1].get_size_inches()[0] / \
                    figs[i + 1][1].get_size_inches()[1] < 1.4:
                row = QHBoxLayout()
                row.setSpacing(12)
                row.addWidget(FigureCard(t, f))
                row.addWidget(FigureCard(*figs[i + 1]))
                lay.addLayout(row)
                i += 2
            else:
                lay.addWidget(FigureCard(t, f))
                i += 1
        if res.table:
            from PySide6.QtWidgets import QAbstractItemView, QTableWidget, QTableWidgetItem
            head, rows = res.table
            tb = QTableWidget(len(rows), len(head))
            tb.setEditTriggers(QAbstractItemView.NoEditTriggers)
            tb.setHorizontalHeaderLabels(head)
            tb.verticalHeader().setVisible(False)
            tb.setAlternatingRowColors(True)
            for r, row in enumerate(rows):
                for c, v in enumerate(row):
                    tb.setItem(r, c, QTableWidgetItem(str(v)))
            tb.horizontalHeader().setStretchLastSection(True)
            tb.setMinimumHeight(min(40 + 30 * len(rows), 360))
            card = Card(res.table_title, "可以选中后 Ctrl+C 复制到表格软件")
            card.add(tb)
            lay.addWidget(card)
        lay.addStretch(1)
        self._swap(w)
        self.verticalScrollBar().setValue(0)

    def _swap(self, w):
        old = self.takeWidget()
        if old is not None and old is not self.empty:
            old.deleteLater()
        self.setWidget(w)

    def reset(self):
        self._swap(self.empty)


def _render(fig, buf, **kw):
    """用独立的 Agg 画布导出图片：界面里的画布可能已随结果页销毁。"""
    import shiboken6
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    credit_figure(fig)
    old = fig.canvas
    FigureCanvasAgg(fig)
    try:
        fig.savefig(buf, **kw)
    finally:
        if isinstance(old, FigureCanvasQTAgg) and shiboken6.isValid(old):
            fig.set_canvas(old)


def fig_pixmap(fig, width=360):
    buf = io.BytesIO()
    _render(fig, buf, format="png", dpi=50)
    pm = QPixmap()
    pm.loadFromData(buf.getvalue())
    return pm.scaledToWidth(width, Qt.SmoothTransformation)


def fig_png_bytes(fig, dpi=110):
    buf = io.BytesIO()
    _render(fig, buf, format="png", dpi=dpi, bbox_inches="tight")
    return buf.getvalue()


def checkbox(text, on=False):
    c = QCheckBox(text)
    c.setChecked(on)
    return c


STEP_ICONS = {"done": ("mdi6.check-circle-outline", "ok"), "todo": ("mdi6.circle-outline", "muted"),
              "wait": ("mdi6.progress-question", "accent"), "warn": ("mdi6.alert-circle-outline", "warn"),
              "off": ("mdi6.minus-circle-outline", "muted")}


class StepRow(QFrame):
    def __init__(self, name, open_settings):
        super().__init__()
        self.name = name
        self.state = None
        self.action = None
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 7, 0, 7)
        row.setSpacing(10)
        self.status_icon = QLabel()
        self.status_icon.setFixedWidth(20)
        row.addWidget(self.status_icon, 0, Qt.AlignTop)
        title = label(name)
        title.setFixedWidth(64)
        row.addWidget(title, 0, Qt.AlignTop)
        self.description = label("", "Sub", wrap=True)
        row.addWidget(self.description, 1)
        self.status = label("", "Muted")
        row.addWidget(self.status, 0, Qt.AlignTop)
        if open_settings:
            self.setObjectName("StepLink")
            self.setCursor(Qt.PointingHandCursor)
            self.action = btn("", lambda: open_settings(name), "ghost")
            self.action.setCheckable(True)
            self.action.setAccessibleName(f"{name}设置")
            self.action.setFocusPolicy(Qt.StrongFocus)
            row.addWidget(self.action)
            for child in self.findChildren(QLabel):
                child.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.set_expanded(False)

    def set_expanded(self, expanded):
        self.action.setChecked(expanded)
        self.action.setIcon(icon("mdi6.chevron-down" if expanded else "mdi6.chevron-right"))
        self.action.setIconSize(QSize(16, 16))
        hint = f"{'收起' if expanded else '展开'}{self.name}设置"
        self.setToolTip(hint)
        self.action.setToolTip(hint)
        self.action.setAccessibleDescription(hint)

    def update_status(self, state, description, right):
        if self.state != state:
            icon_name, color = STEP_ICONS.get(state, STEP_ICONS["todo"])
            self.status_icon.setProperty("themeGlyph", [icon_name, color, "17"])
            self.status_icon.setPixmap(icon(icon_name, C[color]).pixmap(17, 17))
            self.description.setStyleSheet(f"color:{C['muted'] if state == 'off' else C['text2']};font-size:13px;")
            self.status.setStyleSheet(f"color:{C[color] if state in ('wait', 'warn') else C['muted']};font-size:12px;")
            self.state = state
        self.description.setText(description)
        self.status.setText(right)

    def mouseReleaseEvent(self, event):
        if self.action and event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.action.click()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class StepList(QFrame):
    """一列步骤：状态图标、说明、右侧状态文字（像任务清单一样逐项打勾）。"""

    section_requested = Signal(str)

    def __init__(self, title=None):
        super().__init__()
        self.setObjectName("Card")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(18, 16, 18, 16)
        self.lay.setSpacing(8)
        header = QFrame()
        header.setObjectName("FlowHeader")
        bar = QHBoxLayout(header)
        bar.setContentsMargins(16, 10, 16, 10)
        bar.addWidget(label(title, "H2"))
        bar.addStretch()
        self.status = label("", "Sub")
        bar.addWidget(self.status)
        self.lay.addWidget(header)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        self.lay.addLayout(self.rows)
        self.lay.addStretch()
        self.entries = {}
        self.expanded_name = None
        self._detail = None

    def clear_detail(self):
        panel = self._detail
        if self.expanded_name in self.entries:
            self.entries[self.expanded_name].set_expanded(False)
        self.expanded_name = None
        self._detail = None
        if panel is not None and self.rows.indexOf(panel) >= 0:
            self.rows.removeWidget(panel)
            # Hiding a focused editor can synchronously save its value and refresh the list.
            panel.hide()

    def set_detail(self, name, panel):
        """Place the shared editor immediately after its heading, as a sibling of the row."""
        entry = self.entries.get(name)
        if entry is None or entry.action is None:
            return False
        if self.expanded_name != name or self._detail is not panel:
            self.clear_detail()
            self.expanded_name = name
            self._detail = panel
            entry.set_expanded(True)
        position = self.rows.indexOf(entry) + 1
        if self.rows.indexOf(panel) != position:
            self.rows.insertWidget(position, panel)
        panel.show()
        return True

    def set(self, steps):
        """steps: [(状态, 名称, 说明, 右侧文字)]，状态取 done / todo / wait / warn / off。"""
        steps = tuple(steps)
        names = {name for _, name, _, _ in steps}
        if self.expanded_name is not None and self.expanded_name not in names:
            self.clear_detail()
        for removed in self.entries.keys() - names:
            row = self.entries.pop(removed)
            self.rows.removeWidget(row)
            row.hide()
            row.deleteLater()
        position = 0
        for state, name, desc, right in steps:
            if name not in self.entries:
                editable = name in {"通道", "坏段", "滤波", "坏导", "ICA"}
                self.entries[name] = StepRow(name, self.section_requested.emit if editable else None)
            entry = self.entries[name]
            if self.rows.indexOf(entry) != position:
                self.rows.insertWidget(position, entry)
            entry.update_status(state, desc, right)
            position += 1
            if name == self.expanded_name:
                if self.rows.indexOf(self._detail) != position:
                    self.rows.insertWidget(position, self._detail)
                position += 1


def side_list(width=200):
    """页面左侧的被试 / 记录列表。"""
    lst = QListWidget()
    lst.setObjectName("SubList")
    lst.setFixedWidth(width)
    return lst
