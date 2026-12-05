"""模型运行状态指示药丸。

* 常态为纯状态展示；**error 态可点击**（发出 :attr:`clicked` 信号，
  聊天页接到信号后打开 Provider 配置对话框）。
* **connecting 态**用 QTimer 驱动的旋转字符动画（不引入任何额外依赖）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel

from nexus_ai.ui.viewmodels.interfaces import ProviderStatus

_STATE_LABELS = {
    "connected": "已连接",
    "connecting": "连接中",
    "disconnected": "未连接",
    "error": "错误",
}
_STATE_DOTS = {
    "connected": "#4caf7d",
    "connecting": "#e0a83c",
    "disconnected": "#8b93a1",
    "error": "#e05c5c",
}

_SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
_SPINNER_INTERVAL_MS = 120


class StatusPill(QFrame):
    """显示 Provider 状态 + 模型名；error 态可点击打开配置。"""

    clicked = Signal()

    def __init__(self, parent: QFrame | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("statusPill")
        self._state = "disconnected"
        self._spinner_step = 0

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 3, 10, 3)
        layout.setSpacing(6)
        self._dot = QLabel("●")
        self._dot.setTextFormat(Qt.TextFormat.PlainText)
        self._text = QLabel("未连接")
        self._text.setObjectName("pillText")
        self._text.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self._dot)
        layout.addWidget(self._text)

        self._spinner_timer = QTimer(self)
        self._spinner_timer.setInterval(_SPINNER_INTERVAL_MS)
        self._spinner_timer.timeout.connect(self._on_spinner_tick)

        self.set_status(ProviderStatus())

    # ------------------------------------------------------------------
    def set_status(self, status: ProviderStatus) -> None:
        self._state = status.state
        self.setProperty("state", status.state)
        # 动态属性变化后需要 repolish 才能命中 QSS
        self.style().unpolish(self)
        self.style().polish(self)
        self._dot.setStyleSheet(f"color: {_STATE_DOTS.get(status.state, '#8b93a1')}; font-size: 10px;")

        model = f" · {status.model_id}" if status.model_id else ""
        if status.state == "connecting":
            self._spinner_step = 0
            if not self._spinner_timer.isActive():
                self._spinner_timer.start()
            self._text.setText(f"{_SPINNER_FRAMES[0]} 连接中{model}")
        else:
            self._spinner_timer.stop()
            self._text.setText(f"{_STATE_LABELS.get(status.state, '未知')}{model}")

        tooltip = status.detail or (f"{status.provider_name} {model}".strip())
        if status.state == "error":
            tooltip = (tooltip or "Provider 状态异常") + "\n点击打开 Provider 配置"
        self.setToolTip(tooltip or "尚无 Provider")
        # error 态才可点击
        self._update_clickable(status.state == "error")

    # ------------------------------------------------------------------
    def _update_clickable(self, clickable: bool) -> None:
        self.setCursor(Qt.CursorShape.PointingHandCursor if clickable else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        if self._state == "error" and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    # ------------------------------------------------------------------
    def _on_spinner_tick(self) -> None:
        if self._state != "connecting":
            self._spinner_timer.stop()
            return
        self._spinner_step = (self._spinner_step + 1) % len(_SPINNER_FRAMES)
        text = self._text.text()
        # 替换帧首的旋转字符，保留 " · model" 后缀
        rest = text[1:] if text else ""
        self._text.setText(f"{_SPINNER_FRAMES[self._spinner_step]}{rest}")

    def stop_animation(self) -> None:
        """窗口销毁前可手动停表（QTimer 已设 parent，通常无需调用）。"""
        self._spinner_timer.stop()
