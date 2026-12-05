"""Explicit opt-in: py -3.14 -m pytest -q -s tests/voice/accept_local_roundtrip.py

Requires Windows SAPI, installed Chinese Vosk assets and Ollama qwen2.5:0.5b.
Failure is not converted to a skip or to a simulated model result.
"""
import io
import json
import sqlite3
import wave

from tests.voice import local_roundtrip as probe


def test_offline_voice_roundtrip(_isolated_home):
    result = probe.run(_isolated_home)
    heard, reply = result["heard"], result["reply"]
    assert heard == result["input"].translate(str.maketrans("", "", "，。")), heard
    assert reply.strip()
    with sqlite3.connect(_isolated_home / "probe.sqlite") as db:
        rows = db.execute("SELECT role,content FROM chat_messages WHERE character_id=? ORDER BY rowid",
                          ("voice-probe",)).fetchall()
    assert rows == [("user", heard), ("assistant", reply)]
    chunks = result.pop("audio")
    assert chunks, "silent sink received no speech"
    samples = []
    for index, audio in enumerate(chunks):
        with wave.open(io.BytesIO(audio)) as wav:
            pcm = wav.readframes(wav.getnframes())
            assert wav.getsampwidth() == 2 and any(pcm), "not non-silent signed PCM16"
            samples.append({"frames": wav.getnframes(), "rate": wav.getframerate(), "bytes": len(audio)})
        (_isolated_home / f"reply-{index}.wav").write_bytes(audio)
    evidence = dict(result, persisted=rows, audio=samples, profile=str(_isolated_home))
    report = json.dumps(evidence, ensure_ascii=False, indent=2)
    (_isolated_home / "evidence.json").write_text(report, encoding="utf-8")
    print(report)
