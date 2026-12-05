"""语音控制区：麦克风开关 + 聆听状态 + 识别结果回填。

* 通过 VoiceService 协议工作，不内置任何 ASR 逻辑。
* 识别回调可能来自任意线程，通过 Qt 信号 marshal 到 GUI 线程。
* 可用性探测（ASR 后端 + 麦克风枚举）放到后台线程，避免在聊天页构造期
  同步阻塞主界面；结果就绪后经定时器回写按钮状态。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton

from nexus_ai.ui.viewmodels.interfaces import VoiceService
from nexus_ai.ui.widgets.line_icons import line_icon


class _VoiceSignals(QObject):
    partial = Signal(str)
    final = Signal(str)
    failed = Signal(str)


class VoicePanel(QFrame):
    """输入条内嵌的语音控制组件。"""

    text_captured = Signal(str)  # 最终识别文本

    def __init__(self, service: VoiceService, parent: QFrame | None = None) -> None:
        super().__init__(parent)
        self._service = service
        self._listen_id: str | None = None
        self._signals = _VoiceSignals(self)
        self._signals.partial.connect(self._on_partial)
        self._signals.final.connect(self._on_final)
        self._signals.failed.connect(self._on_error)
        self._partial_text = ""
        # 探测结果先存到字段，后台线程写完，GUI 线程定时器回写控件。
        self._probe_state: tuple[bool, str] | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        # 可用性要看**真实原因**（缺依赖 / 没有麦克风），才能给出可操作的提示。
        # 探测可能触发 ASR 后端加载与麦克风设备枚举（几百毫秒级），不能在
        # 构造期同步跑——否则聊天页还没显示就先卡住。这里先置为待定：麦克风
        # 按钮先禁用，探测结束后再按结果启用。
        self.setObjectName("voiceInputPanel")
        self._status = QLabel("检测中…")
        self._status.setObjectName("mutedSmall")
        self._status.setMaximumWidth(150)
        layout.addWidget(self._status)

        self._mic_btn = QPushButton()
        self._mic_btn.setText("开始语音")
        self._mic_btn.setIcon(line_icon("mic"))
        self._mic_btn.setObjectName("inputToolButton")
        self._mic_btn.setCheckable(True)
        self._mic_btn.setEnabled(False)
        self._mic_btn.setToolTip("正在检测语音输入设备…")
        self._mic_btn.toggled.connect(self._on_toggled)
        layout.addWidget(self._mic_btn)

        # 停止朗读（自动朗读时能立刻闭嘴）
        self._stop_btn = QPushButton()
        self._stop_btn.setText("停止")
        self._stop_btn.setIcon(line_icon("stop"))
        self._stop_btn.setObjectName("inputToolButton")
        self._stop_btn.setToolTip("停止当前朗读")
        self._stop_btn.clicked.connect(self._on_stop_speaking)
        layout.addWidget(self._stop_btn)

        self._probe_timer = QTimer(self)
        self._probe_timer.setInterval(120)
        self._probe_timer.timeout.connect(self._poll_probe)
        self._start_probe()

    # ------------------------------------------------------------------
    def _start_probe(self) -> None:
        """后台线程探测语音输入可用性，结果由 ``_poll_probe`` 回写。"""

        def _work() -> None:
            self._probe_state = self._probe(self._service)

        threading.Thread(target=_work, daemon=True, name="nexus-voice-panel-probe").start()
        self._probe_timer.start()

    def _poll_probe(self) -> None:
        if self._probe_state is None:
            return
        self._probe_timer.stop()
        ok, reason = self._probe_state
        try:
            self._apply_probe(ok, reason)
        except RuntimeError:
            # 面板已随窗口销毁：后台探测结果不再回写
            return

    def _apply_probe(self, ok: bool, reason: str) -> None:
        self._mic_btn.setEnabled(ok)
        if ok:
            self._status.setText("语音就绪")
            self._mic_btn.setToolTip("开始语音输入")
        else:
            self._status.setText("语音不可用")
            self._status.setToolTip(reason)
            self._mic_btn.setToolTip(reason or "语音输入不可用")

    # ------------------------------------------------------------------
    def _on_stop_speaking(self) -> None:
        stopper = getattr(self._service, "stop_speaking", None)
        if callable(stopper):
            stopper()
            self._status.setText("已停止朗读")

    # ------------------------------------------------------------------
    @staticmethod
    def _probe(service: VoiceService) -> tuple[bool, str]:
        """取语音输入的真实可用性与原因（老实现只有 is_available）。"""
        getter = getattr(service, "availability", None)
        if callable(getter):
            try:
                result = getter()
                if isinstance(result, tuple) and len(result) == 2:
                    return bool(result[0]), str(result[1] or "")
            except Exception:  # noqa: BLE001 - 探测失败按不可用处理
                pass
        try:
            available = bool(service.is_available())
        except Exception:  # noqa: BLE001
            return (False, "语音服务不可用")
        return (available, "" if available else "语音服务不可用")

    # ------------------------------------------------------------------
    def _on_toggled(self, checked: bool) -> None:
        if checked:
            self._partial_text = ""
            self._status.setText("聆听中… 说完点完成")
            self._mic_btn.setText("完成识别")
            self._mic_btn.setToolTip("结束录音并回填识别文本")
            self._service.start_listening(
                self._signals.partial.emit,
                self._signals.final.emit,
                self._signals.failed.emit,
            )
        else:
            self._service.stop_listening()
            self._status.setText("语音就绪")
            self._mic_btn.setText("开始语音")
            self._mic_btn.setToolTip("开始语音输入")

    def _on_partial(self, text: str) -> None:
        self._partial_text = text
        self._status.setText(f"识别中：{text}")

    def _on_final(self, text: str) -> None:
        self._status.setText("语音就绪")
        self._mic_btn.setChecked(False)
        self._mic_btn.setText("开始语音")
        self.text_captured.emit(text)

    def _on_error(self, error: str) -> None:
        self._status.setText(f"语音错误：{error}")
        self._mic_btn.setChecked(False)
        self._mic_btn.setText("开始语音")
