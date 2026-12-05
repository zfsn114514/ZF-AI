"""V0.2 UI 深化测试：重试路径、清空联动、Provider 状态药丸、双夹具回归。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog

from nexus_ai.ui.dialogs.provider_config import ProviderConfigDialog
from nexus_ai.ui.pages.chat_page import ChatPage
from nexus_ai.ui.viewmodels.interfaces import ProviderStatus, Services
from nexus_ai.ui.viewmodels.mocks import (
    MockChatService,
    MockCharacterService,
    MockFailingChatService,
    MockProviderService,
    MockSettingsService,
    MockVoiceService,
)


# ---------------------------------------------------------------------------
# 测试辅助
# ---------------------------------------------------------------------------
class FailThenSucceedChatService:
    """先失败一次、之后成功的聊天服务（验证 失败→重试→成功 全链路）。"""

    def __init__(self) -> None:
        self._inner = MockChatService(chunk_delay_ms=15)
        self.fail_remaining = 1
        self.sent_texts: list[str] = []
        self.cleared: list[str] = []

    def get_history(self, character_id):
        return self._inner.get_history(character_id)

    def send_message(
        self, character_id, history, text, *, on_chunk, on_finished, on_error, attachments=None, on_thinking=None
    ):
        self.sent_texts.append(text)
        if self.fail_remaining > 0:
            self.fail_remaining -= 1
            QTimer.singleShot(20, lambda: on_error("模拟网络超时"))
            return "gen-failed"
        return self._inner.send_message(
            character_id, history, text,
            on_chunk=on_chunk, on_finished=on_finished, on_error=on_error,
            attachments=attachments,
            on_thinking=on_thinking,
        )

    def cancel_generation(self, generation_id):
        self._inner.cancel_generation(generation_id)

    def clear_history(self, character_id):
        self.cleared.append(character_id)
        self._inner.clear_history(character_id)


class LegacyChatService:
    """模拟旧版业务服务：协议里还没有 clear_history。"""

    def __init__(self) -> None:
        self._inner = MockChatService(chunk_delay_ms=15)

    def get_history(self, character_id):
        return self._inner.get_history(character_id)

    def send_message(
        self, character_id, history, text, *, on_chunk, on_finished, on_error, attachments=None, on_thinking=None
    ):
        return self._inner.send_message(
            character_id, history, text,
            on_chunk=on_chunk, on_finished=on_finished, on_error=on_error,
            attachments=attachments,
            on_thinking=on_thinking,
        )

    def cancel_generation(self, generation_id):
        self._inner.cancel_generation(generation_id)


def _make_window(qtbot, chat_service):
    from nexus_ai.ui.main_window import MainWindow

    services = Services(
        characters=MockCharacterService(),
        chat=chat_service,
        providers=MockProviderService(latency_ms=200),
        settings=MockSettingsService(),
        voice=MockVoiceService(),
    )
    win = MainWindow(services)
    qtbot.addWidget(win)
    win.show()
    # 等角色列表加载完成即可（部分测试用聊天服务没有预置开场白历史）
    qtbot.waitUntil(lambda: bool(win.character_vm.characters), timeout=8000)
    return win


def _click_send(page, qtbot) -> None:
    page.input_bar._input.setPlainText("你好")
    qtbot.mouseClick(page.input_bar._send_btn, Qt.MouseButton.LeftButton)


# ---------------------------------------------------------------------------
# 错误分类
# ---------------------------------------------------------------------------
def test_classify_error_heuristics():
    assert ChatPage.classify_error("网络连接超时") == "network"
    assert ChatPage.classify_error("Connection refused by peer") == "network"
    assert ChatPage.classify_error("401 密钥无效") == "config"
    assert ChatPage.classify_error("模型 model-x 不存在") == "config"
    assert ChatPage.classify_error("未知错误") == "network"  # 默认可重试


# ---------------------------------------------------------------------------
# 重试路径：失败 → 横幅（网络类可重试）→ 重试 → 成功
# ---------------------------------------------------------------------------
def test_retry_path_fail_then_succeed(qtbot):
    chat = FailThenSucceedChatService()
    win = _make_window(qtbot, chat)
    page = win.chat_page

    # 发送 → 失败
    _click_send(page, qtbot)
    qtbot.waitUntil(lambda: page._error_banner.isVisible(), timeout=5000)
    assert page._retry_btn.isVisible()
    assert not page._config_btn.isVisible()
    assert win.chat_vm.last_failed_text == "你好"
    # 开场白 + 用户消息 + 失败占位 = 3 个气泡
    assert page.chat_area.bubble_count() == 3

    # 重试 → 清理失败占位 → 重发 → 成功
    qtbot.mouseClick(page._retry_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: win.chat_vm.is_generating, timeout=5000)
    qtbot.waitUntil(lambda: not win.chat_vm.is_generating, timeout=8000)
    assert page.chat_area.bubble_count() == 3  # 无重复用户气泡
    assert chat.sent_texts == ["你好", "你好"]
    assert not page._error_banner.isVisible()


def test_config_error_banner_opens_provider_dialog(qtbot, monkeypatch):
    chat = MockFailingChatService(error_text="401 Unauthorized：密钥无效", delay_ms=20)
    win = _make_window(qtbot, chat)
    page = win.chat_page

    _click_send(page, qtbot)
    qtbot.waitUntil(lambda: page._error_banner.isVisible(), timeout=5000)
    # 配置类错误：显示「打开配置」、隐藏「重试」
    assert page._config_btn.isVisible()
    assert not page._retry_btn.isVisible()

    opened = []
    monkeypatch.setattr(
        ProviderConfigDialog, "exec",
        lambda self: opened.append(True) or QDialog.DialogCode.Accepted,
    )
    qtbot.mouseClick(page._config_btn, Qt.MouseButton.LeftButton)
    assert opened == [True]


# ---------------------------------------------------------------------------
# 清空对话与业务侧联动
# ---------------------------------------------------------------------------
def test_clear_history_calls_service_and_clears_ui(qtbot):
    chat = FailThenSucceedChatService()
    win = _make_window(qtbot, chat)
    page = win.chat_page

    _click_send(page, qtbot)
    qtbot.waitUntil(lambda: not win.chat_vm.is_generating, timeout=8000)
    assert page.chat_area.bubble_count() >= 3

    cid = win.chat_vm.current_character.id
    win.chat_vm.clear_history()
    assert page.chat_area.bubble_count() == 0
    # clear_history 经 AsyncRunner 异步调用，等待服务端收到
    qtbot.waitUntil(lambda: chat.cleared == [cid], timeout=5000)
    # Mock 内部历史也已清空
    assert chat._inner.get_history(cid) == []


def test_clear_history_without_service_support_still_clears_ui(qtbot):
    """业务侧未实现 clear_history（旧版协议）时，UI 仍能清空界面。"""
    chat = LegacyChatService()
    assert not hasattr(chat, "clear_history")
    win = _make_window(qtbot, chat)

    win.chat_page.chat_vm.clear_history()
    assert win.chat_page.chat_area.bubble_count() == 0  # 仅清界面，不崩溃


# ---------------------------------------------------------------------------
# Provider 状态药丸
# ---------------------------------------------------------------------------
def _make_pill(qtbot):
    from nexus_ai.ui.widgets.status_pill import StatusPill

    pill = StatusPill()
    qtbot.addWidget(pill)
    pill.show()
    return pill


def test_status_pill_clickable_only_in_error_state(qtbot):
    pill = _make_pill(qtbot)
    clicked = []
    pill.clicked.connect(lambda: clicked.append(1))

    # connected 态：点击不触发
    pill.set_status(ProviderStatus(state="connected", model_id="m"))
    qtbot.mouseClick(pill, Qt.MouseButton.LeftButton)
    assert clicked == []

    # error 态：点击触发
    pill.set_status(ProviderStatus(state="error", detail="连接失败"))
    qtbot.mouseClick(pill, Qt.MouseButton.LeftButton)
    assert clicked == [1]


def test_status_pill_connecting_spinner_animates(qtbot):
    pill = _make_pill(qtbot)
    pill.set_status(ProviderStatus(state="connecting", model_id="m1"))
    assert "连接中" in pill._text.text()
    first = pill._text.text()
    qtbot.waitUntil(lambda: pill._text.text() != first, timeout=2000)  # 动画在转
    # 切回 connected 后动画停止
    pill.set_status(ProviderStatus(state="connected"))
    assert not pill._spinner_timer.isActive()
    assert "已连接" in pill._text.text()


def test_error_pill_click_opens_provider_dialog(qtbot, monkeypatch):
    win = _make_window(qtbot, MockChatService(chunk_delay_ms=15))
    opened = []
    monkeypatch.setattr(
        ProviderConfigDialog, "exec",
        lambda self: opened.append(True) or QDialog.DialogCode.Accepted,
    )
    win.provider_vm.status_changed.emit(
        ProviderStatus(state="error", detail="Provider 异常")
    )
    qtbot.waitUntil(lambda: win.chat_page._status_pill._state == "error")
    qtbot.mouseClick(win.chat_page._status_pill, Qt.MouseButton.LeftButton)
    assert opened == [True]


# ---------------------------------------------------------------------------
# 其他
# ---------------------------------------------------------------------------
def test_chat_vm_retry_noop_without_failure(window, qtbot):
    assert window.chat_vm.last_failed_text == ""
    assert window.chat_vm.retry_last() is False


def test_real_services_smoke(window_real):
    """真实服务就绪时自动运行的主流程冒烟；未就绪自动 skip。"""
    win = window_real
    assert win.chat_vm.current_character is not None
    before = len(win.chat_vm.messages)
    win.chat_page._send_text("你好")
    # 用户消息应立即进入会话列表（流式细节由真实 ChatService 决定）
    assert len(win.chat_vm.messages) > before
