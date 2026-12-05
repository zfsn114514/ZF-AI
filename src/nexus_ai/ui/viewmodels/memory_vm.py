"""记忆管理 ViewModel：角色切换、记忆 CRUD、对话提取。

线程契约
--------
``MemoryService`` 的全部方法都是**同步本地调用**（SQLite 单线程连接，
单次查询毫秒级），因此本 ViewModel 直接在 GUI 线程调用，不使用
``AsyncRunner``。唯一例外是 ``extract_candidates``——它要扫描历史对话，
最坏情况数百毫秒，故放在线程池执行，完成后用 Qt 信号回主线程。

错误处理
--------
服务层抛出的 ``ValueError``（内容为空 / 类型非法）与 ``KeyError``
（记忆已被删除）统一转成 ``operation_failed`` 信号，由页面显示横幅，
不向上冒泡——UI 回调里抛异常会打断 Qt 事件循环。
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from nexus_ai.ui.viewmodels.interfaces import (
    Character,
    CharacterService,
    Memory,
    MemoryService,
)

#: 类型筛选下拉的取值 -> 显示名（None 表示全部）
KIND_LABELS: tuple[tuple[str | None, str], ...] = (
    (None, "全部"),
    ("fact", "事实"),
    ("preference", "偏好"),
    ("relationship", "关系"),
    ("event", "事件"),
)

#: 类型 -> 徽标文字
KIND_BADGES: dict[str, str] = {
    "fact": "事实",
    "preference": "偏好",
    "relationship": "关系",
    "event": "事件",
}


class _ExtractTask(QRunnable):
    """在线程池里跑记忆提取，结果通过回调送回主线程。"""

    def __init__(
        self,
        service: MemoryService,
        character_id: str,
        done: Callable[[list[Memory], str], None],
    ) -> None:
        super().__init__()
        self._service = service
        self._character_id = character_id
        self._done = done
        self.setAutoDelete(True)

    def run(self) -> None:  # noqa: D102 - QRunnable 接口
        try:
            candidates = self._service.extract_candidates(self._character_id)
        except Exception as exc:  # noqa: BLE001 - 线程内异常必须自己兜住
            self._done([], f"{type(exc).__name__}: {exc}")
            return
        self._done(candidates, "")


class MemoryViewModel(QObject):
    """记忆页的全部状态与操作。"""

    memories_changed = Signal(list)        # list[Memory]
    stats_changed = Signal(dict)           # {"total","by_kind","avg_importance"}
    characters_changed = Signal(list)      # list[Character]
    candidates_ready = Signal(list)        # list[Memory]（未入库）
    extracting_changed = Signal(bool)      # 提取进行中
    operation_failed = Signal(str)         # 错误横幅文案
    operation_ok = Signal(str)             # 轻提示文案

    def __init__(
        self,
        memory_service: MemoryService,
        character_service: CharacterService,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._memory = memory_service
        self._characters = character_service
        self._pool = QThreadPool.globalInstance()
        self.current_character: Character | None = None
        self.characters: list[Character] = []
        self.kind_filter: str | None = None
        self.memories: list[Memory] = []
        self.candidates: list[Memory] = []
        self.stats: dict = {"total": 0, "by_kind": {}, "avg_importance": 0.0}
        self._extracting = False

    # ------------------------------------------------------------------
    # 角色
    # ------------------------------------------------------------------
    def load_characters(self, preferred_id: str | None = None) -> list[Character]:
        """加载角色列表并选中 ``preferred_id``（缺省选第一个）。"""
        try:
            characters = list(self._characters.list_characters())
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"读取角色列表失败：{exc}")
            characters = []

        self.characters = characters
        # **先定好 current_character 再广播**：页面渲染下拉框时读的是
        # `current_character`，先 emit 会让页面用旧选中项渲染，
        # 于是刷新后选中的人和下拉框显示的人对不上。
        target = None
        if preferred_id:
            target = next((c for c in characters if c.id == preferred_id), None)
        if target is None and characters:
            target = characters[0]
        self.current_character = target
        self.characters_changed.emit(characters)
        self.refresh()
        return characters

    def select_character_by_id(self, character_id: str) -> None:
        """按 id 切换当前角色（页面下拉框调用）。"""
        character = next((c for c in self.characters if c.id == character_id), None)
        if character is None:
            # 列表未加载过（例如页面先于 load_characters 触发），补一次加载
            self.load_characters(character_id)
            return
        self.set_character(character)

    def set_character(self, character: Character) -> None:
        if self.current_character is not None and character.id == self.current_character.id:
            return
        self.current_character = character
        self.candidates = []
        self.candidates_ready.emit([])
        self.refresh()

    def set_kind_filter(self, kind: str | None) -> None:
        self.kind_filter = kind
        self.refresh()

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        """重新加载当前角色的记忆与统计。"""
        character = self.current_character
        if character is None:
            self.memories = []
            self.stats = {"total": 0, "by_kind": {}, "avg_importance": 0.0}
            self.memories_changed.emit([])
            self.stats_changed.emit(self.stats)
            return
        try:
            self.memories = list(
                self._memory.list_memories(character.id, self.kind_filter)
            )
            stats = dict(self._memory.get_stats(character.id))
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"读取记忆失败：{exc}")
            return
        self.stats = stats
        self.memories_changed.emit(self.memories)
        self.stats_changed.emit(stats)

    def search(self, keyword: str) -> list[Memory]:
        """本地过滤（不改变 ``self.memories``，页面自行渲染结果）。"""
        character = self.current_character
        if character is None:
            return []
        needle = (keyword or "").strip().lower()
        if not needle:
            return list(self.memories)
        return [m for m in self.memories if needle in m.content.lower()]

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def add(self, content: str, kind: str = "fact", importance: float = 0.5) -> bool:
        character = self.current_character
        if character is None:
            self.operation_failed.emit("请先选择一个角色")
            return False
        try:
            self._memory.add_memory(character.id, content, kind, importance)
        except (ValueError, KeyError) as exc:
            self.operation_failed.emit(str(exc))
            return False
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"保存记忆失败：{exc}")
            return False
        self.refresh()
        self.operation_ok.emit("已记住")
        return True

    def update(
        self,
        memory_id: str,
        content: str | None = None,
        kind: str | None = None,
        importance: float | None = None,
    ) -> bool:
        try:
            self._memory.update_memory(memory_id, content, kind, importance)
        except (ValueError, KeyError) as exc:
            self.operation_failed.emit(str(exc))
            return False
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"修改记忆失败：{exc}")
            return False
        self.refresh()
        self.operation_ok.emit("已更新")
        return True

    def remove(self, memory_id: str) -> bool:
        try:
            self._memory.delete_memory(memory_id)
        except KeyError:
            self.operation_failed.emit("这条记忆已经不存在了")
            return False
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"删除记忆失败：{exc}")
            return False
        self.refresh()
        self.operation_ok.emit("已遗忘")
        return True

    # ------------------------------------------------------------------
    # 提取
    # ------------------------------------------------------------------
    def extract(self) -> None:
        """从当前角色的历史对话提炼候选记忆（后台线程）。"""
        character = self.current_character
        if character is None:
            self.operation_failed.emit("请先选择一个角色")
            return
        if self._extracting:
            return
        self._set_extracting(True)
        self._pool.start(_ExtractTask(self._memory, character.id, self._on_extracted))

    def _on_extracted(self, candidates: list[Memory], error: str) -> None:
        # 注意：本方法可能在线程池线程中被调用，必须切回 GUI 线程。
        # QObject 的 signal.emit 是线程安全的，Qt 会自动排队投递。
        self._set_extracting(False)
        if error:
            self.operation_failed.emit(f"提取失败：{error}")
            return
        self.candidates = list(candidates)
        self.candidates_ready.emit(self.candidates)
        if not candidates:
            self.operation_ok.emit("没有发现新的可记忆内容")

    def _set_extracting(self, value: bool) -> None:
        self._extracting = value
        self.extracting_changed.emit(value)

    def accept_candidates(self, candidates: list[Memory]) -> int:
        """把用户勾选的候选写入记忆库，返回实际入库条数。"""
        character = self.current_character
        if character is None:
            return 0
        try:
            saved = len(self._memory.remember_many(character.id, candidates))
        except Exception as exc:
            self.operation_failed.emit(f"保存提取结果失败：{exc}")
            return 0
        self.candidates = []
        self.candidates_ready.emit([])
        self.refresh()
        if saved:
            self.operation_ok.emit(f"已记住 {saved} 条")
        return saved

    def source_detail(self, memory: Memory) -> tuple[str, str]:
        if memory.source == "manual":
            return "无关联原话", "此条标记为手动记录，没有关联的对话原文。"
        if not memory.source_message_id:
            return "无来源记录", "这条记忆没有保存消息编号（例如旧版提取记录），无法核实原话。"
        try:
            utterance = self._memory.source_utterance(memory)
        except Exception:
            utterance = None
        if utterance is None:
            return "原话不可用", "找不到可读取的来源消息。"
        role, original = utterance
        speaker = {"user": "用户", "assistant": "助手", "system": "系统"}.get(role, "未知角色")
        return f"对话原文 · {speaker}", original

    def dismiss_candidates(self) -> None:
        self.candidates = []
        self.candidates_ready.emit([])

    @property
    def is_extracting(self) -> bool:
        return self._extracting
