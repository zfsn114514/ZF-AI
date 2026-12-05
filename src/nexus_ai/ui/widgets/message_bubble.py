"""消息气泡：支持流式追加、自适应宽度、错误态。

关键点：
* 使用只读 QTextEdit + WrapAtWordBoundaryOrAnywhere —— 超长无空格文本也能
  正常换行，不破坏布局。
* 宽度取「文档理想宽度」与容器最大宽度的较小值；高度按**真实文档排版**
  计算（气泡宽度 = 文本宽度 + 内边距）。
* 流式输出时在末尾追加光标符号，结束后移除。
* 外层 MessageBubble 是透明行容器：助手消息头像在左、用户消息头像在右。
"""
from __future__ import annotations

import time

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QImageReader, QPixmap, QResizeEvent, QTextOption
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.ui.viewmodels.interfaces import ChatMessage
from nexus_ai.ui.widgets.avatar import AvatarLabel

STREAM_CURSOR = "▌"
_PAD_H = 10        # 气泡内水平留白
_GAP = 10          # 气泡与头像间距
_MIN_VIEW_W = 56  # 文本视口的最小宽度（换行后不至于一个字一行）
#: 思考过程展开时的最大高度（超出部分在框内滚动）
THINKING_MAX_HEIGHT = 240

#: ``(水平差值, 垂直差值)`` —— 控件尺寸与视口尺寸的固定差，懒加载后缓存
_TEXT_MARGINS: tuple[int, int] | None = None
#: 量测时的样式表指纹——主题变了必须重量，否则差值是旧主题的
_TEXT_MARGINS_STYLE: str = ""


def _text_margins() -> tuple[int, int]:
    """量测 QTextEdit「控件尺寸 - 视口尺寸」的固定差值。

    QSS 给 ``#bubbleText`` 加了边距（``QTextEdit`` 的通用规则同时命中它），
    视口因此比控件小。差值与内容无关，用一个离屏探针量一次即可。

    必须在**最终视口宽度**上排版，否则按错误宽度算出的行数与渲染不一致，
    气泡就会裁掉最后一行。

    ``QAbstractScrollArea`` 的视口尺寸是在 resizeEvent 里同步的，直接
    ``resize()`` 一个未显示的探针不会更新视口（仍是默认 640x480）。
    这里用一个**合成 QResizeEvent** 触发同样的同步逻辑，而不是 ``show()``：
    无父控件的 ``show()`` 会把它变成顶层窗口（标题取应用名 "ZF AI"），
    流式生成时每次分片都会触发布局重算，于是屏幕上会冒出一堆这样的窗口，
    直到 ``deleteLater()`` 才消失；``show()`` 里的 ``processEvents()``
    还会重入本函数、递归创建更多探针。

    缓存按样式表指纹失效：换了主题（QSS 里的 padding 变了）必须重量。
    """
    global _TEXT_MARGINS, _TEXT_MARGINS_STYLE
    app = QApplication.instance()
    style_key = app.styleSheet() if app is not None else ""
    if _TEXT_MARGINS is not None and style_key == _TEXT_MARGINS_STYLE:
        return _TEXT_MARGINS

    probe = QTextEdit()
    probe.setObjectName("bubbleText")
    probe.setFrameShape(QFrame.Shape.NoFrame)
    probe.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    probe.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    probe.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    probe.document().setDocumentMargin(0)
    probe.setMinimumHeight(0)
    probe.setMaximumHeight(16777215)
    # 必须 polish：QSS 的边距是在 polish 时才生效的，
    # 否则量到的是"无样式"的差值，与真实控件对不上。
    probe.ensurePolished()
    probe.resize(200, 200)
    # 合成一次 resize 让 QAbstractScrollArea 同步视口几何。
    # 不 show()、不 processEvents()：既不会冒出顶层窗口，也不会重入本函数。
    QApplication.sendEvent(probe, QResizeEvent(probe.size(), probe.size()))
    _TEXT_MARGINS = (
        max(0, probe.width() - probe.viewport().width()),
        max(0, probe.height() - probe.viewport().height()),
    )
    _TEXT_MARGINS_STYLE = style_key
    return _TEXT_MARGINS


class MessageBubble(QWidget):
    def __init__(
        self,
        message: ChatMessage,
        character_name: str,
        avatar_color: str = "",
        avatar_path: str = "",
        max_width: int = 560,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.message = message
        self._max_width = max(160, max_width)
        self._is_user = message.role == "user"

        # ---- 内层气泡框 ----
        self.bubble = QFrame()
        self.bubble.setObjectName("bubbleUser" if self._is_user else "bubbleAssistant")
        if message.error:
            self.bubble.setProperty("error", True)

        self._meta = QLabel(self._meta_text())
        self._meta.setObjectName("bubbleMetaUser" if self._is_user else "bubbleMeta")
        self._meta.setTextFormat(Qt.TextFormat.PlainText)

        self._text = QTextEdit(self.bubble)
        self._text.setObjectName("bubbleText")
        self._text.setReadOnly(True)
        self._text.setFrameShape(QFrame.Shape.NoFrame)
        self._text.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._text.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._text.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self._text.document().setDocumentMargin(0)
        self._text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._text.setText(message.content + (STREAM_CURSOR if message.streaming else ""))

        # ---- 深度思考：推理过程单独一块，默认收起（点标签展开）----
        self._has_thinking = bool(message.thinking)
        self._thinking_expanded = False
        self._thinking_tag = QLabel("🧠 思考过程 ▸", self.bubble)
        self._thinking_tag.setObjectName("bubbleThinkingTag")
        self._thinking_tag.setCursor(Qt.CursorShape.PointingHandCursor)
        self._thinking = QTextEdit(self.bubble)
        self._thinking.setObjectName("bubbleThinking")
        self._thinking.setReadOnly(True)
        self._thinking.setFrameShape(QFrame.Shape.NoFrame)
        self._thinking.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # 思考过程可能几千字（实测 5000+）：展开后必须有上限 + 内部滚动，
        # 否则它会把整条正文挤出屏幕（用户只看得到推理，看不到回答）。
        self._thinking.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._thinking.setMaximumHeight(THINKING_MAX_HEIGHT)
        self._thinking.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self._thinking.document().setDocumentMargin(0)
        self._thinking.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._thinking.setText(message.thinking or "")
        self._thinking.setVisible(False)
        self._thinking_tag.mousePressEvent = self._toggle_thinking  # type: ignore[method-assign]

        bubble_layout = QVBoxLayout(self.bubble)
        self._bubble_layout = bubble_layout
        bubble_layout.setContentsMargins(_PAD_H, 7, _PAD_H, 7)
        bubble_layout.setSpacing(2)
        bubble_layout.addWidget(self._meta)
        bubble_layout.addWidget(self._thinking_tag)
        bubble_layout.addWidget(self._thinking)
        # 可见性必须在加入布局（已有父控件）之后再设：对无父控件的控件调
        # setVisible(True) 会把它变成独立顶层窗口，界面上就会闪出一堆小窗。
        self._thinking_tag.setVisible(self._has_thinking)
        self._images: list[tuple[QLabel, QPixmap]] = []
        self._add_attachment_widgets(message.attachments)
        bubble_layout.addWidget(self._text)
        # 先入布局（已有父控件）再设可见性，避免正文框短暂变成顶层窗口。
        self._text.setVisible(bool(message.content) or not self._images)

        # ---- 外层行 ----
        display_name = message.speaker_name or character_name
        self._avatar = AvatarLabel(
            "你" if self._is_user else display_name,
            size=32,
            color="#4a5568" if self._is_user else avatar_color,
        )
        if not self._is_user:
            self._avatar.set_character(display_name, avatar_color, avatar_path)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 3, 0, 3)
        row.setSpacing(_GAP)
        if self._is_user:
            row.addStretch(1)
            row.addWidget(self.bubble, 0, Qt.AlignmentFlag.AlignBottom)
            row.addWidget(self._avatar, 0, Qt.AlignmentFlag.AlignBottom)
        else:
            row.addWidget(self._avatar, 0, Qt.AlignmentFlag.AlignBottom)
            row.addWidget(self.bubble, 0, Qt.AlignmentFlag.AlignBottom)
            row.addStretch(1)

        self._relayout()

    # ------------------------------------------------------------------
    # 图片 / 表情包附件
    # ------------------------------------------------------------------
    def _add_attachment_widgets(self, attachments) -> None:
        """把图片附件挂到气泡里（正文上方）。"""
        for attachment in attachments or []:
            if not isinstance(attachment, dict) or attachment.get("kind", "image") != "image":
                continue
            label = QLabel()
            label.setObjectName("bubbleImage")
            label.setTextFormat(Qt.TextFormat.PlainText)
            name = str(attachment.get("name") or "图片")
            label.setToolTip(name)
            reader = QImageReader(str(attachment.get("path") or ""))
            reader.setAutoTransform(True)
            bounds = QSize(320, 240)
            size = reader.size()
            if size.isValid() and (size.width() > bounds.width() or size.height() > bounds.height()):
                reader.setScaledSize(size.scaled(bounds, Qt.AspectRatioMode.KeepAspectRatio))
            thumbnail = QPixmap.fromImage(reader.read())
            if thumbnail.isNull():
                label.setText(f"图片不可用：{name}")
                label.setWordWrap(True)
            index = self._bubble_layout.indexOf(self._text) if self._text is not None else -1
            if index >= 0:
                self._bubble_layout.insertWidget(index, label)
            else:
                self._bubble_layout.addWidget(label)
            self._images.append((label, thumbnail))

    def set_attachments(self, attachments) -> None:
        """运行时更新图片附件（AI 发表情包时，流式结束后才拿到图）。"""
        self.message.attachments = list(attachments or [])
        for label, _pixmap in self._images:
            self._bubble_layout.removeWidget(label)
            label.setParent(None)
            label.deleteLater()
        self._images = []
        self._add_attachment_widgets(self.message.attachments)
        self._text.setVisible(bool(self.message.content) or not self._images)
        self._relayout()

    # ------------------------------------------------------------------
    def _meta_text(self) -> str:
        author = "你" if self._is_user else (self.message.speaker_name or self.message.role)
        ts = self.message.timestamp or time.strftime("%H:%M")
        suffix = " · 生成中…" if self.message.streaming and not self.message.error else ""
        if self.message.error:
            suffix = " · 出错了"
        return f"{author}  {ts}{suffix}"

    # ------------------------------------------------------------------
    # 内容更新
    # ------------------------------------------------------------------
    def append_thinking(self, delta: str) -> None:
        """追加深度思考的推理过程（与正文分开显示）。"""
        if not delta:
            return
        scroll = self._thinking.verticalScrollBar()
        previous_value = scroll.value()
        was_at_bottom = previous_value >= scroll.maximum() - 8
        self.message.thinking += delta
        self._thinking.setPlainText(self.message.thinking)
        self._has_thinking = True
        self._thinking_tag.setVisible(True)
        # 生成中的思考过程自动展开，结束后可以自己折叠
        self._thinking_expanded = True
        self._thinking.setVisible(True)
        self._thinking_tag.setText("🧠 思考过程 ▾")
        self._relayout()
        # QTextEdit.setPlainText resets its scrollbar to the beginning. Restore
        # the reader's position after Qt recalculates the document and range.
        def restore_scroll() -> None:
            bar = self._thinking.verticalScrollBar()
            bar.setValue(bar.maximum() if was_at_bottom else min(previous_value, bar.maximum()))

        QTimer.singleShot(0, restore_scroll)

    def set_thinking(self, text: str) -> None:
        """整体替换思考内容（重复截断后由上层以最终版重绘）。"""
        self.message.thinking = text or ""
        self._thinking.setPlainText(self.message.thinking)
        self._has_thinking = bool(self.message.thinking)
        self._thinking_tag.setVisible(self._has_thinking)
        if not self._has_thinking:
            self._thinking_expanded = False
            self._thinking.setVisible(False)
            self._thinking_tag.setText("🧠 思考过程 ▸")
        self._relayout()

    def _toggle_thinking(self, event) -> None:  # noqa: N802 (Qt 事件名)
        self._thinking_expanded = not self._thinking_expanded
        self._thinking.setVisible(self._thinking_expanded)
        self._thinking_tag.setText(
            "🧠 思考过程 ▾" if self._thinking_expanded else "🧠 思考过程 ▸"
        )
        self._relayout()

    def append_stream(self, delta: str) -> None:
        """流式追加文本，保持光标在末尾。"""
        text = self._text.toPlainText()
        had_cursor = text.endswith(STREAM_CURSOR)
        if had_cursor:
            text = text[: -len(STREAM_CURSOR)]
        self._text.setPlainText(text + delta + STREAM_CURSOR)
        self.message.content = text + delta
        self._relayout()

    def finish_stream(self) -> None:
        """生成结束：移除光标、刷新元信息、折叠思考过程。"""
        self.message.streaming = False
        text = self._text.toPlainText()
        if text.endswith(STREAM_CURSOR):
            self._text.setPlainText(text[: -len(STREAM_CURSOR)])
        self._meta.setText(self._meta_text())
        # 思考过程可能很长：生成结束后自动折叠，点标签还能再展开
        if self._has_thinking:
            self._thinking_expanded = False
            self._thinking.setVisible(False)
            self._thinking_tag.setText("🧠 思考过程 ▸")
        self._relayout()

    def set_content(self, text: str) -> None:
        """整体替换正文（分段回复时把长回复截成第一段用）。"""
        self.message.content = text
        self._text.setPlainText(text)
        self._text.setVisible(bool(text) or not self._images)
        self._meta.setText(self._meta_text())
        self._relayout()

    def set_error(self, error: str) -> None:
        """标记为失败态：换错误配色并展示错误说明。"""
        self.message.streaming = False
        self.message.error = error
        self.bubble.setProperty("error", True)
        self.bubble.style().unpolish(self.bubble)
        self.bubble.style().polish(self.bubble)
        self._meta.setText(self._meta_text())
        self._relayout()

    # ------------------------------------------------------------------
    # 布局自适应
    # ------------------------------------------------------------------
    def relayout(self, max_width: int) -> None:
        """容器宽度变化时由 ChatArea 调用。"""
        self._max_width = max(160, max_width)
        self._relayout()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        """首次显示后按真实视口宽度重排一次。

        控件在未显示时视口尺寸是默认值，显示后才是真实值；
        这一步保证"刚显示就看到完整文字"，而不是等下一次流式更新。
        """
        super().showEvent(event)
        self._relayout()

    def _relayout(self) -> None:
        max_text = self._max_width - _PAD_H * 2 - 2  # 气泡内边距 + 边框余量
        for label, thumbnail in self._images:
            label.setMaximumWidth(max_text)
            if not thumbnail.isNull():
                bounds = QSize(min(max_text, thumbnail.width()), min(240, thumbnail.height()))
                label.setPixmap(thumbnail.scaled(bounds, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation))
        self._layout_text(self._text, max_text)
        if self._has_thinking and self._thinking_expanded:
            # 思考过程封顶：几千字的推理不该把正文挤出屏幕（框内滚动看全文）
            self._layout_text(
                self._thinking, max_text, max_height=THINKING_MAX_HEIGHT
            )
        else:
            self._thinking.setFixedHeight(0)

    def _layout_text(
        self, edit: QTextEdit, max_text: int, *, max_height: int | None = None
    ) -> None:
        """按真实文档排版给一个只读文本框定宽定高。

        高度用**真实文档排版**算，不用 fontMetrics 估算：估算用的行距 /
        换行规则与实际渲染并不完全一致（QSS 行高、中英混排、
        WrapAtWordBoundaryOrAnywhere 的断行点），算小了就会裁掉最后一行——
        流式输出时视口停在底部，被裁掉的恰好是**消息开头**，用户看到的是
        "文字被挡住一半"。
        """
        doc = edit.document()
        # 先把文档按可用最大宽度换行，再取"实际所需宽度"，
        # 避免 idealWidth 依赖上次的窄 textWidth 造成气泡无法变宽的反馈循环。
        doc.setTextWidth(max_text)
        ideal = doc.idealWidth()

        # QTextEdit 的视口比控件窄（QSS 边距 + 内部留白），
        # 差值是常数：用一个离屏探针量一次，全局复用。
        dx, dy = _text_margins()
        # 文本视口宽度 = 控件宽度 - 差值；视口太窄会让中文字一行。
        text_w = int(min(max_text, max(_MIN_VIEW_W + dx, ideal)))

        # 必须在**最终视口宽度**上排版，行数才与渲染一致。
        view_w = max(1, text_w - dx)
        doc.setTextWidth(view_w)

        layout = doc.documentLayout()
        layout.documentSize()  # 触发一次完整排版（排版是惰性的）
        # QTextDocument.size() can lag documentLayout.documentSize() after a
        # global stylesheet has been replaced at runtime (theme switching).
        # Use the larger value to avoid clipping the last line during repaint.
        need_h = max(layout.documentSize().height(), doc.size().height())

        edit.setFixedWidth(text_w)
        # 高度 = 文档排版高度 + 视口差值 + 余量
        height = int(need_h) + dy + 2
        if max_height is not None:
            height = min(height, int(max_height))
        edit.setFixedHeight(height)

