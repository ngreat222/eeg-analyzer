"""Resolve an optional model per role from BIAP's existing connection profiles."""
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit

from ..core.agent_team import ROLES
from ..core.workbench import PROVIDERS


def _group(role):
    return "team_models/" + role


def connections(panel, default_connection):
    """Keep credentials in worker memory. Preferences store only provider and model names."""
    resolved = {}
    for role, label in ROLES.items():
        group = _group(role)
        provider = panel.prefs.value(group + "/provider", "")
        if provider and provider not in PROVIDERS:
            raise ValueError(f"请在「协作模型」中重新选择{label}的服务。")
        conn = default_connection if not provider or provider == default_connection[1] else panel.connection(provider)
        key, service, model, endpoint = conn
        override = panel.prefs.value(group + "/model", "").strip()
        if not (override or model):
            raise ValueError(f"请为{label}选择模型，在「模型连接」或「协作模型」中填写模型 ID。")
        if not key and service != "自定义兼容服务":
            raise ValueError(f"{label}使用的 {service} 尚未配置密钥，请先打开「模型连接」。")
        resolved[role] = (key, service, override or model, endpoint)
    return resolved


def configure(panel):
    dialog = QDialog(panel)
    dialog.setWindowTitle("协作模型")
    form = QFormLayout(dialog)
    note = QLabel("两位审阅者各自接收本轮的记录证据和引用图。协调智能体汇总两份意见。")
    note.setWordWrap(True)
    form.addRow(note)
    editors = {}
    for role, title in ROLES.items():
        group = _group(role)
        provider = QComboBox()
        provider.addItem("跟随当前助手", "")
        for name in PROVIDERS:
            provider.addItem(name, name)
        provider.setCurrentIndex(max(0, provider.findData(panel.prefs.value(group + "/provider", ""))))
        model = QLineEdit(panel.prefs.value(group + "/model", ""))
        model.setPlaceholderText("使用连接中设定的模型")
        model.setAccessibleName(title + "的模型 ID")
        provider.setAccessibleName(title + "的服务")
        row = QHBoxLayout()
        row.addWidget(provider)
        row.addWidget(model)
        form.addRow(title, row)
        editors[role] = (provider, model)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if not dialog.exec():
        return
    for role, (provider, model) in editors.items():
        group = _group(role)
        panel.prefs.setValue(group + "/provider", provider.currentData())
        panel.prefs.setValue(group + "/model", model.text().strip())
    panel.prefs.sync()
