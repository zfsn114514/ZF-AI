"""Local-only audio loopback; workers never reference Qt objects."""
from queue import Empty, SimpleQueue
from threading import Event, Thread

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QPushButton, QVBoxLayout
from nexus_ai.services.voice import device_check


class DeviceCheck(QDialog):
    busy_changed = Signal(bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('设备自检')
        self.setModal(True)
        box = QVBoxLayout(self)
        box.addWidget(QLabel('开始后，请说约 3 秒话，然后听回放。\n声音只在本机内存中处理，不保存，也不发给模型。'))
        self.status = QLabel('尚未录音'); self.status.setWordWrap(True)
        self.meter = QProgressBar(); self.meter.setRange(0, 100)
        self.start_button = QPushButton('开始自检'); self.start_button.clicked.connect(self.start)
        self.heard = QPushButton('听到了'); self.missed = QPushButton('没听到')
        self.heard.clicked.connect(lambda: self.verdict('已确认听到自己的声音。'))
        self.missed.clicked.connect(lambda: self.verdict('请检查默认输出设备和音量，再试一次。'))
        close = QPushButton('取消 / 关闭'); close.clicked.connect(self.reject)
        for w in (self.status, self.meter, self.start_button, self.heard, self.missed, close):
            box.addWidget(w)
        self.heard.hide(); self.missed.hide(); self.cancel = None
        self.timer = QTimer(self); self.timer.setInterval(40); self.timer.timeout.connect(self.drain)
        parent.destroyed.connect(self.stop)

    def verdict(self, text):
        self.status.setText(text); self.heard.hide(); self.missed.hide()

    def stop(self, *_):
        if self.cancel is not None:
            self.cancel.set()

    def done(self, result):
        self.stop(); super().done(result)

    def start(self):
        if self.cancel is not None:
            return
        self.cancel = cancel = Event(); self.events = events = SimpleQueue()
        self.verdict('正在打开默认麦克风…'); self.meter.setValue(0)
        self.start_button.setEnabled(False); self.busy_changed.emit(True)
        def work():
            try:
                result = device_check.run_device_check(cancel, lambda s: events.put(('stage', s)), lambda v: events.put(('level', v)))
            except Exception:
                result = {'status': 'error', 'message': '设备自检失败，请检查音频设备后重试。'}
            events.put(('done', result))
        Thread(target=work, daemon=True).start(); self.timer.start()

    def drain(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except Empty:
                return
            if kind == 'level':
                self.meter.setValue(round(value * 100))
            elif kind == 'stage':
                self.status.setText('正在录音，请说话…' if value == 'recording' else '正在回放，请听…')
            else:
                cancelled = self.cancel.is_set(); self.cancel = None; self.timer.stop()
                self.verdict('已取消自检。' if cancelled else value['message'])
                confirm = not cancelled and value['status'] == 'played'
                self.heard.setVisible(confirm); self.missed.setVisible(confirm)
                self.start_button.setText('重新自检'); self.start_button.setEnabled(True)
                self.busy_changed.emit(False); return
