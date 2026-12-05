"""Provider 配置对话框：连接测试成功/失败/取消、保存、UI 不冻结。"""
from PySide6.QtCore import Qt, QTimer

from nexus_ai.ui.dialogs.provider_config import ProviderConfigDialog


def _make_dialog(qtbot, window):
    dialog = ProviderConfigDialog(window.provider_vm)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def test_dialog_prefills_first_provider(window, qtbot):
    dialog = _make_dialog(qtbot, window)
    assert dialog._list.count() >= 1
    assert dialog._name_edit.text() == "演示 Provider"
    assert dialog._url_edit.text().startswith("https://")


def test_connection_success_fills_models(window, qtbot):
    dialog = _make_dialog(qtbot, window)
    qtbot.mouseClick(dialog._test_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: "连接成功" in dialog._test_status.text(), timeout=6000
    )
    assert dialog._model_combo.count() == 3
    assert "延迟" in dialog._test_detail.text()


def test_connection_failure_shows_error_state(window, qtbot):
    dialog = _make_dialog(qtbot, window)
    dialog._url_edit.setText("https://invalid.example.com/v1")
    qtbot.mouseClick(dialog._test_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: "✗" in dialog._test_status.text(), timeout=6000
    )
    assert dialog._test_btn.isEnabled()  # 失败后按钮恢复可用


def test_cancel_test(window, qtbot, services):
    services.providers.latency_ms = 2000  # 慢测试
    dialog = _make_dialog(qtbot, window)
    qtbot.mouseClick(dialog._test_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog._cancel_test_btn.isVisible(), timeout=3000)
    qtbot.mouseClick(dialog._cancel_test_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: "已取消" in dialog._test_status.text(), timeout=4000
    )
    assert dialog._test_btn.isEnabled()


def test_save_provider(window, qtbot, services):
    dialog = _make_dialog(qtbot, window)
    dialog._name_edit.setText("本地 Ollama")
    qtbot.mouseClick(dialog._save_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: any(
            p.name == "本地 Ollama"
            for p in window.provider_vm.list_providers()
        ),
        timeout=8000,
    )
    assert dialog._save_btn.isEnabled()


def test_ui_responsive_during_slow_test(window, qtbot, services):
    """Provider 后台测试期间，事件循环持续运转（UI 不冻结）。"""
    services.providers.latency_ms = 1500
    dialog = _make_dialog(qtbot, window)
    qtbot.mouseClick(dialog._test_btn, Qt.MouseButton.LeftButton)
    assert dialog._test_btn.text() == "测试中…"

    ticks = {"n": 0}
    timer = QTimer(dialog)
    timer.setInterval(50)
    timer.timeout.connect(lambda: ticks.__setitem__("n", ticks["n"] + 1))
    timer.start()

    qtbot.wait(600)  # 让事件循环跑一会儿（测试仍在后台进行）
    assert ticks["n"] >= 8, "GUI 事件循环被阻塞，UI 冻结！"

    qtbot.waitUntil(
        lambda: dialog._test_btn.text() == "测试连接", timeout=6000
    )
    assert ticks["n"] > 8  # 全程保持响应


# ---------------------------------------------------------------------------
# 扫描模型：填完接口地址 → 拉真实模型列表 → 选择
# ---------------------------------------------------------------------------

def test_scan_models_fills_combo(window, qtbot):
    dialog = _make_dialog(qtbot, window)
    dialog._model_combo.clear()
    dialog._url_edit.setText("https://api.demo-ai.local/v1")
    qtbot.mouseClick(dialog._scan_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog._model_combo.count() == 3, timeout=6000)
    assert "发现 3 个模型" in dialog._test_status.text()
    assert dialog._scan_btn.isEnabled()
    assert dialog._model_combo.currentText()  # 已自动选中第一个


def test_scan_keeps_existing_selection(window, qtbot):
    dialog = _make_dialog(qtbot, window)
    dialog._model_combo.clear()
    dialog._model_combo.addItems(["demo-lite-3b"])
    dialog._model_combo.setCurrentText("demo-lite-3b")
    qtbot.mouseClick(dialog._scan_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog._model_combo.count() == 3, timeout=6000)
    assert dialog._model_combo.currentText() == "demo-lite-3b"


def test_scan_requires_url_first(window, qtbot):
    dialog = _make_dialog(qtbot, window)
    dialog._url_edit.clear()
    dialog._model_combo.clear()
    qtbot.mouseClick(dialog._scan_btn, Qt.MouseButton.LeftButton)
    assert "请先填写接口地址" in dialog._error_label.text()


def test_scan_failure_is_explained(window, qtbot):
    dialog = _make_dialog(qtbot, window)
    dialog._model_combo.clear()
    dialog._url_edit.setText("https://invalid.example.com/v1")
    qtbot.mouseClick(dialog._scan_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "扫描失败" in dialog._test_status.text(), timeout=6000)
    assert dialog._scan_btn.isEnabled()


def test_url_edit_auto_scans_when_model_empty(window, qtbot):
    dialog = _make_dialog(qtbot, window)
    dialog._model_combo.clear()
    dialog._model_combo.clearEditText()
    dialog._url_edit.setText("https://api.demo-ai.local/v1")
    dialog._url_edit.editingFinished.emit()
    qtbot.waitUntil(lambda: dialog._model_combo.count() == 3, timeout=6000)
