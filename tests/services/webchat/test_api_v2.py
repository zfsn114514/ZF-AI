"""``/api/v2``：新界面用到的 JSON 接口。"""
from __future__ import annotations

import json
from types import SimpleNamespace

from nexus_ai.core.models import JournalEntry, Memory
from nexus_ai.services.webchat.api_v2 import ApiV2, _persona_text


class _Character:
    def __init__(self, cid: str, name: str, persona: str = "") -> None:
        self.id = cid
        self.name = name
        self.persona = persona
        self.greeting = "你来啦"
        self.tags = ["温柔"]
        self.avatar_color = "#6ea8fe"
        self.avatar_path = ""
        self.model_id = "qwen"
        self.voice_name = ""
        self.created_at = "2026-01-01T00:00:00"
        self.updated_at = "2026-01-01T00:00:00"


class _Characters:
    def __init__(self) -> None:
        self.items = {
            "c1": _Character(
                "c1",
                "小满",
                json.dumps(
                    {"identity": "书店店主", "background": "在老街开店", "speech_style": "说话很慢"},
                    ensure_ascii=False,
                ),
            )
        }

    def list_characters(self):
        return list(self.items.values())

    def get_character(self, cid):
        return self.items.get(cid)

    def save_character(self, character):
        self.items[character.id] = character
        return character

    def delete_character(self, cid):
        self.items.pop(cid, None)


class _Chat:
    def get_history(self, cid):
        return [1, 2, 3]


class _Relationship:
    def get_with_user(self, cid):
        return SimpleNamespace(affinity=0.25, trust=0.6, stage="friend", interactions=7, last_interaction="")


class _Journal:
    def __init__(self) -> None:
        self.entries = [
            JournalEntry(
                id="j1",
                character_id="c1",
                entry_date="2026-12-05",
                content="今天下了雨。",
                mood="calm",
                source="auto",
            )
        ]

    def list_entries(self, cid, limit=30):
        return self.entries[:limit]

    def add_manual(self, cid, content):
        entry = JournalEntry(
            id="j2", character_id=cid, entry_date="2026-12-05", content=content, source="manual"
        )
        self.entries.insert(0, entry)
        return entry

    def delete_entry(self, entry_id):
        self.entries = [e for e in self.entries if e.id != entry_id]


class _MemoryService:
    def __init__(self) -> None:
        self.items = [
            Memory(id="m1", character_id="c1", content="他喜欢冰美式", kind="preference", importance=0.8)
        ]

    def list_memories(self, cid, kind=None):
        return list(self.items)

    def search(self, cid, keyword):
        return [m for m in self.items if keyword in m.content]

    def get_stats(self, cid):
        return {"total": len(self.items)}

    def count(self, cid):
        return len(self.items)

    def add_memory(self, cid, content, kind="fact", importance=0.5):
        memory = Memory(id="m2", character_id=cid, content=content, kind=kind, importance=importance)
        self.items.append(memory)
        return memory

    def update_memory(self, memory_id, content=None, kind=None, importance=None):
        memory = next(m for m in self.items if m.id == memory_id)
        if content is not None:
            memory.content = content
        if kind is not None:
            memory.kind = kind
        if importance is not None:
            memory.importance = importance
        return memory

    def delete_memory(self, memory_id):
        self.items = [m for m in self.items if m.id != memory_id]


class _Simulation:
    def list_events(self, cid, limit=50):
        return [SimpleNamespace(id="e1", character_id=cid, event_at="2026-12-05T10:00:00", summary="泡了杯茶", kind="activity")]


class _Settings:
    def __init__(self) -> None:
        self.values = {"chat.temperature": 0.7}
        self.backend_name = "json"

    def all_settings(self):
        return dict(self.values)

    def set(self, key, value):
        self.values[key] = value

    def flush(self):
        return None


class _Providers:
    def list_providers(self):
        return [
            SimpleNamespace(
                id="p1",
                name="Ollama",
                provider_type="ollama",
                base_url="http://127.0.0.1:11434/v1",
                model_id="qwen",
                enabled=True,
                api_key="",
            )
        ]


class _Services:
    def __init__(self) -> None:
        self.characters = _Characters()
        self.chat = _Chat()
        self.relationship = _Relationship()
        self.journal = _Journal()
        self.memory = _MemoryService()
        self.simulation = _Simulation()
        self.settings = _Settings()
        self.providers = _Providers()


class _App:
    def __init__(self) -> None:
        self._services = _Services()
        self.voice_bridge = _VoiceBridge()

    def status(self):
        return {"running": True, "port": 8777, "token_required": False, "lan": False}

    def media_url(self, path):
        return "/api/media?path=" + path


class _VoiceBridge:
    def __init__(self) -> None:
        self.started = ""

    def status(self):
        return {"running": False, "state": "idle", "lines": [], "partial": "", "level": 0}

    def start(self, character_id):
        self.started = character_id
        return {**self.status(), "running": True, "character_id": character_id}

    def stop(self):
        return self.status()

    def cancel_reply(self):
        return self.status()

    def launch_local_model(self):
        return {**self.status(), "launching": True}


class _Handler:
    def __init__(self) -> None:
        self.app = _App()
        self.payload = None
        self.status = 200
        self.body: dict = {}

    def _send_json(self, payload, status=200):
        self.payload = payload
        self.status = status

    def _read_json(self):
        return self.body


def _call(method: str, path: str, *, body=None, query=None, handler=None):
    handler = handler or _Handler()
    handler.body = body or {}
    api = ApiV2(handler)
    handled = api.dispatch(method, path, query or {})
    return handled, handler


def test_persona_json_becomes_readable_text():
    text = _persona_text('{"identity": "店主", "speech_style": "很慢"}')
    assert "店主" in text and "很慢" in text
    assert _persona_text("纯文本人格") == "纯文本人格"


def test_characters_carry_relationship_and_stats():
    handled, handler = _call("GET", "/api/v2/characters")
    assert handled
    character = handler.payload["characters"][0]
    assert character["name"] == "小满"
    assert "书店店主" in character["persona"]
    assert character["relationship"]["stage"] == "friend"
    assert character["stats"]["messages"] == 3
    assert character["stats"]["memories"] == 1


def test_character_save_and_delete():
    _, handler = _call("POST", "/api/v2/characters", body={"name": "新角色", "tags": ["a"]})
    assert handler.payload["character"]["name"] == "新角色"
    new_id = handler.payload["character"]["id"]
    _, handler = _call("DELETE", f"/api/v2/characters/{new_id}", handler=handler)
    assert handler.payload["deleted"] == new_id
    assert handler.app._services.characters.get_character(new_id) is None


def test_update_check_route(monkeypatch):
    from nexus_ai.services import update as update_service

    monkeypatch.setattr(
        update_service,
        "check_for_update",
        lambda current: {
            "current": current,
            "latest": "0.6.0",
            "has_update": True,
            "download_url": "https://github.com/o/r/releases/download/v0.6.0/setup.exe",
            "error": "",
        },
    )
    handled, handler = _call("GET", "/api/v2/update")
    assert handled and handler.payload["ok"] is True
    assert handler.payload["has_update"] is True
    assert handler.payload["latest"] == "0.6.0"


def test_update_open_route(monkeypatch):
    from nexus_ai.services import update as update_service

    opened = []
    monkeypatch.setattr(update_service, "open_external_url", opened.append)
    url = "https://github.com/o/r/releases/download/v0.6.0/setup.exe"
    handled, handler = _call("POST", "/api/v2/update/open", body={"url": url})
    assert handled and handler.payload["opened"] == url
    assert opened == [url]

    _, handler = _call("GET", "/api/v2/journal", query={"character_id": ["c1"]})
    assert handler.payload["entries"][0]["date"] == "2026-12-05"
    _, handler = _call("POST", "/api/v2/journal", body={"character_id": "c1", "content": "补写"})
    assert handler.payload["entry"]["source"] == "manual"


def test_memories_add_update_delete():
    _, handler = _call("GET", "/api/v2/memories", query={"character_id": ["c1"], "q": ["冰美式"]})
    assert len(handler.payload["memories"]) == 1
    _, handler = _call(
        "POST",
        "/api/v2/memories",
        body={"character_id": "c1", "content": "怕冷", "kind": "fact"},
        handler=handler,
    )
    mid = handler.payload["memory"]["id"]
    _, handler = _call("PATCH", f"/api/v2/memories/{mid}", body={"importance": 0.9}, handler=handler)
    assert handler.payload["memory"]["importance"] == 0.9
    _, handler = _call("DELETE", f"/api/v2/memories/{mid}", handler=handler)
    assert handler.payload["deleted"] == mid


def test_timeline_merges_events_and_journal():
    _, handler = _call("GET", "/api/v2/timeline", query={"character_id": ["c1"]})
    kinds = {event["kind"] for event in handler.payload["events"]}
    titles = [event["title"] for event in handler.payload["events"]]
    assert kinds == {"event", "journal"}
    assert "泡了杯茶" in titles
    assert handler.payload["relationship"]["trust"] == 0.6


def test_settings_expose_schema_and_groups():
    _, handler = _call("GET", "/api/v2/settings")
    assert handler.payload["values"]["chat.temperature"] == 0.7
    assert any(field["key"] == "chat.web_search" for field in handler.payload["schema"])
    assert handler.payload["groups"][0]["keys"]


def test_settings_put_validates_values():
    _, handler = _call("PUT", "/api/v2/settings", body={"values": {"chat.temperature": 1.7}})
    assert handler.payload["ok"] is True
    assert 0 <= handler.payload["applied"]["chat.temperature"] <= 2


def test_providers_masked_key():
    _, handler = _call("GET", "/api/v2/providers")
    provider = handler.payload["providers"][0]
    assert provider["name"] == "Ollama"
    assert provider["has_key"] is False


def test_unknown_route_is_not_handled():
    handled, _ = _call("GET", "/api/v2/nope")
    assert handled is False


def test_voice_status_and_start():
    _, handler = _call("GET", "/api/v2/voice/status")
    assert handler.payload["state"] == "idle"

    _, handler = _call(
        "POST", "/api/v2/voice/start", body={"character_id": "c1"}, handler=handler
    )
    assert handler.payload["running"] is True
    assert handler.app.voice_bridge.started == "c1"

    _, handler = _call("POST", "/api/v2/voice/stop", handler=handler)
    assert handler.payload["running"] is False


def test_voice_unknown_action():
    _, handler = _call("POST", "/api/v2/voice/nope")
    assert handler.status == 404
