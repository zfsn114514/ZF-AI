"""网页聊天设置区：开关持久化、服务重启、状态文字。"""
from __future__ import annotations

from nexus_ai.ui.pages.settings_page import SettingsPage
from nexus_ai.ui.viewmodels.settings_vm import SettingsViewModel


class _ServerStub:
    def __init__(self, running=True, error="") -> None:
        self.running = running
        self.error = error
        self.restarts = 0
        self.stops = 0

    def restart(self):
        self.restarts += 1
        self.running = True
        return True

    def stop(self):
        self.stops += 1
        self.running = False

    def status(self):
        return {
            "running": self.running,
            "enabled": True,
            "port": 8777,
            "host": "127.0.0.1",
            "lan": False,
            "token_required": False,
            "local_url": "http://127.0.0.1:8777/",
            "lan_url": "http://192.168.1.5:8777/",
            "error": self.error,
        }

    def page_url(self, lan=False):
        return "http://127.0.0.1:8777/"


def test_web_group_exists_and_toggle_persists(qtbot, services):
    server = _ServerStub()
    page = SettingsPage(SettingsViewModel(services.settings), web_server=server)
    qtbot.addWidget(page)
    assert page._web_enabled.isChecked() is True
    page._web_enabled.setChecked(False)
    assert services.settings.get("web.enabled") is False
    assert "已关闭" in page._web_status.text()
    assert page._web_port.isEnabled() is False


def test_web_toggle_restarts_and_stops_server(qtbot, services):
    server = _ServerStub(running=False, error="端口被占用")
    page = SettingsPage(SettingsViewModel(services.settings), web_server=server)
    qtbot.addWidget(page)
    page._refresh_web_status()
    assert "未运行" in page._web_status.text()

    page._web_enabled.setChecked(False)
    assert server.stops == 1
    page._web_enabled.setChecked(True)
    assert server.restarts == 1
    assert "运行中" in page._web_status.text()
    assert "8777" in page._web_status.text()


def test_web_lan_and_port_are_persisted(qtbot, services):
    server = _ServerStub()
    page = SettingsPage(SettingsViewModel(services.settings), web_server=server)
    qtbot.addWidget(page)
    page._web_lan.setChecked(True)
    assert services.settings.get("web.lan") is True
    assert server.restarts == 1

    page._web_port.setValue(9000)
    page._persist_web_port()
    assert services.settings.get("web.port") == 9000
    assert server.restarts == 2

    page._web_token.setText("letmein")
    page._persist_web_token()
    assert services.settings.get("web.token") == "letmein"
