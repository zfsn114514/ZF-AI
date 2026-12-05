"""模型语音后端（OpenAI 兼容 /v1/audio/speech）的协议与容错测试。

为什么这些断言重要
------------------
"接入自己的语音模型"最容易错在协议细节：字段名、返回容器格式、错误处理。
这些都用 ``httpx.MockTransport`` 在进程内固定住，不依赖任何真实服务。
"""

from __future__ import annotations

import io
import json
import wave

import httpx
import pytest

from nexus_ai.services.voice.tts import (
    ModelTTSBackend,
    ModelTTSConfig,
    Pyttsx3Backend,
    SapiTTSBackend,
    TTSOptions,
    TTSUnavailableError,
    create_tts_from_settings,
)


def _wav_bytes(amplitude: int = 20000, frames: int = 800) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(
            b"".join(int(amplitude).to_bytes(2, "little", signed=True) for _ in range(frames))
        )
    return buffer.getvalue()


def _peak(data: bytes) -> int:
    with wave.open(io.BytesIO(data), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    values = [
        int.from_bytes(raw[i : i + 2], "little", signed=True)
        for i in range(0, len(raw), 2)
    ]
    return max(abs(v) for v in values)


def _backend(handler, **overrides) -> tuple[ModelTTSBackend, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def _wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    config = ModelTTSConfig(
        base_url=overrides.pop("base_url", "http://127.0.0.1:8880/v1"),
        api_key=overrides.pop("api_key", ""),
        model=overrides.pop("model", "kokoro"),
        default_voice=overrides.pop("default_voice", ""),
        **overrides,
    )
    return ModelTTSBackend(config, transport=httpx.MockTransport(_wrapped)), seen


def test_payload_matches_openai_speech_contract() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=_wav_bytes(), headers={"content-type": "audio/wav"}
        )

    backend, seen = _backend(handler)
    audio = b"".join(
        backend.synthesize("你好，世界。", TTSOptions(voice="zf_xiaoxiao", rate=4, volume=100))
    )

    assert audio[:4] == b"RIFF"
    request = seen[0]
    assert str(request.url) == "http://127.0.0.1:8880/v1/audio/speech"
    body = json.loads(request.content)
    assert body["model"] == "kokoro"
    assert body["input"] == "你好，世界。"
    assert body["voice"] == "zf_xiaoxiao"
    assert body["response_format"] == "wav"
    # rate +4 → speed 1.2（-10..10 映射到 0.5..1.5）
    assert body["speed"] == 1.2


def test_role_voice_design_description_selects_qwen_design_checkpoint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_wav_bytes())

    backend, seen = _backend(handler, model="tts-1")
    b"".join(backend.synthesize(
        "你好。", TTSOptions(voice="nexus:voicedesign:温暖、低沉的女声")
    ))

    payload = json.loads(seen[0].content)
    assert payload["model"] == "qwen3-tts-voicedesign"
    assert payload["voice"] == "温暖、低沉的女声"


def test_volume_scales_pcm_samples() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_wav_bytes(amplitude=20000))

    backend, _seen = _backend(handler)
    loud = b"".join(backend.synthesize("测试", TTSOptions(volume=100)))
    quiet = b"".join(backend.synthesize("测试", TTSOptions(volume=50)))

    assert _peak(loud) == pytest.approx(20000, abs=8)
    assert _peak(quiet) == pytest.approx(10000, abs=120)


def test_default_voice_used_when_option_empty() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_wav_bytes())

    backend, seen = _backend(handler, default_voice="af_bella")
    list(backend.synthesize("hi", TTSOptions(voice="")))
    assert json.loads(seen[0].content)["voice"] == "af_bella"


def test_api_key_sent_as_bearer() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_wav_bytes())

    backend, seen = _backend(handler, api_key="sk-test")
    list(backend.synthesize("hi"))
    assert seen[0].headers["authorization"] == "Bearer sk-test"


def test_mp3_response_is_rejected_with_actionable_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=b"ID3\x04\x00" + b"\x00" * 64, headers={"content-type": "audio/mpeg"}
        )

    backend, _seen = _backend(handler)
    with pytest.raises(TTSUnavailableError) as excinfo:
        list(backend.synthesize("hello"))

    message = str(excinfo.value)
    assert "MP3" in message
    assert "wav" in message.lower()


def test_http_404_points_at_the_request_path() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404, json={"detail": "Not Found"}
        )

    backend, _seen = _backend(handler)
    with pytest.raises(TTSUnavailableError) as excinfo:
        list(backend.synthesize("hello"))

    message = str(excinfo.value)
    assert "HTTP 404" in message
    assert "/v1" in message
    assert "Not Found" in message  # 服务端原话必须保留


def test_http_401_mentions_api_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="invalid api key")

    backend, _seen = _backend(handler)
    with pytest.raises(TTSUnavailableError) as excinfo:
        list(backend.synthesize("hello"))
    assert "API Key" in str(excinfo.value)


def test_connection_error_becomes_readable_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    backend, _seen = _backend(handler, base_url="http://127.0.0.1:9/v1")
    with pytest.raises(TTSUnavailableError) as excinfo:
        list(backend.synthesize("hello"))
    assert "127.0.0.1:9" in str(excinfo.value)
    assert "ConnectError" in str(excinfo.value)


def test_is_available_explains_missing_configuration() -> None:
    ok, reason = ModelTTSBackend(ModelTTSConfig()).is_available()
    assert ok is False
    assert "语音交互" in reason

    ok, reason = ModelTTSBackend(
        ModelTTSConfig(base_url="127.0.0.1:8880")
    ).is_available()
    assert ok is False
    assert "http://" in reason

    ok, reason = ModelTTSBackend(
        ModelTTSConfig(base_url="http://127.0.0.1:8880/v1/")
    ).is_available()
    assert ok is True and reason == ""


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"voices": ["af_bella", "zf_xiaoxiao"]}, ["af_bella", "zf_xiaoxiao"]),
        (["af_bella"], ["af_bella"]),
        ({"data": [{"id": "af_bella"}, {"name": "zf_xiaoxiao"}]}, ["af_bella", "zf_xiaoxiao"]),
        ({"unexpected": True}, []),
    ],
)
def test_list_voices_accepts_common_payload_shapes(payload, expected) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/voices"):
            return httpx.Response(200, json=payload)
        return httpx.Response(200, content=_wav_bytes())

    backend, _seen = _backend(handler)
    assert backend.list_voices() == expected


def test_probe_reports_model_and_voice_counts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "kokoro"}]})
        if request.url.path.endswith("/audio/voices"):
            return httpx.Response(200, json={"voices": ["af_bella", "zf_xiaoxiao"]})
        return httpx.Response(404)

    backend, _seen = _backend(handler)
    ok, message, voices = backend.probe(timeout_s=2.0)
    assert ok is True
    assert "1 个模型" in message
    assert voices == ["af_bella", "zf_xiaoxiao"]


class _FakeSettings:
    def __init__(self, values: dict[str, object]) -> None:
        self._values = values

    def get(self, key: str, default=None):
        return self._values.get(key, default)


def test_engine_choice_builds_the_right_backend() -> None:
    system = create_tts_from_settings(_FakeSettings({"voice.tts_backend": "system"}))
    assert isinstance(system, (SapiTTSBackend, Pyttsx3Backend)) or system is None

    model = create_tts_from_settings(
        _FakeSettings(
            {
                "voice.tts_backend": "model",
                "voice.tts_api_base": "http://127.0.0.1:9880/v1",
                "voice.tts_model": "tts",
                "voice.tts_voice": "default",
            }
        )
    )
    assert isinstance(model, ModelTTSBackend)
    assert model.config.base_url == "http://127.0.0.1:9880/v1"
    assert model.config.model == "tts"
    assert model.config.default_voice == "default"


def test_model_engine_never_silently_falls_back_to_system_tts() -> None:
    """选了「模型服务」但地址没填时，必须报错——不能偷偷用系统音。"""
    backend = create_tts_from_settings(_FakeSettings({"voice.tts_backend": "model"}))
    assert isinstance(backend, ModelTTSBackend)
    ok, reason = backend.is_available()
    assert ok is False
    assert "地址" in reason
