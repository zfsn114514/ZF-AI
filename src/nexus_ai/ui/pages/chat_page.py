"""聊天主页：角色侧边栏 + 对话中心 + 角色信息面板。

布局（水平三栏，支持窗口缩放）：

    ┌──────────┬──────────────────────┬───────────┐
    │ 角色侧栏  │  顶栏(角色名+状态)    │ 角色信息   │
    │ +新建角色 │  聊天滚动区           │ 头像/人格  │
    │ 角色列表  │  错误横幅(条件显示)    │ 编辑按钮   │
    │          │  输入栏(语音+发送/停止)│ 扩展占位   │
    └──────────┴──────────────────────┴───────────┘

未来扩展（记忆管理 / 角色日记 / 关系图谱 / 生活时间线）在信息面板与
主导航中保留入口占位，V0.1 不实现。
"""
from __future__ import annotations

import time
import uuid
import logging
from dataclasses import replace

from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QObject, QPropertyAnimation, QSettings, QSize, Qt, Signal,
)
from PySide6.QtGui import QFontMetrics, QKeyEvent, QShortcut, QKeySequence
from nexus_ai.ui.dialogs.history_find import HistoryFind
from PySide6.QtWidgets import (
    QFrame,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QPushButton,
    QTextEdit,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.ui.dialogs.character_editor import CharacterEditorDialog
from nexus_ai.ui.pages.chat_drafts import draft_key, draft_settings
from nexus_ai.ui.dialogs.provider_config import ProviderConfigDialog
from nexus_ai.ui.viewmodels.chat_vm import ChatViewModel
from nexus_ai.ui.viewmodels.character_vm import CharacterViewModel
from nexus_ai.ui.viewmodels.interfaces import Character, VoiceService
from nexus_ai.ui.viewmodels.provider_vm import ProviderViewModel
from nexus_ai.ui.widgets.avatar import AvatarLabel
from nexus_ai.ui.widgets.chat_area import ChatArea
from nexus_ai.ui.widgets.status_pill import StatusPill
from nexus_ai.ui.widgets.voice_panel import VoicePanel
from nexus_ai.ui.widgets.line_icons import line_icon

SIDEBAR_WIDTH = 264
INFO_WIDTH = 280
#: 右侧资料面板窄屏下的最小可读宽度
INFO_MIN_WIDTH = 200
#: 面板达到设计宽度 INFO_WIDTH 时的基准窗口宽度
INFO_DESIGN_WINDOW_WIDTH = 1440
_logger = logging.getLogger(__name__)


def _read_file_bytes(path: str) -> bytes:
    """读图片文件（UI 层只做 IO，不做业务判断）。"""
    from pathlib import Path

    return Path(path).read_bytes()


# ---------------------------------------------------------------------------
# 角色侧边栏
# ---------------------------------------------------------------------------
class CharacterSidebar(QFrame):
    character_selected = Signal(str)
    new_character_requested = Signal()
    edit_character_requested = Signal(object)
    delete_character_requested = Signal(object)
    new_group_requested = Signal()
    group_selected = Signal(object)
    edit_group_requested = Signal(str)
    delete_group_requested = Signal(str)

    def __init__(self, vm: CharacterViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self.setObjectName("sidePanel")
        self.setFixedWidth(SIDEBAR_WIDTH)
        self._building = False
        #: 角色主动发消息但当前不在该会话时的未读标记（character_id → 徽标）
        self._unread: dict[str, QLabel] = {}
        self._unread_counts: dict[str, int] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 14, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self._title = QLabel("角色")
        self._title.setObjectName("panelTitle")
        self._count = QLabel("")
        self._count.setObjectName("mutedSmall")
        header.addWidget(self._title)
        header.addStretch(1)
        header.addWidget(self._count)
        layout.addLayout(header)

        self._new_btn = QPushButton("＋ 新建角色")
        self._new_btn.setText("新建角色")
        self._new_btn.setIcon(line_icon("plus", "#F3EFF8"))
        self._new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._new_btn.clicked.connect(self.new_character_requested.emit)
        layout.addWidget(self._new_btn)
        self._new_group_btn = QPushButton("新建群聊")
        self._new_group_btn.setObjectName("ghost")
        self._new_group_btn.setIcon(line_icon("plus"))
        self._new_group_btn.clicked.connect(self.new_group_requested.emit)
        layout.addWidget(self._new_group_btn)
        self._groups = QListWidget()
        self._groups.setObjectName("charList")
        self._groups.setMaximumHeight(112)
        self._groups.setVisible(False)
        self._groups.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._groups.itemClicked.connect(lambda item: self.group_selected.emit(item.data(Qt.ItemDataRole.UserRole)))
        self._groups.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._groups.customContextMenuRequested.connect(self._show_group_menu)
        layout.addWidget(self._groups)
        self._search = QLineEdit()
        self._search.setObjectName("characterSearch")
        self._search.setPlaceholderText("搜索角色…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._filter_characters)
        layout.addWidget(self._search)

        # 加载 / 空状态 / 错误状态
        self._state = QLabel("正在加载角色…")
        self._state.setObjectName("stateLabel")
        self._state.setWordWrap(True)
        self._state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._state)

        self._error_label = QLabel("")
        self._error_label.setObjectName("stateError")
        self._error_label.setWordWrap(True)
        self._error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._retry_btn = QPushButton("重试")
        self._retry_btn.clicked.connect(self._vm.refresh)
        layout.addWidget(self._error_label)
        layout.addWidget(self._retry_btn)

        self._list = QListWidget()
        self._list.setObjectName("charList")
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.itemSelectionChanged.connect(self._on_selection_changed)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._show_character_menu)
        layout.addWidget(self._list, 1)

        self.show_loading()
        self._vm.characters_loaded.connect(self.show_characters)
        self._vm.load_failed.connect(self.show_error)

    # ------------------------------------------------------------------
    # 三种界面状态
    # ------------------------------------------------------------------
    def show_loading(self) -> None:
        self._state.setText("正在加载角色…")
        self._state.setVisible(True)
        self._error_label.setVisible(False)
        self._retry_btn.setVisible(False)
        self._list.setVisible(False)
        self._count.setText("")

    def show_error(self, message: str) -> None:
        self._state.setVisible(False)
        self._error_label.setText(f"加载失败：{message}")
        self._error_label.setVisible(True)
        self._retry_btn.setVisible(True)
        self._list.setVisible(False)

    def show_characters(self, characters: list) -> None:
        selected_id = self.selected_character_id()
        self._building = True
        self._list.clear()
        for character in characters:
            self._make_item(character)
        self._count.setText(f"{len(characters)} 位")
        self._state.setVisible(False)
        self._error_label.setVisible(False)
        self._retry_btn.setVisible(False)
        self._list.setVisible(bool(characters))
        if not characters:
            self._state.setText("还没有角色，点击上方「新建角色」创建一个吧。")
            self._state.setVisible(True)
        self._building = False
        self._filter_characters(self._search.text())
        if selected_id:
            self.select_character(selected_id)

    def _filter_characters(self, query: str) -> None:
        query = query.strip().casefold()
        for row in range(self._list.count()):
            item = self._list.item(row)
            widget = self._list.itemWidget(item)
            haystack = " ".join(label.text() for label in widget.findChildren(QLabel)) if widget else ""
            item.setHidden(bool(query) and query not in haystack.casefold())

    def _show_character_menu(self, point) -> None:
        item = self._list.itemAt(point)
        if item is None:
            return
        character = self._vm.get_character(str(item.data(Qt.ItemDataRole.UserRole)))
        if character is None:
            return
        menu = QMenu(self)
        edit = menu.addAction("编辑角色")
        delete = menu.addAction("删除角色")
        chosen = menu.exec(self._list.viewport().mapToGlobal(point))
        if chosen is edit:
            self.edit_character_requested.emit(character)
        elif chosen is delete:
            self.delete_character_requested.emit(character)


    def selected_character_id(self) -> str | None:
        item = self._list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def select_character(self, character_id: str) -> None:
        self._groups.clearSelection()
        self._list.setCurrentRow(-1)
        for row in range(self._list.count()):
            item = self._list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == character_id:
                self._list.setCurrentItem(item)
                return

    def add_group(self, group: dict) -> None:
        item = QListWidgetItem(f"{group['name']}  ·  {len(group['character_ids'])} 位")
        item.setData(Qt.ItemDataRole.UserRole, group["id"])
        self._groups.addItem(item)
        self._groups.setVisible(True)

    def update_group(self, group: dict) -> None:
        for row in range(self._groups.count()):
            item = self._groups.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == group["id"]:
                item.setText(f"{group['name']}  ·  {len(group['character_ids'])} 位")
                return

    def remove_group(self, group_id: str) -> None:
        for row in range(self._groups.count()):
            if self._groups.item(row).data(Qt.ItemDataRole.UserRole) == group_id:
                self._groups.takeItem(row)
                break
        self._groups.setVisible(self._groups.count() > 0)

    def _show_group_menu(self, point) -> None:
        item = self._groups.itemAt(point)
        if item is None:
            return
        group_id = str(item.data(Qt.ItemDataRole.UserRole))
        menu = QMenu(self)
        edit = menu.addAction("编辑群聊和成员")
        delete = menu.addAction("删除群聊")
        chosen = menu.exec(self._groups.viewport().mapToGlobal(point))
        if chosen is edit:
            self.edit_group_requested.emit(group_id)
        elif chosen is delete:
            self.delete_group_requested.emit(group_id)

    def select_group(self, group_id: str) -> None:
        self._list.clearSelection()
        self._groups.setCurrentRow(-1)
        for row in range(self._groups.count()):
            item = self._groups.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == group_id:
                self._groups.setCurrentItem(item)
                return


    # ------------------------------------------------------------------
    def _make_item(self, character: Character) -> None:
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, character.id)
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(6, 6, 6, 6)
        row_layout.setSpacing(10)
        avatar = AvatarLabel(character.name, size=34, color=character.avatar_color)
        avatar.set_character(character.name, character.avatar_color, character.avatar_path)
        text_box = QVBoxLayout()
        text_box.setSpacing(1)
        name = QLabel(character.name)
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setObjectName("charListName")
        unread = QLabel("●")
        unread.setObjectName("charUnread")
        unread.setVisible(False)
        unread.setToolTip("有新消息")
        self._unread[character.id] = unread
        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(4)
        name_row.addWidget(name)
        name_row.addWidget(unread)
        name_row.addStretch(1)
        persona_text = character.persona or character.greeting or "（暂无简介）"
        persona = QLabel(self._elide(persona_text, 150))
        persona.setTextFormat(Qt.TextFormat.PlainText)
        persona.setObjectName("charListDesc")
        text_box.addLayout(name_row)
        text_box.addWidget(persona)
        row_layout.addWidget(avatar)
        row_layout.addLayout(text_box, 1)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(2)
        edit_btn = QPushButton()
        edit_btn.setObjectName("characterRowAction")
        edit_btn.setIcon(line_icon("edit"))
        edit_btn.setFixedSize(24, 28)
        edit_btn.setToolTip("编辑角色")
        edit_btn.clicked.connect(lambda _checked=False, c=character: self.edit_character_requested.emit(c))
        delete_btn = QPushButton()
        delete_btn.setObjectName("characterRowActionDanger")
        delete_btn.setIcon(line_icon("trash"))
        delete_btn.setFixedSize(24, 28)
        delete_btn.setToolTip("删除角色")
        delete_btn.clicked.connect(lambda _checked=False, c=character: self.delete_character_requested.emit(c))
        actions.addWidget(edit_btn)
        actions.addWidget(delete_btn)
        row_layout.addLayout(actions)
        item.setSizeHint(row.sizeHint())
        self._list.addItem(item)
        self._list.setItemWidget(item, row)

    def bump_unread(self, character_id: str) -> None:
        """角色主动发言时给列表项打未读标记。"""
        badge = self._unread.get(character_id)
        if badge is None:
            return
        count = self._unread_counts.get(character_id, 0) + 1
        self._unread_counts[character_id] = count
        badge.setText("●" if count == 1 else f"●{count}")
        badge.setVisible(True)

    def clear_unread(self, character_id: str) -> None:
        self._unread_counts.pop(character_id, None)
        badge = self._unread.get(character_id)
        if badge is not None:
            badge.setVisible(False)

    def unread_count(self, character_id: str) -> int:
        return self._unread_counts.get(character_id, 0)

    @staticmethod
    def _elide(text: str, width_px: int) -> str:
        metrics = QFontMetrics(QLabel().font())
        return metrics.elidedText(text, Qt.TextElideMode.ElideRight, width_px)

    def _on_selection_changed(self) -> None:
        if self._building:
            return
        cid = self.selected_character_id()
        if cid:
            self.character_selected.emit(cid)


class GroupChatDialog(QDialog):
    """创建群聊并选择至少两个 AI 成员。"""

    def __init__(self, characters: list[Character], group: dict | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑群聊" if group else "新建群聊")
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("给群聊起个名字"))
        self.name_input = QLineEdit(group["name"] if group else "新的群聊")
        layout.addWidget(self.name_input)
        layout.addWidget(QLabel("选择至少两位 AI 成员"))
        self.members = QListWidget()
        selected = set(group["character_ids"]) if group else set()
        for character in characters:
            item = QListWidgetItem(character.name)
            item.setData(Qt.ItemDataRole.UserRole, character.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if character.id in selected else Qt.CheckState.Unchecked)
            self.members.addItem(item)
        layout.addWidget(self.members)
        self.error = QLabel("")
        self.error.setObjectName("stateError")
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_ids(self) -> list[str]:
        return [str(self.members.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.members.count()) if self.members.item(i).checkState() == Qt.CheckState.Checked]

    def _accept_if_valid(self) -> None:
        if len(self.selected_ids()) < 2:
            self.error.setText("群聊至少需要两位 AI 成员。")
            return
        self.accept()


class _GroupChatBridge(QObject):
    chunk = Signal(str, str)
    finished = Signal(str, object)
    failed = Signal(str, str)



# ---------------------------------------------------------------------------
# 角色信息面板
# ---------------------------------------------------------------------------
class CharacterInfoPanel(QFrame):
    edit_requested = Signal(object)  # Character

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("infoPanel")
        self.setMinimumWidth(0)
        self.setMaximumWidth(INFO_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._character: Character | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 18, 16, 16)
        layout.setSpacing(10)

        title = QLabel("角色资料")
        title.setObjectName("panelTitle")
        layout.addWidget(title)
        card = QFrame()
        card.setObjectName("profileIdentity")
        identity = QVBoxLayout(card)
        identity.setContentsMargins(14, 14, 14, 14)
        identity.setSpacing(6)
        self._avatar = AvatarLabel("?", size=48)
        identity.addWidget(self._avatar)
        self._name = QLabel("未选择角色")
        self._name.setObjectName("charName")
        self._tags = QLabel()
        self._tags.setObjectName("profileTags")
        for label in (self._name, self._tags):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            identity.addWidget(label)
        layout.addWidget(card)

        self._sections = QTabWidget()
        self._sections.setObjectName("profileSections")
        self._sections.tabBar().setAccessibleName("角色资料章节")
        self._sections.tabBar().setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._persona = self._add_section("角色设定")
        self._greeting = self._add_section("开场白")
        layout.addWidget(self._sections, 1)
        self._edit_btn = QPushButton("编辑角色")
        self._edit_btn.setObjectName("profileEdit")
        self._edit_btn.setIcon(line_icon("edit"))
        self._edit_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._edit_btn.clicked.connect(self._on_edit_clicked)
        layout.addWidget(self._edit_btn)
        self.clear_character()

    def _add_section(self, title: str) -> QLabel:
        scroll = QScrollArea()
        scroll.setObjectName("profileBody")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        label = QLabel()
        label.setObjectName("profileCopy")
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setContentsMargins(12, 14, 12, 14)
        scroll.setWidget(label)
        self._sections.addTab(scroll, title)
        return label

    def clear_character(self) -> None:
        self.set_character(None)

    def _on_edit_clicked(self) -> None:
        if self._character is not None:
            self.edit_requested.emit(self._character)

    def set_character(self, character: Character | None) -> None:
        if character is None or getattr(self._character, "id", None) != character.id:
            self._sections.setCurrentIndex(0)
        self._character = character
        self._greeting.setText((character.greeting if character else "") or "暂无开场白。")
        if character is None:
            self._avatar.set_character("?")
            self._name.setText("未选择角色")
            self._tags.setText("")
            self._persona.setText("在左侧选择一个角色，或创建新角色。")
            self._edit_btn.setEnabled(False)
            return
        self._avatar.set_character(character.name, character.avatar_color, character.avatar_path)
        self._name.setText(character.name)
        self._tags.setText(" · ".join(character.tags) if character.tags else "暂无标签")
        self._persona.setText(character.persona or "（暂无人格设定）")
        self._edit_btn.setEnabled(True)


# ---------------------------------------------------------------------------
# 输入编辑框（Enter 发送 / Shift+Enter 换行）
# ---------------------------------------------------------------------------
class ChatInputEdit(QTextEdit):
    send_requested = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt 命名)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.send_requested.emit()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------------------
# 输入栏（语音控制 + 发送/停止）
# ---------------------------------------------------------------------------
class InputBar(QFrame):
    send_requested = Signal(str)
    stop_requested = Signal()
    read_aloud_requested = Signal()
    #: 选中文件路径时发出
    files_picked = Signal(list)
    #: 点「表情」时发出（由聊天页打开表情选择器）
    meme_picker_requested = Signal()
    #: 发送时带上附件清单
    send_with_attachments = Signal(str, list)

    #: 输入框高度范围（像素）：够写三四行，也不会把对话区挤掉
    INPUT_MIN_H = 80
    INPUT_MAX_H = 200

    def __init__(self, voice_service: VoiceService | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("inputBar")
        self._generating = False
        # 待发送的附件（图片描述符）
        self._attachments: list = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(8)

        # 附件缩略图条（有附件时才可见）
        self._attachment_bar = QHBoxLayout()
        self._attachment_bar.setContentsMargins(0, 0, 0, 0)
        self._attachment_bar.setSpacing(6)
        self._attachment_widget = QWidget()
        self._attachment_widget.setLayout(self._attachment_bar)
        self._attachment_widget.setObjectName("attachmentTray")
        self._attachment_widget.setVisible(False)
        layout.addWidget(self._attachment_widget)

        self._input = ChatInputEdit()
        self._input.setObjectName("chatInput")
        self._input.setPlaceholderText("说点什么…  Enter 发送，Shift+Enter 换行")
        self._input.setFixedHeight(self.INPUT_MIN_H)
        self._input.send_requested.connect(self._emit_send)
        layout.addWidget(self._input)

        row = QHBoxLayout()
        row.setSpacing(6)
        self._attach_btn = QPushButton("附件")
        self._attach_btn.setIcon(line_icon("paperclip", size=16))
        self._attach_btn.setIconSize(QSize(16, 16))
        self._attach_btn.setObjectName("inputToolButton")
        self._attach_btn.setToolTip("可添加图片以及 TXT、Markdown、CSV、JSON 文本文件")
        self._attach_btn.clicked.connect(self._emit_attach)
        row.addWidget(self._attach_btn)
        self._meme_btn = QPushButton("表情")
        self._meme_btn.setIcon(line_icon("smile", size=16))
        self._meme_btn.setIconSize(QSize(16, 16))
        self._meme_btn.setObjectName("inputToolButton")
        self._meme_btn.setToolTip("挑一张表情包发给对方（也可以让 AI 自己发）")
        self._meme_btn.clicked.connect(self.meme_picker_requested.emit)
        row.addWidget(self._meme_btn)
        if voice_service is not None:
            self._voice = VoicePanel(voice_service)
            self._voice.text_captured.connect(self._on_voice_text)
            row.addWidget(self._voice)
        else:
            self._voice = None
        row.addStretch(1)

        self._read_btn = QPushButton("朗读")
        self._read_btn.setIcon(line_icon("volume", size=16))
        self._read_btn.setIconSize(QSize(16, 16))
        self._read_btn.setObjectName("inputToolButton")
        self._read_btn.setToolTip("朗读最近一条 AI 回复")
        self._read_btn.clicked.connect(self.read_aloud_requested.emit)
        row.addWidget(self._read_btn)

        self._stop_btn = QPushButton("■ 停止生成")
        self._stop_btn.setText("停止生成")
        self._stop_btn.setIcon(line_icon("stop", "#F08B91", size=16))
        self._stop_btn.setIconSize(QSize(16, 16))
        self._stop_btn.setMinimumHeight(36)
        self._stop_btn.setObjectName("dangerOutline")
        self._stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stop_btn.setToolTip("中断当前的流式生成")
        self._stop_btn.clicked.connect(self.stop_requested.emit)
        self._stop_btn.setVisible(False)
        row.addWidget(self._stop_btn)

        self._send_btn = QPushButton("发送")
        self._send_btn.setObjectName("primary")
        self._send_btn.setMinimumSize(92, 38)
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setDefault(True)
        self._send_btn.clicked.connect(self._emit_send)
        row.addWidget(self._send_btn)

        layout.addLayout(row)
        self._input.textChanged.connect(self._update_send_enabled)
        self._input.textChanged.connect(self._auto_grow)
        self._update_send_enabled()

    # ------------------------------------------------------------------
    def _emit_attach(self) -> None:
        """打开文件选择框（支持图片和常见文本文件）。"""
        from PySide6.QtWidgets import QFileDialog

        paths, _selected = QFileDialog.getOpenFileNames(
            self,
            "添加文件",
            "",
            "支持的文件 (*.png *.jpg *.jpeg *.webp *.gif *.bmp *.txt *.md *.csv *.json *.docx *.pdf);;所有文件 (*)",
        )
        if paths:
            self.files_picked.emit(paths)

    def set_attachments(self, attachments: list) -> None:
        """设置待发送的附件（描述符列表），并显示文件名标签。"""
        self._attachments = list(attachments or [])
        while self._attachment_bar.count():
            item = self._attachment_bar.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        for attachment in self._attachments:
            chip = QLabel(str(attachment.get("name") or "图片"))
            chip.setObjectName("attachmentChip")
            chip.setToolTip(str(attachment.get("path") or ""))
            self._attachment_bar.addWidget(chip)
        self._attachment_bar.addStretch(1)
        self._attachment_widget.setVisible(bool(self._attachments))
        self._update_send_enabled()

    def _emit_send(self) -> None:
        if not self._generating:
            text = self._input.toPlainText().strip()
            if self._attachments:
                self.send_with_attachments.emit(text, list(self._attachments))
                self.set_attachments([])
            elif text:
                self.send_requested.emit(text)

    def _update_send_enabled(self) -> None:
        has_text = bool(self._input.toPlainText().strip()) or bool(self._attachments)
        self._send_btn.setEnabled(has_text and not self._generating)

    def _auto_grow(self) -> None:
        """输入框随内容增高（封顶 ``INPUT_MAX_H``）。

        固定高度会把超过三行的输入裁掉——用户看不到自己写了什么，
        回车发送后才发现内容被截断。高度按文档真实排版算，超出上限则
        输入框内部滚动。
        """
        doc = self._input.document()
        viewport_w = max(1, self._input.viewport().width())
        doc.setTextWidth(viewport_w)
        layout = doc.documentLayout()
        layout.documentSize()
        need = int(layout.documentSize().height())
        # QSS 里 QTextEdit 加了上下内边距，视口比控件矮一点
        margin = max(0, self._input.height() - self._input.viewport().height())
        target = min(self.INPUT_MAX_H, max(self.INPUT_MIN_H, need + margin + 8))
        if target != self._input.height():
            self._input.setFixedHeight(target)

    def set_generating(self, active: bool) -> None:
        self._generating = active
        self._stop_btn.setVisible(active)
        self._send_btn.setText("生成中…" if active else "发送")
        self._update_send_enabled()

    def clear_input(self) -> None:
        self._input.clear()

    def insert_text(self, text: str) -> None:
        """语音识别结果回填输入框。"""
        current = self._input.toPlainText()
        sep = "" if not current.strip() else " "
        self._input.setPlainText(current + sep + text)
        cursor = self._input.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self._input.setTextCursor(cursor)

    def focus_input(self) -> None:
        self._input.setFocus()

    def _on_voice_text(self, text: str) -> None:
        self.insert_text(text)
        self.focus_input()


# ---------------------------------------------------------------------------
# 聊天主页
# ---------------------------------------------------------------------------
class ChatPage(QWidget):
    #: 用户发出了消息（携带角色 id，供主动消息服务重置沉默计时）
    user_message_sent = Signal(str)

    def __init__(
        self,
        chat_vm: ChatViewModel,
        character_vm: CharacterViewModel,
        provider_vm: ProviderViewModel,
        voice_service: VoiceService | None,
        model_router: object | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.chat_vm = chat_vm
        self.character_vm = character_vm
        self.provider_vm = provider_vm
        self._voice_service = voice_service
        self._model_router = model_router
        self._active_stream_msg_id: str | None = None
        self._group_sessions: dict[str, dict] = {}
        self._active_group_id: str | None = None
        self._group_member_index = 0
        self._group_busy = False
        self._group_generation_id: str | None = None
        self._group_turn_has_user = False
        self._group_bridge = _GroupChatBridge(self)
        self._group_bridge.chunk.connect(self._on_group_chunk)
        self._group_bridge.finished.connect(self._on_group_finished)
        self._group_bridge.failed.connect(self._on_group_failed)
        self._group_store_path = self._resolve_group_store_path()

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 左：角色侧边栏 ----
        self.sidebar = CharacterSidebar(character_vm)
        self._load_group_sessions()
        for group in self._group_sessions.values():
            self.sidebar.add_group(group)
        self.sidebar.new_character_requested.connect(self._open_new_character)
        self.sidebar.edit_character_requested.connect(self._open_edit_character)
        self.sidebar.delete_character_requested.connect(self._confirm_delete_character)
        self.sidebar.new_group_requested.connect(self._open_new_group)
        self.sidebar.group_selected.connect(self._select_group)
        self.sidebar.edit_group_requested.connect(self._edit_group)
        self.sidebar.delete_group_requested.connect(self._delete_group)
        self.sidebar.character_selected.connect(self._on_character_selected)
        root.addWidget(self.sidebar)

        # ---- 中：对话中心 ----
        center = QVBoxLayout()
        center.setContentsMargins(0, 0, 0, 0)
        center.setSpacing(0)

        top_bar = QFrame()
        top_bar.setObjectName("topBar")
        top_bar.setFixedHeight(56)
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(20, 10, 20, 10)
        top_layout.setSpacing(10)
        self._page_title = QLabel("ZF 对话")
        self._page_title.setObjectName("pageTitle")
        self._page_title.setTextFormat(Qt.TextFormat.PlainText)
        self._status_pill = StatusPill()
        # **先订阅再取当前值**：反过来的话，状态恰好在两句之间变化时，
        # 药丸会永远停在旧值（状态栏却是对的）——本地模型探活很快，
        # 这个窗口期真的会被撞上。
        provider_vm.status_changed.connect(self._status_pill.set_status)
        self._status_pill.set_status(provider_vm.status)
        # 状态药丸只有 error 态可点，连接正常时用户就没有入口去换模型了——
        # 这里补一个常驻的"模型服务"按钮，随时能开 Provider 配置对话框。
        self._provider_btn = QPushButton("⚙ 模型服务")
        self._provider_btn.setObjectName("ghost")
        self._provider_btn.setToolTip("配置模型服务（地址 / API Key / 模型）")
        self._provider_btn.clicked.connect(self._open_provider_config)
        self._group_continue_btn = QPushButton("让 AI 们继续聊")
        self._group_continue_btn.setObjectName("ghost")
        self._group_continue_btn.setIcon(line_icon("chat"))
        self._group_continue_btn.setVisible(False)
        self._group_continue_btn.clicked.connect(self._continue_group_chat)
        self._info_toggle_btn = QPushButton("收起介绍")
        self._info_toggle_btn.setObjectName("ghost")
        self._info_toggle_btn.setIcon(line_icon("panel"))
        self._info_toggle_btn.setCheckable(True)
        self._info_toggle_btn.setChecked(True)  # 选中 = 面板展开
        self._info_toggle_btn.setToolTip("显示/收起右侧角色资料")
        self._info_toggle_btn.clicked.connect(self._toggle_info_panel)
        top_layout.addWidget(self._page_title)
        top_layout.addStretch(1)
        top_layout.addWidget(self._info_toggle_btn)
        top_layout.addWidget(self._status_pill)
        top_layout.addWidget(self._group_continue_btn)
        top_layout.addWidget(self._provider_btn)
        center.addWidget(top_bar)

        self.chat_area = ChatArea()
        center.addWidget(self.chat_area, 1)
        find_button = QPushButton("查找")
        find_button.setToolTip("查找当前对话原文 (Ctrl+F)")
        top_layout.insertWidget(2, find_button)
        def open_find():
            dialog = HistoryFind(self.chat_area)
            dialog.exec()
            dialog.deleteLater()
        find_button.clicked.connect(open_find)
        self._find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self._find_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._find_shortcut.activated.connect(open_find)

        # 错误横幅（默认隐藏；按错误类型切换「重试」/「配置」按钮）
        self._error_banner = QFrame()
        self._error_banner.setObjectName("errorBanner")
        banner_layout = QHBoxLayout(self._error_banner)
        banner_layout.setContentsMargins(12, 6, 12, 6)
        self._error_text = QLabel("")
        self._error_text.setObjectName("errorBannerText")
        self._error_text.setWordWrap(True)
        self._error_text.setTextFormat(Qt.TextFormat.PlainText)
        self._retry_btn = QPushButton("↻ 重试")
        self._retry_btn.clicked.connect(self._retry_last)
        self._config_btn = QPushButton("⚙ 打开 Provider 配置")
        self._config_btn.clicked.connect(self._open_provider_config)
        self._dismiss_btn = QPushButton("关闭")
        self._dismiss_btn.setObjectName("ghost")
        self._dismiss_btn.clicked.connect(self.hide_error_banner)
        banner_layout.addWidget(self._error_text, 1)
        banner_layout.addWidget(self._retry_btn)
        banner_layout.addWidget(self._config_btn)
        banner_layout.addWidget(self._dismiss_btn)
        self._error_banner.setVisible(False)
        center.addWidget(self._error_banner)

        self._drafts = draft_settings()
        self._draft_key: str | None = None
        self.input_bar = InputBar(voice_service)
        self.input_bar._input.textChanged.connect(self._save_draft)
        self.input_bar.send_requested.connect(self._send_text)
        self.input_bar.send_with_attachments.connect(self._send_with_attachments)
        self.input_bar.read_aloud_requested.connect(self._read_latest_reply)
        self.input_bar.files_picked.connect(self._on_files_picked)
        self.input_bar.meme_picker_requested.connect(self._open_meme_picker)
        self.input_bar.stop_requested.connect(self._stop_generation)
        center.addWidget(self.input_bar)

        center_widget = QWidget()
        center_widget.setLayout(center)
        root.addWidget(center_widget, 1)

        # ---- 右：角色信息面板 ----
        self.info_panel = CharacterInfoPanel()
        self.info_panel.edit_requested.connect(self._open_edit_character)
        root.addWidget(self.info_panel)
        self._info_panel_animation = QPropertyAnimation(self.info_panel, b"maximumWidth", self)
        self._info_panel_animation.setDuration(220)
        self._info_panel_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._info_panel_animation.finished.connect(self._on_info_animation_finished)
        self._info_panel_collapsed = False

        # ---- ViewModel 信号接线 ----
        character_vm.characters_loaded.connect(self._on_characters_loaded)
        character_vm.character_deleted.connect(self._on_character_deleted)
        character_vm.character_saved.connect(self._on_character_saved)
        chat_vm.history_loading.connect(self._on_history_loading)
        chat_vm.history_loaded.connect(self._on_history_loaded)
        chat_vm.message_added.connect(self._on_message_added)
        chat_vm.message_content_changed.connect(self._on_message_content_changed)
        chat_vm.stream_started.connect(self._on_stream_started)
        chat_vm.stream_chunk.connect(self._on_stream_chunk)
        chat_vm.stream_thinking.connect(self._on_stream_thinking)
        chat_vm.message_thinking_changed.connect(self._on_message_thinking_changed)
        chat_vm.message_attachments_changed.connect(self.chat_area.set_message_attachments)
        chat_vm.stream_finished.connect(self._on_stream_finished)
        chat_vm.stream_failed.connect(self._on_stream_failed)
        chat_vm.generation_active.connect(self.input_bar.set_generating)
        chat_vm.history_cleared.connect(self.chat_area.reset_history)
        chat_vm.message_removed.connect(self.chat_area.remove_message)
        # error 态药丸可点击 → 打开 Provider 配置
        self._status_pill.clicked.connect(self._open_provider_config)

        # 首次加载
        self.sidebar.show_loading()
        character_vm.refresh()

    # ------------------------------------------------------------------
    # 角色选择
    # ------------------------------------------------------------------
    def _on_characters_loaded(self, characters: list) -> None:
        for group in self._group_sessions.values():
            valid_ids = {c.id for c in characters}
            group["character_ids"] = [cid for cid in group["character_ids"] if cid in valid_ids]
        if self._group_sessions:
            self._save_group_sessions()
        preferred = getattr(self, "_preferred_character_id", None)
        if preferred and any(c.id == preferred for c in characters):
            self.sidebar.select_character(preferred)
            self._preferred_character_id = None
        elif self.sidebar.selected_character_id() is None and characters:
            self.sidebar.select_character(characters[0].id)

    def _on_character_saved(self, character: Character) -> None:
        self._preferred_character_id = character.id

    def _on_character_deleted(self, character_id: str) -> None:
        current = getattr(self.chat_vm.current_character, "id", None)
        if current == character_id:
            self.chat_vm.clear_character()
            self.info_panel.clear_character()
            self._page_title.setText("ZF 对话")

    def _info_panel_target_width(self) -> int:
        """按顶层窗口宽度线性缩放资料面板，窄屏下保留最小可读宽度。

        窗口 >= 设计宽度（1440）时面板取满设计宽度（280）；窗口变窄时按
        比例收缩，但不低于 ``INFO_MIN_WIDTH``，保证文字仍能阅读。
        """
        host = self.window()
        win_width = host.width() if host is not None else self.width()
        ratio = min(1.0, win_width / INFO_DESIGN_WINDOW_WIDTH)
        return max(INFO_MIN_WIDTH, int(INFO_WIDTH * ratio))

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        super().resizeEvent(event)
        # 折叠态由动画控制宽度（0），不要在此把它撑开。
        if getattr(self, "_info_panel_collapsed", False):
            return
        animation = getattr(self, "_info_panel_animation", None)
        if animation is not None and animation.state() == QAbstractAnimation.State.Running:
            return
        self.info_panel.setMaximumWidth(self._info_panel_target_width())

    def _on_info_animation_finished(self) -> None:
        """折叠完成后真正隐藏面板；展开后按当前窗口宽度校准。"""
        if self._info_panel_collapsed:
            self.info_panel.hide()
        else:
            self.info_panel.setMaximumWidth(self._info_panel_target_width())

    def _toggle_info_panel(self) -> None:
        self._info_panel_animation.stop()
        start = self.info_panel.maximumWidth()
        self._info_panel_collapsed = not self._info_panel_collapsed
        if self._info_panel_collapsed:
            end = 0
        else:
            # 折叠时被 hide() 了，展开前先显示，否则动画过程不可见。
            self.info_panel.show()
            end = self._info_panel_target_width()
        self._info_toggle_btn.setText("显示介绍" if self._info_panel_collapsed else "收起介绍")
        # setChecked 不应再次触发 clicked → _toggle_info_panel（避免重入）
        self._info_toggle_btn.blockSignals(True)
        self._info_toggle_btn.setChecked(not self._info_panel_collapsed)
        self._info_toggle_btn.blockSignals(False)
        self._info_panel_animation.setStartValue(start)
        self._info_panel_animation.setEndValue(end)
        self._info_panel_animation.start()

    def _confirm_delete_character(self, character: Character) -> None:
        answer = QMessageBox.question(
            self, "删除角色", f"确定删除「{character.name}」？相关聊天记录和关系数据也可能一并移除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.character_vm.delete_character(character.id)

    def _save_draft(self) -> None:
        if self._draft_key is None:
            return
        text = self.input_bar._input.toPlainText()
        if text:
            self._drafts.setValue(self._draft_key, text)
        else:
            self._drafts.remove(self._draft_key)

    def _switch_draft(self, key: str | None) -> None:
        if key == self._draft_key:
            return
        # Restore via plain text only, never through the send or attachment paths.
        self._draft_key = None
        self.input_bar.set_attachments([])
        editor = self.input_bar._input
        editor.setPlainText(self._drafts.value(key, '', type=str) if key else '')
        cursor = editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        editor.setTextCursor(cursor)
        self._draft_key = key

    def _on_character_selected(self, character_id: str) -> None:
        character = self.character_vm.get_character(character_id)
        if character is None:
            return
        self._cancel_group_generation()
        self.sidebar.clear_unread(character.id)
        self._switch_draft(draft_key("character", character.id))
        self._active_group_id = None
        self._group_continue_btn.setVisible(False)
        self.chat_area.set_character_context(character.name, character.avatar_color, character.avatar_path)
        self._page_title.setText(character.name)
        self.info_panel.set_character(character)
        self.chat_vm.set_character(character)

    def _open_new_group(self) -> None:
        characters = list(getattr(self.character_vm, "characters", []) or [])
        if not characters:
            self._show_error("请先创建 AI 角色，再建立群聊。")
            return
        dialog = GroupChatDialog(characters, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        group_id = uuid.uuid4().hex[:12]
        group = {
            "id": group_id,
            "name": dialog.name_input.text().strip() or "新的群聊",
            "character_ids": dialog.selected_ids(),
            "messages": [],
        }
        self._group_sessions[group_id] = group
        self._save_group_sessions()
        self.sidebar.add_group(group)
        self.sidebar.select_group(group_id)
        self._select_group(group_id)

    def _edit_group(self, group_id: str) -> None:
        group = self._group_sessions.get(group_id)
        if group is None:
            return
        dialog = GroupChatDialog(list(self.character_vm.characters), group=group, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        group["name"] = dialog.name_input.text().strip() or "群聊"
        group["character_ids"] = dialog.selected_ids()
        self.sidebar.update_group(group)
        self._save_group_sessions()
        if self._active_group_id == group_id:
            self._select_group(group_id)

    def _delete_group(self, group_id: str) -> None:
        group = self._group_sessions.get(group_id)
        if group is None:
            return
        answer = QMessageBox.question(
            self, "删除群聊", f"确定删除群聊「{group['name']}」及其中的群聊记录吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self._active_group_id == group_id:
            self._cancel_group_generation()
            self._active_group_id = None
            self._group_continue_btn.setVisible(False)
            self.chat_area.reset_history()
            self._page_title.setText("ZF 对话")
        self._group_sessions.pop(group_id, None)
        self.sidebar.remove_group(group_id)
        self._save_group_sessions()

    def _select_group(self, group_id: str) -> None:
        group = self._group_sessions.get(str(group_id))
        if group is None:
            return
        self._cancel_group_generation()
        if self.chat_vm.is_generating:
            self.chat_vm.stop_generation()
        self._switch_draft(draft_key("group", group["id"]))
        self._active_group_id = group["id"]
        self.chat_vm.current_character = None
        self.chat_vm.messages = []
        self.chat_area.set_character_context(group["name"], "#6577D8", "")
        self._page_title.setText(group["name"])
        self.info_panel.clear_character()
        self.chat_area.load_history(group["messages"])
        self.chat_area.refresh_after_history_load()
        self._group_continue_btn.setVisible(len(group["character_ids"]) >= 2)

    def _send_group_message(self, text: str, attachments: list | None = None) -> None:
        group = self._group_sessions.get(self._active_group_id or "")
        if group is None or self._group_busy:
            return
        from nexus_ai.ui.viewmodels.interfaces import ChatMessage
        user = ChatMessage(id=uuid.uuid4().hex[:12], role="user", content=text, timestamp=time.strftime("%H:%M"), attachments=list(attachments or []))
        group["messages"].append(user)
        self._save_group_sessions()
        self.chat_area.add_message(user)
        self._group_busy = True
        self._group_turn_has_user = True
        self.input_bar.set_generating(True)
        self._group_member_index = 0
        self._request_group_member(text, attachments or [])

    def _continue_group_chat(self) -> None:
        if self._active_group_id is None or self._group_busy:
            return
        self._group_busy = True
        self._group_turn_has_user = False
        self.input_bar.set_generating(True)
        self._group_member_index = 0
        self._request_group_member("请根据群聊之前的内容，自然地开启或延续一段交流。", [])

    def _stop_generation(self) -> None:
        if self._active_group_id and self._group_busy:
            self._cancel_group_generation()
            return
        self.chat_vm.stop_generation()

    def _request_group_member(self, prompt: str, attachments: list) -> None:
        group = self._group_sessions.get(self._active_group_id or "")
        if group is None:
            self._finish_group_round()
            return
        member_ids = group["character_ids"]
        if self._group_member_index >= len(member_ids):
            self._finish_group_round()
            return
        character = self.character_vm.get_character(member_ids[self._group_member_index])
        if character is None:
            self._group_member_index += 1
            self._request_group_member("请结合群聊继续回应。", [])
            return
        from nexus_ai.ui.viewmodels.interfaces import ChatMessage
        placeholder = ChatMessage(id=uuid.uuid4().hex[:12], role="assistant", content="", streaming=True, timestamp=time.strftime("%H:%M"), speaker_name=character.name)
        group["messages"].append(placeholder)
        self._save_group_sessions()
        self.chat_area.add_message(placeholder)
        self._active_stream_msg_id = placeholder.id
        service = self.chat_vm._service
        history = list(group["messages"][:-1])
        if self._group_member_index == 0 and getattr(self, "_group_turn_has_user", False) and history and history[-1].role == "user":
            history = history[:-1]
        # The model API only sees the assistant role, so include each member's
        # display name in assistant history to keep group speakers distinct.
        history = [
            replace(message, content=f"[{message.speaker_name}] {message.content}")
            if message.role == "assistant" and message.speaker_name
            else message
            for message in history
        ]
        next_prompt = prompt if self._group_member_index == 0 else "请接着群聊内容自然回应其他成员，保持你自己的角色个性。"
        try:
            self._group_generation_id = service.send_message(
                character.id, history, next_prompt,
                on_chunk=lambda delta, mid=placeholder.id: self._group_bridge.chunk.emit(mid, delta),
                on_finished=lambda msg, mid=placeholder.id: self._group_bridge.finished.emit(mid, msg),
                on_error=lambda err, mid=placeholder.id: self._group_bridge.failed.emit(mid, str(err)),
                attachments=attachments if self._group_member_index == 0 else [],
                persist_history=False,
            )
        except TypeError:
            # 第三方/旧版服务若未实现临时群聊参数，继续兼容调用。
            self._group_generation_id = service.send_message(character.id, history, next_prompt,
                on_chunk=lambda delta, mid=placeholder.id: self._group_bridge.chunk.emit(mid, delta),
                on_finished=lambda msg, mid=placeholder.id: self._group_bridge.finished.emit(mid, msg),
                on_error=lambda err, mid=placeholder.id: self._group_bridge.failed.emit(mid, str(err)),
                attachments=attachments if self._group_member_index == 0 else [])

    def _on_group_chunk(self, message_id: str, delta: str) -> None:
        if message_id == self._active_stream_msg_id:
            self.chat_area.append_chunk(message_id, delta)

    def _on_group_finished(self, message_id: str, message) -> None:
        if not self._group_busy or message_id != self._active_stream_msg_id:
            return
        group = self._group_sessions.get(self._active_group_id or "")
        if group is None:
            return
        placeholder = next((m for m in group["messages"] if m.id == message_id), None)
        if placeholder is None:
            return
        placeholder.content = message.content
        placeholder.streaming = False
        placeholder.thinking = getattr(message, "thinking", "")
        self._save_group_sessions()
        self.chat_area.finish_message(message_id)
        self._active_stream_msg_id = None
        self._group_generation_id = None
        self._group_member_index += 1
        self._request_group_member("请结合群聊继续回应。", [])

    def _on_group_failed(self, message_id: str, error: str) -> None:
        if not self._group_busy or message_id != self._active_stream_msg_id:
            return
        group = self._group_sessions.get(self._active_group_id or "")
        if group is not None:
            message = next((m for m in group["messages"] if m.id == message_id), None)
            if message is not None:
                message.streaming = False
                message.error = error
                self._save_group_sessions()
        self.chat_area.mark_error(message_id, error)
        self._finish_group_round()

    def _finish_group_round(self) -> None:
        self._group_busy = False
        self._group_generation_id = None
        self.input_bar.set_generating(False)

    def _cancel_group_generation(self) -> None:
        generation_id = self._group_generation_id
        message_id = self._active_stream_msg_id
        group = self._group_sessions.get(self._active_group_id or "")
        if message_id and group is not None:
            message = next((m for m in group["messages"] if m.id == message_id), None)
            if message is not None and message.streaming:
                message.streaming = False
                message.error = "已取消"
                self.chat_area.finish_message(message_id)
                self.chat_area.mark_error(message_id, "已取消")
                self._save_group_sessions()
        self._group_generation_id = None
        self._group_busy = False
        self._active_stream_msg_id = None
        if generation_id:
            try:
                self.chat_vm._service.cancel_generation(generation_id)
            except Exception:
                pass
        self._finish_group_round()

    def _load_group_sessions(self) -> None:
        import json
        from nexus_ai.ui.viewmodels.interfaces import ChatMessage
        try:
            raw = self._group_store_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            # One-time migration from the earlier QSettings-based storage.
            raw = str(QSettings().value("chat/groups", "[]"))
        except OSError:
            raw = "[]"
        try:
            saved = json.loads(str(raw))
        except (TypeError, ValueError):
            saved = []
        for row in saved if isinstance(saved, list) else []:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            messages = []
            for item in row.get("messages", []):
                try:
                    messages.append(ChatMessage(**item))
                except (TypeError, ValueError):
                    continue
            self._group_sessions[str(row["id"])] = {
                "id": str(row["id"]),
                "name": str(row.get("name") or "群聊"),
                "character_ids": [str(cid) for cid in row.get("character_ids", [])],
                "messages": messages,
            }
        if self._group_sessions and not self._group_store_path.exists():
            self._save_group_sessions()
            QSettings().remove("chat/groups")

    def _save_group_sessions(self) -> None:
        import json
        from dataclasses import asdict
        import os
        import tempfile
        rows = []
        for group in self._group_sessions.values():
            rows.append({
                "id": group["id"], "name": group["name"],
                "character_ids": list(group["character_ids"]),
                "messages": [asdict(message) for message in group["messages"] if not message.streaming],
            })
        path = self._group_store_path
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".groups-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(rows, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            _logger.exception("保存群聊记录失败：%s", path)
            if hasattr(self, "_error_banner"):
                self._show_error("群聊记录保存失败，请检查应用数据目录权限。")

    @staticmethod
    def _resolve_group_store_path():
        from nexus_ai.core.config import get_app_paths

        return get_app_paths().data_dir / "group_chats.json"

    def _open_new_character(self) -> None:
        dialog = CharacterEditorDialog(
            self.character_vm,
            character=None,
            parent=self,
            provider_vm=self.provider_vm,
            bindings=self._model_bindings(),
            on_bind=self._bind_model,
            voice_service=self._voice_service,
        )
        dialog.exec()

    def _open_edit_character(self, character: Character) -> None:
        dialog = CharacterEditorDialog(
            self.character_vm,
            character=character,
            parent=self,
            provider_vm=self.provider_vm,
            bindings=self._model_bindings(),
            on_bind=self._bind_model,
            voice_service=self._voice_service,
        )
        dialog.exec()
        updated = self.character_vm.get_character(character.id)
        if updated is not None:
            self.info_panel.set_character(updated)

    # ------------------------------------------------------------------
    # 角色 → 模型绑定
    # ------------------------------------------------------------------
    def _model_bindings(self) -> dict:
        """当前所有角色的模型绑定（供角色编辑对话框显示"已绑定"）。"""
        router = self._model_router
        if router is None:
            return {}
        try:
            lister = getattr(router, "list_bindings", None)
            if callable(lister):
                return dict(lister())
        except Exception:  # noqa: BLE001 - 取不到就当没有绑定
            return {}
        return {}

    def _bind_model(self, character_id: str, provider_id: str, model_id: str) -> bool:
        """把角色绑定到某个 Provider 的模型（由角色编辑对话框调用）。"""
        router = self._model_router
        if router is None:
            return False
        binder = getattr(router, "bind", None)
        if not callable(binder):
            return False
        try:
            binder(character_id, provider_id, model_id)
        except Exception:  # noqa: BLE001 - 绑定失败由界面提示
            return False
        return True

    # ------------------------------------------------------------------
    # 发送 / 流式 / 错误
    # ------------------------------------------------------------------
    def _send_text(self, text: str) -> None:
        self.hide_error_banner()
        if self._active_group_id:
            self._send_group_message(text)
        else:
            self.chat_vm.send(text)
            self._emit_user_message_sent()
        self.input_bar.clear_input()
        self.input_bar.focus_input()

    def _emit_user_message_sent(self) -> None:
        character = getattr(self.chat_vm, "current_character", None)
        if character is not None and getattr(character, "id", ""):
            self.user_message_sent.emit(character.id)

    def _open_meme_picker(self) -> None:
        """打开表情包选择器，选中的图作为用户消息发出去。"""
        if getattr(self.chat_vm, "current_character", None) is None:
            self._show_error("先选择一个角色，再发表情")
            return
        if getattr(self.chat_vm, "is_generating", False):
            self._show_error("正在生成回复，等它说完再发表情")
            return
        from nexus_ai.ui.dialogs.meme_picker import MemePickerDialog

        dialog = MemePickerDialog(self)
        try:
            if dialog.exec():
                attachment = dialog.selected_attachment()
                if attachment:
                    self._send_with_attachments("", [attachment])
        finally:
            dialog.deleteLater()

    def _send_with_attachments(self, text: str, attachments: list) -> None:
        """带图片发送。"""
        self.hide_error_banner()
        if self._active_group_id:
            self._send_group_message(text, attachments)
        else:
            self.chat_vm.send(text, attachments=attachments)
            self._emit_user_message_sent()
        self.input_bar.clear_input()
        self.input_bar.set_attachments([])
        self.input_bar.focus_input()

    def _read_latest_reply(self) -> None:
        messages = getattr(self.chat_vm, "messages", ())
        message = next((m for m in reversed(messages) if m.role == "assistant" and m.content.strip()), None)
        if message is None:
            self._show_error("还没有可朗读的 AI 回复")
            return
        voice = getattr(self, "_voice_service", None)
        available = False
        if voice is not None:
            try:
                available = bool(voice.tts_available()[0])
            except Exception:  # noqa: BLE001 - voice engine availability is optional
                available = False
        if not available:
            self._show_error("语音朗读当前不可用，请检查语音设置")
            return
        voice.speak(message.content)

    def _on_files_picked(self, paths: list[str]) -> None:
        """把图片缓存、文本读取后，整理为消息附件。"""
        from nexus_ai.services.chat.attachments import (
            ImageTooLargeError,
            UnsupportedImageError,
            read_text_document,
            save_image,
        )

        current = list(self.input_bar._attachments)
        for path in paths:
            suffix = path.lower().rsplit(".", 1)[-1] if "." in path else ""
            try:
                if suffix in {"txt", "md", "csv", "json", "docx", "pdf"}:
                    from pathlib import Path

                    content = read_text_document(path)
                    current.append({"kind": "text", "name": Path(path).name, "content": content})
                else:
                    current.append(save_image(_read_file_bytes(path), path))
            except (UnsupportedImageError, ImageTooLargeError, UnicodeError, ValueError) as exc:
                self._show_error(f"文件无法附加：{exc}")
                continue
            except OSError as exc:
                self._show_error(f"读取文件失败：{exc}")
                continue
        self.input_bar.set_attachments(current)

    def _on_history_loading(self) -> None:
        self.chat_area.reset_history()

    def _on_history_loaded(self, messages: list) -> None:
        self.chat_area.load_history(messages)
        self.chat_area.refresh_after_history_load()

    def _on_message_added(self, message) -> None:
        self.chat_area.add_message(message)

    def _on_message_content_changed(self, message_id: str, text: str) -> None:
        """分段回复：把已渲染的长气泡截成第一段。"""
        self.chat_area.set_message_content(message_id, text)

    # -- 角色主动开口 -----------------------------------------------------
    def apply_proactive_message(self, character_id: str, message) -> None:
        """收到角色主动发来的消息：当前会话直接上屏，否则记为未读。"""
        if self.chat_vm.current_character is not None and self.chat_vm.current_character.id == character_id:
            self.chat_vm.insert_message(message)
            self.chat_area.scroll_to_bottom(force=True)
            return
        self.sidebar.bump_unread(character_id)

    def _on_stream_started(self, message_id: str) -> None:
        self._active_stream_msg_id = message_id

    def _on_stream_chunk(self, message_id: str, delta: str) -> None:
        self.chat_area.append_chunk(message_id, delta)

    def _on_stream_thinking(self, message_id: str, delta: str) -> None:
        """深度思考的推理过程（与正文分开显示在气泡里）。"""
        self.chat_area.append_thinking(message_id, delta)

    def _on_message_thinking_changed(self, message_id: str, text: str) -> None:
        """生成结束：以服务端最终思考内容重绘（截掉复读尾巴）。"""
        self.chat_area.set_message_thinking(message_id, text)

    def _on_stream_finished(self, message_id: str) -> None:
        if self._active_stream_msg_id == message_id:
            self._active_stream_msg_id = None
        self.chat_area.finish_message(message_id)

    # -- 错误分类与重试 ----------------------------------------------------
    # 关键词启发式：网络类错误可重试；配置类错误引导用户修改 Provider。
    _NETWORK_ERROR_KEYWORDS = (
        "网络", "连接", "超时", "timeout", "timed out", "unreachable",
        "refused", "reset", "断开", "eof", "dns",
    )
    _CONFIG_ERROR_KEYWORDS = (
        "401", "403", "密钥", "api key", "api_key", "unauthorized",
        "认证", "鉴权", "模型", "model", "无效", "invalid", "配置",
    )

    @classmethod
    def classify_error(cls, error: str) -> str:
        """把错误文本粗分类为 ``network``（可重试）或 ``config``（引导配置）。"""
        lowered = (error or "").lower()
        if any(k in lowered for k in cls._CONFIG_ERROR_KEYWORDS):
            return "config"
        return "network"

    def _on_stream_failed(self, error: str) -> None:
        if self._active_stream_msg_id is not None:
            self.chat_area.mark_error(self._active_stream_msg_id, error)
            self._active_stream_msg_id = None
        kind = self.classify_error(error)
        self._error_text.setText(
            f"请求失败：{error}" + ("\n可尝试：检查网络、模型服务。" if kind == "network" else "")
        )
        self._error_banner.setVisible(True)
        # 网络类 → 提供重试；配置类 → 提供 Provider 配置
        self._retry_btn.setVisible(kind == "network")
        self._config_btn.setVisible(kind == "config")

    def _show_error(self, error: str) -> None:
        """在错误横幅上显示一条提示（不牵涉生成状态）。"""
        self._error_text.setText(error)
        self._error_banner.setVisible(True)
        self._retry_btn.setVisible(False)
        self._config_btn.setVisible(False)

    def hide_error_banner(self) -> None:
        self._error_banner.setVisible(False)

    def _retry_last(self) -> None:
        self.hide_error_banner()
        if self.chat_vm.retry_last():
            self.input_bar.focus_input()

    def _open_provider_config(self) -> None:
        dialog = ProviderConfigDialog(self.provider_vm, parent=self)
        dialog.exec()
