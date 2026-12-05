"""按名称或别名查找工作区页面。"""
from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout


class NavigationPalette(QDialog):
    page_requested = Signal(int)

    def __init__(self, entries, parent):
        super().__init__(parent)
        self.setObjectName("navigationPalette")
        self.setWindowTitle("快速导航")
        self._entries = entries
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        heading = QLabel("跳转到页面")
        heading.setStyleSheet("font-size: 19px; font-weight: 600;")
        layout.addWidget(heading)
        self.search = QLineEdit()
        self.search.setAccessibleName("搜索页面")
        self.search.setPlaceholderText("搜索页面，如：日记、voice…")
        self.search.setClearButtonEnabled(True)
        self.search.installEventFilter(self)
        layout.addWidget(self.search)
        self.results = QListWidget()
        self.results.setAccessibleName("匹配的页面")
        layout.addWidget(self.results, 1)
        self.empty = QLabel("未找到匹配的页面\n\n试试中文名称或英文关键词，或清空搜索查看全部页面。")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty, 1)
        hints = QLabel("↑ ↓  选择页面       Enter  打开       Esc  取消")
        hints.setObjectName("muted")
        layout.addWidget(hints)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._choose)
        self.results.itemClicked.connect(self._choose)
        self.results.itemActivated.connect(self._choose)
        self.resize(450, 440)

    def present(self):
        self.search.clear()
        self._filter("")
        self.open()
        self.search.setFocus()

    def _filter(self, query):
        self.results.clear()
        words = query.casefold().split()
        for page, label, aliases, icon in self._entries:
            if all(word in (label + " " + aliases).casefold() for word in words):
                item = QListWidgetItem(icon, label)
                item.setSizeHint(QSize(0, 35))
                item.setData(Qt.ItemDataRole.UserRole, page)
                self.results.addItem(item)
        self.results.setCurrentRow(0)
        self.results.setVisible(bool(self.results.count()))
        self.empty.setVisible(not self.results.count())

    def eventFilter(self, obj, event):
        if obj is self.search and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                delta = 1 if event.key() == Qt.Key.Key_Down else -1
                row = max(0, min(self.results.currentRow() + delta, self.results.count() - 1))
                self.results.setCurrentRow(row)
                return True
        return super().eventFilter(obj, event)

    def _choose(self, *_):
        item = self.results.currentItem()
        if self.isVisible() and item is not None:
            page = item.data(Qt.ItemDataRole.UserRole)
            self.accept()
            self.page_requested.emit(page)
