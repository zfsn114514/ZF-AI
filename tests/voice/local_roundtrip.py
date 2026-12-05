"""One public utterance through actual local app services, without devices."""
import threading

import httpx

from nexus_ai.core.models import Character
from nexus_ai.db import Database
from nexus_ai.runtime.adapters import SqliteChatRepositoryAdapter
from nexus_ai.services.chat.service import ChatRequestDefaults, ChatServiceImpl
from nexus_ai.services.voice.asr import VoskBackend
from nexus_ai.services.voice.realtime import RealtimeCallbacks, RealtimeVoiceSession
from nexus_ai.services.voice.tts import SapiTTSBackend
from tests.voice.support import REAL_SPEECH_TEXT, FakePlayer, make_real_speech_pcm, make_service

OLLAMA = "http://127.0.0.1:11434"
MODEL = "qwen2.5:0.5b"


def run(home):
    # Inventory only: no pulls, redirects, proxies or credentials.
    with httpx.Client(trust_env=False, timeout=4) as client:
        tags = client.get(OLLAMA + "/api/tags").raise_for_status().json()["models"]
    assert MODEL in [m["name"] for m in tags if m.get("size", 0) > 0], f"Missing local {MODEL}"
    asr, tts = VoskBackend(), SapiTTSBackend()
    for backend in (asr, tts):
        ok, reason = backend.is_available()
        assert ok, reason
    pcm, _ = make_real_speech_pcm(REAL_SPEECH_TEXT)
    sink = FakePlayer()  # Records actual WAV bytes; never opens a device.
    voice, _ = make_service(asr, pcm, tts_backend=tts, player=sink, partial_interval_s=30)
    db = Database(home / "probe.sqlite")
    role = Character(id="voice-probe", name="星星", persona="用一句简短的中文回答。")
    db.characters.save(role)
    chat = ChatServiceImpl(SqliteChatRepositoryAdapter(db.messages, db.connections),
                           character_provider=db.characters.get,
                           defaults=ChatRequestDefaults(base_url=OLLAMA + "/v1", model_id=MODEL,
                                                        temperature=0, max_tokens=40))
    heard, replies, errors = [], [], []
    finished = threading.Event()

    def state_changed(state):
        if state == "listening" and replies and sink.played:
            finished.set()

    def failed(message):
        errors.append(message)
        finished.set()

    session = RealtimeVoiceSession(voice, chat, role.id, callbacks=RealtimeCallbacks(
        on_user_text=heard.append, on_reply_done=replies.append, on_error=failed, on_state=state_changed))
    try:
        assert session.start(), errors
        assert finished.wait(120), f"Timed out in {session.state}: heard={heard}, replies={replies}"
        assert not errors, errors
        assert len(heard) == len(replies) == 1
        return dict(input=REAL_SPEECH_TEXT, heard=heard[0], reply=replies[0], model=MODEL,
                    provider=OLLAMA, asr=asr.name, tts=tts.name, audio=sink.played.copy())
    finally:
        session.stop()
        voice.wait_idle()
        chat.shutdown()
        db.close()
