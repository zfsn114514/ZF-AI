"""表情包选择器：左侧分类，右侧缩略图。"""
from __future__ import annotations

import random

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QListView,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.services.memes import get_meme_library


class MemePickerDialog(QDialog):
    """按分类浏览表情包，双击或点「发送这张」选中。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("选择表情包")
        self.resize(860, 600)
        self._library = get_meme_library()
        self._category = ""
        self._path: str = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        title = QLabel("挑一张表情发给对方")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        hint = QLabel("双击图片即可发送；AI 也会按对话语境自己挑表情。")
        hint.setObjectName("mutedSmall")
        root.addWidget(hint)

        body = QHBoxLayout()
        body.setSpacing(12)

        self._category_list = QListWidget()
        self._category_list.setObjectName("memeCategoryList")
        self._category_list.setFixedWidth(190)
        body.addWidget(self._category_list)

        right = QVBoxLayout()
        right.setSpacing(8)
        self._grid = QListWidget()
        self._grid.setViewMode(QListView.ViewMode.IconMode)
        self._grid.setFlow(QListView.Flow.LeftToRight)
        self._grid.setWrapping(True)
        self._grid.setResizeMode(QListView.ResizeMode.Adjust)
        self._grid.setMovement(QListView.Movement.Static)
        self._grid.setUniformItemSizes(True)
        self._grid.setIconSize(QSize(88, 88))
        self._grid.setGridSize(QSize(106, 106))
        self._grid.setSpacing(4)
        self._grid.setObjectName("memeGrid")
        right.addWidget(self._grid, 1)

        footer = QHBoxLayout()
        self._count_label = QLabel("")
        self._count_label.setObjectName("mutedSmall")
        footer.addWidget(self._count_label)
        footer.addStretch(1)
        self._random_btn = QPushButton("🎲 随机一张")
        self._random_btn.setObjectName("ghost")
        self._random_btn.clicked.connect(self._accept_random)
        footer.addWidget(self._random_btn)
        cancel = QPushButton("取消")
        cancel.setObjectName("ghost")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self._send_btn = QPushButton("发送这张")
        self._send_btn.setObjectName("primary")
        self._send_btn.setEnabled(False)
        self._send_btn.clicked.connect(self._accept_selected)
        footer.addWidget(self._send_btn)
        right.addLayout(footer)
        body.addLayout(right, 1)
        root.addLayout(body, 1)

        self._category_list.currentItemChanged.connect(self._on_category_changed)
        self._grid.itemClicked.connect(self._on_item_clicked)
        self._grid.itemDoubleClicked.connect(lambda _item: self._accept_selected())

        self._populate_categories()

    # ------------------------------------------------------------------
    def _populate_categories(self) -> None:
        categories = self._library.categories
        if not categories:
            item = QListWidgetItem("暂无表情资源")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._category_list.addItem(item)
            self._send_btn.setEnabled(False)
            self._random_btn.setEnabled(False)
            return
        for key, meta in categories.items():
            item = QListWidgetItem(f"{meta.label}  ·  {meta.count}")
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(meta.description)
            self._category_list.addItem(item)
        self._category_list.setCurrentRow(0)

    def _on_category_changed(self, current: QListWidgetItem | None, _previous=None) -> None:
        if current is None:
            return
        key = str(current.data(Qt.ItemDataRole.UserRole) or "")
        self._category = key
        self._path = ""
        self._send_btn.setEnabled(False)
        self._grid.clear()
        files = self._library.files(key)
        meta = self._library.categories.get(key)
        for path in files:
            item = QListWidgetItem(QIcon(str(path)), "")
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            item.setToolTip(f"{meta.label if meta else key} · {path.name}")
            self._grid.addItem(item)
        self._count_label.setText(f"共 {len(files)} 张")

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        self._path = str(item.data(Qt.ItemDataRole.UserRole) or "")
        self._send_btn.setEnabled(bool(self._path))

    def _accept_selected(self) -> None:
        if self._path:
            self.accept()

    def _accept_random(self) -> None:
        files = self._library.files(self._category)
        if not files:
            return
        self._path = str(random.choice(files))
        self.accept()

    # ------------------------------------------------------------------
    def selected_attachment(self) -> dict | None:
        """返回可直接发给聊天服务的表情附件描述符。"""
        if not self._path or not self._category:
            return None
        return self._library.descriptor(self._category, self._path)
