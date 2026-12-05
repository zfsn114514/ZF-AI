"""主动消息服务在设置开关下的接线（主窗口层）。"""
from __future__ import annotations

from nexus_ai.core.models import ChatMessage
from nexus_ai.ui.main_window import MainWindow
from nexus_ai.ui.viewmodels.interfaces import Services
from nexus_ai.ui.viewmodels.mocks import (
    MockCharacterService,
    MockChatService,
    MockProviderService,
    MockSettingsService,
    MockVoiceService,
)


class _ProactiveChat(MockChatService):
    def generate_unsolicited(self, character_id, **kwargs):
        return ChatMessage(id="p-x", role="assistant", content="（主动）")


def _services(settings=None) -> Services:
    return Services(
        characters=MockCharacterService(),
        chat=_ProactiveChat(chunk_delay_ms=10),
        providers=MockProviderService(latency_ms=10),
        settings=settings or MockSettingsService(),
        voice=MockVoiceService(),
    )


def test_service_is_created_but_idle_when_disabled(qtbot) -> None:
    settings = MockSettingsService()
    settings.set("proactive.enabled", False)
    settings.set("chat.segment_reply", False)
    win = MainWindow(_services(settings))
    qtbot.addWidget(win)

    assert win._proactive_service is not None
    assert win._proactive_service._thread is None
    # 分段开关从设置里读出来了
    assert win.chat_vm._segmentation_enabled is False
    win.close()


def test_toggle_starts_and_stops_service(qtbot) -> None:
    settings = MockSettingsService()
    settings.set("proactive.enabled", False)
    win = MainWindow(_services(settings))
    qtbot.addWidget(win)

    win.settings_vm.set("proactive.enabled", True)
    assert win._proactive_service._thread is not None
    assert win._proactive_service._thread.is_alive()

    win.settings_vm.set("proactive.enabled", False)
    assert win._proactive_service._thread is None
    win.close()


def test_segment_setting_toggles_viewmodel(qtbot) -> None:
    win = MainWindow(_services())
    qtbot.addWidget(win)

    win.settings_vm.set("chat.segment_reply", False)
    assert win.chat_vm._segmentation_enabled is False
    win.settings_vm.set("chat.segment_reply", True)
    assert win.chat_vm._segmentation_enabled is True
    win.close()
