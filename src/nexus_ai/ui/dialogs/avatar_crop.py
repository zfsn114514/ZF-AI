"""Interactive circular avatar cropper with drag and wheel zoom."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class _CropCanvas(QWidget):
    def __init__(self, pixmap: QPixmap, parent=None) -> None:
        super().__init__(parent)
        self.pixmap = pixmap
        self.zoom = 1.0
        self.offset = QPointF()
        self._last = QPointF()
        self.setMinimumSize(380, 380)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def _circle(self) -> QRectF:
        d = min(self.width(), self.height()) - 52
        return QRectF((self.width()-d)/2, (self.height()-d)/2, d, d)

    def _target(self) -> QRectF:
        circle = self._circle()
        base = max(circle.width()/self.pixmap.width(), circle.height()/self.pixmap.height())
        w, h = self.pixmap.width()*base*self.zoom, self.pixmap.height()*base*self.zoom
        return QRectF((self.width()-w)/2+self.offset.x(), (self.height()-h)/2+self.offset.y(), w, h)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        target, circle = self._target(), self._circle()
        painter.drawPixmap(target, self.pixmap, QRectF(self.pixmap.rect()))
        painter.fillRect(self.rect(), QColor(8, 7, 12, 145))
        clip = QPainterPath(); clip.addEllipse(circle)
        painter.save(); painter.setClipPath(clip)
        painter.drawPixmap(target, self.pixmap, QRectF(self.pixmap.rect()))
        painter.restore()
        painter.setPen(QPen(QColor("#D4C4FF"), 2)); painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(circle)
        painter.end()

    def mousePressEvent(self, event) -> None:
        self._last = event.position(); self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:
        delta = event.position()-self._last; self._last = event.position()
        self.offset += delta; self._clamp(); self.update()

    def mouseReleaseEvent(self, event) -> None:
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def wheelEvent(self, event) -> None:
        self.zoom = max(1.0, min(4.0, self.zoom * (1.12 if event.angleDelta().y() > 0 else 1/1.12)))
        self._clamp(); self.update()

    def _clamp(self) -> None:
        circle, target = self._circle(), self._target()
        dx = max(0.0, (target.width()-circle.width())/2)
        dy = max(0.0, (target.height()-circle.height())/2)
        self.offset.setX(max(-dx, min(dx, self.offset.x())))
        self.offset.setY(max(-dy, min(dy, self.offset.y())))

    def cropped(self) -> QPixmap:
        circle, target = self._circle(), self._target()
        scale = target.width()/self.pixmap.width()
        side = min(self.pixmap.width(), int(circle.width()/scale))
        cx = (self.width()/2-target.left())/scale
        cy = (self.height()/2-target.top())/scale
        left = max(0, min(self.pixmap.width()-side, int(cx-side/2)))
        top = max(0, min(self.pixmap.height()-side, int(cy-side/2)))
        # Preserve the crop's native pixel dimensions; never downsample at import time.
        return self.pixmap.copy(left, top, side, side)


class AvatarCropDialog(QDialog):
    def __init__(self, image_path: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("调整头像")
        self.setMinimumSize(480, 570)
        self.output_path = ""
        self.canvas = _CropCanvas(QPixmap(image_path), self)
        root = QVBoxLayout(self)
        root.addWidget(QLabel("拖动调整位置 · 滚轮缩放 · 头像将以圆形显示"))
        root.addWidget(self.canvas, 1)
        buttons = QHBoxLayout(); buttons.addStretch(1)
        cancel = QPushButton("取消"); cancel.clicked.connect(self.reject)
        save = QPushButton("保存头像"); save.setObjectName("primary"); save.clicked.connect(self.accept)
        buttons.addWidget(cancel); buttons.addWidget(save); root.addLayout(buttons)

    def accept(self) -> None:
        from nexus_ai.core.config import ensure_dirs, get_app_paths
        paths = get_app_paths(); ensure_dirs(paths)
        target = paths.cache_dir / "avatars"
        target.mkdir(parents=True, exist_ok=True)
        import uuid
        output = target / f"avatar-{uuid.uuid4().hex}.png"
        if self.canvas.cropped().save(str(output), "PNG"):
            self.output_path = str(output)
            super().accept()
