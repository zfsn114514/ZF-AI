"""对话前上下文组装 + 对话后处理的测试。

用假 stream_chat 拦截请求，避免真实网络。
"""
import threading
import time

import pytest

from nexus_ai.core.models import Character, Memory
from nexus_ai.services.chat import service as chat_service_module
from nexus_ai.services.chat.service import ChatRequestDefaults, ChatServiceImpl


@pytest.fixture()
def captured_request(monkeypatch):
    """拦截 stream_chat，记录发给模型的请求。"""
    box = {}

    def fake_stream_chat(request, options, on_chunk, cancel_check=None):
        box["request"] = request
        on_chunk("好的")
        return "好的"

    monkeypatch.setattr(chat_service_module, "stream_chat", fake_stream_chat)
    return box


def _service(**kwargs):
    defaults = ChatRequestDefaults(
        base_url="http://model.local/v1",
        api_key="k",
        model_id="m",
    )
    kwargs.setdefault("character_provider", lambda cid: Character(id=cid, name="小语", persona="安静"))
    return ChatServiceImpl(defaults=defaults, **kwargs)


def _wait(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class _MemoryService:
    def __init__(self, memories=None):
        self._memories = memories or []
        self.extracted = []
        self.remembered = []

    def list_memories(self, character_id, kind=None):
        return list(self._memories)

    def extract_candidates(self, character_id, limit=20):
        self.extracted.append((character_id, limit))
        return [Memory(id="", character_id=character_id, content="我喜欢猫", kind="preference", importance=0.7)]

    def remember_many(self, character_id, candidates):
        self.remembered.append((character_id, list(candidates)))
        return list(candidates)


class _BrokenMemoryService(_MemoryService):
    def extract_candidates(self, character_id, limit=20):
        raise RuntimeError("提取失败")


class _Relationship:
    def __init__(self):
        self.applied = []

    def estimate_sentiment(self, text):
        return 0.5

    def apply_interaction(self, character_id, target_id, sentiment=None):
        self.applied.append((character_id, target_id, sentiment))


class _BrokenRelationship(_Relationship):
    def apply_interaction(self, character_id, target_id, sentiment=None):
        raise RuntimeError("关系更新失败")


class _Journal:
    def __init__(self):
        self.appended = []

    def append_turn(self, character_id, user_text, assistant_text, virtual_now):
        self.appended.append((character_id, user_text, assistant_text, virtual_now))


class _Simulation:
    def __init__(self):
        self.ticked = []

    def now(self, character_id):
        return "2026-11-21T10:00:00"

    def tick(self, character_id):
        self.ticked.append(character_id)
        return []


# ---------------------------------------------------------------------------
# 对话前：注入
# ---------------------------------------------------------------------------
def test_request_payload_contains_memory_section(captured_request):
    memory = _MemoryService(
        [Memory(id="m1", character_id="c1", content="用户对花生过敏", kind="preference", importance=0.9)]
    )
    svc = _service(memory_service=memory)
    done = threading.Event()
    svc.send_message(
        "c1", [], "今天吃什么？",
        on_chunk=lambda d: None,
        on_finished=lambda m: done.set(),
        on_error=lambda e: None,
    )
    assert done.wait(3)
    content = captured_request["request"].messages[0]["content"]
    assert "【关于用户的记忆】" in content
    assert "- [偏好] 用户对花生过敏" in content


def test_request_payload_contains_relationship_section(captured_request):
    class _Rel:
        def get_relationship(self, character_id, user_id):
            return {"stage": "老友"}

    svc = _service(relationship_service=_Rel())
    done = threading.Event()
    svc.send_message(
        "c1", [], "在吗",
        on_chunk=lambda d: None,
        on_finished=lambda m: done.set(),
        on_error=lambda e: None,
    )
    assert done.wait(3)
    assert "【与用户的关系】" in captured_request["request"].messages[0]["content"]


def test_request_still_sent_when_memory_service_broken(captured_request):
    class _Broken:
        def list_memories(self, character_id, kind=None):
            raise RuntimeError("炸了")

    svc = _service(memory_service=_Broken())
    done = threading.Event()
    errors = []
    svc.send_message(
        "c1", [], "你好",
        on_chunk=lambda d: None,
        on_finished=lambda m: done.set(),
        on_error=errors.append,
    )
    assert done.wait(3)
    assert not errors
    assert captured_request["request"].messages  # 请求照常发出


def test_history_turns_setting_limits_history(captured_request):
    class _Settings:
        def get(self, key, default=None):
            return {"chat.history_turns": 2}.get(key, default)

    history = []
    for i in range(6):
        history.append(_msg("user", f"u{i}"))
        history.append(_msg("assistant", f"a{i}"))

    svc = _service(settings=_Settings())
    done = threading.Event()
    svc.send_message(
        "c1", history, "最新",
        on_chunk=lambda d: None,
        on_finished=lambda m: done.set(),
        on_error=lambda e: None,
    )
    assert done.wait(3)
    contents = [m["content"] for m in captured_request["request"].messages]
    assert "u4" in contents and "a5" in contents
    assert "u0" not in contents


def _msg(role, content):
    from nexus_ai.core.models import ChatMessage

    return ChatMessage(id=content, role=role, content=content)


# ---------------------------------------------------------------------------
# 对话后：提取 / 关系 / 日记 / 事件
# ---------------------------------------------------------------------------
def test_post_turn_extracts_memory_and_updates_relationship(captured_request):
    memory = _MemoryService()
    relation = _Relationship()
    svc = _service(memory_service=memory, relationship_service=relation)
    done = threading.Event()
    svc.send_message(
        "c1", [], "我喜欢猫",
        on_chunk=lambda d: None,
        on_finished=lambda m: done.set(),
        on_error=lambda e: None,
    )
    assert done.wait(3)
    assert _wait(lambda: relation.applied)
    assert memory.extracted and memory.extracted[0] == ("c1", 5)
    assert memory.remembered


def test_post_turn_failures_are_isolated(captured_request):
    memory = _BrokenMemoryService()
    relation = _Relationship()
    svc = _service(memory_service=memory, relationship_service=relation)
    done = threading.Event()
    svc.send_message(
        "c1", [], "你好",
        on_chunk=lambda d: None,
        on_finished=lambda m: done.set(),
        on_error=lambda e: None,
    )
    assert done.wait(3)
    # 记忆提取失败，但关系更新照常执行
    assert _wait(lambda: relation.applied)


def test_relationship_failure_does_not_break_memory(captured_request):
    memory = _MemoryService()
    relation = _BrokenRelationship()
    svc = _service(memory_service=memory, relationship_service=relation)
    done = threading.Event()
    svc.send_message(
        "c1", [], "你好",
        on_chunk=lambda d: None,
        on_finished=lambda m: done.set(),
        on_error=lambda e: None,
    )
    assert done.wait(3)
    assert _wait(lambda: memory.remembered)


def test_auto_extract_disabled_skips_remember(captured_request):
    class _Settings:
        def get(self, key, default=None):
            return {"memory.auto_extract": False}.get(key, default)

    memory = _MemoryService()
    svc = _service(memory_service=memory, settings=_Settings())
    done = threading.Event()
    svc.send_message(
        "c1", [], "你好",
        on_chunk=lambda d: None,
        on_finished=lambda m: done.set(),
        on_error=lambda e: None,
    )
    assert done.wait(3)
    assert _wait(lambda: memory.extracted)
    time.sleep(0.1)
    assert not memory.remembered


def test_journal_and_simulation_invoked_after_turn(captured_request):
    """一轮对话之后：日记与虚拟时间都要被推进。

    日记现在是**按小时汇总**的（避免逐轮生成空洞记录），所以在一轮结束时
    它还在缓冲区里；会话收尾（``shutdown()``）时才会写出去——这也正是
    "退出前不丢对话"的保证。
    """
    journal = _Journal()
    simulation = _Simulation()
    svc = _service(journal_service=journal, simulation_service=simulation)
    done = threading.Event()
    svc.send_message(
        "c1", [], "你好呀",
        on_chunk=lambda d: None,
        on_finished=lambda m: done.set(),
        on_error=lambda e: None,
    )
    assert done.wait(3)
    assert _wait(lambda: simulation.ticked)
    svc.shutdown()
    assert journal.appended, "会话收尾时应当把缓冲的对话写进日记"
    assert journal.appended[0][0] == "c1"
    assert journal.appended[0][3] == "2026-11-21T10:00:00"
