"""Animated pill switch that remains a native, accessible QCheckBox."""
from PySide6.QtCore import QEasingCurve, Property, QPropertyAnimation, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QCheckBox, QStyle, QStyleOptionButton


class AnimatedSwitch(QCheckBox):
    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self._position = 1.0 if self.isChecked() else 0.0
        self._animation = QPropertyAnimation(self, b"position", self)
        self._animation.setDuration(180)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)
        self.setMinimumHeight(30)

    def _get_position(self) -> float:
        return self._position

    def _set_position(self, value: float) -> None:
        self._position = value
        self.update()

    position = Property(float, _get_position, _set_position)

    def _animate(self, checked: bool) -> None:
        self._animation.stop()
        self._animation.setStartValue(self._position)
        self._animation.setEndValue(1.0 if checked else 0.0)
        self._animation.start()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = self.rect().adjusted(2, 5, -2, -5)
        track.setWidth(42)
        track.setHeight(22)
        track.moveTop((self.height() - track.height()) // 2)
        off = QColor("#45404f")
        on = QColor("#A78BFA")
        color = QColor.fromRgbF(*(a + (b-a)*self._position for a,b in zip(
            (off.redF(), off.greenF(), off.blueF()), (on.redF(), on.greenF(), on.blueF())
        )))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(track, 11, 11)
        x = track.left() + 3 + self._position * 18
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(int(x), track.top() + 3, 16, 16)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.rect = self.rect().adjusted(52, 0, 0, 0)
        self.style().drawControl(QStyle.ControlElement.CE_CheckBoxLabel, option, painter, self)
        painter.end()
