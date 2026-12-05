"""圆形文字头像（无图片资源依赖，按名字哈希取色）。"""
from __future__ import annotations

import hashlib

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap, QPainterPath
from PySide6.QtWidgets import QLabel

PALETTE = [
    "#5b7cff", "#4caf7d", "#e0a83c", "#e05c5c",
    "#9c6ade", "#3aa6b9", "#c96a9e", "#6a9e5c",
]

_COLOR_CACHE: dict[str, str] = {}


def color_for_name(name: str) -> str:
    if name in _COLOR_CACHE:
        return _COLOR_CACHE[name]
    digest = hashlib.md5(name.encode("utf-8")).hexdigest()
    color = PALETTE[int(digest[:8], 16) % len(PALETTE)]
    _COLOR_CACHE[name] = color
    return color


class AvatarLabel(QLabel):
    """绘制圆形底 + 名字首字，支持指定或自动配色。"""

    def __init__(
        self, name: str, size: int = 36, color: str = "", parent=None
    ) -> None:
        super().__init__(parent)
        self._name = name
        self._size = size
        self._color = color or color_for_name(name)
        self._avatar_path = ""
        self._avatar_pixmap = QPixmap()
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def set_character(self, name: str, color: str = "", avatar_path: str = "") -> None:
        self._name = name
        self._color = color or color_for_name(name)
        self._avatar_path = avatar_path
        self._avatar_pixmap = QPixmap(avatar_path) if avatar_path else QPixmap()
        self.update()

    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = self.rect().adjusted(1, 1, -1, -1)
        if self._avatar_path:
            pixmap = self._avatar_pixmap
            if not pixmap.isNull():
                path = QPainterPath()
                path.addEllipse(rect)
                painter.setClipPath(path)
                painter.drawPixmap(rect, pixmap, pixmap.rect())
                painter.end()
                return
        painter.setPen(QPen(QColor(self._color), 1))
        painter.setBrush(QColor(self._color))
        painter.drawEllipse(rect)
        initial = self._name.strip()[:1] if self._name.strip() else "?"
        font = QFont()
        font.setPixelSize(int(self._size * 0.44))
        font.setBold(True)
        painter.setPen(QColor("#ffffff"))
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, initial)
        painter.end()
