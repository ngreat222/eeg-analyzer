"""Exercise the analysis sidebar with real records, Qt controls and EEG results."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QTabWidget, QToolBar

from eegapp import compat
from eegapp.core import project as pj
from eegapp.ui.main_window import MainWindow


class GuidedWorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        settings = QSettings(str(self.folder / "test.ini"), QSettings.IniFormat)
        self.window = MainWindow(settings=settings)
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.show()
        self.addCleanup(self.window.close)
        errors = patch("eegapp.ui.common.show_error")
        self.error_dialog = errors.start()
        self.addCleanup(errors.stop)
        self.app.processEvents()

    def click(self, widget):
        self.assertTrue(widget.isVisibleTo(self.window), widget.text())
        self.assertTrue(widget.isEnabled(), widget.toolTip())
        widget.click()
        self.app.processEvents()

    def wait_for_job(self):
        deadline = time.monotonic() + 90
        while self.window.runner.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.app.processEvents()
        self.assertFalse(self.window.runner.busy, "分析超时")
        self.error_dialog.assert_not_called()

    def test_network_sidebar_scope_settings_and_report(self):
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest

        project = pj.make_demo_project(str(self.folder / "networks"), n_subs=2, n_per_cond=4, sfreq=100)
        window = self.window
        window.set_project(project, quiet=True)
        window.open_analysis("ERP", subject=project.subjects[-1].name)
        self.click(window.area_buttons["network"])
        self.click(window.nav_btns["功能连接"])
        page = window.pages["功能连接"]
        self.assertIs(window.stack.currentWidget(), page)
        self.assertEqual(window.area, "network")
        self.assertEqual(page.scope.currentData(), project.subjects[-1].name)
        self.assertEqual(page.max_edges.value(), 60)
        self.assertTrue(page.run_btn.isEnabled())
        page.ch.setText("Fz")
        self.assertFalse(page.run_btn.isEnabled())
        page.ch.clear()
        page.max_edges.setValue(5)
        self.assertTrue(page.run_btn.isEnabled())
        self.click(page.run_btn)
        self.wait_for_job()
        self.assertTrue(page.export_result.isVisibleTo(window))
        self.assertTrue(window.reports[-1][1].figures)
        self.assertTrue(window.reports[-1][1].table)
        tabs = page.view.widget().findChild(QTabWidget)
        self.assertEqual(tabs.tabText(tabs.currentIndex()), "交互三维图")
        self.assertIs(tabs.flat_view.widget(), tabs.flat_view.empty)
        window.resize(1050, 700)
        self.app.processEvents()
        scene = tabs.currentWidget()
        self.assertGreater(scene.canvas.width(), 400)
        self.assertGreater(scene.canvas.height(), 200)
        scene.canvas.draw()
        bounds = scene.ax.bbox
        scale = scene.canvas.device_pixel_ratio
        center = QPoint(round((bounds.x0 + bounds.x1) / (2 * scale)),
                        round(scene.canvas.height() - (bounds.y0 + bounds.y1) / (2 * scale)))
        camera_before = (scene.ax.azim, scene.ax.elev, scene.ax.roll)
        moved = center + QPoint(45, 20)
        QTest.mousePress(scene.canvas, Qt.LeftButton, Qt.NoModifier, center)
        QTest.mouseMove(scene.canvas, moved)
        QTest.mouseRelease(scene.canvas, Qt.LeftButton, Qt.NoModifier, moved)
        self.app.processEvents()
        rotated_camera = (scene.ax.azim, scene.ax.elev, scene.ax.roll)
        self.assertNotEqual(rotated_camera, camera_before)
        initial_zoom = scene.zoom
        wheel = QWheelEvent(QPointF(center), QPointF(scene.canvas.mapToGlobal(center)),
                            QPoint(), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
        QApplication.sendEvent(scene.canvas, wheel)
        self.assertGreater(scene.zoom, initial_zoom)
        zoom_after_wheel = scene.zoom
        scene.condition.setCurrentIndex(1)
        self.assertEqual((scene.ax.azim, scene.ax.elev, scene.ax.roll), rotated_camera)
        self.assertEqual(scene.zoom, zoom_after_wheel)
        self.click(scene.top)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.folder)), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            self.click(page.export_result)
            self.wait_for_job()
        report = window.pages["报告"].refresh_last_export()
        self.assertTrue(report.is_file())
        self.assertTrue(list((report.parent / "数据").glob("*.npz")))
        self.assertIs(window.stack.currentWidget(), page)
        self.assertIs(tabs.currentWidget(), scene)
        self.assertEqual(scene.condition.currentIndex(), 1)
        self.assertEqual(scene.ax.elev, 90)
        tabs.setCurrentIndex(1)
        self.assertIsNot(tabs.flat_view.widget(), tabs.flat_view.empty)
        saved = pj.Project.load(project.folder)
        self.assertEqual(saved.assistant_data["analysis"]["功能连接"]["max_edges"], 5)
        window.goto("报告")
        window.open_analysis()
        self.assertIs(window.stack.currentWidget(), page)
        self.assertTrue(page.export_result.isVisibleTo(window))
        self.assertIs(page.view.widget().findChild(QTabWidget), tabs)
        self.assertEqual(tabs.currentIndex(), 1)
        page.max_edges.setValue(4)
        self.assertFalse(page.export_result.isVisibleTo(window))
        self.assertIs(page.view.widget(), page.view.empty)

    def test_sidebar_opens_each_method_for_one_participant(self):
        study = pj.make_demo_project(str(self.folder / "epoched"), n_subs=1, n_per_cond=16, sfreq=100)
        window = self.window
        window.set_project(study, quiet=True)
        self.app.processEvents()
        def top(widget):
            return widget.mapTo(window, QPoint()).y()

        self.click(window.area_buttons["analysis"])
        self.assertIs(window.stack.currentWidget(), window.pages["项目"])
        self.assertTrue(window.nav_btns["项目"].isVisibleTo(window))
        self.assertLess(top(window.area_buttons["analysis"]), top(window.nav_btns["ERP"]))
        self.assertLess(top(window.nav_btns["报告"]), top(window.area_buttons["ai"]))
        self.click(window.nav_btns["ERP"])
        self.assertIs(window.stack.currentWidget(), window.pages["ERP"])
        self.assertNotIn("研究问题", window.nav_btns)
        for key in ("ERP", "时频", "RSA", "报告"):
            self.assertTrue(window.nav_btns[key].isVisibleTo(window))
        algorithms = ("逐时间点解码", "跨时间泛化", "反向编码模型 IEM")
        for key in algorithms:
            self.assertTrue(window.nav_btns[key].isVisibleTo(window))
        for method in ("时频", "RSA"):
            with self.subTest(method=method):
                self.click(window.nav_btns[method])
                page = window.pages[method]
                self.assertIs(window.stack.currentWidget(), page)
                self.assertEqual(page.scope.currentData(), study.subjects[0].name)
                if method == "时频":
                    page.do_stat.setChecked(False)
                else:
                    page.label.setCurrentText("条件")
                    self.assertFalse(page.run_btn.isEnabled())
                    page.label.setCurrentText("朝向")
                    page.kind.setCurrentText("类别是否相同（0/1）")
                    self.assertFalse(page.run_btn.isEnabled())
                    self.click(page.prompt_button)
                    self.assertEqual(page.group_picker.currentText(), "模型与参数")
                    page.kind.setCurrentText("环形距离（如朝向、位置）")
                    page.show_settings(False)
                    page.step.setValue(20)
                self.click(page.run_btn)
                self.wait_for_job()
                self.assertEqual(window.reports[-1][1].kind, method)
                self.assertTrue(page.export_result.isVisibleTo(window))
        self.click(window.area_buttons["ai"])
        self.assertIs(window.stack.currentWidget(), window.pages["RSA"])
        self.click(window.nav_btns["CNN"])
        self.assertIs(window.stack.currentWidget(), window.pages["CNN"])
        self.assertTrue(window.nav_btns["CNN"].isVisibleTo(window))
        self.assertTrue(window.nav_btns[algorithms[0]].isVisibleTo(window))
        self.assertIsNone(window.assistant)
        self.assertIsInstance(window.assistant_button.parentWidget(), QToolBar)
        self.click(window.area_buttons["ai"])
        self.assertFalse(window.nav_btns["CNN"].isVisibleTo(window))
        self.assertIs(window.stack.currentWidget(), window.pages["CNN"])
        page = window.pages["解码"]
        for key in algorithms:
            with self.subTest(algorithm=key):
                self.click(window.nav_btns[key])
                self.assertEqual(page.method.currentText(), key)
                self.assertEqual(page.scope.currentData(), study.subjects[0].name)
                page.label.setCurrentText("朝向" if key == "反向编码模型 IEM" else "条件")
                page.navg.setValue(2)
                page.folds.setValue(2)
                page.reps.setValue(1)
                page.nperm.setValue(100)
                page.win.setValue(30)
                page.step.setValue(20)
                self.click(page.run_btn)
                self.wait_for_job()
                result = window.reports[-1][1]
                self.assertEqual((result.kind, result.params["方法"]), ("解码", key))
                self.assertTrue(page.export_result.isVisibleTo(window))
        self.click(window.assistant_button)
        self.assertTrue(window.assistant.isVisible() and window.work_area.isVisible())
        self.assertIs(window.stack.currentWidget(), page)
        self.click(window.assistant_button)
        self.assertFalse(window.assistant.isVisible())
        self.assertEqual(page.method.currentText(), algorithms[-1])
        self.click(window.area_buttons["prepare"])
        self.assertFalse(window.nav_btns["项目"].isVisibleTo(window))
        self.click(window.area_buttons["analysis"])
        self.assertFalse(window.nav_btns["ERP"].isVisibleTo(window))
        self.assertIs(window.stack.currentWidget(), page)
        self.assertEqual(page.method.currentText(), algorithms[-1])
        window.goto("事件")
        self.assertTrue(window.nav_btns["事件"].isVisibleTo(window))
        self.assertTrue(window.nav_btns["事件"].isChecked())

    def test_project_multiselect_preprocesses_only_selected_raw_records(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QAbstractButton, QWidget

        project = pj.make_demo_project(str(self.folder / "mixed"), n_subs=1, n_per_cond=4, sfreq=100)
        epoched = project.subjects[0]
        imported_epochs = Path(project.path(epoched.epochs_file))
        before_epochs = imported_epochs.read_bytes()
        sample = compat.resource_path("sample_data", "eeglab_data.set")
        raw = [pj.add_raw_files(project, [sample], subject="连续被试", condition=name)[0]
               for name in ("第一次", "第二次", "第三次")]
        project.pipeline.ica = False
        project.pipeline.resample = 100
        project.save()
        window = self.window
        window.set_project(project, quiet=True)
        project_page = window.pages["项目"]
        batch = window.pages["批量预处理"]
        self.click(window.nav_btns["批量预处理"])
        batch.select_records([raw[1].id])
        self.click(window.nav_btns["项目"])

        # Select the epochs-only row and two nonadjacent continuous recordings
        # with the same Ctrl+clicks used in the desktop project table.
        table = project_page.table
        for i, row in enumerate([0, 1, 3]):
            item = table.item(row, 0)
            table.scrollToItem(item)
            QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.ControlModifier if i else Qt.NoModifier,
                             table.visualItemRect(item).center())
        self.assertEqual(project_page.next_step.text(), "批量预处理（2 条）")
        self.click(project_page.next_step)
        self.assertIs(window.stack.currentWidget(), batch)
        selected = [raw[0].id, raw[2].id]
        self.assertEqual(batch.selected_ids(), selected)
        self.assertEqual(batch.input_table.rowCount(), 3)

        toolbar = window.assistant_button.parentWidget()
        self.assertIsInstance(toolbar, QToolBar)
        self.assertGreater(window.assistant_button.geometry().center().x(), toolbar.width() / 2)
        rail = window.findChild(QWidget, "Rail")
        self.assertIsNotNone(rail)
        self.assertFalse(any(b.text() == "AI 助手" for b in rail.findChildren(QAbstractButton)))
        self.click(window.assistant_button)
        self.assertTrue(window.assistant.isVisible())
        self.assertIs(window.stack.currentWidget(), batch)
        self.click(window.assistant_button)

        self.click(batch.run_button)
        self.wait_for_job()
        saved = pj.Project.load(project.folder)
        self.assertEqual([(j["record"], j["status"]) for j in batch.jobs], [(rid, "完成") for rid in selected])
        for rid in selected:
            rec = saved.get_rec(rid)[1]
            self.assertEqual(rec.status, pj.REC_DONE)
            self.assertTrue(Path(saved.path(rec.clean_file)).is_file())
        self.assertEqual(saved.get_rec(raw[1].id)[1].clean_file, "")
        self.assertEqual(saved.get_rec(raw[1].id)[1].status, pj.REC_RAW)
        self.assertEqual(saved.get(epoched.name).epochs_file, epoched.epochs_file)
        self.assertEqual(imported_epochs.read_bytes(), before_epochs)

    def test_prepare_one_record_analyze_export_and_change_scope(self):
        window = self.window
        erp = window.pages["ERP"]
        self.click(window.area_buttons["analysis"])
        self.click(window.nav_btns["ERP"])
        self.assertIs(window.stack.currentWidget(), erp)
        self.assertFalse(erp.run_btn.isEnabled())
        self.click(erp.prompt_button)
        self.assertIs(window.stack.currentWidget(), window.pages["项目"])

        # A participant with imported epochs and two sibling raw records make it
        # possible to catch accidental fallbacks to the first available scope.
        project = pj.make_demo_project(str(self.folder / "study"), n_subs=1, n_per_cond=4)
        imported = project.done_subjects()[0].name
        sample = compat.resource_path("sample_data", "eeglab_data.set")
        target, = pj.add_raw_files(project, [sample], subject="多记录被试", condition="图像")
        sibling, = pj.add_raw_files(project, [sample], subject="多记录被试", condition="文本")
        owner, _ = project.get_rec(target.id)
        owner.locs = compat.resource_path("sample_data", "eeglab_chan32.locs")
        owner.rename_from_locs = True
        project.pipeline.resample = 100
        project.pipeline.reject_uv = 0
        project.save()
        window.set_project(project, quiet=True)
        window.goto("预处理", target.id)
        pre = window.pages["预处理"]
        self.click(window.nav_btns["ERP"])
        self.assertEqual(erp.scope.currentIndex(), -1)
        self.assertFalse(erp.run_btn.isEnabled())
        self.click(window.nav_btns["时频"])
        tfr = window.pages["时频"]
        self.assertEqual(tfr.scope.currentIndex(), -1)
        self.assertFalse(tfr.run_btn.isEnabled())
        self.click(tfr.prompt_button)
        events = window.pages["事件"]
        self.assertEqual(events.recs.currentData(), target.id)
        self.click(window.nav_btns["预处理"])
        pre.step_picker.setCurrentText("重采样")
        self.click(pre.run_step_btn)
        self.wait_for_job()
        self.assertEqual([r["step"] for r in target.step_history], ["重采样"])
        self.click(pre.to_events)
        self.assertEqual(events.recs.currentData(), target.id)
        self.assertEqual(events.epoch_input.currentData(), "current")
        self.click(events.epoch_button)
        self.wait_for_job()
        self.assertTrue(target.record_epochs_file)
        self.assertFalse(sibling.record_epochs_file)
        self.assertFalse(owner.epochs_file)
        self.click(events.analysis_button)
        self.assertIs(window.stack.currentWidget(), tfr)
        self.assertEqual(tfr.selected_record_id(), target.id)
        self.click(window.nav_btns["ERP"])
        self.assertEqual(erp.selected_record_id(), target.id)
        self.assertTrue(erp.conds.checked())
        erp.test.setCurrentText("不做检验")
        self.click(erp.run_btn)
        self.wait_for_job()
        self.assertEqual(window.reports[-1][1].params["记录"], target.id)
        self.assertIsNot(erp.view.widget(), erp.view.empty)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.folder)), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            self.click(erp.export_result)
            self.wait_for_job()
        report = window.pages["报告"].refresh_last_export().read_text(encoding="utf-8")
        self.assertIn("1 项分析", report)
        self.assertIn(target.id, report)
        self.assertNotIn(sibling.id, report)
        self.assertIs(window.stack.currentWidget(), erp)

        self.click(window.nav_btns["时频"])
        self.assertEqual(tfr.selected_record_id(), target.id)
        tfr.scope.setCurrentIndex(tfr.scope.findData(imported))
        self.click(window.nav_btns["ERP"])
        self.assertEqual(erp.scope.currentData(), imported)
        self.assertIsNone(erp.selected_record_id())
        self.assertIs(erp.view.widget(), erp.view.empty)
        self.assertFalse(erp.export_result.isVisibleTo(window))
        self.assertTrue(erp.select_record_scope(target.id))
        self.assertTrue(erp.export_result.isVisibleTo(window))

        other = pj.Project(str(self.folder / "another"))
        window.set_project(other, quiet=True)
        window.goto("ERP")
        self.assertIs(erp.view.widget(), erp.view.empty)
        self.assertFalse(erp.export_result.isVisibleTo(window))
        window.goto("报告")
        self.assertFalse(window.pages["报告"].export_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
