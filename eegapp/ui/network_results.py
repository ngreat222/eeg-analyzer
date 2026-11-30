"""在网络分析页切换交互三维图与可导出的平面图。"""
from PySide6.QtWidgets import QStackedWidget, QTabWidget, QVBoxLayout, QWidget

from .widgets import ResultView


class _NetworkTabs(QTabWidget):
    def __init__(self, result):
        super().__init__()
        from .network_3d import Network3DView

        self._result = result
        self.setAccessibleName("网络图谱视图")
        self.addTab(Network3DView(result, self), "交互三维图")
        self.flat_view = ResultView(QWidget())
        self.addTab(self.flat_view, "论文平面图与数据")
        self.currentChanged.connect(self._show_tab)

    def _show_tab(self, index):
        if self.widget(index) is self.flat_view and self.flat_view.widget() is self.flat_view.empty:
            self.flat_view.show_result(self._result)


class NetworkResultView(QWidget):
    def __init__(self, empty):
        super().__init__()
        self.empty = empty
        self._stack = QStackedWidget()
        self._stack.addWidget(empty)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)

    def widget(self):
        return self._stack.currentWidget()

    def show_result(self, result):
        self.reset()
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(_NetworkTabs(result), 1)
        self._stack.addWidget(panel)
        self._stack.setCurrentWidget(panel)

    def reset(self):
        current = self.widget()
        if current is not self.empty:
            self._stack.setCurrentWidget(self.empty)
            self._stack.removeWidget(current)
            current.deleteLater()
