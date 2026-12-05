"""An actual user click starts an isolated local API, without audio devices."""
import socket
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from nexus_ai.services.voice.qwen_launcher import QwenLauncher
from nexus_ai.ui.pages.voice_page import VoicePage
from test_qwen_launcher import SERVER


def test_voice_page_launch_is_explicit_and_nonblocking(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    service = QwenLauncher(tmp_path, python=Path(sys.executable), port=port, timeout=6)
    (tmp_path / 'server.py').write_text(SERVER)
    monkeypatch.setattr('nexus_ai.ui.pages.voice_page.local_qwen', service, raising=False)
    page = VoicePage()
    page.show()
    try:
        button = page.findChild(QPushButton, 'launchLocalQwen')
        assert button is not None and button.isVisible()
        assert not (tmp_path / 'starts').exists()
        heartbeats = []
        QTimer.singleShot(10, lambda: heartbeats.append(not button.isEnabled()))
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        assert not button.isEnabled()
        deadline = time.monotonic() + 8
        while not button.isEnabled() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        assert heartbeats == [True]
        assert '就绪' in page.launch_status.text(), page.launch_status.text()
        assert len((tmp_path / 'starts').read_text().splitlines()) == 1
    finally:
        service.close()
        page.close()
