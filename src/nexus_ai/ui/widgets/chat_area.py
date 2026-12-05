"""聊天消息滚动区。

* 管理消息气泡的增删与流式更新。
* 空状态：无消息时显示引导文案。
* 自动滚动：新消息或流式更新时，若用户本来就在底部则跟随滚动；
  用户向上翻阅时不打扰。
* 窗口缩放时按视口宽度重新约束气泡最大宽度（0.72 × 视口宽，上限 760px）。
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, Qt, QTimer, QPropertyAnimation
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QScrollArea, QVBoxLayout, QWidget

from nexus_ai.ui.viewmodels.interfaces import ChatMessage
from nexus_ai.ui.widgets.message_bubble import MessageBubble

MAX_BUBBLE_CAP = 980
MAX_BUBBLE_RATIO = 0.90
_BOTTOM_SNAP_PX = 60
#: 贴底要连贴几轮（滚动条 range 是异步更新的）
_SNAP_ROUNDS = 3


class ChatArea(QWidget):
    def __init__(self, character_name: str = "", avatar_color: str = "", parent=None) -> None:
        super().__init__(parent)
        self._character_name = character_name
        self._avatar_color = avatar_color
        self._avatar_path = ""
        self._bubbles: dict[str, MessageBubble] = {}
        #: 是否跟随底部（用户主动上翻时置 False）
        self._follow = True
        #: 等待按真实视口宽度重排的气泡
        self._pending_relayout: list[MessageBubble] = []
        self._loading_history = False
        self._virtual_history: list[ChatMessage] = []
        self._virtual_offset = 0
        self._virtual_limit = 40
        self._bubble_animations: list[QPropertyAnimation] = []
        #: 贴底轮次计数
        self._snap_rounds = 0

        self._scroll = QScrollArea()
        self._scroll.setObjectName("chatScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        # 聊天区只纵向滚：气泡宽度按视口比例算，横向滚动条一旦出现就说明
        # 布局差了几像素，宁可裁掉那点留白也不要一条横杠横在对话下面。
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._container = QWidget()
        self._container.setObjectName("chatContainer")
        self._container_layout = QVBoxLayout(self._container)
        self._container_layout.setContentsMargins(24, 16, 24, 16)
        self._container_layout.setSpacing(2)
        self._container_layout.addStretch(1)

        self._empty_icon = QLabel("N")
        self._empty_icon.setObjectName("emptyIcon")
        self._empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label = QLabel("选择左侧角色，开始你们的对话吧")
        self._empty_label.setObjectName("emptyState")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._container_layout.addWidget(self._empty_icon)
        self._container_layout.addWidget(self._empty_label)

        self._scroll.setWidget(self._container)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._scroll)
        self._update_empty_state()

        # 贴底是**延迟一拍**的：气泡内容变化后，布局要等事件循环重算，
        # 滚动条的最大值此刻还是旧的。立即设 value 会停在半截，
        # 于是"最后一条回复"永远露不全（实测差 200+ 像素）。
        self._snap_timer = QTimer(self)
        self._snap_timer.setSingleShot(True)
        self._snap_timer.setInterval(0)
        self._snap_timer.timeout.connect(self._snap_to_bottom)

        # 只有"用户自己动过滚动条"才改变跟随状态；内容变高不算
        bar = self._scroll.verticalScrollBar()
        bar.sliderMoved.connect(self._on_user_scroll)
        bar.actionTriggered.connect(self._on_user_scroll)

    # ------------------------------------------------------------------
    # 角色上下文
    # ------------------------------------------------------------------
    def set_character_context(self, name: str, color: str, avatar_path: str = "") -> None:
        self._character_name = name
        self._avatar_color = color
        self._avatar_path = avatar_path

    # ------------------------------------------------------------------
    # 消息管理
    # ------------------------------------------------------------------
    def load_history(self, messages: list[ChatMessage]) -> None:
        self.reset_history()
        self._virtual_history = list(messages)
        self._virtual_offset = max(0, len(messages) - self._virtual_limit)
        self._render_history_slice(self._virtual_offset)
        self.scroll_to_bottom(force=True)

    def refresh_after_history_load(self) -> None:
        """Force the scroll viewport to paint newly loaded role history now."""
        self._container.updateGeometry()
        self._container.update()
        self._scroll.viewport().update()
        self.update()
        viewport = self._scroll.viewport()
        QTimer.singleShot(0, viewport, viewport.update)

    def _render_history_slice(self, offset: int) -> None:
        self._loading_history = True
        self.clear_messages()
        self._virtual_offset = offset
        self._loading_history = True
        self._container.setUpdatesEnabled(False)
        try:
            for msg in self._virtual_history[offset : offset + self._virtual_limit]:
                self.add_message(msg)
        finally:
            self._loading_history = False
            self._container.setUpdatesEnabled(True)
            self._container.updateGeometry()
        self._pending_relayout.extend(self._bubbles.values())
        self._update_empty_state()

    def find_text(self, query: str) -> list[ChatMessage]:
        needle = query.strip().casefold()
        return [m for m in reversed(self._virtual_history) if needle and needle in m.content.casefold()]

    def reveal_message(self, message_id: str) -> bool:
        for index, message in enumerate(self._virtual_history):
            if message.id == message_id:
                if message_id not in self._bubbles:
                    self._render_history_slice(min(index, max(0, len(self._virtual_history) - self._virtual_limit)))
                self._follow = False
                bubble = self._bubbles[message_id]
                QTimer.singleShot(0, bubble, lambda: self._scroll.ensureWidgetVisible(bubble))
                return True
        return False

    def add_message(self, message: ChatMessage) -> MessageBubble:
        if not self._loading_history:
            self._virtual_history.append(message)
        if not self._loading_history and len(self._virtual_history) > self._virtual_limit:
            self._render_history_slice(len(self._virtual_history) - self._virtual_limit)
            self.scroll_to_bottom(force=True)
            return self._bubbles[message.id]
        bubble = MessageBubble(
            message,
            character_name=message.speaker_name or self._character_name,
            avatar_color=self._avatar_color,
            avatar_path=self._avatar_path,
            max_width=self._current_max_width(),
            parent=self._container,
        )
        self._bubbles[message.id] = bubble
        # stretch 在末尾，插入到 stretch 之前
        self._container_layout.insertWidget(self._container_layout.count() - 1, bubble)
        self._update_empty_state()
        # 刚插入时视口宽度可能还没定下来（首条消息时尤其明显），
        # 等布局落定后按真实宽度重排一次，否则气泡高度是按旧宽度算的。
        if self._loading_history:
            self._pending_relayout.append(bubble)
        else:
            self._pending_relayout.append(bubble)
            effect = QGraphicsOpacityEffect(bubble)
            bubble.setGraphicsEffect(effect)
            animation = QPropertyAnimation(effect, b"opacity", self)
            animation.setDuration(150)
            animation.setStartValue(0.55)
            animation.setEndValue(1.0)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            animation.finished.connect(lambda a=animation: self._bubble_animations.remove(a) if a in self._bubble_animations else None)
            self._bubble_animations.append(animation)
            animation.start()
            self.scroll_to_bottom(force=True)
        return bubble

    def append_chunk(self, message_id: str, delta: str) -> None:
        bubble = self._bubbles.get(message_id)
        if bubble is None:
            return
        bubble.append_stream(delta)
        self.scroll_to_bottom()

    def append_thinking(self, message_id: str, delta: str) -> None:
        """追加深度思考的推理过程。"""
        bubble = self._bubbles.get(message_id)
        if bubble is None:
            return
        bubble.append_thinking(delta)
        self.scroll_to_bottom()

    def set_message_thinking(self, message_id: str, text: str) -> None:
        """整体替换某条消息的思考内容（重复截断后重绘用）。"""
        bubble = self._bubbles.get(message_id)
        if bubble is not None:
            bubble.set_thinking(text)
            self.scroll_to_bottom()

    def set_message_content(self, message_id: str, text: str) -> None:
        """替换某条消息的正文（分段回复：把长回复截成第一段）。"""
        bubble = self._bubbles.get(message_id)
        if bubble is None:
            for message in self._virtual_history:
                if message.id == message_id:
                    message.content = text
                    break
            return
        bubble.set_content(text)
        if not self._loading_history:
            for message in self._virtual_history:
                if message.id == message_id:
                    message.content = text
                    break
        self.scroll_to_bottom()

    def set_message_attachments(self, message_id: str, attachments: list) -> None:
        """给已上屏的消息补挂图片（AI 表情包在流式结束后才确定）。"""
        for message in self._virtual_history:
            if message.id == message_id:
                message.attachments = list(attachments or [])
                break
        bubble = self._bubbles.get(message_id)
        if bubble is not None:
            bubble.set_attachments(attachments)
            self.scroll_to_bottom()

    def finish_message(self, message_id: str) -> None:
        bubble = self._bubbles.get(message_id)
        if bubble is not None:
            bubble.finish_stream()
            self.scroll_to_bottom()

    def mark_error(self, message_id: str, error: str) -> None:
        bubble = self._bubbles.get(message_id)
        if bubble is not None:
            bubble.set_error(error)
            self.scroll_to_bottom()

    def _discard_bubble(self, bubble: MessageBubble) -> None:
        """安全地销毁气泡：先隐藏并停掉动画，再脱离父对象。

        Qt 里对一个**当前可见**的控件调用 ``setParent(None)``，会让它变成
        顶层窗口（在 Windows 上标题取应用名 "ZF AI"），直到 ``deleteLater()``
        才消失。气泡创建时挂了 QGraphicsOpacityEffect 淡入动画，动画运行时
        脱离父对象尤其容易以独立窗口闪出来——用户看到的现象就是"一点发送
        就冒出一堆 ZF AI 窗口，回复完成后又消失"。
        """
        bubble.hide()
        bubble.setParent(None)
        bubble.deleteLater()

    def remove_message(self, message_id: str) -> None:
        """移除单个气泡（重试路径清理失败占位用）。"""
        bubble = self._bubbles.pop(message_id, None)
        if bubble is not None:
            self._virtual_history = [m for m in self._virtual_history if m.id != message_id]
            self._pending_relayout = [b for b in self._pending_relayout if b is not bubble]
            self._discard_bubble(bubble)
            self._update_empty_state()

    def clear_messages(self) -> None:
        self._pending_relayout.clear()
        for bubble in self._bubbles.values():
            self._discard_bubble(bubble)
        self._bubbles.clear()
        self._update_empty_state()

    def reset_history(self) -> None:
        """清除消息控件与虚拟化缓存。"""
        self.clear_messages()
        self._virtual_history = []
        self._virtual_offset = 0
        self._update_empty_state()

    def bubble_count(self) -> int:
        return len(self._bubbles)

    # ------------------------------------------------------------------
    # 滚动与空状态
    # ------------------------------------------------------------------
    def is_at_bottom(self) -> bool:
        bar = self._scroll.verticalScrollBar()
        return bar.value() >= bar.maximum() - _BOTTOM_SNAP_PX

    def scroll_to_bottom(self, force: bool = False) -> None:
        """贴到底部。

        ``force=False`` 时只在"跟随底部"状态下滚动——**用户向上翻阅时
        不打断**。跟随状态由 ``_follow`` 记录，而不是每次都拿
        ``value >= max - 60`` 去猜：流式输出时气泡不断变高，滚动条最大值
        会跟着涨，用几何判断会把"内容变高"误当成"用户往上翻了"，
        于是自动跟随在第一个长回复的中途就停掉（最后一条回复露不全）。
        """
        if not force and not self._follow:
            return
        bar = self._scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._follow = True
        self._snap_rounds = 0
        # 布局重算后再贴一次底（见 __init__ 里的说明）
        self._snap_timer.start()

    def _snap_to_bottom(self) -> None:
        """布局重算之后：先按真实宽度重排新气泡，再把滚动条按到底。

        滚动条的取值范围是**异步**更新的（内容变高 → 容器变高 →
        滚动区在下一轮事件循环里才更新 range），所以这里要连贴几轮，
        贴到"内容不再变化"为止。
        """
        try:
            if self._pending_relayout:
                max_w = self._current_max_width()
                pending, self._pending_relayout = self._pending_relayout, []
                for bubble in pending:
                    try:
                        bubble.relayout(max_w)
                    except RuntimeError:
                        # 气泡已被销毁（清空历史 / 删除消息），跳过
                        pass
            if not self._follow:
                return
            bar = self._scroll.verticalScrollBar()
            bar.setValue(bar.maximum())
        except RuntimeError:
            # 控件正在销毁（窗口关闭）：本轮放弃
            return
        if self._snap_rounds < _SNAP_ROUNDS:
            self._snap_rounds += 1
            self._snap_timer.start()
        else:
            self._snap_rounds = 0

    def _on_user_scroll(self, *_args) -> None:
        """用户自己滚动（拖滑块 / 滚轮 / 翻页）→ 更新跟随状态。"""
        bar = self._scroll.verticalScrollBar()
        if self._virtual_offset > 0 and bar.value() <= 20:
            next_offset = max(0, self._virtual_offset - self._virtual_limit)
            self._render_history_slice(next_offset)
            self._scroll.verticalScrollBar().setValue(20)
            return
        self._follow = bar.value() >= bar.maximum() - _BOTTOM_SNAP_PX

    def _update_empty_state(self) -> None:
        empty = len(self._bubbles) == 0 and not self._virtual_history
        self._empty_icon.setVisible(empty)
        self._empty_label.setVisible(empty)

    # ------------------------------------------------------------------
    def _current_max_width(self) -> int:
        # 再扣掉容器左右各 24px 的内边距，否则 90% 加上边距会顶出视口
        width = max(200, self._scroll.viewport().width() - 52)
        return min(int(width * MAX_BUBBLE_RATIO), MAX_BUBBLE_CAP)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        super().resizeEvent(event)
        max_w = self._current_max_width()
        for bubble in self._bubbles.values():
            bubble.relayout(max_w)

