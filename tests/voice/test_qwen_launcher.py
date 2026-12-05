import socket
import sys
import time
from pathlib import Path

import pytest

from nexus_ai.services import voice

SERVER = "import argparse, json, os, time\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\nfrom pathlib import Path\np=argparse.ArgumentParser();p.add_argument('--host');p.add_argument('--port',type=int);a=p.parse_args()\nassert a.host == '127.0.0.1'\nwith open('starts','a') as f: print(os.getpid(),file=f)\nclass API(BaseHTTPRequestHandler):\n    def do_GET(self):\n        assert self.path == '/v1/models'\n        self.send_response(200);self.end_headers()\n        self.wfile.write(json.dumps({'data':[{'id':'qwen3-tts-voicedesign','owned_by':'qwen3-tts'}]}).encode())\ntime.sleep(.3)\nHTTPServer((a.host,a.port),API).serve_forever()\n"

@pytest.fixture
def launcher(tmp_path):
    from importlib.util import find_spec
    assert find_spec('nexus_ai.services.voice.qwen_launcher'), 'missing local Qwen launcher'
    from nexus_ai.services.voice.qwen_launcher import QwenLauncher
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
    (tmp_path / 'server.py').write_text(SERVER)
    service = QwenLauncher(tmp_path, python=Path(sys.executable), port=port, timeout=4)
    yield service
    service.close()


def test_concurrent_clicks_start_one_owned_process(launcher,tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda _:launcher.start(),range(2)))
    assert all('就绪' in r or '已在运行' in r for r in results), results
    assert len((tmp_path/'starts').read_text().splitlines()) == 1
    launcher.close()
    with socket.socket() as s:
        assert s.connect_ex(('127.0.0.1', launcher.port)) != 0


def test_external_service_is_never_stopped(launcher, tmp_path):
    from nexus_ai.services.voice.qwen_launcher import QwenLauncher
    launcher.start()
    other = QwenLauncher(tmp_path / 'not installed', port=launcher.port)
    assert '已在运行' in other.start()
    other.close()
    assert '已在运行' in launcher.start()
    assert len((tmp_path/'starts').read_text().splitlines()) == 1


def test_wrong_service_is_not_replaced(launcher, tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    class WrongService(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data":[{"id":"qwen2.5:0.5b"}]}')
    with HTTPServer(('127.0.0.1', launcher.port), WrongService) as server:
        threading.Thread(target=server.handle_request, daemon=True).start()
        with pytest.raises(RuntimeError, match='端口'):
            launcher.start()
        assert not (tmp_path/'starts').exists()


def test_missing_install_and_early_exit_are_actionable(launcher, tmp_path):
    script = tmp_path / 'server.py'
    script.unlink()
    with pytest.raises(RuntimeError, match='缺少.*server.py'):
        launcher.start()
    script.write_text('raise SystemExit(17)')
    with pytest.raises(RuntimeError, match='代码 17'):
        launcher.start()


def test_timeout_releases_owned_process_and_can_retry(launcher,tmp_path):
    script = tmp_path / 'server.py'
    script.write_text('import time; time.sleep(60)')
    launcher.timeout = .4
    with pytest.raises(RuntimeError, match='超时'):
        launcher.start()
    script.write_text(SERVER)
    launcher.timeout = 4
    assert '就绪' in launcher.start()


def test_documented_autostart_shares_explicit_launcher(monkeypatch):
    from nexus_ai.services.voice import qwen_launcher
    from nexus_ai.services.voice.tts import ModelTTSBackend, ModelTTSConfig
    calls = []
    monkeypatch.setattr(qwen_launcher.local_qwen, 'start', lambda: calls.append(True) or '就绪')
    backend = ModelTTSBackend(ModelTTSConfig(
        base_url='http://127.0.0.1:8890/v1',
        start_command=r'C:\AI\TTS\environment\Scripts\python.exe C:\AI\TTS\server.py --port 8890'))
    monkeypatch.setattr(backend, '_service_alive', lambda **kwargs: True)
    assert backend.ensure_local_service()
    assert calls == [True]
