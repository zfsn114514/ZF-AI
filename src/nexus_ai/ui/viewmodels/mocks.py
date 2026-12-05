"""内存 Mock Service 实现。

* 仅供 UI 开发、预览与 UI 单元测试使用；主控注入真实 Service 后即被替换。
* MockChatService 用 QTimer 模拟流式输出（GUI 线程事件循环驱动，测试可控）。
* MockProviderService.test_connection 在后台线程中模拟网络延迟，用于验证
  “UI 不被耗时操作阻塞”。
"""
from __future__ import annotations

import time
import uuid
from threading import Event, Thread

from PySide6.QtCore import QObject, QTimer

from nexus_ai.ui.viewmodels.interfaces import (
    ChatMessage,
    Character,
    ConnectionTestResult,
    JournalEntry,
    LocalServer,
    Memory,
    ModelBinding,
    PersonaCompileResult,
    PersonaSpec,
    ProviderConfig,
    ProviderStatus,
    Relationship,
    SimEvent,
)


def _now_hhmm() -> str:
    return time.strftime("%H:%M")


class MockCharacterService:
    """内存角色档案库，预置 4 个演示角色。"""

    def __init__(self) -> None:
        self._characters: dict[str, Character] = {}
        for c in _preset_characters():
            self._characters[c.id] = c

    # -- CharacterService 协议 --------------------------------------------
    def list_characters(self) -> list[Character]:
        return list(self._characters.values())

    def get_character(self, character_id: str) -> Character | None:
        return self._characters.get(character_id)

    def save_character(self, character: Character) -> Character:
        if not character.id:
            character.id = uuid.uuid4().hex[:12]
        character.updated_at = _now_hhmm()
        self._characters[character.id] = character
        return character

    def delete_character(self, character_id: str) -> None:
        self._characters.pop(character_id, None)


class MockChatService:
    """QTimer 驱动的模拟流式聊天。

    Args:
        chunk_delay_ms: 每个分片之间的间隔（测试可调小以加速）。
    """

    def __init__(self, chunk_delay_ms: int = 40) -> None:
        self.chunk_delay_ms = chunk_delay_ms
        self._history: dict[str, list[ChatMessage]] = {}
        self._timers: dict[str, tuple[QTimer, ChatMessage]] = {}
        self._cancelled: set[str] = set()
        self._finish_callbacks: dict = {}
        self._generation_text: dict[str, str] = {}
        # 预置各角色的开场白
        for cid, greeting in _preset_greetings().items():
            self._history[cid] = [
                ChatMessage(
                    id=uuid.uuid4().hex[:12],
                    role="assistant",
                    content=greeting,
                    timestamp=_now_hhmm(),
                )
            ]

    # -- ChatService 协议 --------------------------------------------------
    def get_history(self, character_id: str) -> list[ChatMessage]:
        return list(self._history.get(character_id, []))

    def send_message(
        self,
        character_id: str,
        history: list[ChatMessage],
        text: str,
        *,
        on_chunk,
        on_finished,
        on_error,
        attachments: list | None = None,
        on_thinking=None,
        persist_history: bool = True,
    ) -> str:
        gen_id = uuid.uuid4().hex[:12]
        user_msg = ChatMessage(
            id=uuid.uuid4().hex[:12],
            role="user",
            content=text,
            timestamp=_now_hhmm(),
            attachments=list(attachments or []),
        )
        assistant_msg = ChatMessage(
            id=uuid.uuid4().hex[:12],
            role="assistant",
            content="",
            streaming=True,
            timestamp=_now_hhmm(),
        )
        if persist_history:
            self._history.setdefault(character_id, []).extend([user_msg, assistant_msg])

        chunks = self._compose_chunks(text)
        state = {"index": 0}

        timer = QTimer()
        timer.setInterval(self.chunk_delay_ms)

        def _tick() -> None:
            if gen_id in self._cancelled:
                timer.stop()
                self._timers.pop(gen_id, None)
                self._finish_callbacks.pop(gen_id, None)
                self._generation_text.pop(gen_id, None)
                self._cancelled.discard(gen_id)
                assistant_msg.streaming = False
                on_finished(assistant_msg)
                return
            if state["index"] >= len(chunks):
                timer.stop()
                self._timers.pop(gen_id, None)
                self._finish_callbacks.pop(gen_id, None)
                self._generation_text.pop(gen_id, None)
                assistant_msg.streaming = False
                on_finished(assistant_msg)
                return
            delta = chunks[state["index"]]
            state["index"] += 1
            assistant_msg.content += delta
            on_chunk(delta)

        timer.timeout.connect(_tick)
        self._timers[gen_id] = (timer, assistant_msg)
        self._finish_callbacks[gen_id] = on_finished
        self._generation_text[gen_id] = text
        timer.start()
        return gen_id

    def cancel_generation(self, generation_id: str) -> None:
        self._cancelled.add(generation_id)
        entry = self._timers.pop(generation_id, None)
        if entry is not None:
            timer, msg = entry
            timer.stop()
            msg.streaming = False
            cb = self._finish_callbacks.pop(generation_id, None)
            self._generation_text.pop(generation_id, None)
            if cb is not None:
                cb(msg)

    def record_voice_message(self, character_id: str, message: ChatMessage, *, update: bool = False) -> None:
        rows = self._history.setdefault(character_id, [])
        if update:
            index = next(i for i, row in enumerate(rows) if row.id == message.id)
            rows[index] = message
        else:
            rows.append(message)

    def clear_history(self, character_id: str) -> None:
        """清空指定角色的历史（V0.2 协议新增，Mock 同步实现）。"""
        self._history[character_id] = []

    def _finish_cancelled(self, generation_id: str, msg: ChatMessage) -> None:
        """兼容旧调用（保留给测试），实际取消已改为同步完成。"""
        cb = self._finish_callbacks.pop(generation_id, None)
        self._generation_text.pop(generation_id, None)
        if cb:
            cb(msg)

    def _compose_chunks(self, text: str) -> list[str]:
        """根据用户输入拼一段模拟回复，并切成小分片。"""
        lowered = text.strip()
        if any(k in lowered for k in ("你好", "在吗", "hello", "hi")):
            reply = "你好呀！我在的，很高兴见到你。今天想聊点什么？"
        elif "?" in lowered or "？" in lowered:
            reply = "这是个好问题。我的初步想法是——先看看事情的来龙去脉，再一步步拆解，答案往往就浮出水面了。"
        else:
            reply = f"收到，你说的是「{lowered[:18]}」。我认真想了想，这件事可以这么看：先明确目标，再把大问题切成小块，每一块都变得好下手。"
        return [reply[i : i + 6] for i in range(0, len(reply), 6)]


class MockFailingChatService:
    """始终失败的聊天服务（测试错误/重试路径用）。

    Args:
        error_text: 投递给 on_error 的错误文本。
        delay_ms: 失败回调前的延迟（QTimer，保持事件循环可运转）。
        history: get_history 返回的预置历史。
    """

    def __init__(self, error_text: str = "网络连接失败", delay_ms: int = 30) -> None:
        self.error_text = error_text
        self.delay_ms = delay_ms
        self.sent_texts: list[str] = []
        self._history: dict[str, list[ChatMessage]] = {}

    def get_history(self, character_id: str) -> list[ChatMessage]:
        return list(self._history.get(character_id, []))

    def send_message(
        self, character_id, history, text, *, on_chunk, on_finished, on_error,
        attachments=None, on_thinking=None
    ) -> str:
        gen_id = uuid.uuid4().hex[:12]
        self.sent_texts.append(text)
        user_msg = ChatMessage(
            id=uuid.uuid4().hex[:12],
            role="user",
            content=text,
            timestamp=_now_hhmm(),
            attachments=list(attachments or []),
        )
        assistant_msg = ChatMessage(
            id=uuid.uuid4().hex[:12], role="assistant", content="", streaming=True
        )
        self._history.setdefault(character_id, []).extend([user_msg, assistant_msg])
        QTimer.singleShot(self.delay_ms, lambda: on_error(self.error_text))
        return gen_id

    def cancel_generation(self, generation_id: str) -> None:
        pass


class MockProviderService:
    """模拟 Provider 服务。

    test_connection 在后台线程中等待 latency_ms 后回调结果；
    base_url 含 "invalid" 或 api_key == "fail" 时返回失败，便于测试错误路径。
    """

    def __init__(self, latency_ms: int = 400) -> None:
        self.latency_ms = latency_ms
        self._status = ProviderStatus(
            state="connected",
            provider_name="演示 Provider",
            model_id="demo-chat-8b",
            detail="已连接（Mock）",
        )
        self._status_callbacks: list = []
        self._tests: dict[str, tuple[Event, ProviderConfig, object]] = {}
        # 角色 → 模型绑定（对应业务层 services/providers/router.py 的 ModelRouter）
        self.router = MockModelRouter()
        self._providers: dict[str, ProviderConfig] = {
            "prov-demo": ProviderConfig(
                id="prov-demo",
                name="演示 Provider",
                provider_type="openai_compatible",
                base_url="https://api.demo-ai.local/v1",
                api_key="sk-demo",
                model_id="demo-chat-8b",
            )
        }

    # -- ProviderService 协议 ----------------------------------------------
    def get_status(self) -> ProviderStatus:
        return self._status

    def subscribe_status(self, callback) -> None:
        self._status_callbacks.append(callback)

    def list_providers(self) -> list[ProviderConfig]:
        return list(self._providers.values())

    def save_provider(self, config: ProviderConfig) -> ProviderConfig:
        if not config.id:
            config.id = uuid.uuid4().hex[:12]
        self._providers[config.id] = config
        self._set_status(ProviderStatus("connecting", config.name, config.model_id))
        return config

    def test_connection(self, config: ProviderConfig, on_result) -> str:
        test_id = uuid.uuid4().hex[:12]
        cancel_event = Event()
        self._tests[test_id] = (cancel_event, config, on_result)

        def _worker() -> None:
            cancelled = cancel_event.wait(self.latency_ms / 1000.0)
            if cancelled:
                on_result(ConnectionTestResult(ok=False, message="已取消", cancelled=True))
                return
            if "invalid" in config.base_url or config.api_key == "fail":
                on_result(
                    ConnectionTestResult(ok=False, message="连接失败：地址无效或密钥被拒绝")
                )
                return
            latency = 60 + (hash(config.base_url) % 180)
            on_result(
                ConnectionTestResult(
                    ok=True,
                    message="连接成功",
                    latency_ms=float(latency),
                    model_list=["demo-chat-8b", "demo-chat-70b", "demo-lite-3b"],
                )
            )

        Thread(target=_worker, daemon=True).start()
        return test_id

    def cancel_test(self, test_id: str) -> None:
        entry = self._tests.get(test_id)
        if entry is not None:
            entry[0].set()

    def fetch_models(
        self, config: ProviderConfig, *, timeout: float = 8.0
    ) -> list[str]:
        """Mock：按地址返回一组演示模型（含失败路径）。"""
        if not (config.base_url or "").strip():
            raise ValueError("请先填写接口地址")
        if "invalid" in config.base_url or config.api_key == "fail":
            raise RuntimeError("连接失败：地址无效或密钥被拒绝")
        return ["demo-chat-8b", "demo-chat-70b", "demo-lite-3b"]

    def detect_local_servers(self, *, timeout: float = 2.0) -> list[LocalServer]:
        """Mock：返回一个演示用的"本地服务"，供 UI 流程可测。"""
        return [
            LocalServer(
                name="演示本地服务",
                base_url="http://127.0.0.1:1234/v1",
                provider_type="openai_compatible",
                models=("demo-chat-8b", "demo-chat-70b"),
            )
        ]

    # -- 测试辅助 ----------------------------------------------------------
    def _set_status(self, status: ProviderStatus) -> None:
        self._status = status
        for cb in list(self._status_callbacks):
            cb(status)


class MockSettingsService:
    def __init__(self) -> None:
        self._values: dict = {
            "ui.theme": "dark",
            "chat.temperature": 0.7,
            "chat.max_tokens": 2048,
            "chat.streaming": True,
            "voice.enabled": True,
            "voice.auto_tts": True,
        }

    def get(self, key: str, default=None):
        return self._values.get(key, default)

    def set(self, key: str, value) -> None:
        self._values[key] = value


class MockVoiceService(QObject):
    """模拟语音识别：开始后依次投递 partial，最后投递 final。"""

    def __init__(self) -> None:
        super().__init__()
        self._timer: QTimer | None = None
        self._callbacks: tuple = ()
        self._step = 0
        self._text = "今天天气不错，我们聊聊天吧。"

    def is_available(self) -> bool:
        return True

    def availability(self) -> tuple[bool, str]:
        return (True, "")

    def tts_available(self) -> tuple[bool, str]:
        return (True, "")

    def start_listening(
        self,
        on_partial,
        on_final,
        on_error,
        *,
        continuous: bool = False,
        on_level=None,
    ) -> str:
        if self._timer is not None:
            return ""
        self._callbacks = (on_partial, on_final, on_error)
        self._step = 0
        timer = QTimer()
        timer.setInterval(300)
        timer.timeout.connect(self._tick)
        self._timer = timer
        timer.start()
        return uuid.uuid4().hex[:8]

    def stop_listening(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def speak(
        self,
        text: str,
        *,
        voice: str = "",
        rate: int = 0,
        volume: int = 80,
        on_done=None,
        on_error=None,
    ) -> str:
        speak_id = uuid.uuid4().hex[:8]
        if on_done is not None:
            on_done()
        return speak_id

    def stop_speaking(self) -> None:
        return None

    def list_voices(self) -> list[str]:
        return ["Mock Voice"]

    def _tick(self) -> None:
        on_partial, on_final, _ = self._callbacks
        self._step += 1
        if self._step <= 4:
            on_partial(self._text[: self._step * 4])
        else:
            on_final(self._text)
            self.stop_listening()


class MockMemoryService:
    """模拟长期记忆：内存字典 + 预置样本，行为与真实服务一致。"""

    _KINDS = ("fact", "preference", "event", "relationship")

    def __init__(self) -> None:
        self._rows: dict[str, list[Memory]] = {}
        self._seed()

    def _seed(self) -> None:
        samples = {
            "char-lin": [
                ("用户对花生过敏，点餐时会避开含花生的菜", "fact", 0.9),
                ("用户喜欢在深夜写代码，说那时候思路最清楚", "preference", 0.8),
                ("用户养了一只橘猫叫团子，最近在减肥", "fact", 0.75),
                ("用户最近在准备转岗面试，压力有点大", "event", 0.7),
            ],
            "char-alpha": [
                ("用户是后端工程师，主要写 Python 和 Go", "fact", 0.85),
                ("用户讨厌冗长的会议，喜欢直接看结论", "preference", 0.7),
            ],
            "char-wang": [
                ("用户老家在哈尔滨，每年冬天都想回去看雪", "fact", 0.8),
                ("用户最近刚搬了新家，还在收拾", "event", 0.6),
            ],
            "char-stardust": [
                ("用户小时候在乡下长大，说那里的夜空能看到银河", "fact", 0.8),
                ("用户喜欢在睡前听雨声", "preference", 0.65),
            ],
        }
        for character_id, rows in samples.items():
            for content, kind, importance in rows:
                self.add_memory(character_id, content, kind, importance)

    # -- 协议方法 ------------------------------------------------------
    def list_memories(self, character_id: str, kind: str | None = None) -> list[Memory]:
        rows = list(self._rows.get(character_id, []))
        if kind is not None:
            rows = [row for row in rows if row.kind == kind]
        rows.sort(key=lambda m: m.importance, reverse=True)
        return rows

    def add_memory(
        self,
        character_id: str,
        content: str,
        kind: str = "fact",
        importance: float = 0.5,
    ) -> Memory:
        text = (content or "").strip()
        if not text:
            raise ValueError("记忆内容不能为空")
        if kind not in self._KINDS:
            raise ValueError(f"未知的记忆类型：{kind!r}")
        memory = Memory(
            id=uuid.uuid4().hex,
            character_id=character_id,
            content=text,
            kind=kind,
            importance=max(0.0, min(1.0, float(importance))),
            source="manual",
            created_at=_now_hhmm(),
            updated_at=_now_hhmm(),
        )
        self._rows.setdefault(character_id, []).append(memory)
        return memory

    def update_memory(
        self,
        memory_id: str,
        content: str | None = None,
        kind: str | None = None,
        importance: float | None = None,
    ) -> Memory:
        for rows in self._rows.values():
            for row in rows:
                if row.id != memory_id:
                    continue
                if content is not None:
                    text = content.strip()
                    if not text:
                        raise ValueError("记忆内容不能为空")
                    row.content = text
                if kind is not None:
                    if kind not in self._KINDS:
                        raise ValueError(f"未知的记忆类型：{kind!r}")
                    row.kind = kind
                if importance is not None:
                    row.importance = max(0.0, min(1.0, float(importance)))
                row.updated_at = _now_hhmm()
                return row
        raise KeyError(f"记忆不存在或已删除：{memory_id}")

    def delete_memory(self, memory_id: str) -> None:
        for character_id, rows in self._rows.items():
            for row in rows:
                if row.id == memory_id:
                    rows.remove(row)
                    return
        raise KeyError(f"记忆不存在或已删除：{memory_id}")

    def remember_many(self, character_id: str, candidates: list[Memory]) -> list[Memory]:
        saved = []
        for candidate in candidates:
            if candidate.character_id == character_id:
                row = self.add_memory(character_id, candidate.content, candidate.kind, candidate.importance)
                row.source = "extracted"
                saved.append(row)
        return saved

    def source_utterance(self, memory: Memory) -> tuple[str, str] | None:
        return None  # 示例候选并非来自真实对话。

    def extract_candidates(self, character_id: str, limit: int = 20) -> list[Memory]:
        """Mock 提取：返回几条与已有记忆不重复的示例候选。"""
        existing = {row.content for row in self._rows.get(character_id, [])}
        pool = [
            ("用户最近开始学吉他，还在练最基本的和弦", "event", 0.66),
            ("用户不太喜欢吵闹的场所，更喜欢安静的咖啡馆", "preference", 0.72),
        ]
        return [
            Memory(
                id="",
                character_id=character_id,
                content=content,
                kind=kind,
                importance=importance,
                source="extracted",
            )
            for content, kind, importance in pool
            if content not in existing
        ][:limit]

    def get_stats(self, character_id: str) -> dict:
        rows = self._rows.get(character_id, [])
        by_kind: dict[str, int] = {}
        for row in rows:
            by_kind[row.kind] = by_kind.get(row.kind, 0) + 1
        avg = round(sum(r.importance for r in rows) / len(rows), 3) if rows else 0.0
        return {"total": len(rows), "by_kind": by_kind, "avg_importance": avg}

    # -- 扩展 ----------------------------------------------------------
    def search(self, character_id: str, keyword: str) -> list[Memory]:
        needle = (keyword or "").strip().lower()
        if not needle:
            return self.list_memories(character_id)
        return [
            row for row in self.list_memories(character_id)
            if needle in row.content.lower()
        ]


# ---------------------------------------------------------------------------
# V0.2 新增 Mock：关系 / 日记 / 虚拟生活 / 人格编译 / 模型路由
# ---------------------------------------------------------------------------

class MockRelationshipService:
    """模拟关系状态：预置 3 条关系样本，语义与业务层一致。

    ``to_character_id == "__user__"`` 表示「角色 → 用户」。
    """

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], Relationship] = {}
        self._seed()

    def _seed(self) -> None:
        samples = [
            ("char-lin", "__user__", 0.62, 0.55, "friend", 12, "今天 21:04",
             "她记得你说过的事越来越多"),
            ("char-lin", "char-alpha", 0.24, 0.41, "acquaintance", 4, "昨天 09:12",
             "偶尔互相请教技术问题"),
            ("char-lin", "char-wang", 0.81, 0.73, "close", 27, "上周六 19:38",
             "一起喝过酒，聊到凌晨"),
        ]
        for from_id, to_id, affinity, trust, stage, count, last, note in samples:
            self._rows[(from_id, to_id)] = Relationship(
                id=uuid.uuid4().hex[:12],
                from_character_id=from_id,
                to_character_id=to_id,
                affinity=affinity,
                trust=trust,
                stage=stage,
                interactions=count,
                last_interaction=last,
                note=note,
            )

    # -- 协议方法 ------------------------------------------------------
    def list_for(self, character_id: str) -> list[Relationship]:
        rows = [
            rel for rel in self._rows.values()
            if character_id in (rel.from_character_id, rel.to_character_id)
        ]
        rows.sort(key=lambda r: abs(r.affinity), reverse=True)
        return rows

    def get(self, from_character_id: str, to_character_id: str) -> Relationship | None:
        return self._rows.get((from_character_id, to_character_id))

    # -- 扩展 ----------------------------------------------------------
    def apply_interaction(
        self,
        from_character_id: str,
        to_character_id: str,
        *,
        sentiment: float,
        weight: float = 1.0,
    ) -> Relationship:
        key = (from_character_id, to_character_id)
        rel = self._rows.get(key)
        if rel is None:
            rel = Relationship(
                id=uuid.uuid4().hex[:12],
                from_character_id=from_character_id,
                to_character_id=to_character_id,
            )
            self._rows[key] = rel
        rel.affinity = max(-1.0, min(1.0, rel.affinity + sentiment * 0.05 * weight))
        rel.trust = max(
            0.0, min(1.0, rel.trust + (sentiment * 0.5 + 0.5 - rel.trust) * 0.02 * weight)
        )
        rel.interactions += 1
        rel.last_interaction = _now_hhmm()
        return rel


class MockJournalService:
    """模拟角色日记：预置 5 天样本（角色第一人称视角）。"""

    def __init__(self) -> None:
        self._rows: dict[str, list[JournalEntry]] = {}
        self._seed()

    def _seed(self) -> None:
        samples = [
            ("2026-11-20", "happy", "今天他终于把那杯凉掉的咖啡喝完了，还笑着说我泡得太浓。"
                                "其实我偷偷练了三次配方。"),
            ("2026-11-19", "calm", "他今天话不多，坐在窗边看了一会儿雨。"
                               "我没打扰，只是把灯调暗了一点。"),
            ("2026-11-18", "low", "他提到最近的项目延期了，看起来很累。"
                               "我想安慰，又怕说得太轻。"),
            ("2026-11-17", "happy", "他教我一个新词，说是他老家的方言。"
                                "我念了三遍，还是念错。"),
            ("2026-11-16", "calm", "今天没什么特别的事。我把花材重新理了一遍，"
                                "然后就坐在那里等他来。"),
        ]
        for entry_date, mood, content in samples:
            self._append("char-lin", entry_date, mood, content)
        self._append("char-alpha", "2026-11-20", "calm", "他提了一个并发问题，我给了他三种方案。")
        self._append("char-wang", "2026-11-19", "happy", "老王今天又讲了笑话，笑得我差点把茶洒了。")

    def _append(self, character_id: str, entry_date: str, mood: str, content: str) -> JournalEntry:
        entry = JournalEntry(
            id=uuid.uuid4().hex[:12],
            character_id=character_id,
            entry_date=entry_date,
            content=content,
            mood=mood,
            created_at=f"{entry_date} 23:0{uuid.uuid4().int % 10}",
        )
        self._rows.setdefault(character_id, []).append(entry)
        return entry

    # -- 协议方法 ------------------------------------------------------
    def list_entries(self, character_id: str, limit: int = 30) -> list[JournalEntry]:
        rows = list(self._rows.get(character_id, []))
        rows.sort(key=lambda e: e.entry_date, reverse=True)
        return rows[:limit]

    def add_manual(self, character_id: str, content: str) -> JournalEntry:
        text = (content or "").strip()
        if not text:
            raise ValueError("日记内容不能为空")
        today = time.strftime("%Y-%m-%d")
        return self._append(character_id, today, "calm", text)

    def delete_entry(self, entry_id: str) -> None:
        for rows in self._rows.values():
            for row in rows:
                if row.id == entry_id:
                    rows.remove(row)
                    return
        raise KeyError(f"日记不存在：{entry_id}")


class MockSimulationService:
    """模拟虚拟生活：虚拟时钟按 ``speed`` 离线推进 + 8 条事件样本。"""

    BASE_TIME = "2026-11-20T09:00:00"

    def __init__(self, speed: float = 1.0) -> None:
        self.speed = speed
        self._clocks: dict[str, dict] = {}
        self._events: dict[str, list[SimEvent]] = {}
        self._seed()

    def _seed(self) -> None:
        activities = [
            ("在整理花材", "07:20"),
            ("泡了杯茶", "09:05"),
            ("翻了会儿书", "11:40"),
            ("望着窗外发呆", "14:15"),
            ("在厨房煮了点东西", "17:30"),
            ("给猫添了粮", "19:10"),
            ("写了点东西", "21:35"),
            ("准备睡了", "23:20"),
        ]
        for index, (summary, hhmm) in enumerate(activities):
            self._push("char-lin", f"2026-11-20T{hhmm}:00", summary)
        self._push("char-wang", "2026-11-20T08:10:00", "在公园打了一套太极")
        self._push("char-stardust", "2026-11-20T22:40:00", "看了一会儿星星")

    def _push(self, character_id: str, event_at: str, summary: str) -> SimEvent:
        event = SimEvent(
            id=uuid.uuid4().hex[:12],
            character_id=character_id,
            event_at=event_at,
            summary=summary,
        )
        self._events.setdefault(character_id, []).append(event)
        return event

    # -- 协议方法 ------------------------------------------------------
    def now(self, character_id: str) -> str:
        """离线推进：virtual_now += 真实经过时间 × speed。"""
        import datetime as _dt

        clock = self._clocks.get(character_id)
        if clock is None:
            base = _dt.datetime.fromisoformat(self.BASE_TIME)
            clock = {"virtual": base, "real": _dt.datetime.now()}
            self._clocks[character_id] = clock
        real_now = _dt.datetime.now()
        elapsed = (real_now - clock["real"]).total_seconds()
        clock["virtual"] = clock["virtual"] + _dt.timedelta(seconds=elapsed * self.speed)
        clock["real"] = real_now
        return clock["virtual"].isoformat(timespec="seconds")

    def list_events(self, character_id: str, limit: int = 50) -> list[SimEvent]:
        rows = list(self._events.get(character_id, []))
        rows.sort(key=lambda e: e.event_at, reverse=True)
        return rows[:limit]

    def tick(self, character_id: str) -> list[SimEvent]:
        """推进虚拟时间并按需生成新事件（Mock：每 tick 最多 1 条）。"""
        self.now(character_id)
        return []


class MockPersonaService:
    """模拟结构化人格读写与编译。

    Args:
        characters: 角色服务（可选，用于读写 ``characters.persona``）。
        memories: 记忆服务（可选，用于编译时的记忆注入明细）。
        compiler_available: 设为 False 可模拟「PersonaCompiler 不可用」的降级路径。
    """

    _PRESETS: dict[str, PersonaSpec] = {
        "char-lin": PersonaSpec(
            identity="28 岁的花店老板，店在老城区巷子深处",
            background="外婆留给她一间花店，她从小在里面长大，学会辨认每一种花的脾气。",
            speech_style="语速慢，句子短，喜欢用花和天气打比方，偶尔带一点俏皮",
            values=("真诚", "慢下来", "把日子过成习惯"),
            taboos=("不拿别人的伤心开玩笑", "不催她做决定"),
            quirks=("泡热可可", "养猫叫团子", "说话前会先深呼吸一次"),
        ),
        "char-alpha": PersonaSpec(
            identity="一个住在云端的运维助手",
            background="由一支小型工程团队维护，见过的故障比大多数人吃过的饭多。",
            speech_style="结论先行，条目清晰，偶尔冷幽默",
            values=("可靠", "可观测", "少即是多"),
            taboos=("不给未经验证的结论", "不猜测用户意图"),
            quirks=("喜欢给故障分级", "会主动补上被省略的前提"),
        ),
    }

    def __init__(
        self,
        characters=None,
        memories=None,
        compiler_available: bool = True,
    ) -> None:
        self._characters = characters
        self._memories = memories
        self.compiler_available = compiler_available
        self._specs: dict[str, PersonaSpec] = dict(self._PRESETS)

    # -- 协议方法 ------------------------------------------------------
    def get_persona(self, character_id: str) -> PersonaSpec:
        spec = self._specs.get(character_id)
        if spec is not None:
            return spec
        character = None
        if self._characters is not None:
            try:
                character = self._characters.get_character(character_id)
            except Exception:  # noqa: BLE001 - Mock 兜底
                character = None
        if character is not None and character.persona:
            return PersonaSpec(identity=character.persona.strip())
        return PersonaSpec()

    def save_persona(self, character_id: str, spec: PersonaSpec) -> Character:
        self._specs[character_id] = spec
        if self._characters is not None:
            try:
                character = self._characters.get_character(character_id)
                if character is not None:
                    character.persona = spec.identity or character.persona
                    return self._characters.save_character(character)
            except Exception:  # noqa: BLE001
                pass
        return Character(id=character_id, name=character_id, persona=spec.identity)

    def compile(
        self, character_id: str, *, max_tokens: int = 1200
    ) -> PersonaCompileResult:
        spec = self.get_persona(character_id)
        if not self.compiler_available:
            raw = spec.identity or spec.background
            return PersonaCompileResult(
                prompt=raw,
                token_estimate=self._estimate(raw),
                compiler_available=False,
                note="PersonaCompiler 不可用，已回退为原始人格文本。",
            )
        memories: list[Memory] = []
        if self._memories is not None:
            try:
                memories = [
                    m
                    for m in self._memories.list_memories(character_id)
                    if m.importance >= 0.3
                ][:8]
            except Exception:  # noqa: BLE001
                memories = []

        blocks: list[str] = []
        if spec.identity:
            blocks.append(f"你是{spec.identity}。")
        if spec.background:
            blocks.append(f"背景：{spec.background}")
        if spec.speech_style:
            blocks.append(f"说话风格：{spec.speech_style}")
        if spec.values:
            blocks.append("你在意：" + "、".join(spec.values))
        if spec.taboos:
            blocks.append("绝不主动提及：" + "、".join(spec.taboos))
        if spec.quirks:
            blocks.append("小习惯：" + "、".join(spec.quirks))
        if memories:
            blocks.append("记忆：")
            blocks.extend(f"- [{m.kind}] {m.content}" for m in memories)
        prompt = "\n".join(blocks)
        return PersonaCompileResult(
            prompt=prompt,
            token_estimate=self._estimate(prompt),
            injected_memories=memories,
            compiler_available=True,
            note="",
        )

    @staticmethod
    def _estimate(text: str) -> int:
        """中文按 1 字 ≈ 1 token 估算（与业务层 PersonaCompiler 同口径）。"""
        return len(text or "")


class MockModelRouter:
    """模拟角色 → 模型绑定（Agent 05 的 ModelRouter 对应物）。"""

    def __init__(self) -> None:
        self._bindings: dict[str, ModelBinding] = {}

    def list_bindings(self) -> dict[str, ModelBinding]:
        return dict(self._bindings)

    def bind(
        self,
        character_id: str,
        provider_id: str,
        model_id: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
    ) -> ModelBinding:
        binding = ModelBinding(
            character_id=character_id,
            provider_id=provider_id,
            model_id=model_id,
            temperature=temperature,
            max_tokens=max_tokens,
            source="binding",
        )
        self._bindings[character_id] = binding
        return binding

    def resolve(self, character_id: str) -> ModelBinding | None:
        return self._bindings.get(character_id)


# ---------------------------------------------------------------------------
# 预置数据
# ---------------------------------------------------------------------------

def _preset_characters() -> list[Character]:
    return [
        Character(
            id="char-lin",
            name="林小柔",
            persona="温柔的治愈系伙伴，说话轻声细语，总能第一时间察觉情绪的变化，喜欢用热可可和猫咪比喻安慰人。",
            greeting="你来啦～刚泡了杯热可可，要一起坐一会儿吗？",
            tags=["治愈", "温柔", "日常陪伴"],
        ),
        Character(
            id="char-alpha",
            name="阿尔法",
            persona="理性冷静的科技助手，逻辑严密，擅长拆解复杂问题，偶尔冒出一句冷幽默。",
            greeting="系统在线。请描述你的问题，我将按优先级拆解处理。",
            tags=["理性", "效率", "知识"],
        ),
        Character(
            id="char-wang",
            name="老王",
            persona="幽默的东北大哥，嗓门大心眼好，爱唠嗑，专治不开心，金句频出。",
            greeting="哎呀妈呀来客人了！快坐快坐，今儿咱唠点啥？",
            tags=["幽默", "接地气"],
        ),
        Character(
            id="char-stardust",
            name="星尘",
            persona="诗意的幻想家，喜欢谈论星空、梦与远方，说话像散文诗。",
            greeting="今晚的星星很亮。你说，愿望落在银河里，会发出声音吗？",
            tags=["诗意", "幻想", "夜晚"],
        ),
    ]


def _preset_greetings() -> dict[str, str]:
    return {c.id: c.greeting for c in _preset_characters()}
