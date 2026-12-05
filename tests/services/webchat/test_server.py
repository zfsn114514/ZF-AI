"""网页聊天服务：状态、SSE 对话、口令、媒体白名单。"""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from nexus_ai.core.models import ChatMessage
from nexus_ai.services.settings.schema import SCHEMA, validate
from nexus_ai.services.webchat import WebChatServer


class _Character:
    def __init__(self, cid: str, name: str) -> None:
        self.id = cid
        self.name = name
        self.greeting = "你来啦"
        self.avatar_color = "#6ea8fe"
        self.tags = ["温柔"]
        self.persona = "一个安静的倾听者"


class _Characters:
    def __init__(self) -> None:
        self._items = [_Character("c1", "小满")]

    def list_characters(self):
        return list(self._items)

    def get_character(self, cid):
        return next((c for c in self._items if c.id == cid), None)


class _Chat:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def get_history(self, cid):
        return []

    def send_message(
        self,
        character_id,
        history,
        text,
        *,
        on_chunk,
        on_finished,
        on_error=None,
        attachments=None,
        on_thinking=None,
        persist_history=True,
    ):
        self.sent.append(
            {"character_id": character_id, "text": text, "attachments": attachments}
        )
        on_chunk("你好")
        on_chunk("呀～")
        on_finished(
            ChatMessage(
                id="m1",
                role="assistant",
                content="你好呀～",
                attachments=[
                    {
                        "kind": "image",
                        "mime": "image/png",
                        "name": "happy.png",
                        "meme": True,
                        "path": str(_meme_path()),
                    }
                ],
            )
        )
        return "gen-1"

    def cancel_generation(self, generation_id):
        return True


class _Settings:
    def __init__(self, **values) -> None:
        self._values = dict(values)

    def get(self, key, default=None):
        return self._values.get(key, default)

    def set(self, key, value):
        self._values[key] = value


class _Services:
    def __init__(self, settings: _Settings) -> None:
        self.characters = _Characters()
        self.chat = _Chat()
        self.settings = settings


def _meme_path() -> Path:
    root = Path(__file__).resolve().parents[3] / "src" / "nexus_ai" / "assets" / "memes"
    for path in sorted(root.rglob("*.png")):
        if path.is_file():
            return path
    pytest.skip("表情包资源缺失")


@pytest.fixture()
def server():
    settings = _Settings(**{"web.enabled": True, "web.port": 0, "web.lan": False, "web.token": ""})
    srv = WebChatServer(_Services(settings))
    assert srv.start()
    yield srv
    srv.stop()


def _get(server, path: str):
    return urllib.request.urlopen(server.page_url().split("?")[0].rstrip("/") + path)


def test_state_lists_characters_and_meme_categories(server):
    with _get(server, "/api/state") as resp:
        data = json.loads(resp.read().decode("utf-8"))
    assert data["characters"][0]["id"] == "c1"
    assert data["characters"][0]["greeting"] == "你来啦"
    assert any(item["key"] == "happy" for item in data["memes"])
    assert data["web"]["token_required"] is False


def test_chat_streams_chunks_and_final_message(server):
    body = json.dumps({"character_id": "c1", "text": "在吗"}).encode()
    conn = http.client.HTTPConnection("127.0.0.1", server.status()["port"], timeout=5)
    conn.request("POST", "/api/chat", body=body, headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    assert resp.status == 200
    raw = resp.read().decode("utf-8")
    conn.close()
    assert "event: chunk" in raw
    assert "你好" in raw
    assert "event: done" in raw
    assert "/api/media?path=" in raw
    assert server._services.chat.sent[0]["text"] == "在吗"


def test_chat_accepts_meme_category_without_text(server):
    body = json.dumps({"character_id": "c1", "text": "", "meme_category": "happy"}).encode()
    conn = http.client.HTTPConnection("127.0.0.1", server.status()["port"], timeout=5)
    conn.request("POST", "/api/chat", body=body, headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    assert resp.status == 200
    resp.read()
    conn.close()
    attachment = server._services.chat.sent[0]["attachments"][0]
    assert attachment["meme"] is True
    assert attachment["category"] == "happy"


def test_unknown_character_is_rejected(server):
    body = json.dumps({"character_id": "nope", "text": "嗨"}).encode()
    conn = http.client.HTTPConnection("127.0.0.1", server.status()["port"], timeout=5)
    conn.request("POST", "/api/chat", body=body, headers={"Content-Type": "application/json"})
    assert conn.getresponse().status == 400
    conn.close()


def test_token_required_for_api_and_media(server):
    server._token = "s3cret"
    port = server.status()["port"]
    # 静态页不需要口令（否则页面里的 css/js 拿不到 token 会 401）
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as resp:
        assert resp.status == 200
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/app.js") as resp:
        assert resp.status == 200
    assert server.page_url().endswith("token=s3cret")
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/state")
    with pytest.raises(urllib.error.HTTPError) as info:
        urllib.request.urlopen(req)
    assert info.value.code == 401
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/state", headers={"X-Access-Token": "s3cret"}
    )
    with urllib.request.urlopen(req) as resp:
        assert resp.status == 200


def test_media_only_serves_allowed_roots(server):
    port = server.status()["port"]
    path = str(_meme_path())
    url = f"http://127.0.0.1:{port}/api/media?path={urllib.parse.quote(path)}"
    with urllib.request.urlopen(url) as resp:
        assert resp.status == 200
        assert resp.read(8)
    bad = f"http://127.0.0.1:{port}/api/media?path={urllib.parse.quote(str(Path(__file__)))}"
    with pytest.raises(urllib.error.HTTPError) as info:
        urllib.request.urlopen(bad)
    assert info.value.code == 403


def test_port_conflict_reports_error_instead_of_raising():
    settings = _Settings(**{"web.enabled": True, "web.port": 0})
    first = WebChatServer(_Services(settings))
    second = WebChatServer(_Services(settings))
    assert first.start()
    second_settings = _Settings(**{"web.enabled": True, "web.port": first.status()["port"]})
    second = WebChatServer(_Services(second_settings))
    assert second.start() is False
    assert "无法监听" in second.status()["error"]
    first.stop()
    second.stop()


def test_web_settings_are_declared_in_schema():
    for key in ("web.enabled", "web.port", "web.lan", "web.token"):
        assert key in SCHEMA
    result = validate("web.port", 8777)
    assert result.ok and result.value == 8777 and not result.unknown


def test_new_app_ui_is_served_without_token(server):
    with _get(server, "/app") as resp:
        html = resp.read().decode("utf-8")
        assert resp.headers.get("Content-Type", "").startswith("text/html")
    assert "ZF AI" in html
    assert "/app/js/app.js" in html
    with _get(server, "/app/css/core.css") as resp:
        assert resp.status == 200
        assert "--mint" in resp.read().decode("utf-8")
    with _get(server, "/app/js/views/chat.js") as resp:
        assert resp.status == 200


def test_new_app_static_rejects_path_traversal(server):
    with pytest.raises(urllib.error.HTTPError) as info:
        _get(server, "/app/../../main.py")
    assert info.value.code == 404


def test_v2_meta_over_http(server):
    with _get(server, "/api/v2/meta") as resp:
        data = json.loads(resp.read().decode("utf-8"))
    assert data["ok"] is True
    assert data["characters"][0]["id"] == "c1"
    assert data["web"]["port"] == server.status()["port"]
