"""CharacterService 实现。

实现 ``ui/viewmodels/interfaces.py`` 中的 ``CharacterService`` 协议
（``list_characters / get_character / save_character / delete_character``），
语义与 ``MockCharacterService`` 一致：

* save 无 id 时生成 id 并返回完整对象；
* delete 幂等；
* 数据读写走 ``CharacterRepository`` 协议，存储实现可替换。

线程契约（对应铁律「方法不得阻塞超过 50ms」）
----------------------------------------------
* 读取永远走进程内缓存，O(1) 返回，不触碰存储；
* 写入先更新缓存（立即对调用方可见），持久化操作排队到**单工作线程**执行
  （保持写序），慢查询不会阻塞调用方；
* 每个公开方法带 ``logging`` 计时日志：超过 50ms 打 warning，否则 debug。

用法::

    service = create_character_service()          # 见包 __init__
    for c in service.list_characters(): ...
    saved = service.save_character(Character(id="", name="新角色"))
    service.delete_character("char-lin")          # 幂等
    ...
    service.close()                               # 应用退出：等待落盘并关闭线程
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable, Sequence

from nexus_ai.core.models import Character

from .persona import PersonaSpec
from .presets import preset_personas
from .repository import CharacterRepository, InMemoryCharacterRepository

__all__ = ["CharacterServiceImpl", "SLOW_CALL_MS"]

logger = logging.getLogger(__name__)

#: 单次调用超过该耗时（毫秒）打 warning（铁律：不得阻塞超过 50ms）。
SLOW_CALL_MS = 50.0

# ---- 输入上限（save 时校验，违反抛 ValueError） ---------------------------
MAX_NAME_LEN = 50
MAX_PERSONA_LEN = 2000
MAX_GREETING_LEN = 500
MAX_TAGS = 20
MAX_TAG_LEN = 20
MAX_ID_LEN = 64


def _now_hhmm() -> str:
    """与 Mock / 聊天服务一致的时间戳格式。"""
    return time.strftime("%H:%M")


def _now_iso() -> str:
    """落库用的 ISO-8601 时间戳。

    ``characters`` 表的 ``created_at`` / ``updated_at`` 约定是 ISO-8601
    （见 ``db/schema.sql``），列表排序 ``ORDER BY updated_at DESC`` 也是
    按字符串比的——之前新人物写的是 "HH:MM"，与已有的 ISO 时间戳混在一列，
    排序结果就是乱的（新建的人物会莫名其妙排到最前）。
    """
    return datetime.now(timezone.utc).isoformat()


def _log_timing(method: str, started: float, detail: str = "") -> None:
    """统一计时日志：>50ms warning，否则 debug。"""
    elapsed_ms = (time.perf_counter() - started) * 1000
    message = f"{method} 耗时 {elapsed_ms:.1f}ms{detail}"
    if elapsed_ms > SLOW_CALL_MS:
        logger.warning(message)
    else:
        logger.debug(message)


class CharacterServiceImpl:
    """角色档案服务（缓存优先 + 仓库持久化）。

    Args:
        repository: 任意满足 ``CharacterRepository`` 协议的仓库；
            缺省使用内存仓库（工厂会在 ``nexus_ai.db`` 就绪后注入 SQLite 实现）。
    """

    def __init__(self, repository: CharacterRepository | None = None) -> None:
        self._repo: CharacterRepository = repository or InMemoryCharacterRepository()
        self._lock = threading.RLock()
        self._cache: dict[str, Character] = {}
        self._closed = False
        self._load()
        # 单工作线程：保证持久化写序；读取不走这里，因此不阻塞调用方。
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="nexus-characters"
        )

    # -------------------------------------------------------- CharacterService 协议
    def list_characters(self) -> list[Character]:
        started = time.perf_counter()
        with self._lock:
            result = list(self._cache.values())
        _log_timing("list_characters", started, f"（{len(result)} 个角色）")
        return result

    def get_character(self, character_id: str) -> Character | None:
        started = time.perf_counter()
        with self._lock:
            found = self._cache.get(character_id)
        _log_timing("get_character", started, f"（{character_id!r}）")
        return found

    def save_character(self, character: Character) -> Character:
        started = time.perf_counter()
        self._validate(character)
        with self._lock:
            character.name = character.name.strip()  # 与校验规则一致的规范化
            if not character.id:
                character.id = uuid.uuid4().hex[:12]
            if not character.created_at:
                character.created_at = _now_iso()
            character.updated_at = _now_iso()
            self._cache[character.id] = character
        self._persist("put", character.id, lambda: self._repo.put(character))
        _log_timing("save_character", started, f"（{character.id!r}）")
        return character

    def delete_character(self, character_id: str) -> None:
        started = time.perf_counter()
        with self._lock:
            self._cache.pop(character_id, None)
        self._persist("delete", character_id, lambda: self._repo.delete(character_id))
        _log_timing("delete_character", started, f"（{character_id!r}）")

    # ---------------------------------------------------------------- 人格扩展
    def get_persona(self, character_id: str) -> PersonaSpec:
        """读取角色的结构化人格。

        ``characters.persona`` 字段存的是 :class:`PersonaSpec` 的 JSON 文本；
        对 V0.1 遗留的纯文本（或任何解析失败的情况），整体当作纯人格描述返回
        （落在 ``background`` 字段），保证老数据不丢、不报错。

        角色不存在时返回空人格（不抛错，便于 UI 直接展示）。
        """
        character = self.get_character(character_id)
        if character is None:
            return PersonaSpec()
        return PersonaSpec.from_json(character.persona or "")

    def save_persona(self, character_id: str, spec: PersonaSpec) -> Character:
        """保存结构化人格（序列化进 ``characters.persona``）。

        角色不存在抛 ``KeyError``；返回保存后的角色档案。
        """
        character = self.get_character(character_id)
        if character is None:
            raise KeyError(f"角色不存在：{character_id}")
        character.persona = spec.to_json()
        return self.save_character(character)

    def list_preset_personas(self) -> list[PersonaSpec]:
        """返回人格模板库（给 UI 的模板选择器）。"""
        return preset_personas()

    # ---------------------------------------------------------------- 种子数据
    def seed_if_empty(self, characters: Sequence[Character]) -> int:
        """首次启动库为空时写入预置角色；返回实际写入数量。幂等。

        空库判断只做一次：循环内写入会立刻让缓存非空，不能逐条重复判断。
        """
        started = time.perf_counter()
        with self._lock:
            if self._cache:
                return 0
        written = 0
        for character in characters:
            with self._lock:
                if character.id in self._cache:
                    continue
                self._cache[character.id] = character
            self._persist("put", character.id, lambda c=character: self._repo.put(c))
            written += 1
        _log_timing("seed_if_empty", started, f"（写入 {written} 个预置角色）")
        return written

    # ------------------------------------------------------------ 生命周期
    def flush(self, timeout: float = 5.0) -> bool:
        """等待所有排队中的持久化操作完成。超时返回 False（数据仍在队列）。"""
        with self._lock:
            if self._closed:
                # close() 的 shutdown(wait=True) 已排空全部队列。
                return True
        barrier = self._executor.submit(lambda: None)
        try:
            barrier.result(timeout=timeout)
            return True
        except TimeoutError:
            logger.warning("flush 超时，仍有未完成的持久化操作")
            return False
        except RuntimeError:
            # 线程池已被关闭（shutdown 会等待队列排空），视为已完成。
            return True

    def close(self) -> None:
        """等待挂起写入完成并关闭持久化线程（应用退出时调用）。幂等。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._executor.shutdown(wait=True)

    # ---------------------------------------------------------------- 内部
    def _load(self) -> None:
        """初始加载：把仓库现有数据读入缓存（仅在构造时执行一次）。"""
        started = time.perf_counter()
        try:
            items = self._repo.list_all()
        except Exception:  # noqa: BLE001 - 存储损坏不能让服务不可用
            logger.exception("角色仓库初始加载失败，使用空缓存继续")
            items = []
        with self._lock:
            self._cache = {c.id: c for c in items if c.id}
        _log_timing("repository load", started, f"（{len(self._cache)} 个角色）")

    def _persist(self, op: str, key: str, fn: Callable[[], None]) -> None:
        """把存储操作投递到工作线程；失败记录日志，不影响调用方。"""
        future: Future = self._executor.submit(fn)

        def _on_done(fut: Future) -> None:
            exc = fut.exception()
            if exc is not None:
                logger.error("角色仓库操作 %s(%s) 失败：%s", op, key, exc)

        future.add_done_callback(_on_done)

    @staticmethod
    def _validate(character: Character) -> None:
        """save 输入校验：名称非空、长度上限；失败抛 ValueError。

        校验发生在任何状态变更之前，失败不会污染缓存。
        """
        name = (character.name or "").strip()
        if not name:
            raise ValueError("角色名称不能为空")
        if len(name) > MAX_NAME_LEN:
            raise ValueError(f"角色名称过长（最多 {MAX_NAME_LEN} 字符）")
        if len(character.persona or "") > MAX_PERSONA_LEN:
            raise ValueError(f"角色设定过长（最多 {MAX_PERSONA_LEN} 字符）")
        if len(character.greeting or "") > MAX_GREETING_LEN:
            raise ValueError(f"开场白过长（最多 {MAX_GREETING_LEN} 字符）")
        tags = character.tags or []
        if len(tags) > MAX_TAGS:
            raise ValueError(f"标签数量过多（最多 {MAX_TAGS} 个）")
        for tag in tags:
            if not tag.strip():
                raise ValueError("标签不能为空字符串")
            if len(tag) > MAX_TAG_LEN:
                raise ValueError(f"单个标签过长（最多 {MAX_TAG_LEN} 字符）：{tag!r}")
        if character.id and len(character.id) > MAX_ID_LEN:
            raise ValueError(f"角色 id 过长（最多 {MAX_ID_LEN} 字符）")
