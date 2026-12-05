from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout


class HistoryFind(QDialog):
    def __init__(self, area):
        super().__init__(area)
        self.area = area
        self.setWindowTitle("查找当前对话")
        self.resize(540, 360)
        layout = QVBoxLayout(self)
        self.query = QLineEdit()
        self.query.setPlaceholderText("输入聊天原文，回车跳转，Esc 关闭")
        self.status = QLabel()
        self.results = QListWidget()
        for widget in (self.query, self.status, self.results):
            layout.addWidget(widget)
        self.query.textChanged.connect(self.refresh)
        self.query.returnPressed.connect(self.choose)
        self.results.itemActivated.connect(self.choose)
        self.refresh("")

    def refresh(self, query):
        self.results.clear()
        for message in self.area.find_text(query):
            text = message.content
            pos = max(0, text.casefold().find(query.strip().casefold()) - 18)
            snippet = ("…" if pos else "") + " ".join(text[pos:pos+90].splitlines())
            speaker = message.speaker_name or ("你" if message.role == "user" else "角色")
            item = QListWidgetItem(f"{speaker}  {message.timestamp}  ·  {snippet}")
            item.setData(Qt.ItemDataRole.UserRole, message.id)
            self.results.addItem(item)
        self.status.setText(f"范围：当前对话已载入的消息  ·  {self.results.count()} 条匹配")
        self.results.setCurrentRow(0)

    def choose(self, *_):
        item = self.results.currentItem()
        if item and self.area.reveal_message(item.data(Qt.ItemDataRole.UserRole)):
            self.accept()
