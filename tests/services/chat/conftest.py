"""聊天引擎测试公共设施。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture()
def sse_server():
    """线程托管的本地假 SSE 服务器；base_url 指向 /v1。"""
    from fake_server import FakeSSEServer

    server = FakeSSEServer()
    server.start()
    yield server
    server.stop()
    server.state.reset()
