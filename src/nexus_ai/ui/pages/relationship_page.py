"""关系图谱页：以某个角色为中心的关系卡片列表。

布局::

    ┌──────────────────────────────────────────────────────┐
    │ 关系                                                  │
    │ 角色之间的相处状态。聊得越多，关系越近。              │
    ├──────────────────────────────────────────────────────┤
    │ [从谁看 ▾]                                           │
    ├──────────────────────────────────────────────────────┤
    │ ● 你        [朋友]      好感 ██████░░░░  62%          │
    │                       信任 █████░░░░░  55%          │
    │                       最后互动 今天 21:04 · 12 次     │
    └──────────────────────────────────────────────────────┘

设计取舍
--------
不做力导向图：Qt Widgets 里画图代价高、信息密度低。关系卡片 + 双向
进度条更实用，也更容易在窗口缩放时保持可读。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.ui.viewmodels.relationship_vm import (
    STAGE_BADGES,
    STAGE_LABELS,
    RelationshipViewModel,
)
from nexus_ai.ui.widgets.avatar import AvatarLabel

#: 好感度为负时的进度条颜色（动态颜色，允许内联）
_NEGATIVE_COLOR = "#e05c5c"
_POSITIVE_COLOR = "#5b7cff"
_TRUST_COLOR = "#4caf7d"


class RelationshipPage(QWidget):
    """关系图谱页面。"""

    def __init__(self, vm: RelationshipViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._cards: list[QWidget] = []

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

        title = QLabel("关系")
        title.setObjectName("pageTitle")
        self._layout.addWidget(title)
        subtitle = QLabel("角色之间的相处状态。聊得越多，关系越近。")
        subtitle.setObjectName("mutedSmall")
        self._layout.addWidget(subtitle)
        self._layout.addSpacing(6)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self._char_combo = QComboBox()
        self._char_combo.setMinimumWidth(160)
        self._char_combo.currentIndexChanged.connect(self._on_character_changed)
        toolbar.addWidget(QLabel("从谁看"))
        toolbar.addWidget(self._char_combo)
        toolbar.addStretch(1)
        self._layout.addLayout(toolbar)

        # ---- 轻提示 / 错误横幅 ----
        self._flash = QLabel("")
        self._flash.setObjectName("flashLabel")
        self._flash.hide()
        self._layout.addWidget(self._flash)
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._flash.hide)

        # ---- 关系卡片列表 ----
        self._list_layout = QVBoxLayout()
        self._list_layout.setSpacing(8)
        self._layout.addLayout(self._list_layout)

        # ---- 空状态 ----
        self._empty = QWidget()
        empty_layout = QVBoxLayout(self._empty)
        empty_layout.setContentsMargins(0, 40, 0, 40)
        empty_layout.setSpacing(6)
        empty_icon = QLabel("🕸")
        empty_icon.setObjectName("emptyIcon")
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_icon)
        self._empty_text = QLabel("还没有互动记录")
        self._empty_text.setObjectName("emptyState")
        self._empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_text)
        self._empty_hint = QLabel("和 TA 聊几句，关系就会开始变化。")
        self._empty_hint.setObjectName("mutedSmall")
        self._empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_hint)
        self._layout.addWidget(self._empty)

        self._layout.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll)

        # ---- 信号接线 ----
        self._vm.relationships_changed.connect(self._render_relationships)
        self._vm.characters_changed.connect(self._render_characters)
        self._vm.operation_failed.connect(self._on_error)
        self._vm.operation_ok.connect(self._on_ok)

    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        # 每次进入都重载人物列表（新建人物要能立即出现）
        self._vm.load_characters()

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

    def _render_relationships(self, relationships: list | None = None) -> None:
        if relationships is None:
            relationships = self._vm.relationships
        self._clear_layout(self._list_layout)
        self._cards.clear()

        if not relationships:
            self._empty.show()
            if self._vm.current_character is None:
                self._empty_text.setText("还没有角色")
                self._empty_hint.setText("先去「对话」创建一个角色")
            else:
                self._empty_text.setText("还没有互动记录")
                self._empty_hint.setText("和 TA 聊几句，关系就会开始变化。")
            return

        self._empty.hide()
        for relationship in relationships:
            card = self._build_card(relationship)
            self._list_layout.addWidget(card)
            self._cards.append(card)

    def _build_card(self, relationship) -> QWidget:
        card = QFrame()
        card.setObjectName("relCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(10)
        avatar = AvatarLabel(
            self._vm.counterpart_name(relationship),
            size=42,
            color=self._vm.counterpart_color(relationship),
        )
        head.addWidget(avatar)

        name_box = QVBoxLayout()
        name_box.setSpacing(3)
        name = QLabel(self._vm.counterpart_name(relationship))
        name.setObjectName("relName")
        name_box.addWidget(name)

        stage = QLabel(STAGE_LABELS.get(relationship.stage, relationship.stage))
        stage.setObjectName(STAGE_BADGES.get(relationship.stage, "relBadgeStranger"))
        stage.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_box.addWidget(stage)
        head.addLayout(name_box)
        head.addStretch(1)

        last = QLabel(relationship.last_interaction or "还没有互动")
        last.setObjectName("memoryMeta")
        head.addWidget(last, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)

        # 好感度（-1 ~ 1 的双向条：负值红、正值蓝）
        affinity = float(relationship.affinity)
        affinity_pct = int(round((affinity + 1.0) / 2.0 * 100))
        layout.addWidget(self._build_bar(
            "好感",
            affinity_pct,
            f"{affinity * 100:+.0f}%",
            _NEGATIVE_COLOR if affinity < 0 else _POSITIVE_COLOR,
        ))
        # 信任度（0 ~ 1）
        trust = float(relationship.trust)
        layout.addWidget(self._build_bar(
            "信任",
            int(round(trust * 100)),
            f"{trust * 100:.0f}%",
            _TRUST_COLOR,
        ))

        meta = QLabel(f"互动 {relationship.interactions} 次")
        meta.setObjectName("memoryMeta")
        layout.addWidget(meta)

        if relationship.note:
            note = QLabel(relationship.note)
            note.setObjectName("relNote")
            note.setWordWrap(True)
            layout.addWidget(note)
        return card

    @staticmethod
    def _build_bar(
        label_text: str, percent: int, value_text: str, color: str
    ) -> QWidget:
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(10)

        label = QLabel(label_text)
        label.setObjectName("relBarLabel")
        label.setFixedWidth(32)
        row_layout.addWidget(label)

        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(max(0, min(100, percent)))
        bar.setTextVisible(False)
        bar.setFixedHeight(8)
        # 动态颜色（进度条填充色随正负变化）
        bar.setStyleSheet(f"QProgressBar::chunk {{ background: {color}; border-radius: 4px; }}")
        row_layout.addWidget(bar, 1)

        value = QLabel(value_text)
        value.setObjectName("relBarValue")
        value.setFixedWidth(52)
        value.setAlignment(Qt.AlignmentFlag.AlignRight)
        row_layout.addWidget(value)
        return row

    # ------------------------------------------------------------------
    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _on_character_changed(self, index: int) -> None:
        character_id = self._char_combo.itemData(index)
        if character_id:
            self._vm.select_character_by_id(str(character_id))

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
