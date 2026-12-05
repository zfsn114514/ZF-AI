"""角色日记页：左侧日期列表 + 右侧沉浸式阅读区。

布局::

    ┌──────────────────────────────────────────────────────┐
    │ 日记                                                  │
    │ TA 用自己的话记录的日子。                             │
    ├──────────────────────────────────────────────────────┤
    │ [角色 ▾]                              [+ 补记一条]    │
    ├──────────────┬───────────────────────────────────────┤
    │ 11-20  愉快  │  2026 年 11 月 20 日 · 愉快            │
    │ 11-19  平静  │                                       │
    │ 11-18  低落  │  今天他终于把那杯凉掉的咖啡喝完了，    │
    │              │  还笑着说我泡得太浓。                  │
    └──────────────┴───────────────────────────────────────┘

阅读区是**只读**的（像读一本书，不是编辑器）：大行距、衬线字体、
没有输入框——要写内容只能通过「+ 补记一条」。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.ui.viewmodels.journal_vm import MOOD_LABELS, JournalViewModel


class _ManualEntryDialog(QDialog):
    """「+ 补记一条」的输入框。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("补记一条")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        hint = QLabel("用角色的口吻补一条日记，例如「今天他把伞借给了我」。")
        hint.setObjectName("mutedSmall")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self._content = QLineEdit()
        self._content.setPlaceholderText("日记内容")
        layout.addWidget(self._content)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def text(self) -> str:
        return self._content.text().strip()


class JournalPage(QWidget):
    """角色日记页面。"""

    def __init__(self, vm: JournalViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._list_items: dict[str, QListWidgetItem] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        content = QWidget()
        self._layout = QVBoxLayout(content)
        self._layout.setContentsMargins(40, 30, 40, 34)
        self._layout.setSpacing(14)

        title = QLabel("日记")
        title.setObjectName("pageTitle")
        self._layout.addWidget(title)
        subtitle = QLabel("TA 用自己的话记录的日子。")
        subtitle.setObjectName("mutedSmall")
        self._layout.addWidget(subtitle)
        self._layout.addSpacing(6)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self._char_combo = QComboBox()
        self._char_combo.setMinimumWidth(150)
        self._char_combo.currentIndexChanged.connect(self._on_character_changed)
        toolbar.addWidget(self._char_combo)
        toolbar.addStretch(1)
        self._add_btn = QPushButton("+ 补记一条")
        self._add_btn.setObjectName("primary")
        self._add_btn.clicked.connect(self._on_add_manual)
        toolbar.addWidget(self._add_btn)
        self._layout.addLayout(toolbar)

        self._flash = QLabel("")
        self._flash.setObjectName("flashLabel")
        self._flash.hide()
        self._layout.addWidget(self._flash)
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._flash.hide)

        # ---- 主体：左日期列表 + 右阅读区 ----
        body = QHBoxLayout()
        body.setSpacing(16)

        self._date_list = QListWidget()
        self._date_list.setObjectName("journalDateList")
        self._date_list.setFixedWidth(220)
        self._date_list.currentItemChanged.connect(self._on_date_selected)
        body.addWidget(self._date_list)

        right = QFrame()
        right.setObjectName("journalReader")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(32, 28, 32, 30)
        right_layout.setSpacing(12)

        self._date_label = QLabel("")
        self._date_label.setObjectName("journalDate")
        right_layout.addWidget(self._date_label)

        self._mood_label = QLabel("")
        self._mood_label.setObjectName("moodCalm")
        self._mood_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        right_layout.addWidget(self._mood_label)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._body = QTextBrowser()
        self._body.setObjectName("journalBody")
        self._body.setOpenExternalLinks(False)
        scroll.setWidget(self._body)
        right_layout.addWidget(scroll, 1)

        self._empty = QLabel("TA 还没有写下什么。\n多聊几天，这里会慢慢长出来。")
        self._empty.setObjectName("emptyState")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)
        right_layout.addWidget(self._empty, 1)

        body.addWidget(right, 1)
        self._layout.addLayout(body, 1)
        outer.addWidget(content)

        # ---- 信号接线 ----
        self._vm.entries_changed.connect(self._render_entries)
        self._vm.characters_changed.connect(self._render_characters)
        self._vm.entry_selected.connect(self._render_entry)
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

    def _render_entries(self, entries: list | None = None) -> None:
        if entries is None:
            entries = self._vm.entries
        self._date_list.blockSignals(True)
        self._date_list.clear()
        self._list_items.clear()
        for entry in entries:
            mood_text, _badge = MOOD_LABELS.get(entry.mood, ("平静", "moodCalm"))
            item = QListWidgetItem(f"{entry.entry_date[5:]}   {mood_text}")
            item.setData(Qt.ItemDataRole.UserRole, entry.id)
            self._date_list.addItem(item)
            self._list_items[entry.id] = item
        if entries:
            first = self._date_list.item(0)
            self._date_list.setCurrentItem(first)
        self._date_list.blockSignals(False)

    def _render_entry(self, entry) -> None:
        if entry is None:
            self._date_label.setText("")
            self._mood_label.setText("")
            self._body.setHtml("")
            self._body.hide()
            self._empty.show()
            return
        mood_text, badge = MOOD_LABELS.get(entry.mood, ("平静", "moodCalm"))
        self._mood_label.setText(mood_text)
        self._mood_label.setObjectName(badge)
        self._mood_label.style().unpolish(self._mood_label)
        self._mood_label.style().polish(self._mood_label)
        self._date_label.setText(self._format_date(entry.entry_date))
        paragraphs = "".join(
            f"<p>{line.strip()}</p>"
            for line in (entry.content or "").split("\n")
            if line.strip()
        )
        self._body.setHtml(paragraphs or "<p>（空白）</p>")
        self._body.show()
        self._empty.hide()

    @staticmethod
    def _format_date(date_text: str) -> str:
        if not date_text:
            return ""
        parts = date_text.split("-")
        if len(parts) == 3:
            return f"{parts[0]} 年 {int(parts[1])} 月 {int(parts[2])} 日"
        return date_text

    # ------------------------------------------------------------------
    def _on_character_changed(self, index: int) -> None:
        character_id = self._char_combo.itemData(index)
        if character_id:
            self._vm.select_character_by_id(str(character_id))

    def _on_date_selected(self, current: QListWidgetItem, _previous) -> None:
        if current is None:
            return
        entry_id = current.data(Qt.ItemDataRole.UserRole)
        if entry_id:
            self._vm.select_entry(str(entry_id))

    def _on_add_manual(self) -> None:
        if self._vm.current_character is None:
            self._on_error("请先选择一个角色")
            return
        dialog = _ManualEntryDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        text = dialog.text()
        if not text:
            self._on_error("日记内容不能为空")
            return
        self._vm.add_manual(text)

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
