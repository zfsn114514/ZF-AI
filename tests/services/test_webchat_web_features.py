"""网页端新增能力：朗读 / 语音识别 / 头像上传 的接口测试。

覆盖两层：
* ``VoiceServiceImpl.synthesize`` / ``transcribe_pcm`` —— 纯服务层；
* ``WebChatServer`` 的真实 HTTP 路由 —— 用假服务实例起一个临时端口，
  验证 content-type、JSON 结构、文件落盘与旧头像清理。
"""
from __future__ import annotations

import base64
import io
import json
import struct
import urllib.error
import urllib.request
import wave

import pytest

from nexus_ai.core.models import Character
from nexus_ai.services.voice.service import VoiceServiceImpl
from nexus_ai.services.webchat.server import WebChatServer


def _wav_bytes(seconds: float = 0.1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(16000)
        writer.writeframes(struct.pack(f"<{int(16000 * seconds)}h", *([0] * int(16000 * seconds))))
    return buf.getvalue()


WAV = _wav_bytes()
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8AAAwAB/AL+2gAAAABJRU5ErkJggg=="
)


class _FakeTTS:
    name = "fake-tts"

    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def is_available(self) -> tuple[bool, str]:
        return True, ""

    def synthesize(self, text, options):  # noqa: ANN001
        self.calls.append((text, options))
        yield WAV

    def list_voices(self) -> list[str]:
        return ["测试音色"]


class _FakeASR:
    name = "fake-asr"

    def __init__(self) -> None:
        self.calls: list[tuple[int, int]] = []

    def is_available(self) -> tuple[bool, str]:
        return True, ""

    def transcribe_segment(self, pcm, sample_rate):  # noqa: ANN001
        self.calls.append((len(list(pcm)), sample_rate))
        return "你好，今天下雨了"


# ---------------------------------------------------------------------------
# 服务层
# ---------------------------------------------------------------------------
def test_synthesize_returns_audio_bytes():
    tts = _FakeTTS()
    voice = VoiceServiceImpl(tts_backend=tts)
    audio = voice.synthesize("你好呀", voice="测试音色", rate=2, volume=90)
    assert audio[:4] == b"RIFF"
    assert tts.calls and tts.calls[0][0] == "你好呀"
    assert voice.synthesize("   ") == b""


def test_transcribe_pcm_uses_injected_backend():
    asr = _FakeASR()
    voice = VoiceServiceImpl(backend=asr, tts_backend=_FakeTTS())
    assert voice.transcribe_pcm([0.0] * 1600, 16000) == "你好，今天下雨了"
    assert asr.calls == [(1600, 16000)]
    assert voice.transcribe_pcm([], 16000) == ""


# ---------------------------------------------------------------------------
# HTTP 路由
# ---------------------------------------------------------------------------
class _Settings:
    def __init__(self) -> None:
        self.values = {"web.enabled": True, "web.lan": False, "web.token": ""}

    def get(self, key, default=None):  # noqa: ANN001
        return self.values.get(key, default)

    def set(self, key, value):  # noqa: ANN001
        self.values[key] = value


class _Characters:
    def __init__(self, character: Character) -> None:
        self.character = character
        self.saved: list[Character] = []

    def list_characters(self):
        return [self.character]

    def get_character(self, character_id):
        return self.character if character_id == self.character.id else None

    def save_character(self, character):
        self.saved.append(character)
        self.character = character
        return character


class _Services:
    def __init__(self, character: Character, voice) -> None:  # noqa: ANN001
        self.characters = _Characters(character)
        self.voice = voice
        self.settings = _Settings()
        self.chat = None


@pytest.fixture()
def server():
    character = Character(
        id="char-test",
        name="测试角色",
        voice_name="测试音色",
        voice_rate=3,
        voice_volume=70,
        created_at="2026-12-06T00:00:00",
    )
    voice = VoiceServiceImpl(backend=_FakeASR(), tts_backend=_FakeTTS())
    services = _Services(character, voice)
    chat_server = WebChatServer(services, port=0)
    assert chat_server.start(force=True), chat_server.status()
    base = f"http://127.0.0.1:{chat_server.status()['port']}"
    try:
        yield chat_server, base, services
    finally:
        chat_server.stop()


def _post(base: str, path: str, payload: dict):
    body = json.dumps(payload).encode()
    request = urllib.request.Request(base + path, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(request, timeout=10)


def _post_raw(base: str, path: str, data: bytes):
    request = urllib.request.Request(base + path, data=data, method="POST",
                                     headers={"Content-Type": "application/octet-stream"})
    return urllib.request.urlopen(request, timeout=10)


def _get(base: str, path: str):
    return urllib.request.urlopen(base + path, timeout=10)


def test_state_exposes_avatar_and_voice(server):
    _, base, _services = server
    data = json.loads(_get(base, "/api/state").read().decode())
    character = data["characters"][0]
    assert character["avatar_url"] == ""  # 没设头像时不要给出半截 media 地址
    assert character["voice_name"] == "测试音色"
    assert "thinking" not in character


def test_tts_endpoint_returns_wav(server):
    _, base, services = server
    response = _post(base, "/api/tts", {"character_id": "char-test", "text": "朗读这一段"})
    assert response.status == 200
    assert response.headers["Content-Type"] == "audio/wav"
    assert response.read()[:4] == b"RIFF"
    text, options = services.voice._tts.calls[0]
    assert text == "朗读这一段"
    assert options.voice == "测试音色"
    assert options.rate == 3 and options.volume == 70


def test_tts_endpoint_rejects_empty(server):
    _, base, _services = server
    with pytest.raises(urllib.error.HTTPError) as info:
        _post(base, "/api/tts", {"text": "   "})
    assert info.value.code == 400


def test_asr_endpoint_decodes_pcm(server):
    _, base, services = server
    pcm = struct.pack("<1600h", *([1000] * 1600))
    response = _post_raw(base, "/api/asr?rate=16000", pcm)
    data = json.loads(response.read().decode())
    assert data["text"] == "你好，今天下雨了"
    assert data["bytes"] == len(pcm)
    assert services.voice._backend.calls[-1] == (1600, 16000)


def test_asr_endpoint_rejects_too_short(server):
    _, base, _services = server
    with pytest.raises(urllib.error.HTTPError) as info:
        _post_raw(base, "/api/asr?rate=16000", b"\x00" * 10)
    assert info.value.code == 400


def test_avatar_upload_and_clear(server):
    _, base, services = server
    image = "data:image/png;base64," + base64.b64encode(PNG).decode()
    response = _post(base, "/api/avatar", {"character_id": "char-test", "image": image})
    data = json.loads(response.read().decode())
    assert data["avatar_url"].startswith("/api/media?path=")

    character = services.characters.character
    assert character.avatar_path.endswith(".png")
    with open(character.avatar_path, "rb") as handle:
        assert handle.read() == PNG

    # 拿到的地址真的能取回图片
    media = _get(base, data["avatar_url"])
    assert media.status == 200
    assert media.headers["Content-Type"].startswith("image/png")
    assert media.read() == PNG

    state = json.loads(_get(base, "/api/state").read().decode())
    assert state["characters"][0]["avatar_url"].startswith("/api/media?path=")

    # 清理：角色回到纯色头像，旧文件被删掉
    old_path = character.avatar_path
    response = _post(base, "/api/avatar", {"character_id": "char-test", "clear": True})
    cleared = json.loads(response.read().decode())
    assert cleared["avatar_url"] == ""
    assert services.characters.character.avatar_path == ""
    import os
    assert not os.path.exists(old_path)


def test_avatar_rejects_bad_payload(server):
    _, base, _services = server
    with pytest.raises(urllib.error.HTTPError) as info:
        _post(base, "/api/avatar", {"character_id": "char-test", "image": "data:image/png;base64,bm90LWltYWdl"})
    assert info.value.code == 400


def test_tts_unavailable_returns_503(server):
    _, base, services = server

    class _Broken:
        name = "broken"

        def is_available(self):
            return False, "本机没有可用的朗读引擎"

    services.voice._tts = _Broken()
    with pytest.raises(urllib.error.HTTPError) as info:
        _post(base, "/api/tts", {"character_id": "char-test", "text": "在吗"})
    assert info.value.code == 503
    assert "朗读引擎" in json.loads(info.value.read().decode())["error"]
