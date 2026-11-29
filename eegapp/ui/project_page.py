"""项目页：新建/打开项目，导入各种格式的数据，查看被试列表。"""
import os

from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHeaderView, QInputDialog, QListWidget, QMenu, QFrame, QHBoxLayout, QMessageBox, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ..compat import resource_path
from ..core import arrays, events as ev, project as pj
from ..core.reading import RAW_FILE_FILTER
from ..core.single import parse_names
from ..theme import C
from .base import BasePage
from .common import combo, fspin, ispin, line, log
from .files_widget import ConditionDialog, FileList
from .widgets import EmptyState, btn, checkbox, hbox, label


class RecordTable(QTableWidget):
    def __init__(self, page):
        super().__init__(0, 7)
        self.page=page
        self.setDragEnabled(True)

    def startDrag(self, actions):
        from PySide6.QtCore import QMimeData
        from PySide6.QtGui import QDrag
        from .assistant_panel import MIME
        import json
        row=self.currentRow()
        if row < 0 or row >= len(self.page._rows): return
        subject, rec=self.page._rows[row]
        if self.currentColumn()==3 and rec: kind,name="events",rec.id
        elif self.currentColumn()==5 and subject.epochs_file: kind,name="epochs",subject.name
        elif rec: kind,name="record",rec.id
        elif subject.epochs_file: kind,name="epochs",subject.name
        else: return
        mime=QMimeData()
        mime.setData(MIME,json.dumps(("project",self.page.project.folder,kind,name)).encode())
        drag=QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)


def analysis_target(project, subject, record):
    """Only offer an analysis scope that points to saved epochs on disk."""
    if record and record.record_epochs_file and os.path.isfile(project.path(record.record_epochs_file)):
        return {"subject": subject.name, "record_id": record.id}
    if subject.epochs_file and os.path.isfile(project.path(subject.epochs_file)):
        return {"subject": subject.name}
    return None


class ProjectPage(BasePage):
    title = "项目与数据"
    subtitle = "管理被试、记录与分析进度"

    def __init__(self, ctx):
        super().__init__(ctx, with_side=False)
        self._rows = []
        self._table_project = None
        self.stack = QStackedWidget()
        self.body.addWidget(self.stack, 1)
        self.empty = EmptyState("mdi6.folder-open-outline", "打开工作项目",
            "可从连续脑电记录开始，也可以直接导入已经分段的数据。",
            [btn("新建项目", ctx.new_project, "primary", "mdi6.plus"),
             btn("打开项目", ctx.open_project, None, "mdi6.folder-open-outline"),
             btn("体验示例", ctx.demo_project, "ghost", "mdi6.flask-outline")])
        self.stack.addWidget(self.empty)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.import_button = btn("导入数据", None, None, "mdi6.plus")
        self.import_menu = QMenu(self.import_button)
        for title, fn in (("连续脑电文件…", self.add_raw), ("按被试导入文件夹…", self.add_folder),
                          ("已分段的数据…", self.add_epochs), ("数据数组和实验标签…", self.add_arrays),
                          ("导入示例记录", self.add_sample)):
            self.import_menu.addAction(title, fn)
        self.import_button.setMenu(self.import_menu)
        manage = btn("记录操作", None, None, "mdi6.dots-horizontal")
        actions = QMenu(manage)
        self.prep_selected = actions.addAction("检查这条记录", lambda: self._open_selected("预处理"))
        self.events_selected = actions.addAction("这条记录的事件与分段", lambda: self._open_selected("事件"))
        actions.addSeparator()
        actions.addAction("修改被试或条件…", self.edit_rows)
        actions.addAction("移除所选记录…", self.remove)
        manage.setMenu(actions)
        lay.addLayout(hbox(label("被试与记录", "H2"), "stretch", self.import_button, manage,
                           btn("保存项目", ctx.save_project, "ghost", "mdi6.content-save-outline")))
        self.table = RecordTable(self)
        self.table.setToolTip("可拖入 AI 助手。拖事件列引用事件表；拖文件列引用记录摘要。")
        self.table.setHorizontalHeaderLabels(["被试", "条件", "预处理", "事件", "坏导", "分段", "文件 / 备注"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.cellDoubleClicked.connect(self._open_subject)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        lay.addWidget(self.table, 1)
        detail = QFrame()
        detail.setObjectName("Card")
        detail_row = QHBoxLayout(detail)
        detail_row.setContentsMargins(12, 9, 12, 9)
        names = QVBoxLayout()
        names.setSpacing(2)
        self.selected_title = label("", "H2", wrap=True)
        self.selection_hint = label("", "Sub", wrap=True)
        names.addWidget(self.selected_title)
        names.addWidget(self.selection_hint)
        detail_row.addLayout(names, 1)
        self.next_step = btn("打开分析", self.continue_project, "primary")
        detail_row.addWidget(self.next_step)
        lay.addWidget(detail)
        self.stack.addWidget(w)

    def continue_project(self):
        if not self._rows:
            self.import_button.showMenu()
            return
        self._open_selected(self.next_page)

    def _open_selected(self, page):
        selection = self._selected()
        if page == "批量预处理":
            records = [rec.id for _, rec in selection if rec]
            if records and self.ctx.goto(page):
                self.ctx.pages[page].select_records(records)
            return
        if len(selection) != 1:
            return
        subject, record = selection[0]
        if page == "分析":
            scope = analysis_target(self.project, subject, record)
            if scope:
                self.ctx.open_analysis(**scope)
        elif record is not None:
            self.ctx.goto(page, subject=record.id)

    def _selection_changed(self):
        selected = self._selected()
        self.next_step.setEnabled(len(selected) == 1 or not self._rows)
        self.prep_selected.setVisible(False)
        self.events_selected.setVisible(False)
        self.next_page = None
        if len(selected) > 1:
            continuous = sum(rec is not None for _, rec in selected)
            self.selected_title.setText(f"已选 {len(selected)} 行")
            self.next_step.setEnabled(continuous > 0)
            if continuous:
                self.next_page = "批量预处理"
                self.selection_hint.setText(f"其中 {continuous} 条连续记录可一起预处理，开始前可核对名单与设置。")
                self.next_step.setText(f"批量预处理（{continuous} 条）")
            else:
                self.selection_hint.setText("这些行都是已分段的数据，可以在「数据分析区 → 批量分析」中选用。")
                self.next_step.setText("已分段")
            return
        if len(selected) != 1:
            self.selected_title.setText("尚未导入数据" if not self._rows else "请选择一条记录")
            self.selection_hint.setText("可导入连续脑电，也可直接导入已有的分段。" if not self._rows else
                                        "单击表格中的一行，查看这条数据可以做什么。")
            self.next_step.setText("导入数据" if not self._rows else "选择一条记录继续")
            return
        subject, record = selected[0]
        scope = analysis_target(self.project, subject, record)
        self.selected_title.setText(record.id if record else subject.name)
        if scope:
            self.next_page, action = "分析", "打开分析"
            self.selection_hint.setText("使用这条记录自己的分段。" if "record_id" in scope else
                                        f"使用被试「{subject.name}」的分段数据。")
        elif record and pj.has_continuous_result(self.project, record):
            self.next_page, action = "事件", "查看事件与分段"
            self.selection_hint.setText("已保存处理结果，可以按刺激出现的时间或固定长度切分。")
        elif record:
            self.next_page, action = "预处理", "检查这条记录"
            self.selection_hint.setText("可查看波形、选择通道、标记坏段，也可直接分段。")
        else:
            self.next_step.setEnabled(False)
            action = "需要重新导入数据"
            self.selection_hint.setText("找不到这名被试的分段文件，请重新导入。")
        self.next_step.setText(action)
        self.prep_selected.setVisible(record is not None and self.next_page != "预处理")
        self.events_selected.setVisible(record is not None and self.next_page != "事件")


    def on_show(self):
        super().on_show()
        p = self.project
        if p is None:
            self.stack.setCurrentIndex(0)
            self.heading.setText(self.title)
            self.heading.setToolTip("")
            self.sub.hide()
            self._table_project = None
            return
        self.stack.setCurrentIndex(1)
        self.heading.setText(p.name)
        self.heading.setToolTip(p.folder)
        records = p.recordings()
        subject_epochs = sum(bool(analysis_target(p, subject, None)) for subject in p.subjects)
        single_epochs = sum(bool(rec.record_epochs_file and os.path.isfile(p.path(rec.record_epochs_file)))
                            for _, rec in records)
        caption = f"{len(p.subjects)} 名被试 · {len(records)} 条连续记录"
        if subject_epochs:
            caption += f" · {subject_epochs} 份被试分段"
        if single_epochs:
            caption += f" · {single_epochs} 条记录有独立分段"
        self.sub.setText(caption)
        self.sub.show()
        rows = []          # (被试, 记录或 None)
        for s in p.subjects:
            rows += [(s, r) for r in s.recordings] or [(s, None)]
        carried = {(s.name, r.id if r else None) for s, r in self._selected()} if p is self._table_project else set()
        self._table_project = p
        blocker = QSignalBlocker(self.table)
        self.table.clearSelection()
        self.table.setRowCount(len(rows))
        self._rows = rows
        for i, (s, r) in enumerate(rows):
            scope = analysis_target(p, s, r)
            seg = (" / ".join(f"{k} {v}" for k, v in s.n_trials.items()) or "被试分段") if scope else "—"
            if r is None:
                vals = [s.name, "—", "导入的分段数据", "—", "—", seg, s.note]
                state = None
            else:
                if scope and "record_id" in scope:
                    seg = "可单独分析"
                elif scope and len(s.recordings) > 1:
                    seg = "被试合并分段"
                epath = p.events_path(r)
                n_ev = len(ev.load(epath)) if os.path.exists(epath) else None
                vals = [s.name, r.condition or "—", r.status, "—" if n_ev is None else str(n_ev),
                        ", ".join(r.bads) or "—", seg, r.source]
                state = pj.has_continuous_result(p, r)
            for j, v in enumerate(vals):
                it = QTableWidgetItem(os.path.basename(v) if j == 6 and r else v)
                it.setToolTip(v)
                if j == 2 and state is not None:
                    it.setForeground(QColor(C["ok"] if state else C["warn"]))
                if j == 5 and scope:
                    it.setForeground(QColor(C["ok"]))
                self.table.setItem(i, j, it)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        selection = self.table.selectionModel()
        previous = [i for i, (s, r) in enumerate(rows) if (s.name, r.id if r else None) in carried]
        for i in previous or ([0] if rows else []):
            index = self.table.model().index(i, 0)
            selection.setCurrentIndex(index, QItemSelectionModel.NoUpdate)
            selection.select(index, QItemSelectionModel.Select | QItemSelectionModel.Rows)
        blocker.unblock()
        self._selection_changed()

    # ------------------------------------------------------------ 导入
    def _ensure(self):
        return self.ctx.ensure_project()

    def _imported(self, added, message):
        self.ctx.project_changed(message)
        if added:
            for i, (subject, record) in enumerate(self._rows):
                if added[0] is subject or added[0] is record:
                    self.table.selectRow(i)
                    break

    def add_raw(self):
        ps, _ = QFileDialog.getOpenFileNames(self, "选择原始脑电文件（可多选）", os.path.expanduser("~/Desktop"),
                                             RAW_FILE_FILTER)
        if ps and self._ensure():
            added = pj.add_raw_files(self.project, ps)
            self._imported(added, f"已添加 {len(added)} 条记录，可以单步处理或直接分段")

    def add_epochs(self):
        ps, _ = QFileDialog.getOpenFileNames(self, "选择分段数据", os.path.expanduser("~/Desktop"),
                                             "MNE 分段数据 (*-epo.fif *_epo.fif *.fif);;所有文件 (*)")
        if ps and self._ensure():
            p = self.project
            self.run("导入分段数据", lambda: pj.add_epochs_files(p, ps, log=log),
                     lambda a: self._imported(a, f"导入 {len(a)} 个被试"))

    def add_arrays(self):
        if not self._ensure():
            return
        d = ArrayImportDialog(self)
        if d.exec():
            p = self.project
            fn = d.job(p)
            self.run("导入数组数据", fn, lambda a: self._imported(a, f"导入 {len(a)} 个被试"))

    def add_sample(self):
        if not self._ensure():
            return
        r = pj.add_raw_files(self.project, [resource_path("sample_data", "eeglab_data.set")])[0]
        s = self.project.get_rec(r.id)[0]
        s.locs = resource_path("sample_data", "eeglab_chan32.locs")
        s.rename_from_locs = True
        s.note = r.note = "EEGLAB 连续脑电示例"
        self._imported([r], "已添加示例记录。这份数据的工频为 60 Hz。")

    def add_folder(self):
        root = QFileDialog.getExistingDirectory(self, "选择数据文件夹（里面按 被试/条件/文件 存放）",
                                                os.path.expanduser("~/Desktop"))
        if not root:
            return
        rows = pj.scan_folder(root)
        if not rows:
            QMessageBox.information(self, "没有找到", "这个文件夹里没有找到脑电数据文件。")
            return
        d = FolderImportDialog(self, root, rows)
        if d.exec() and self._ensure():
            rows = d.rows()
            added = pj.add_scanned(self.project, rows)
            subs = {r["subject"] for r in rows if r["use"]}
            self._imported(added, f"导入 {len(subs)} 个被试、{len(added)} 条记录，可选择记录开始检查或分段")

    def _selected(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self._rows[r] for r in rows if r < len(self._rows)]

    def edit_rows(self):
        sel = [(s, r) for s, r in self._selected() if r is not None]
        if not sel:
            QMessageBox.information(self, "改被试 / 条件", "先在表里选中要改的记录（可多选）。")
            return
        d = QDialog(self)
        d.setWindowTitle("改被试 / 条件")
        f = QFormLayout(d)
        f.addRow(label(f"选中了 {len(sel)} 条记录。留空的项不改。把几条记录的被试改成同一个名字，就合并到同一个被试下。",
                       "Sub", wrap=True))
        subj = line(sel[0][0].name if len(sel) == 1 else "", "被试名")
        cond = line(sel[0][1].condition if len(sel) == 1 else "", "条件，例如 文本")
        f.addRow("被试", subj)
        f.addRow("条件", cond)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if not d.exec():
            return
        p = self.project
        new_s, new_c = subj.text().strip(), cond.text().strip()
        target_name = pj._safe(new_s) if new_s else ""
        if new_s and not target_name:
            QMessageBox.warning(self, "被试名", "请填写可用于文件名的被试名。")
            return
        changed = set()
        for s, r in sel:
            if new_c and new_c != r.condition:
                r.condition = new_c
                changed.add(s.name)
            if target_name and target_name != s.name:
                s.recordings.remove(r)
                t = p.find(target_name)
                if t is None:
                    t = pj.Subject(name=target_name)
                    p.subjects.append(t)
                t.recordings.append(r)
                changed.update((s.name, t.name))
        if not changed:
            return
        for name in changed:
            subject = p.get(name)
            subject.epochs_file, subject.status, subject.n_trials = "", pj.STATUS_RAW, {}
            p._cache.pop(name, None)
        p.subjects = [s for s in p.subjects if s.recordings or s.epochs_file]
        self.ctx.project_changed(f"已修改 {len(sel)} 条记录，需要重新分段")

    def remove(self):
        sel = self._selected()
        if not sel:
            return
        names = [r.id if r is not None else s.name for s, r in sel]
        if QMessageBox.question(self, "移除", f"从项目里移除 {', '.join(names)}？\n（不会删除原始文件）") \
                != QMessageBox.Yes:
            return
        for s, r in sel:
            if r is None:
                self.project.remove(s.name)
            else:
                self.project.remove_rec(r.id)
        self.ctx.project_changed(f"已移除 {len(names)} 项")

    def _open_subject(self, row, col):
        if 0 <= row < len(self._rows):
            self.table.selectRow(row)
            record = self._rows[row][1]
            if record and col in (2, 3):
                self._open_selected("预处理" if col == 2 else "事件")
            else:
                self.continue_project()


class LabelSetDialog(QDialog):
    def __init__(self, parent, n_files):
        super().__init__(parent)
        self.setWindowTitle("添加一组标签")
        self.resize(600, 420)
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.name = line("", "例：朝向")
        self.col = ispin(2, 1, 100)
        f.addRow("标签名称", self.name)
        f.addRow("用第几列", self.col)
        lay.addLayout(f)
        lay.addWidget(label(f"每名被试选一个标签文件，顺序与 {n_files} 份数据文件一致。列号从 1 开始。", "Sub", wrap=True))
        self.files = FileList(arrays.LABEL_FILE_FILTER, "选择标签文件")
        lay.addWidget(self.files)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def value(self):
        return self.name.text().strip() or "标签", self.files.files(), self.col.value() - 1


class ArrayImportDialog(QDialog):
    """导入手册格式的数组数据，转成项目里的分段数据。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("导入数组数据")
        self.resize(760, 640)
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs)

        a = QWidget()
        al = QVBoxLayout(a)
        al.addWidget(label("例如比较首次阅读和重复阅读：为两个条件分别添加文件，每名被试在每个条件下各一份。"
                           "不同条件的文件顺序要一致。", "Sub", wrap=True))
        self.conds = QListWidget()
        self._conds = []
        al.addWidget(self.conds)
        al.addLayout(hbox(btn("添加条件…", self._add_cond, "accent", "mdi6.plus"),
                          btn("删除", self._del_cond, "ghost"), "stretch"))
        self.tabs.addTab(a, "条件分文件")

        b = QWidget()
        bl = QVBoxLayout(b)
        bl.addWidget(label("每名被试添加一份数据，再为每个试次提供实验标签，例如阅读材料或刺激类型。"
                           "第一组标签同时用作条件。", "Sub", wrap=True))
        self.files = FileList(arrays.GROUP_FILE_FILTER, "选择每个被试的数据文件", on_change=self._keys)
        bl.addWidget(self.files)
        f = QFormLayout()
        self.key = combo([])
        self.key.setEditable(True)
        f.addRow("变量名", self.key)
        bl.addLayout(f)
        self.labels = QListWidget()
        self.labels.setMaximumHeight(90)
        self._labels = []
        bl.addWidget(self.labels)
        bl.addLayout(hbox(btn("添加标签…", self._add_label, "accent", "mdi6.tag-plus-outline"), "stretch"))
        self.tabs.addTab(b, "被试文件 + 标签")

        c = QFormLayout()
        self.dim = combo(list(arrays.DIM_ORDERS))
        self.sfreq = fspin(250, 1, 100000, 50, 2, " Hz")
        self.tmin = fspin(-0.5, -60, 60, 0.1, 4, " s")
        self.crop = checkbox("只保留一段时间")
        self.c0, self.c1 = fspin(-0.5, -60, 60, 0.1, 3, " s"), fspin(1.5, -60, 60, 0.1, 3, " s")
        self.chn = line("", "可不填；填标准名（Fp1, Fz…）可画地形图")
        c.addRow("维度顺序", self.dim)
        c.addRow("采样率", self.sfreq)
        c.addRow("分段起点", self.tmin)
        c.addRow(self.crop)
        w = QWidget()
        w.setLayout(hbox(self.c0, label("到", "Muted"), self.c1))
        c.addRow("时间段", w)
        c.addRow("通道名", self.chn)
        lay.addLayout(c)
        lay.addWidget(label("请按数据导出时的实际设置填写。分段起点以事件发生为 0 秒，负值表示事件之前。", "Muted", wrap=True))
        self.tabs.currentChanged.connect(self._tab)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._tab(0)

    def _tab(self, i):
        if i == 0:
            self.dim.setCurrentIndex(0)
            self.tmin.setValue(-0.5)
            self.crop.setChecked(False)
        else:
            self.dim.setCurrentIndex(1)
            self.tmin.setValue(-1.5)
            self.crop.setChecked(True)

    def _add_cond(self):
        d = ConditionDialog(self, files=self._conds[-1][1] if self._conds else None)
        if d.exec():
            self._conds.append(d.value())
            n, fs, k = d.value()
            self.conds.addItem(f"{n}　←　{len(fs)} 个文件" + (f"　[{k}]" if k else ""))

    def _del_cond(self):
        r = self.conds.currentRow()
        if r >= 0:
            del self._conds[r]
            self.conds.takeItem(r)

    def _keys(self):
        fs = self.files.files()
        self.key.clear()
        if fs:
            try:
                self.key.addItems(arrays.list_keys(fs[0]))
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "读取文件", str(e))

    def _add_label(self):
        d = LabelSetDialog(self, len(self.files.files()))
        if d.exec():
            v = d.value()
            self._labels.append(v)
            self.labels.addItem(f"{v[0]}　←　{len(v[1])} 个文件，第 {v[2] + 1} 列")

    def _ok(self):
        if self.tabs.currentIndex() == 0 and not self._conds:
            QMessageBox.information(self, "条件", "请添加至少一个条件。")
            return
        if self.tabs.currentIndex() == 1 and (not self.files.files() or not self._labels):
            QMessageBox.information(self, "数据", "请添加数据文件和至少一组标签。")
            return
        self.accept()

    def job(self, project):
        dim = arrays.DIM_ORDERS[self.dim.currentText()]
        sf, t0 = self.sfreq.value(), self.tmin.value()
        chn = parse_names(self.chn.text()) or None
        if self.tabs.currentIndex() == 0:
            conds = list(self._conds)
            return lambda: pj.import_arrays_by_condition(project, conds, dim, sf, t0, chn, log=log)
        files, key = self.files.files(), self.key.currentText().strip()
        key = "" if key == "(整个数组)" else key
        labels = list(self._labels)
        crop = (self.c0.value(), self.c1.value()) if self.crop.isChecked() else None
        return lambda: pj.import_arrays_with_labels(project, files, key, dim, labels, sf, t0, crop, chn, log=log)


class FolderImportDialog(QDialog):
    """扫描到的文件：确认被试、条件，勾选要导入的。表格里的被试和条件可以直接改。"""

    def __init__(self, parent, root, rows):
        super().__init__(parent)
        self.setWindowTitle("导入文件夹")
        self.resize(900, 640)
        lay = QVBoxLayout(self)
        n_sub = len({r["subject"] for r in rows if r["use"]})
        skipped = sum(not r["use"] for r in rows)
        lay.addWidget(label(f"在 {root} 里找到 {len(rows)} 个脑电文件，按目录猜出 {n_sub} 个被试。"
                            "第一层文件夹当作被试，第二层（“脑电”“EEG”这类名字除外）当作条件。"
                            + (f"有 {skipped} 个看起来是附属文件（如 X.md.edf），默认不导入。" if skipped else "")
                            + "被试和条件可以双击修改。", "Sub", wrap=True))
        self.table = QTableWidget(len(rows), 4)
        self.table.setHorizontalHeaderLabels(["导入", "被试", "条件", "文件"])
        self.table.verticalHeader().setVisible(False)
        for i, r in enumerate(rows):
            c = QTableWidgetItem("")
            c.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            c.setCheckState(Qt.Checked if r["use"] else Qt.Unchecked)
            self.table.setItem(i, 0, c)
            self.table.setItem(i, 1, QTableWidgetItem(r["subject"]))
            self.table.setItem(i, 2, QTableWidgetItem(r["condition"]))
            f = QTableWidgetItem(os.path.relpath(r["path"], root))
            f.setFlags(f.flags() & ~Qt.ItemIsEditable)
            f.setToolTip(r["path"])
            self.table.setItem(i, 3, f)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        self._paths = [r["path"] for r in rows]
        self.excl = line("", "文件名包含这些文字的不导入，用逗号分开，例如 .md., test")
        lay.addLayout(hbox(label("排除", "Sub"), self.excl, btn("应用", self._exclude, "ghost")))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("导入")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _exclude(self):
        keys = parse_names(self.excl.text())
        for i, p in enumerate(self._paths):
            if any(k in os.path.basename(p) for k in keys):
                self.table.item(i, 0).setCheckState(Qt.Unchecked)

    def rows(self):
        out = []
        for i, p in enumerate(self._paths):
            out.append(dict(path=p, subject=self.table.item(i, 1).text().strip(),
                            condition=self.table.item(i, 2).text().strip(),
                            use=self.table.item(i, 0).checkState() == Qt.Checked))
        return out


def ask_project_name(parent, default):
    name, ok = QInputDialog.getText(parent, "新建项目", "项目名称：", text=default)
    return name.strip() if ok and name.strip() else None
