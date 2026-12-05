"""生活时间线页：角色的虚拟当前时间 + 生活事件流。

布局::

    ┌──────────────────────────────────────────────────────┐
    │ 时间线                                              │
    │ 角色在你自己不在的时候，也过着自己的日子。          │
    │ 2026-11-20 09:00                    流速 ×1.0        │
    │ [角色 ▾]                                            │
    ├──────────────────────────────────────────────────────┤
    │ 11-20 21:35  ●  写了点东西                          │
    │ 11-20 19:10  ●  给猫添了粮                          │
    │ 11-20 17:30  ●  在厨房煮了点东西                    │
    └──────────────────────────────────────────────────────┘

时间语义
--------
* 顶部大号时间是**虚拟时间**（角色世界里的时间），不是本机时间。
* 页面每秒刷新一次显示，但**不查库**——虚拟时钟的权威推进由业务侧
  ``SimulationService.tick()`` 完成（页面每分钟调用一次）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.ui.viewmodels.timeline_vm import TimelineViewModel

#: 分钟级 tick（推进虚拟时钟并拉取新事件）
TICK_INTERVAL_MS = 60_000
#: 秒级显示刷新（只重绘时间文本）
DISPLAY_INTERVAL_MS = 1_000


class TimelinePage(QWidget):
    """虚拟生活时间线页面。"""

    def __init__(self, vm: TimelineViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._rows: list[QWidget] = []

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

        head = QHBoxLayout()
        head.setSpacing(12)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("时间线")
        title.setObjectName("pageTitle")
        title_box.addWidget(title)
        subtitle = QLabel("角色在你自己不在的时候，也过着自己的日子。")
        subtitle.setObjectName("mutedSmall")
        title_box.addWidget(subtitle)
        head.addLayout(title_box)
        head.addStretch(1)
        self._speed_label = QLabel("流速 ×1.0")
        self._speed_label.setObjectName("statChipAccent")
        head.addWidget(self._speed_label, 0, Qt.AlignmentFlag.AlignTop)
        self._layout.addLayout(head)

        self._now_label = QLabel("--:--")
        self._now_label.setObjectName("timelineNow")
        self._layout.addWidget(self._now_label)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self._char_combo = QComboBox()
        self._char_combo.setMinimumWidth(150)
        self._char_combo.currentIndexChanged.connect(self._on_character_changed)
        toolbar.addWidget(QLabel("角色"))
        toolbar.addWidget(self._char_combo)
        toolbar.addStretch(1)
        self._layout.addLayout(toolbar)

        self._flash = QLabel("")
        self._flash.setObjectName("flashLabel")
        self._flash.hide()
        self._layout.addWidget(self._flash)
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._flash.hide)

        # ---- 事件流 ----
        self._list_layout = QVBoxLayout()
        self._list_layout.setSpacing(2)
        self._layout.addLayout(self._list_layout)

        self._empty = QWidget()
        empty_layout = QVBoxLayout(self._empty)
        empty_layout.setContentsMargins(0, 40, 0, 40)
        empty_layout.setSpacing(6)
        empty_icon = QLabel("⏱")
        empty_icon.setObjectName("emptyIcon")
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_icon)
        self._empty_text = QLabel("这段生活还没有记录。")
        self._empty_text.setObjectName("emptyState")
        self._empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_text)
        self._empty_hint = QLabel("时间在走，角色也会遇到一些事。")
        self._empty_hint.setObjectName("mutedSmall")
        self._empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_hint)
        self._layout.addWidget(self._empty)

        self._layout.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll)

        # ---- 定时器：显示刷新（不查库）+ 分钟级 tick（查库）----
        self._display_timer = QTimer(self)
        self._display_timer.setInterval(DISPLAY_INTERVAL_MS)
        self._display_timer.timeout.connect(self._refresh_display)

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(TICK_INTERVAL_MS)
        self._tick_timer.timeout.connect(self._vm.tick)

        # ---- 信号接线 ----
        self._vm.events_changed.connect(self._render_events)
        self._vm.characters_changed.connect(self._render_characters)
        self._vm.virtual_now_changed.connect(lambda _now: self._refresh_display())
        self._vm.speed_changed.connect(self._on_speed_changed)
        self._vm.operation_failed.connect(self._on_error)
        self._vm.operation_ok.connect(self._on_ok)

    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        # 每次进入都重载人物列表（新建人物要能立即出现）
        self._vm.load_characters()
        if not self._display_timer.isActive():
            self._display_timer.start()
        if not self._tick_timer.isActive():
            self._tick_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().hideEvent(event)
        self._display_timer.stop()
        self._tick_timer.stop()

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

    def _render_events(self, events: list | None = None) -> None:
        if events is None:
            events = self._vm.events
        self._clear_layout(self._list_layout)
        self._rows.clear()

        if not events:
            self._empty.show()
            if self._vm.current_character is None:
                self._empty_text.setText("还没有角色")
                self._empty_hint.setText("先去「对话」创建一个角色")
            else:
                self._empty_text.setText("这段生活还没有记录。")
                self._empty_hint.setText("时间在走，角色也会遇到一些事。")
            return

        self._empty.hide()
        for event in events:
            row = self._build_row(event)
            self._list_layout.addWidget(row)
            self._rows.append(row)

    def _build_row(self, event) -> QWidget:
        row = QWidget()
        row.setObjectName("timelineRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.setSpacing(12)

        time_label = QLabel(self._vm.format_event_time(event.event_at))
        time_label.setObjectName("timelineTime")
        time_label.setFixedWidth(96)
        time_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        layout.addWidget(time_label)

        rail = QFrame()
        rail.setObjectName("timelineRail")
        rail.setFixedWidth(14)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(6, 0, 0, 0)
        rail_layout.setSpacing(0)
        dot = QLabel("●")
        dot.setObjectName("timelineDot")
        rail_layout.addWidget(dot)
        rail_layout.addStretch(1)
        layout.addWidget(rail)

        text = QLabel(event.summary or "")
        text.setObjectName("timelineText")
        text.setWordWrap(True)
        layout.addWidget(text, 1)
        return row

    def _refresh_display(self) -> None:
        """只重绘时间文本，不查库。"""
        now_text = self._vm.format_virtual_time(self._vm.virtual_now)
        self._now_label.setText(now_text)

    def _on_speed_changed(self, speed: float) -> None:
        self._speed_label.setText(f"流速 ×{speed:.1f}")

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
