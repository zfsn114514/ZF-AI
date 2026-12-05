"""左侧导航栏（重置版）。

设计目标
--------
* **折叠/展开有动画**：宽度 220ms 缓动，文字同步淡入淡出；
* **条目有生命感**：悬停底色淡入、选中时左侧指示条从中间"长"出来；
* 折叠态只留图标（68px），展开态 214px，ICON 位置在两态下都居中于 68px 列；
* 保留 ``QPushButton`` 语义（可 check、可被 QButtonGroup 管理），
  以免破坏既有的导航测试与快捷键。

实现要点
--------
宽度动画必须在 ``minimumWidth`` 与 ``maximumWidth`` 同步进行：只动一个会让
布局在两个方向互相顶掉，出现"抽一下"的跳变。
"""
from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.ui import theme as T
from nexus_ai.ui.widgets.line_icons import line_icon

EXPANDED_WIDTH = 232
COLLAPSED_WIDTH = 72
_WIDTH_MS = 220
_FADE_MS = 140


class BrandMark(QWidget):
    """品牌徽标：圆角渐变方块 + 字母（不依赖图片资源）。"""

    def __init__(self, letter: str = "Z", size: int = 32, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._letter = letter
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt 命名)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # 先清空：折叠时兄弟控件带 QGraphicsOpacityEffect，可能带着旧底图局部重绘，
        # 不清的话字母会被上一帧的纯色块盖住。
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 9.0, 9.0)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0.0, QColor(T.ACCENT_HOVER))
        gradient.setColorAt(1.0, QColor("#6D4CD1"))
        painter.fillPath(path, gradient)

        font = QFont(self.font())
        font.setPixelSize(int(rect.height() * 0.54))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._letter)


class NavItem(QPushButton):
    """一条导航项：图标 + 文字，自绘悬停/选中动效。"""

    def __init__(
        self,
        text: str,
        icon_name: str,
        page_index: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("", parent)  # 文字由子 QLabel 绘制，便于单独淡出
        self.setObjectName("navItem")
        self.setProperty("navText", text)
        self.setProperty("navIcon", icon_name)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFlat(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(48)
        self.setMaximumHeight(48)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._page_index = page_index
        self._hover = 0.0
        self._indicator = 0.0

        layout = QHBoxLayout(self)
        # 折叠态（宽 72、两侧各 10px 外边距 → 内宽 52）下 26px 图标左缩进 13 正好居中
        layout.setContentsMargins(14, 0, 10, 0)
        layout.setSpacing(11)
        self._layout = layout

        self._icon = QLabel(self)
        self._icon.setFixedSize(26, 26)
        self._icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._icon.setStyleSheet("background: transparent;")
        layout.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignVCenter)

        self._label = QLabel(text, self)
        self._label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._label.setStyleSheet("background: transparent;")
        layout.addWidget(self._label, 1, Qt.AlignmentFlag.AlignVCenter)

        self._text_effect = QGraphicsOpacityEffect(self._label)
        self._text_effect.setOpacity(1.0)
        self._label.setGraphicsEffect(self._text_effect)

        self._apply_icon(selected=False)
        self._apply_text_style()
        self.toggled.connect(self._animate_indicator)

    # -- 对外 -----------------------------------------------------------
    @property
    def text_label(self) -> QLabel:
        return self._label

    def page_index(self) -> int:
        return self._page_index

    def set_compact(self, compact: bool) -> None:
        """折叠态只留图标，文字隐藏（由 SidebarNav 统一调度淡出）。"""
        self._label.setVisible(not compact)
        # 折叠时把图标挪到 52px 内容区的正中（26 宽 → 左 13）
        self._layout.setContentsMargins(13 if compact else 14, 0, 10, 0)
        self.setToolTip(str(self.property("navText")) if compact else "")
        self.setAccessibleName(str(self.property("navText")))

    # -- 视觉 -----------------------------------------------------------
    def _apply_icon(self, *, selected: bool, hovered: bool = False) -> None:
        color = T.ACCENT if selected else (T.TEXT if hovered else T.TEXT_MUTED)
        icon = line_icon(str(self.property("navIcon")), color=color, size=22)
        self._icon.setPixmap(icon.pixmap(QSize(22, 22)))

    def _apply_text_style(self) -> None:
        selected = self.isChecked()
        hovered = self._hover > 0.45
        color = T.TEXT if (selected or hovered) else T.TEXT_MUTED
        weight = 700 if selected else 500
        self._label.setStyleSheet(
            f"color: {color}; font-size: 14px; font-weight: {weight}; background: transparent;"
        )

    def _animate_indicator(self, checked: bool) -> None:
        anim = QVariantAnimation(self)
        anim.setDuration(220)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(float(self._indicator))
        anim.setEndValue(1.0 if checked else 0.0)
        anim.valueChanged.connect(self._on_indicator_value)
        anim.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)

    def _on_indicator_value(self, value) -> None:
        self._indicator = float(value)
        self.update()

    def _animate_hover(self, target: float) -> None:
        anim = QVariantAnimation(self)
        anim.setDuration(130)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(float(self._hover))
        anim.setEndValue(float(target))
        anim.valueChanged.connect(self._on_hover_value)
        anim.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)

    def _on_hover_value(self, value) -> None:
        self._hover = float(value)
        self.update()

    # -- 事件 -----------------------------------------------------------
    def enterEvent(self, event) -> None:  # noqa: N802
        self._animate_hover(1.0)
        self._apply_icon(selected=self.isChecked(), hovered=True)
        self._apply_text_style()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._animate_hover(0.0)
        self._apply_icon(selected=self.isChecked(), hovered=False)
        self._apply_text_style()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        checked = self.isChecked()

        # 背景：选中常亮 15%，悬停按进度淡入
        alpha = 40 if checked else int(24 * self._hover)
        if alpha > 0:
            color = QColor(T.ACCENT)
            color.setAlpha(alpha)
            body = QRectF(self.rect()).adjusted(4.5, 1.5, -4.5, -1.5)
            path = QPainterPath()
            path.addRoundedRect(body, 10.0, 10.0)
            painter.fillPath(path, color)

        # 左侧指示条：选中时从 0 长到 18px 高
        if self._indicator > 0.02:
            height = 18.0 * self._indicator
            center = self.height() / 2.0
            bar = QRectF(0.6, center - height / 2.0, 3.0, height)
            indicator = QColor(T.ACCENT)
            indicator.setAlphaF(min(1.0, self._indicator))
            path = QPainterPath()
            path.addRoundedRect(bar, 1.5, 1.5)
            painter.fillPath(path, indicator)


class SidebarNav(QFrame):
    """左侧导航容器：品牌区 + 条目组 + 底部版本/折叠按钮。"""

    toggle_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("navBar")
        self._expanded = True
        self._items: list[NavItem] = []
        self._text_widgets: list[tuple[QWidget, QGraphicsOpacityEffect]] = []

        self.setMinimumWidth(EXPANDED_WIDTH)
        self.setMaximumWidth(EXPANDED_WIDTH)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 14, 10, 12)
        outer.setSpacing(6)

        # ---- 品牌行 ----
        brand_row = QWidget(self)
        brand_row.setStyleSheet("background: transparent;")
        brand_layout = QHBoxLayout(brand_row)
        brand_layout.setContentsMargins(4, 0, 0, 0)
        brand_layout.setSpacing(9)
        self._brand_layout = brand_layout
        self._brand_mark = BrandMark("Z", 32, brand_row)
        brand_layout.addWidget(self._brand_mark, 0, Qt.AlignmentFlag.AlignVCenter)
        self._brand_text = QLabel("ZF AI", brand_row)
        self._brand_text.setObjectName("appLogo")
        self._brand_text.setStyleSheet("background: transparent;")
        brand_layout.addWidget(self._brand_text, 1, Qt.AlignmentFlag.AlignVCenter)
        brand_layout.addStretch(0)
        outer.addWidget(brand_row)
        self._register_text(self._brand_text)

        # ---- 快速导航 ----
        self.palette_button = QPushButton("快速导航   Ctrl+K", self)
        self.palette_button.setObjectName("ghost")
        self.palette_button.setToolTip("搜索并跳转到页面 (Ctrl+K)")
        self.palette_button.setAccessibleName("快速导航")
        self.palette_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.palette_button.setIcon(line_icon("panel"))
        self.palette_button.setIconSize(QSize(19, 19))
        self.palette_button.setMinimumHeight(38)
        outer.addWidget(self.palette_button)
        self._palette_full_text = "快速导航   Ctrl+K"

        outer.addSpacing(6)
        self._divider_top = self._make_divider(outer)
        outer.addSpacing(2)

        self.button_group_host = QWidget(self)
        self.button_group_host.setStyleSheet("background: transparent;")
        self._items_layout = QVBoxLayout(self.button_group_host)
        self._items_layout.setContentsMargins(0, 0, 0, 0)
        self._items_layout.setSpacing(2)
        outer.addWidget(self.button_group_host)

        self._future_layout = QVBoxLayout()
        self._future_layout.setContentsMargins(0, 0, 0, 0)
        self._future_layout.setSpacing(2)
        outer.addLayout(self._future_layout)

        outer.addStretch(1)

        # ---- 底部 ----
        self._divider_bottom = self._make_divider(outer)
        outer.addSpacing(2)
        self.version_label = QLabel("", self)
        self.version_label.setObjectName("mutedSmall")
        self.version_label.setStyleSheet("background: transparent;")
        outer.addWidget(self.version_label)
        self._register_text(self.version_label)

        self.collapse_button = QPushButton("‹", self)
        self.collapse_button.setObjectName("ghost")
        self.collapse_button.setToolTip("收起导航")
        self.collapse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_button.setMinimumHeight(34)
        self.collapse_button.setText("‹   收起导航")
        self.collapse_button.clicked.connect(self.toggle_requested.emit)
        outer.addWidget(self.collapse_button)
        self._collapse_full_text = "‹   收起导航"

        # ---- 宽度动画 ----
        self._width_group = QParallelAnimationGroup(self)
        self._anim_min = QPropertyAnimation(self, b"minimumWidth", self)
        self._anim_max = QPropertyAnimation(self, b"maximumWidth", self)
        for anim in (self._anim_min, self._anim_max):
            anim.setDuration(_WIDTH_MS)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._width_group.addAnimation(anim)
        self._width_group.finished.connect(self._after_width_animation)

    # -- 构建 -----------------------------------------------------------
    def _make_divider(self, layout: QVBoxLayout) -> QFrame:
        line = QFrame(self)
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {T.BORDER_SOFT}; border: none;")
        layout.addWidget(line)
        return line

    def _register_text(self, widget: QWidget) -> None:
        """登记需要随折叠淡出的**纯文字**控件（按钮带图标，直接切文本）。"""
        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(1.0)
        widget.setGraphicsEffect(effect)
        self._text_widgets.append((widget, effect))

    def add_item(self, text: str, icon_name: str, page_index: int) -> NavItem:
        item = NavItem(text, icon_name, page_index, self.button_group_host)
        self._items_layout.addWidget(item)
        self._items.append(item)
        return item

    def add_future_item(self, text: str, tooltip: str) -> QPushButton:
        btn = QPushButton("", self)
        btn.setObjectName("navItem")
        btn.setEnabled(False)
        btn.setToolTip(tooltip)
        btn.setCursor(Qt.CursorShape.ForbiddenCursor)
        btn.setMinimumHeight(38)
        btn.setProperty("navText", text)
        self._future_layout.addWidget(btn)
        return btn

    def set_version(self, text: str) -> None:
        self.version_label.setText(text)

    # -- 折叠 -----------------------------------------------------------
    @property
    def expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        expanded = bool(expanded)
        if expanded == self._expanded and self.width() in (EXPANDED_WIDTH, COLLAPSED_WIDTH):
            self._apply_text_state(expanded, animate=False)
            return
        self._expanded = expanded
        target = EXPANDED_WIDTH if expanded else COLLAPSED_WIDTH

        # 文字：折叠立即淡出；展开先显示再从 0 淡入
        if expanded:
            self._set_text_visible(True)
            self._fade_text(0.0, _FADE_MS, delay=70)
        else:
            self._fade_text(0.0, _FADE_MS)

        if animate and self.isVisible():
            self._width_group.stop()
            self._anim_min.setStartValue(self.width())
            self._anim_min.setEndValue(target)
            self._anim_max.setStartValue(self.width())
            self._anim_max.setEndValue(target)
            self._width_group.start()
        else:
            self.setMinimumWidth(target)
            self.setMaximumWidth(target)
            self._after_width_animation()

        self.collapse_button.setText("»" if not expanded else self._collapse_full_text)
        self.collapse_button.setToolTip("展开导航" if not expanded else "收起导航")
        self.palette_button.setText("" if not expanded else self._palette_full_text)
        self.palette_button.setToolTip(
            "快速导航 (Ctrl+K)" if not expanded else "搜索并跳转到页面 (Ctrl+K)"
        )

    def _fade_text(self, to: float, duration: int, *, delay: int = 0) -> None:
        old = getattr(self, "_fade_group", None)
        if old is not None:
            old.stop()
            old.deleteLater()
        group = QParallelAnimationGroup(self)
        for _widget, effect in self._text_widgets:
            anim = QPropertyAnimation(effect, b"opacity", self)
            anim.setDuration(duration)
            anim.setStartValue(float(effect.opacity()))
            anim.setEndValue(float(to))
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            group.addAnimation(anim)
        self._fade_group = group

        def _start() -> None:
            if group is self._fade_group:
                group.start()

        if delay:
            from PySide6.QtCore import QTimer

            QTimer.singleShot(delay, _start)
        else:
            _start()

    def _after_width_animation(self) -> None:
        if not self._expanded:
            self._set_text_visible(False)
        self._apply_text_state(self._expanded, animate=False)

    def _set_text_visible(self, visible: bool) -> None:
        for widget, effect in self._text_widgets:
            widget.setVisible(visible)
            effect.setOpacity(1.0 if visible else 0.0)
        for item in self._items:
            item.set_compact(not visible)

    def _apply_text_state(self, expanded: bool, *, animate: bool) -> None:
        self._brand_text.setVisible(expanded)
        # 折叠时让徽标落在 68px 列的中轴上（容器内宽 48，徽标 30）
        self._brand_layout.setContentsMargins(4 if expanded else 10, 0, 0, 0)
        self._brand_mark.update()
        self.palette_button.setText("" if not expanded else self._palette_full_text)
        self.collapse_button.setText("»" if not expanded else self._collapse_full_text)
        for item in self._items:
            item.set_compact(not expanded)
