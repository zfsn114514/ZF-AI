"""人格调试器 ViewModel：结构化人格编辑 + System Prompt 实时编译预览。

线程契约
--------
* 读人格 / 存人格：同步本地调用。
* **编译**可能涉及读记忆、算 token，放线程池执行，结果经 Qt 信号回主线程。

降级
----
``PersonaCompiler`` 不可用（未注入、签名不匹配或抛异常）时，本 ViewModel
自行拼一份**纯人格文本**作为预览，并把 ``compiler_available`` 置 False，
页面据此提示"已回退为原始人格文本"。

兼容两种编译签名（业务侧可能实现其一）::

    compiler.compile(prompt_context, max_tokens=1200)
    compiler.compile(character_id, max_tokens=1200)
"""
from __future__ import annotations

import dataclasses
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from nexus_ai.ui.viewmodels.interfaces import (
    Character,
    CharacterService,
    Memory,
    MemoryService,
    PersonaCompileResult,
    PersonaSpec,
    PromptContext,
    RelationshipService,
    SimulationService,
    USER_ID,
)

#: 记忆注入条数上限（与业务层 memory.inject_max_items 默认值一致）
MAX_INJECTED_MEMORIES = 8
#: 记忆重要性阈值（低于此值不注入，与业务层注入规则一致）
MEMORY_IMPORTANCE_FLOOR = 0.3
DEFAULT_MAX_TOKENS = 1200


class _CompileTask(QRunnable):
    """在线程池里编译 System Prompt。"""

    def __init__(
        self,
        compiler,
        context: PromptContext,
        character_id: str,
        max_tokens: int,
        done: Callable[[object, str], None],
    ) -> None:
        super().__init__()
        self._compiler = compiler
        self._context = context
        self._character_id = character_id
        self._max_tokens = max_tokens
        self._done = done
        self.setAutoDelete(True)

    def run(self) -> None:  # noqa: D102 - QRunnable 接口
        try:
            result = self._compiler.compile(self._context, max_tokens=self._max_tokens)
        except TypeError:
            # 兼容 compile(character_id, ...) 签名
            try:
                result = self._compiler.compile(self._character_id, max_tokens=self._max_tokens)
            except TypeError:
                try:
                    result = self._compiler.compile(self._context)
                except Exception as exc:  # noqa: BLE001
                    self._done(None, f"{type(exc).__name__}: {exc}")
                    return
            except Exception as exc:  # noqa: BLE001
                self._done(None, f"{type(exc).__name__}: {exc}")
                return
        except Exception as exc:  # noqa: BLE001 - 线程内异常必须自己兜住
            self._done(None, f"{type(exc).__name__}: {exc}")
            return
        self._done(result, "")


class PersonaDebuggerViewModel(QObject):
    """人格调试页的全部状态与操作。"""

    spec_changed = Signal(object)            # PersonaSpec
    characters_changed = Signal(list)        # list[Character]
    compile_result_changed = Signal(object)  # PersonaCompileResult
    compiling_changed = Signal(bool)
    operation_failed = Signal(str)
    operation_ok = Signal(str)

    def __init__(
        self,
        character_service: CharacterService,
        persona_compiler=None,
        memory_service: MemoryService | None = None,
        relationship_service: RelationshipService | None = None,
        simulation_service: SimulationService | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._characters = character_service
        self._compiler = persona_compiler
        self._memories = memory_service
        self._relationships = relationship_service
        self._simulation = simulation_service
        self._pool = QThreadPool.globalInstance()
        self.current_character: Character | None = None
        self.characters: list[Character] = []
        self.spec: PersonaSpec = PersonaSpec()
        self.compile_result: PersonaCompileResult = PersonaCompileResult()
        self._compiling = False

    # ------------------------------------------------------------------
    # 角色
    # ------------------------------------------------------------------
    def load_characters(self, preferred_id: str | None = None) -> list[Character]:
        try:
            characters = list(self._characters.list_characters())
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"读取角色列表失败：{exc}")
            characters = []

        self.characters = characters
        # **先定好 current_character 再广播**：页面渲染下拉框时读的是
        # ``current_character``，先 emit 会让页面用旧选中项渲染。
        target = None
        if preferred_id:
            target = next((c for c in characters if c.id == preferred_id), None)
        if target is None and characters:
            target = characters[0]
        self.current_character = target
        self.characters_changed.emit(characters)
        self.load_spec()
        if target is not None:
            # 打开页面即给出 Prompt 预览（否则右侧面板一片空白）
            self.compile_preview()
        return characters

    def select_character_by_id(self, character_id: str) -> None:
        character = next((c for c in self.characters if c.id == character_id), None)
        if character is None:
            self.load_characters(character_id)
            return
        self.set_character(character)

    def set_character(self, character: Character) -> None:
        if self.current_character is not None and character.id == self.current_character.id:
            return
        self.current_character = character
        self.load_spec()
        self.compile_preview()

    # ------------------------------------------------------------------
    # 人格读写
    # ------------------------------------------------------------------
    def load_spec(self) -> PersonaSpec:
        """读取当前角色的结构化人格（业务侧不支持时回退为纯文本 persona）。"""
        character = self.current_character
        if character is None:
            self.spec = PersonaSpec()
            self.spec_changed.emit(self.spec)
            return self.spec

        getter = getattr(self._characters, "get_persona", None)
        if callable(getter):
            try:
                spec = getter(character.id)
                if isinstance(spec, PersonaSpec):
                    self.spec = spec
                    self.spec_changed.emit(self.spec)
                    return self.spec
                if spec is not None:
                    # 业务侧返回 dict 时按字段名映射
                    data = {f.name: getattr(spec, f.name, None) for f in dataclasses.fields(PersonaSpec)}
                    self.spec = PersonaSpec(
                        identity=str(data.get("identity") or ""),
                        background=str(data.get("background") or ""),
                        speech_style=str(data.get("speech_style") or ""),
                        values=tuple(data.get("values") or ()),
                        taboos=tuple(data.get("taboos") or ()),
                        quirks=tuple(data.get("quirks") or ()),
                    )
                    self.spec_changed.emit(self.spec)
                    return self.spec
            except Exception as exc:  # noqa: BLE001
                self.operation_failed.emit(f"读取人格失败：{exc}")

        # 回退：把纯文本 persona 当作 identity
        self.spec = PersonaSpec(identity=(character.persona or "").strip())
        self.spec_changed.emit(self.spec)
        return self.spec

    def update_field(self, name: str, value: str) -> None:
        """更新一个文本字段（identity / background / speech_style）。"""
        if name not in ("identity", "background", "speech_style"):
            return
        self.spec = dataclasses.replace(self.spec, **{name: value})
        self.spec_changed.emit(self.spec)

    def update_list_field(self, name: str, text: str) -> None:
        """更新一个列表字段（values / taboos / quirks），用顿号或逗号分隔。"""
        if name not in ("values", "taboos", "quirks"):
            return
        items = tuple(
            part.strip()
            for part in text.replace("，", ",").replace("、", ",").split(",")
            if part.strip()
        )
        self.spec = dataclasses.replace(self.spec, **{name: items})
        self.spec_changed.emit(self.spec)

    def save(self) -> bool:
        """保存结构化人格。优先走业务侧的 save_persona，其次降级到纯文本。"""
        character = self.current_character
        if character is None:
            self.operation_failed.emit("请先选择一个角色")
            return False
        saver = getattr(self._characters, "save_persona", None)
        if callable(saver):
            try:
                saver(character.id, self.spec)
                self.operation_ok.emit("人格已保存")
                return True
            except Exception as exc:  # noqa: BLE001
                self.operation_failed.emit(f"保存人格失败：{exc}")
                return False
        if self._compiler is not None:
            saver = getattr(self._compiler, "save_persona", None)
            if callable(saver):
                try:
                    saver(character.id, self.spec)
                    self.operation_ok.emit("人格已保存")
                    return True
                except Exception as exc:  # noqa: BLE001
                    self.operation_failed.emit(f"保存人格失败：{exc}")
                    return False
        # 最后降级：写回纯文本 persona
        try:
            character.persona = self.spec.identity or character.persona
            self._characters.save_character(character)
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"保存人格失败：{exc}")
            return False
        self.operation_ok.emit("已保存为纯文本人格")
        return True

    # ------------------------------------------------------------------
    # 编译预览
    # ------------------------------------------------------------------
    def injected_memories(self) -> list[Memory]:
        """本次会注入的记忆（importance ≥ 0.3，最多 8 条）。"""
        character = self.current_character
        if character is None or self._memories is None:
            return []
        try:
            rows = list(self._memories.list_memories(character.id))
        except Exception:  # noqa: BLE001
            return []
        rows = [m for m in rows if m.importance >= MEMORY_IMPORTANCE_FLOOR]
        rows.sort(key=lambda m: m.importance, reverse=True)
        return rows[:MAX_INJECTED_MEMORIES]

    def _build_context(self) -> PromptContext | None:
        character = self.current_character
        if character is None:
            return None
        relationship = None
        if self._relationships is not None:
            try:
                relationship = self._relationships.get(character.id, USER_ID)
            except Exception:  # noqa: BLE001
                relationship = None
        virtual_now = ""
        if self._simulation is not None:
            try:
                virtual_now = str(self._simulation.now(character.id))
            except Exception:  # noqa: BLE001
                virtual_now = ""
        return PromptContext(
            character=character,
            persona=self.spec,
            memories=tuple(self.injected_memories()),
            relationship=relationship,
            virtual_now=virtual_now,
        )

    def compile_preview(self) -> None:
        """重新编译 System Prompt（后台线程）。"""
        character = self.current_character
        if character is None:
            self.operation_failed.emit("请先选择一个角色")
            return
        if self._compiling:
            return
        context = self._build_context()
        if context is None:
            return
        self._set_compiling(True)
        self._pool.start(
            _CompileTask(
                self._compiler,
                context,
                character.id,
                DEFAULT_MAX_TOKENS,
                self._on_compiled,
            )
            if self._compiler is not None
            else _FallbackTask(context, self._on_compiled)
        )

    def _on_compiled(self, result: object, error: str) -> None:
        # 可能在线程池线程中被调用，Qt 信号会自动排队回主线程
        self._set_compiling(False)
        if error:
            self.compile_result = self._fallback_result(error)
            self.compile_result_changed.emit(self.compile_result)
            return
        self.compile_result = self._normalize(result)
        self.compile_result_changed.emit(self.compile_result)

    def _normalize(self, result: object) -> PersonaCompileResult:
        """把业务侧返回的编译结果统一成 PersonaCompileResult。"""
        if isinstance(result, PersonaCompileResult):
            return result
        if isinstance(result, str):
            return PersonaCompileResult(
                prompt=result,
                token_estimate=len(result),
                compiler_available=True,
            )
        prompt = getattr(result, "prompt", "")
        return PersonaCompileResult(
            prompt=str(prompt),
            token_estimate=int(getattr(result, "token_estimate", len(str(prompt))) or 0),
            injected_memories=list(getattr(result, "injected_memories", []) or []),
            compiler_available=bool(getattr(result, "compiler_available", True)),
            note=str(getattr(result, "note", "") or ""),
        )

    def _fallback_result(self, reason: str) -> PersonaCompileResult:
        """编译器不可用时的降级预览：纯人格文本。"""
        blocks: list[str] = []
        if self.spec.identity:
            blocks.append(f"你是{self.spec.identity}。")
        if self.spec.background:
            blocks.append(f"背景：{self.spec.background}")
        if self.spec.speech_style:
            blocks.append(f"说话风格：{self.spec.speech_style}")
        if self.spec.values:
            blocks.append("你在意：" + "、".join(self.spec.values))
        if self.spec.taboos:
            blocks.append("绝不主动提及：" + "、".join(self.spec.taboos))
        if self.spec.quirks:
            blocks.append("小习惯：" + "、".join(self.spec.quirks))
        prompt = "\n".join(blocks)
        return PersonaCompileResult(
            prompt=prompt,
            token_estimate=len(prompt),
            injected_memories=self.injected_memories(),
            compiler_available=False,
            note=f"PersonaCompiler 不可用，已回退为原始人格文本（{reason}）。",
        )

    def _set_compiling(self, value: bool) -> None:
        self._compiling = value
        self.compiling_changed.emit(value)

    @property
    def is_compiling(self) -> bool:
        return self._compiling


class _FallbackTask(QRunnable):
    """没有编译器时的降级任务：直接产出回退预览。"""

    def __init__(self, context: PromptContext, done: Callable[[object, str], None]) -> None:
        super().__init__()
        self._context = context
        self._done = done
        self.setAutoDelete(True)

    def run(self) -> None:  # noqa: D102 - QRunnable 接口
        persona = self._context.persona
        blocks: list[str] = []
        if persona.identity:
            blocks.append(f"你是{persona.identity}。")
        if persona.background:
            blocks.append(f"背景：{persona.background}")
        if persona.speech_style:
            blocks.append(f"说话风格：{persona.speech_style}")
        prompt = "\n".join(blocks)
        self._done(
            PersonaCompileResult(
                prompt=prompt,
                token_estimate=len(prompt),
                injected_memories=list(self._context.memories),
                compiler_available=False,
                note="PersonaCompiler 未注入，已回退为原始人格文本。",
            ),
            "",
        )
