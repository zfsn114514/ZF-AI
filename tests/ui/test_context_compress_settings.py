"""上下文压缩设置区：默认值、开关持久化、关闭后禁用数值项。"""
from __future__ import annotations

from nexus_ai.ui.pages.settings_page import SettingsPage
from nexus_ai.ui.viewmodels.settings_vm import SettingsViewModel


def _page(qtbot, services) -> SettingsPage:
    page = SettingsPage(SettingsViewModel(services.settings))
    qtbot.addWidget(page)
    return page


def test_context_compress_defaults_and_toggle(qtbot, services):
    page = _page(qtbot, services)
    assert page._context_compress.isChecked() is True
    assert page._context_threshold.value() == 12000
    assert page._context_keep.value() == 6
    assert page._context_summary_chars.value() == 1200
    assert page._context_threshold.isEnabled() is True

    page._context_compress.setChecked(False)
    assert services.settings.get("chat.context_compress") is False
    assert page._context_threshold.isEnabled() is False
    assert page._context_keep.isEnabled() is False
    assert page._context_summary_chars.isEnabled() is False

    page._context_compress.setChecked(True)
    assert services.settings.get("chat.context_compress") is True
    assert page._context_threshold.isEnabled() is True


def test_context_numbers_are_persisted(qtbot, services):
    page = _page(qtbot, services)
    page._context_threshold.setValue(20000)
    page._persist_context_threshold(20000)
    assert services.settings.get("chat.context_compact_chars") == 20000

    page._context_keep.setValue(4)
    page._persist_context_keep(4)
    assert services.settings.get("chat.context_keep_rounds") == 4

    page._context_summary_chars.setValue(800)
    page._persist_context_summary_chars(800)
    assert services.settings.get("chat.context_summary_chars") == 800
