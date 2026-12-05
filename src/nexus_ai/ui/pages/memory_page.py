"""记忆管理页：角色的长期记忆列表、编辑、以及从对话自动提炼。

布局
----
::

    ┌──────────────────────────────────────────────────────────┐
    │ 记忆                                                      │
    │ 角色记住的关于你的事。重要性越高，越优先进入对话上下文。    │
    ├──────────────────────────────────────────────────────────┤
    │ [角色▾] [类型▾] [搜索…]              [从对话提取] [+ 添加] │
    │ 共 12 条   事实 6   偏好 4   关系 1   事件 1               │
    ├──────────────────────────────────────────────────────────┤
    │ ◆ 从对话中发现 3 条  [全部记住] [忽略]                     │
    │   ☑ [偏好] 我最近特别喜欢喝美式咖啡…                       │
    ├──────────────────────────────────────────────────────────┤
    │ [事实]  我住在杭州，在西湖区上班            ★★★☆☆  ✎  🗑 │
    └──────────────────────────────────────────────────────────┘

交互约定
--------
* 所有写操作立即生效并刷新列表，不设「保存」按钮。
* 删除是软删除（可从数据库恢复），但 UI 不做撤销入口——需求上"遗忘"
  应是确定动作，避免误操作后角色仍"记得"。
* 提取是异步的：按钮进入「提取中…」禁用态，完成后弹出候选区。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.ui.viewmodels.interfaces import Memory
from nexus_ai.ui.viewmodels.memory_vm import KIND_BADGES, KIND_LABELS, MemoryViewModel

#: 类型 -> 徽标 objectName（不同颜色区分）
_BADGE_OBJECT = {
    "fact": "memoryBadge",
    "preference": "memoryBadgePref",
    "relationship": "memoryBadgeRel",
    "event": "memoryBadgeEvt",
}


class _MemoryEditorDialog(QDialog):
    """新增 / 编辑记忆的模态对话框。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        content: str = "",
        kind: str = "fact",
        importance: float = 0.5,
        title: str = "添加记忆",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        hint = QLabel("用一句话描述这个角色应该记住的事，例如「用户对花生过敏」。")
        hint.setObjectName("mutedSmall")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self._content = QTextEdit()
        self._content.setPlainText(content)
        self._content.setPlaceholderText("记忆内容")
        self._content.setFixedHeight(88)
        layout.addWidget(self._content)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(QLabel("类型"))
        self._kind = QComboBox()
        for value, label in KIND_LABELS:
            if value is None:
                continue
            self._kind.addItem(label, value)
        index = self._kind.findData(kind)
        if index >= 0:
            self._kind.setCurrentIndex(index)
        row.addWidget(self._kind)
        row.addSpacing(12)
        row.addWidget(QLabel("重要性"))
        self._importance = QDoubleSpinBox()
        self._importance.setRange(0.0, 1.0)
        self._importance.setSingleStep(0.1)
        self._importance.setDecimals(1)
        self._importance.setValue(float(importance))
        row.addWidget(self._importance)
        row.addStretch(1)
        layout.addLayout(row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> tuple[str, str, float]:
        return (
            self._content.toPlainText().strip(),
            str(self._kind.currentData() or "fact"),
            float(self._importance.value()),
        )


class MemoryPage(QWidget):
    """记忆管理页面。"""

    memory_changed = Signal()   # 记忆发生写入，供其他页面（如聊天）刷新

    def __init__(self, memory_vm: MemoryViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = memory_vm
        self._cards: list[QWidget] = []
        self._candidate_checks: list[tuple[QCheckBox, Memory]] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        self._layout = QVBoxLayout(content)
        self._layout.setContentsMargins(40, 30, 40, 34)
        self._layout.setSpacing(14)

        # ---- 标题 ----
        title = QLabel("记忆")
        title.setObjectName("pageTitle")
        self._layout.addWidget(title)
        subtitle = QLabel("角色记住的关于你的事。重要性越高，越优先进入对话上下文。")
        subtitle.setObjectName("mutedSmall")
        self._layout.addWidget(subtitle)
        self._layout.addSpacing(6)

        # ---- 工具行 ----
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self._char_combo = QComboBox()
        self._char_combo.setMinimumWidth(150)
        self._char_combo.currentIndexChanged.connect(self._on_character_changed)
        toolbar.addWidget(self._char_combo)

        self._kind_combo = QComboBox()
        for value, label in KIND_LABELS:
            self._kind_combo.addItem(label, value)
        self._kind_combo.currentIndexChanged.connect(self._on_kind_changed)
        toolbar.addWidget(self._kind_combo)

        self._search = QLineEdit()
        self._search.setPlaceholderText("搜索记忆…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _text: self._render_memories())
        toolbar.addWidget(self._search, 1)

        self._extract_btn = QPushButton("从对话提取")
        self._extract_btn.setToolTip("扫描历史对话，找出值得记住的内容供你确认")
        self._extract_btn.clicked.connect(self._vm.extract)
        toolbar.addWidget(self._extract_btn)

        self._add_btn = QPushButton("+ 添加")
        self._add_btn.setObjectName("primary")
        self._add_btn.clicked.connect(self._on_add)
        toolbar.addWidget(self._add_btn)
        self._layout.addLayout(toolbar)

        # ---- 统计 ----
        self._stats_row = QHBoxLayout()
        self._stats_row.setSpacing(8)
        self._stat_labels: list[QLabel] = []
        for _ in range(5):
            chip = QLabel("")
            chip.setObjectName("statChip")
            chip.hide()
            self._stats_row.addWidget(chip)
            self._stat_labels.append(chip)
        self._stats_row.addStretch(1)
        self._layout.addLayout(self._stats_row)

        # ---- 轻提示 / 错误横幅 ----
        self._flash = QLabel("")
        self._flash.setObjectName("mutedSmall")
        self._flash.hide()
        self._layout.addWidget(self._flash)
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._flash.hide)

        # ---- 候选区 ----
        self._candidate_frame = QFrame()
        self._candidate_frame.setObjectName("candidateCard")
        cand_layout = QVBoxLayout(self._candidate_frame)
        cand_layout.setContentsMargins(14, 12, 14, 12)
        cand_layout.setSpacing(6)
        head = QHBoxLayout()
        self._candidate_title = QLabel("从对话中发现")
        self._candidate_title.setObjectName("panelTitle")
        head.addWidget(self._candidate_title)
        head.addStretch(1)
        self._accept_all_btn = QPushButton("全部记住")
        self._accept_all_btn.setObjectName("primary")
        self._accept_all_btn.clicked.connect(self._on_accept_candidates)
        head.addWidget(self._accept_all_btn)
        self._dismiss_btn = QPushButton("忽略")
        self._dismiss_btn.setObjectName("ghost")
        self._dismiss_btn.clicked.connect(self._vm.dismiss_candidates)
        head.addWidget(self._dismiss_btn)
        cand_layout.addLayout(head)
        self._candidate_body = QVBoxLayout()
        self._candidate_body.setSpacing(4)
        cand_layout.addLayout(self._candidate_body)
        self._candidate_frame.hide()
        self._layout.addWidget(self._candidate_frame)

        # ---- 列表 ----
        self._list_layout = QVBoxLayout()
        self._list_layout.setSpacing(8)
        self._layout.addLayout(self._list_layout)

        # ---- 空状态 ----
        self._empty = QWidget()
        empty_layout = QVBoxLayout(self._empty)
        empty_layout.setContentsMargins(0, 40, 0, 40)
        empty_layout.setSpacing(6)
        empty_icon = QLabel("🧠")
        empty_icon.setObjectName("emptyIcon")
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_icon)
        self._empty_text = QLabel("还没有记忆")
        self._empty_text.setObjectName("emptyState")
        self._empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_text)
        self._empty_hint = QLabel("点「从对话提取」自动发现，或「+ 添加」手动记录")
        self._empty_hint.setObjectName("mutedSmall")
        self._empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_hint)
        self._layout.addWidget(self._empty)

        self._layout.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll)

        # ---- 信号接线 ----
        self._vm.memories_changed.connect(self._render_memories)
        self._vm.stats_changed.connect(self._render_stats)
        self._vm.candidates_ready.connect(self._render_candidates)
        self._vm.characters_changed.connect(self._render_characters)
        self._vm.extracting_changed.connect(self._on_extracting)
        self._vm.operation_failed.connect(self._on_error)
        self._vm.operation_ok.connect(self._on_ok)

    # ------------------------------------------------------------------
    # 首次显示时加载（避免构造期就查库，拖慢窗口打开）
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        # **每次进入都重载**人物列表：以前只在 combo 为空时加载一次，
        # 于是新建的人物在这五个模块里永远看不到（列表是首次访问时的快照）。
        # CharacterService.list_characters() 走内存缓存，代价可以忽略。
        self._vm.load_characters(self._vm.current_character.id if self._vm.current_character else None)

    # ------------------------------------------------------------------
    # 渲染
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

    def _render_stats(self, stats: dict) -> None:
        total = int(stats.get("total", 0))
        by_kind = stats.get("by_kind", {}) or {}
        values = [f"共 {total} 条"]
        for key in ("fact", "preference", "relationship", "event"):
            count = int(by_kind.get(key, 0))
            values.append(f"{KIND_BADGES.get(key, key)} {count}")
        for index, chip in enumerate(self._stat_labels):
            if index < len(values):
                chip.setText(values[index])
                chip.setObjectName("statChipAccent" if index == 0 else "statChip")
                chip.style().unpolish(chip)
                chip.style().polish(chip)
                chip.show()
            else:
                chip.hide()

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _render_memories(self, memories: list | None = None) -> None:
        if memories is None:
            memories = self._vm.memories
        keyword = self._search.text().strip().lower()
        visible = [
            m for m in memories if not keyword or keyword in m.content.lower()
        ]

        self._clear_layout(self._list_layout)
        self._cards.clear()

        if not visible:
            self._empty.show()
            if keyword:
                self._empty_text.setText("没有匹配的记忆")
                self._empty_hint.setText(f"换个关键词试试：{keyword}")
            elif self._vm.current_character is None:
                self._empty_text.setText("还没有角色")
                self._empty_hint.setText("先去「对话」创建一个角色")
            else:
                self._empty_text.setText("还没有记忆")
                self._empty_hint.setText("点「从对话提取」自动发现，或「+ 添加」手动记录")
            return

        self._empty.hide()
        for memory in visible:
            card = self._build_card(memory)
            self._list_layout.addWidget(card)
            self._cards.append(card)

    def _build_card(self, memory: Memory) -> QWidget:
        card = QFrame()
        card.setObjectName("memoryCard")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(14, 10, 10, 10)
        layout.setSpacing(10)

        badge = QLabel(KIND_BADGES.get(memory.kind, memory.kind))
        badge.setObjectName(_BADGE_OBJECT.get(memory.kind, "memoryBadge"))
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)

        text = QLabel(memory.content)
        text.setTextFormat(Qt.TextFormat.PlainText)
        text.setObjectName("memoryText")
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(text, 1)

        meta = QLabel("★" * max(1, round(memory.importance * 5)))
        meta.setObjectName("memoryMeta")
        meta.setToolTip(f"重要性 {memory.importance:.1f}")
        layout.addWidget(meta, 0, Qt.AlignmentFlag.AlignTop)

        source = QPushButton("查看来源")
        source.setObjectName("memorySource")
        source.clicked.connect(lambda _=False, m=memory: self._show_source(m))
        layout.addWidget(source, 0, Qt.AlignmentFlag.AlignTop)

        edit = QPushButton("✎")
        edit.setObjectName("iconAction")
        edit.setToolTip("编辑")
        edit.setFixedWidth(30)
        edit.clicked.connect(lambda _=False, m=memory: self._on_edit(m))
        layout.addWidget(edit, 0, Qt.AlignmentFlag.AlignTop)

        delete = QPushButton("🗑")
        delete.setObjectName("iconAction")
        delete.setProperty("class", "danger")
        delete.setToolTip("遗忘（删除）")
        delete.setFixedWidth(30)
        delete.clicked.connect(lambda _=False, m=memory: self._on_delete(m))
        layout.addWidget(delete, 0, Qt.AlignmentFlag.AlignTop)

        return card

    def _show_source(self, memory: Memory) -> None:
        title, detail = self._vm.source_detail(memory)
        dialog = QDialog(self)
        dialog.setObjectName("sourceDialog")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(title)
        layout = QVBoxLayout(dialog)
        original = QPlainTextEdit()
        original.setReadOnly(True)
        original.setPlainText(detail)
        layout.addWidget(original)
        close = QPushButton("关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.resize(440, 240)
        dialog.open()

    def _render_candidates(self, candidates: list) -> None:
        self._clear_layout(self._candidate_body)
        self._candidate_checks.clear()

        if not candidates:
            self._candidate_frame.hide()
            return

        self._candidate_title.setText(f"从对话中发现 {len(candidates)} 条，确认后加入记忆")
        for item in candidates:
            row = QHBoxLayout()
            row.setSpacing(8)
            check = QCheckBox()
            check.setChecked(True)
            row.addWidget(check)

            badge = QLabel(KIND_BADGES.get(item.kind, item.kind))
            badge.setObjectName(_BADGE_OBJECT.get(item.kind, "memoryBadge"))
            row.addWidget(badge)

            label = QLabel(item.content)
            label.setObjectName("memoryText")
            label.setWordWrap(True)
            row.addWidget(label, 1)

            importance = QLabel(f"{item.importance:.1f}")
            importance.setObjectName("memoryMeta")
            row.addWidget(importance)

            self._candidate_body.addLayout(row)
            self._candidate_checks.append((check, item))

        self._candidate_frame.show()

    # ------------------------------------------------------------------
    # 交互
    # ------------------------------------------------------------------
    def _on_character_changed(self, index: int) -> None:
        character_id = self._char_combo.itemData(index)
        if character_id:
            self._vm.select_character_by_id(str(character_id))

    def _on_kind_changed(self, index: int) -> None:
        self._vm.set_kind_filter(self._kind_combo.itemData(index))

    def _on_extracting(self, active: bool) -> None:
        self._extract_btn.setEnabled(not active)
        self._extract_btn.setText("提取中…" if active else "从对话提取")

    def _on_add(self) -> None:
        if self._vm.current_character is None:
            self._on_error("请先选择一个角色")
            return
        dialog = _MemoryEditorDialog(self, title="添加记忆")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        content, kind, importance = dialog.values()
        if not content:
            self._on_error("记忆内容不能为空")
            return
        if self._vm.add(content, kind, importance):
            self.memory_changed.emit()

    def _on_edit(self, memory: Memory) -> None:
        dialog = _MemoryEditorDialog(
            self,
            content=memory.content,
            kind=memory.kind,
            importance=memory.importance,
            title="编辑记忆",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        content, kind, importance = dialog.values()
        if not content:
            self._on_error("记忆内容不能为空")
            return
        if self._vm.update(memory.id, content, kind, importance):
            self.memory_changed.emit()

    def _on_delete(self, memory: Memory) -> None:
        answer = QMessageBox.question(
            self,
            "遗忘这条记忆",
            f"确定要让角色忘掉这条记忆吗？\n\n「{memory.content}」",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self._vm.remove(memory.id):
            self.memory_changed.emit()

    def _on_accept_candidates(self) -> None:
        selected = [item for check, item in self._candidate_checks if check.isChecked()]
        if not selected:
            self._on_error("请至少勾选一条")
            return
        if self._vm.accept_candidates(selected):
            self.memory_changed.emit()

    def _on_error(self, message: str) -> None:
        self._flash.setText(f"⚠ {message}")
        self._flash.setStyleSheet("color: #e05c5c; font-size: 12px;")
        self._flash.show()
        self._flash_timer.start(4000)

    def _on_ok(self, message: str) -> None:
        self._flash.setText(f"✓ {message}")
        self._flash.setStyleSheet("color: #4caf7d; font-size: 12px;")
        self._flash.show()
        self._flash_timer.start(2200)
