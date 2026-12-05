"""人格调试器页：结构化人格编辑 + System Prompt 实时编译预览。

这是**开发者视角**的工具页，回答一个问题：「角色为什么这样说话？」

布局::

    ┌──────────────────────────────────────────────────────┐
    │ 人格调试                                              │
    │ 编辑结构化人格，实时看到最终注入的 System Prompt。    │
    ├───────────────────────┬──────────────────────────────┤
    │ 身份                  │ 最终 System Prompt            │
    │ 背景                  │ ┌──────────────────────────┐ │
    │ 说话风格              │ │ 你是 28 岁的花店老板…    │ │
    │ 在意 / 禁忌 / 小习惯  │ └──────────────────────────┘ │
    │ [保存人格] [重新编译] │ 约 412 token                 │
    │                       │ 记忆注入 3 条                 │
    │                       │  · [偏好] 用户喜欢深夜写代码 │
    │                       │ [复制 Prompt]                │
    └───────────────────────┴──────────────────────────────┘
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.ui.viewmodels.persona_debugger_vm import PersonaDebuggerViewModel

#: 列表字段的展示名
_LIST_FIELD_LABELS = {
    "values": "在意什么",
    "taboos": "禁忌话题",
    "quirks": "小习惯",
}


class PersonaDebuggerPage(QWidget):
    """人格调试页面。"""

    def __init__(self, vm: PersonaDebuggerViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._loading = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(40, 30, 40, 34)
        root.setSpacing(14)

        title = QLabel("人格调试")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        subtitle = QLabel("编辑结构化人格，实时看到最终注入的 System Prompt。")
        subtitle.setObjectName("mutedSmall")
        root.addWidget(subtitle)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self._char_combo = QComboBox()
        self._char_combo.setMinimumWidth(150)
        self._char_combo.currentIndexChanged.connect(self._on_character_changed)
        toolbar.addWidget(QLabel("角色"))
        toolbar.addWidget(self._char_combo)
        toolbar.addStretch(1)
        self._save_btn = QPushButton("保存人格")
        self._save_btn.setObjectName("primary")
        self._save_btn.clicked.connect(self._vm.save)
        toolbar.addWidget(self._save_btn)
        self._compile_btn = QPushButton("重新编译")
        self._compile_btn.clicked.connect(self._vm.compile_preview)
        toolbar.addWidget(self._compile_btn)
        root.addLayout(toolbar)

        self._flash = QLabel("")
        self._flash.setObjectName("flashLabel")
        self._flash.hide()
        root.addWidget(self._flash)
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._flash.hide)

        # ---- 左：人格编辑器 / 右：编译预览 ----
        body = QHBoxLayout()
        body.setSpacing(20)

        left = QFrame()
        left.setObjectName("personaEditor")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(24, 22, 24, 24)
        left_layout.setSpacing(14)

        left_title = QLabel("结构化人格")
        left_title.setObjectName("panelTitle")
        left_layout.addWidget(left_title)

        self._identity = QLineEdit()
        self._identity.setPlaceholderText("一句话身份，例如：28 岁的花店老板")
        self._identity.textChanged.connect(
            lambda text: self._on_field_changed("identity", text)
        )
        left_layout.addWidget(self._field_label("身份"))
        left_layout.addWidget(self._identity)

        self._background = QPlainTextEdit()
        self._background.setPlaceholderText("背景故事")
        self._background.setFixedHeight(84)
        self._background.textChanged.connect(
            lambda: self._on_field_changed("background", self._background.toPlainText())
        )
        left_layout.addWidget(self._field_label("背景"))
        left_layout.addWidget(self._background)

        self._speech_style = QPlainTextEdit()
        self._speech_style.setPlaceholderText("说话风格，例如：语速慢，多用短句")
        self._speech_style.setFixedHeight(64)
        self._speech_style.textChanged.connect(
            lambda: self._on_field_changed("speech_style", self._speech_style.toPlainText())
        )
        left_layout.addWidget(self._field_label("说话风格"))
        left_layout.addWidget(self._speech_style)

        self._list_edits: dict[str, QLineEdit] = {}
        for name, label in _LIST_FIELD_LABELS.items():
            edit = QLineEdit()
            edit.setPlaceholderText("用顿号或逗号分隔")
            edit.textChanged.connect(
                lambda text, field=name: self._on_list_field_changed(field, text)
            )
            self._list_edits[name] = edit
            left_layout.addWidget(self._field_label(label))
            left_layout.addWidget(edit)

        left_layout.addStretch(1)
        body.addWidget(left, 1)

        right = QFrame()
        right.setObjectName("personaPreview")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(18, 16, 18, 16)
        right_layout.setSpacing(8)

        right_title = QLabel("最终 System Prompt")
        right_title.setObjectName("panelTitle")
        right_layout.addWidget(right_title)

        self._prompt_view = QTextBrowser()
        self._prompt_view.setObjectName("personaPrompt")
        right_layout.addWidget(self._prompt_view, 1)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        self._token_label = QLabel("约 0 token")
        self._token_label.setObjectName("statChip")
        meta_row.addWidget(self._token_label)
        self._memory_label = QLabel("记忆注入 0 条")
        self._memory_label.setObjectName("statChip")
        meta_row.addWidget(self._memory_label)
        meta_row.addStretch(1)
        self._copy_btn = QPushButton("复制 Prompt")
        self._copy_btn.clicked.connect(self._on_copy)
        meta_row.addWidget(self._copy_btn)
        right_layout.addLayout(meta_row)

        self._note_label = QLabel("")
        self._note_label.setObjectName("flashLabel")
        self._note_label.setProperty("tone", "warn")
        self._note_label.setWordWrap(True)
        self._note_label.hide()
        right_layout.addWidget(self._note_label)

        self._memory_detail = QLabel("")
        self._memory_detail.setObjectName("mutedSmall")
        self._memory_detail.setWordWrap(True)
        right_layout.addWidget(self._memory_detail)

        body.addWidget(right, 1)
        root.addLayout(body, 1)
        outer.addWidget(content)

        # ---- 信号接线 ----
        self._vm.characters_changed.connect(self._render_characters)
        self._vm.spec_changed.connect(self._render_spec)
        self._vm.compile_result_changed.connect(self._render_compile_result)
        self._vm.compiling_changed.connect(self._on_compiling)
        self._vm.operation_failed.connect(self._on_error)
        self._vm.operation_ok.connect(self._on_ok)

    # ------------------------------------------------------------------
    @staticmethod
    def _field_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("panelTitle")
        return label

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        # 每次进入都重载人物列表（新建人物要能立即出现）
        self._vm.load_characters()
        self._vm.compile_preview()

    # ------------------------------------------------------------------
    def _render_characters(self, characters: list) -> None:
        self._char_combo.blockSignals(True)
        self._char_combo.clear()
        for character in characters:
            self._char_combo.addItem(character.name, character.id)
        current = self._vm.current_character
        if current is not None:
            index = self._char_combo.findData(current.id)
            if index >= 0:
                self._char_combo.setCurrentIndex(index)
        self._char_combo.blockSignals(False)

    def _render_spec(self, spec) -> None:
        self._loading = True
        try:
            self._identity.setText(spec.identity)
            self._background.setPlainText(spec.background)
            self._speech_style.setPlainText(spec.speech_style)
            self._list_edits["values"].setText("、".join(spec.values))
            self._list_edits["taboos"].setText("、".join(spec.taboos))
            self._list_edits["quirks"].setText("、".join(spec.quirks))
        finally:
            self._loading = False

    def _render_compile_result(self, result) -> None:
        self._prompt_view.setPlainText(result.prompt or "")
        self._token_label.setText(f"约 {result.token_estimate} token")
        memories = result.injected_memories or []
        self._memory_label.setText(f"记忆注入 {len(memories)} 条")
        if result.compiler_available:
            self._note_label.hide()
        else:
            self._note_label.setText(result.note or "PersonaCompiler 不可用，已回退为原始人格文本。")
            self._note_label.show()
        details = [
            f"· [{m.kind}] {m.content}（重要性 {m.importance:.1f}）"
            for m in memories
        ]
        self._memory_detail.setText("\n".join(details))

    def _on_compiling(self, active: bool) -> None:
        self._compile_btn.setEnabled(not active)
        self._compile_btn.setText("编译中…" if active else "重新编译")

    # ------------------------------------------------------------------
    def _on_field_changed(self, name: str, text: str) -> None:
        if self._loading:
            return
        self._vm.update_field(name, text)

    def _on_list_field_changed(self, name: str, text: str) -> None:
        if self._loading:
            return
        self._vm.update_list_field(name, text)

    def _on_character_changed(self, index: int) -> None:
        character_id = self._char_combo.itemData(index)
        if character_id:
            self._vm.select_character_by_id(str(character_id))

    def _on_copy(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is None:
            self._on_error("剪贴板不可用")
            return
        clipboard.setText(self._vm.compile_result.prompt or "")
        self._on_ok("Prompt 已复制到剪贴板")

    # ------------------------------------------------------------------
    def _on_error(self, message: str) -> None:
        self._flash.setText(f"⚠ {message}")
        self._flash.setProperty("tone", "error")
        self._flash.style().unpolish(self._flash)
        self._flash.style().polish(self._flash)
        self._flash.show()
        self._flash_timer.start(4000)

    def _on_ok(self, message: str) -> None:
        self._flash.setText(f"✓ {message}")
        self._flash.setProperty("tone", "ok")
        self._flash.style().unpolish(self._flash)
        self._flash.style().polish(self._flash)
        self._flash.show()
        self._flash_timer.start(2200)
