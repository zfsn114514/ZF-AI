from threading import Event
from nexus_ai.ui.pages.voice_page import VoicePage


def test_explicit_check_and_listener_confirmation(qtbot, monkeypatch):
    from nexus_ai.services.voice import device_check
    called = Event()
    def fake(cancel, stage, level):
        called.set(); stage('recording'); level(.4); stage('playing')
        return {'status':'played','message':'请确认回放'}
    monkeypatch.setattr(device_check, 'run_device_check', fake)
    page = VoicePage(); qtbot.addWidget(page); page.show()
    page.set_running(True); assert not page.check_button.isEnabled()
    page.set_running(False); page.check_button.click(); d = page.check_dialog
    assert d.isVisible() and not called.is_set()
    d.start_button.click(); qtbot.waitUntil(d.heard.isVisible)
    assert called.is_set(); d.heard.click(); assert '已确认' in d.status.text()


def test_leave_page_cancels_recording(qtbot, monkeypatch):
    from nexus_ai.services.voice import device_check
    entered, stopped = Event(), Event()
    def fake(cancel, stage, level):
        entered.set()
        if cancel.wait(2): stopped.set()
        return {'status':'cancelled','message':'已取消'}
    monkeypatch.setattr(device_check, 'run_device_check', fake)
    page = VoicePage(); qtbot.addWidget(page); page.show(); page.check_button.click()
    page.check_dialog.start_button.click(); qtbot.waitUntil(entered.is_set)
    page.hide(); qtbot.waitUntil(stopped.is_set); assert not page.check_dialog.isVisible()
