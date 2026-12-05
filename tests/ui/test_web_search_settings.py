"""联网设置项：默认值、开关持久化、自动读网页随联网开关联动。"""
from __future__ import annotations

from nexus_ai.ui.pages.settings_page import SettingsPage
from nexus_ai.ui.viewmodels.settings_vm import SettingsViewModel


def _page(qtbot, services) -> SettingsPage:
    page = SettingsPage(SettingsViewModel(services.settings))
    qtbot.addWidget(page)
    return page


def test_web_auto_fetch_default_and_toggle(qtbot, services):
    page = _page(qtbot, services)
    assert page._web_auto_fetch.isChecked() is True, "默认应开启"

    page._web_auto_fetch.setChecked(False)
    assert services.settings.get("chat.web_auto_fetch") is False
    page._web_auto_fetch.setChecked(True)
    assert services.settings.get("chat.web_auto_fetch") is True


def test_auto_fetch_switch_follows_web_search(qtbot, services):
    page = _page(qtbot, services)
    page._web_search.setChecked(True)
    assert page._web_auto_fetch.isEnabled() is True
    page._web_search.setChecked(False)
    assert page._web_auto_fetch.isEnabled() is False
