"""实时语音对话界面。

设计目标：**像打电话一样**——一个大的角色形象 + 连续的状态动画 +
一行行滚动的对话记录，而不是"录音按钮 + 转文字按钮"的拼凑。

状态动画由 :class:`_StateOrb` 绘制：
* 空闲：静止的圆环；
* 聆听：随麦克风电平起伏的波纹；
* 思考：旋转的点；
* 说话：向外扩散的声波。
"""
from __future__ import annotations

import math
import threading

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QTextCursor, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.services.voice.realtime import RealtimeState
from nexus_ai.services.voice.qwen_launcher import local_qwen
from nexus_ai.ui.dialogs.device_check import DeviceCheck
from nexus_ai.ui.widgets.line_icons import line_icon

#: 各状态对应的配色与文案
_STATE_STYLE = {
    RealtimeState.IDLE: ("#777184", "待机中"),
    RealtimeState.LISTENING: ("#8BCEB4", "正在聆听…"),
    RealtimeState.THINKING: ("#E9C47A", "正在思考…"),
    RealtimeState.SPEAKING: ("#A78BFA", "正在说话…"),
    RealtimeState.ERROR: ("#F08B91", "出错了"),
}


class _StateOrb(QWidget):
    """状态动画球（自己绘制，不依赖任何图片资源）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(180, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._state = RealtimeState.IDLE
        self._level = 0.0        # 麦克风电平 0..1
        self._phase = 0.0
        self._color = QColor("#777184")
        self._timer = QTimer(self)
        self._timer.setInterval(33)  # ~30fps
        self._timer.timeout.connect(self._tick)

    def set_state(self, state: str) -> None:
        self._state = state
        color, _text = _STATE_STYLE.get(state, ("#8b93a1", ""))
        self._color = QColor(color)
        self.update()

    def set_level(self, level: float) -> None:
        """麦克风电平（0..1），让"聆听"状态随说话起伏。"""
        self._level = max(0.0, min(1.0, float(level)))
        self.update()

    def start_animation(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def stop_animation(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.06) % (2 * math.pi)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(16, 16, -16, -16)
        center = rect.center()
        radius = min(rect.width(), rect.height()) / 2.0

        painter.setPen(Qt.PenStyle.NoPen)
        # 球的尺寸跟着**真实麦克风电平**变化：说话时鼓起来，安静时收回去。
        level = max(0.0, min(1.0, float(self._level)))
        painter.setBrush(QColor(self._color.red(), self._color.green(), self._color.blue(), 40))
        painter.drawEllipse(
            center, radius * (0.42 + 0.20 * level), radius * (0.42 + 0.20 * level)
        )

        painter.setBrush(self._color)
        painter.drawEllipse(
            center, radius * (0.30 + 0.14 * level), radius * (0.30 + 0.14 * level)
        )

        if self._state == RealtimeState.LISTENING:
            # 麦克风波纹：半径随说话起伏，振幅跟着电平
            for index in range(3):
                wave = (self._phase / (2 * math.pi) + index / 3.0) % 1.0
                r = radius * (0.45 + wave * (0.25 + 0.45 * level))
                alpha = int(150 * (1.0 - wave))
                painter.setPen(QPen(QColor(self._color.red(), self._color.green(),
                                           self._color.blue(), alpha), 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(center, r, r)
        elif self._state == RealtimeState.THINKING:
            # 思考：转圈的小点
            painter.setPen(Qt.PenStyle.NoPen)
            for index in range(8):
                angle = self._phase + index * math.pi / 4
                dot = center + radius * 0.5 * math.cos(angle), radius * 0.5 * math.sin(angle)
                alpha = int(60 + 195 * (index / 8.0))
                painter.setBrush(QColor(self._color.red(), self._color.green(),
                                        self._color.blue(), alpha))
                painter.drawEllipse(QRectF(dot.x() - 4, dot.y() - 4, 8, 8))
        elif self._state == RealtimeState.SPEAKING:
            # 说话：扩散的声波
            for index in range(3):
                wave = (self._phase / (2 * math.pi) + index / 3.0) % 1.0
                r = radius * (0.4 + wave * 0.55)
                alpha = int(170 * (1.0 - wave))
                painter.setPen(QPen(QColor(self._color.red(), self._color.green(),
                                           self._color.blue(), alpha), 2.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(center, r, r)
        painter.end()


class VoicePage(QWidget):
    """实时语音对话页。"""

    #: 退出语音模式（回到普通聊天）
    exit_requested = Signal()
    #: 需要切换到某个角色
    character_requested = Signal(str)
    _launch_finished = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._character_id = ""
        self._character_name = ""
        self._reply_start = None

        root = QVBoxLayout(self)
        root.setContentsMargins(40, 30, 40, 34)
        root.setSpacing(20)

        title = QLabel("实时语音对话")
        title.setObjectName("pageTitle")
        root.addWidget(title)

        hint = QLabel(
            "像打电话一样直接说话：人物会听见并用声音回应。"
            "人物说话时你可以随时插话打断。"
        )
        hint.setObjectName("mutedSmall")
        hint.setWordWrap(True)
        root.addWidget(hint)

        service_row = QHBoxLayout()
        self.launch_button = QPushButton("启动本地语音模型 · Qwen3-TTS")
        self.launch_button.setObjectName("launchLocalQwen")
        self.launch_button.clicked.connect(self._launch_qwen)
        self.launch_status = QLabel("仅本机运行。使用时在「设置 → 语音交互」选择模型服务，地址为 http://127.0.0.1:8890/v1。")
        self.launch_status.setWordWrap(True)
        self.launch_status.setTextFormat(Qt.TextFormat.PlainText)
        self.launch_status.setObjectName("mutedSmall")
        service_row.addWidget(self.launch_button)
        service_row.addWidget(self.launch_status, 1)
        root.addLayout(service_row)
        self._launch_finished.connect(self._show_launch_result)

        # ---- 中间：形象 + 状态 ----
        center = QHBoxLayout()
        center.setSpacing(24)

        self._orb = _StateOrb()
        center.addWidget(self._orb, 1)

        side = QVBoxLayout()
        side.setSpacing(10)
        self._avatar = QLabel("NEXUS")
        self._avatar.setObjectName("voiceBrand")
        self._avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self._avatar)
        self._name = QLabel("未选择角色")
        self._name.setObjectName("voiceCharacterName")
        self._name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self._name)
        self._state_label = QLabel("待机中")
        self._state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._state_label.setObjectName("muted")
        side.addWidget(self._state_label)
        side.addStretch(1)
        center.addLayout(side)
        root.addLayout(center)

        # ---- 对话记录 ----
        self._transcript = QTextBrowser()
        self._transcript.setObjectName("voiceTranscript")
        self._transcript.setMinimumHeight(180)
        self._transcript.setFrameShape(QFrame.Shape.NoFrame)
        self._transcript.setOpenExternalLinks(False)
        root.addWidget(self._transcript, 1)

        # ---- 实时识别字幕（partial）----
        # 旧实现把 partial 文本直接丢掉了，只拿它的长度去伪造电平；
        # 用户看不到"它现在听到了什么"，实时语音少了最重要的一块反馈。
        self._partial_label = QLabel("")
        self._partial_label.setObjectName("muted")
        self._partial_label.setWordWrap(True)
        self._partial_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._partial_label.setVisible(False)
        root.addWidget(self._partial_label)

        # ---- 控制 ----
        buttons = QHBoxLayout()
        self._toggle_btn = QPushButton("开始语音对话")
        self._toggle_btn.setIcon(line_icon("mic"))
        self._toggle_btn.setObjectName("primary")
        self._toggle_btn.clicked.connect(self._on_toggle)
        self._mute_btn = QPushButton("停止朗读")
        self._mute_btn.setIcon(line_icon("volume"))
        self._mute_btn.setObjectName("ghost")
        self._mute_btn.clicked.connect(self._on_stop_speaking)
        self._exit_btn = QPushButton("退出语音模式")
        self._exit_btn.setIcon(line_icon("close"))
        self._exit_btn.setObjectName("ghost")
        self._exit_btn.clicked.connect(self.exit_requested.emit)
        # 设备自检对话框按需创建：启动时不实例化，否则会在主窗口之外
        # 多出一个隐藏的原生顶层窗口（Windows 上会先注册到窗口表，
        # 主窗口显示后才消失）。
        self._check_dialog: DeviceCheck | None = None
        self.check_button = QPushButton("设备自检")
        self.check_button.clicked.connect(self._open_check_dialog)
        buttons.addWidget(self.check_button)
        buttons.addWidget(self._toggle_btn)
        buttons.addWidget(self._mute_btn)
        buttons.addStretch(1)
        buttons.addWidget(self._exit_btn)
        root.addLayout(buttons)

        self._orb.set_state(RealtimeState.IDLE)
        self._orb.stop_animation()

    @property
    def check_dialog(self) -> DeviceCheck:
        """惰性创建并返回设备自检对话框（兼容既有访问方式）。"""
        if self._check_dialog is None:
            self._check_dialog = DeviceCheck(self)
            self._check_dialog.busy_changed.connect(
                lambda busy: self._toggle_btn.setEnabled(not busy)
            )
        return self._check_dialog

    def _open_check_dialog(self) -> None:
        self.check_dialog.open()

    def _launch_qwen(self) -> None:
        if not self.launch_button.isEnabled():
            return
        self.launch_button.setEnabled(False)
        self.launch_status.setText("正在检查本机端口并等待服务就绪…")

        def work():
            try:
                result = local_qwen.start()
            except Exception as exc:
                result = f"启动失败：{exc}"
            try:
                self._launch_finished.emit(result)
            except RuntimeError:
                pass  # Window destroyed during shutdown.

        threading.Thread(target=work, name="local-qwen-launch", daemon=True).start()

    def _show_launch_result(self, result: str) -> None:
        self.launch_status.setText(result)
        self.launch_button.setEnabled(True)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._orb.start_animation()

    def hideEvent(self, event) -> None:  # noqa: N802
        if self._check_dialog is not None:
            self._check_dialog.reject()
        super().hideEvent(event)
        self._orb.stop_animation()

    # ------------------------------------------------------------------
    def set_character(self, character_id: str, name: str) -> None:
        self._character_id = character_id
        self._character_name = name
        self._name.setText(name or "未选择角色")
        self._avatar.setText("NEXUS")

    def set_state(self, state: str) -> None:
        self._orb.set_state(state)
        _color, text = _STATE_STYLE.get(state, ("#8b93a1", state))
        self._state_label.setText(text)

    def set_level(self, level: float) -> None:
        self._orb.set_level(level)

    def _append_transcript_line(self, label: str, text: str, color: str) -> None:
        cursor = self._transcript.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self._transcript.document().isEmpty():
            cursor.insertBlock()
        cursor.insertHtml(f"<b style='color:{color}'>{label}</b>")
        cursor.insertText(text)
        self._transcript.setTextCursor(cursor)
        self._transcript.ensureCursorVisible()

    def append_user_text(self, text: str) -> None:
        self._reply_start = None
        self._append_transcript_line("你：", text, "#b9c4e6")

    def append_partial_text(self, text: str) -> None:
        """显示识别中的中间结果（实时字幕）。

        每次 partial 覆盖上一次；最终结果落进对话记录后自动收起。
        """
        self._partial_label.setText(f"正在识别：{text}" if text else "")
        self._partial_label.setVisible(bool(text))

    def clear_partial_text(self) -> None:
        """收起实时字幕（最终结果已入记录时调用）。"""
        self._partial_label.setText("")
        self._partial_label.setVisible(False)

    def append_reply_text(self, text: str) -> None:
        if self._reply_start is None:
            cursor = self._transcript.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            if not self._transcript.document().isEmpty():
                cursor.insertBlock()
            cursor.insertHtml(
                f"<b style='color:#4caf7d'>{self._character_name or '对方'}：</b>"
            )
            self._reply_start = cursor.position()
            cursor.insertText(" ")
        cursor = self._transcript.textCursor()
        cursor.setPosition(self._reply_start)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(text)
        self._transcript.setTextCursor(cursor)
        self._transcript.ensureCursorVisible()

    def append_error(self, message: str) -> None:
        self._reply_start = None
        self._append_transcript_line("⚠ ", message, "#e05c5c")

    def clear_transcript(self) -> None:
        self._transcript.clear()
        self._reply_start = None

    def set_running(self, running: bool) -> None:
        self.check_button.setEnabled(not running)
        if running and self._check_dialog is not None:
            self._check_dialog.reject()
        self._toggle_btn.setText("结束语音对话" if running else "开始语音对话")
        self._toggle_btn.setIcon(line_icon("stop" if running else "mic"))

    # ------------------------------------------------------------------
    def _on_toggle(self) -> None:
        toggle = getattr(self, "_on_toggle_requested", None)
        if callable(toggle):
            toggle()

    def _on_stop_speaking(self) -> None:
        stopper = getattr(self, "_on_stop_speech_requested", None)
        if callable(stopper):
            stopper()
