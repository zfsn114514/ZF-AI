"""主题调色板常量 + 全局 QSS（支持暗色和浅色）。

设计原则：
* 深灰底 + 蓝紫强调色，层级用背景明度区分（window < panel < card）。
* 所有控件样式集中于此，视图代码只设置 objectName，不散落内联样式。
"""
from __future__ import annotations

# 调色板 ------------------------------------------------------------------
BG_WINDOW = "#17151F"
BG_PANEL = "#201D2B"
BG_CARD = "#292536"
BG_ELEVATED = "#302B3D"
BG_HOVER = "#373044"
BG_SELECTED = "#393247"
BORDER = "#393345"
BORDER_SOFT = "#302B3A"
TEXT = "#F3EFF8"
TEXT_MUTED = "#AAA3B8"
ACCENT = "#A78BFA"
ACCENT_HOVER = "#B69FFF"
ACCENT_SOFT = "#342B49"
ACCENT_TEXT = "#D4C4FF"
SUCCESS = "#8BCEB4"
WARNING = "#E9C47A"
DANGER = "#F08B91"
USER_BUBBLE = "#493C64"
ERROR_BUBBLE_BG = "#3A272F"
ERROR_BUBBLE_BORDER = "#65414C"

FONT_FAMILY = '"Microsoft YaHei UI", "Segoe UI Variable", "Microsoft YaHei", sans-serif'


def build_qss(theme: str = "dark") -> str:
    qss = f"""
* {{
    font-family: {FONT_FAMILY};
    font-size: 13px;
    color: {TEXT};
}}
QMainWindow, QDialog {{ background: {BG_WINDOW}; }}
QToolTip {{
    background: {BG_CARD}; color: {TEXT};
    border: 1px solid {BORDER}; padding: 4px 8px;
}}

/* ---------------- 页面内容区 ----------------
   QScrollArea 的视口在 Fusion 风格下默认画成白色（Base 颜色），
   页面因此出现"白底 + 深色文字"的割裂感。这里统一成窗口底色。 */
QScrollArea {{ background: {BG_WINDOW}; border: none; }}
QScrollArea > QWidget > QWidget {{ background: {BG_WINDOW}; }}

/* ---------------- 左侧导航 ---------------- */
QFrame#navBar {{
    background: #121820;
    border-right: 1px solid {BORDER_SOFT};
}}
QLabel#appLogo {{
    color: {ACCENT_TEXT}; font-size: 17px; font-weight: 700; padding: 4px 6px;
}}
QPushButton#navBtn {{
    background: #282432; border: 1px solid #393445; border-bottom: 2px solid #17151f;
    border-radius: 10px; padding: 10px 14px 12px 14px;
    text-align: left; font-size: 13px; color: {TEXT_MUTED};
}}
QPushButton#navBtn:hover {{ background: #342f40; color: {TEXT}; border-color: #51495f; border-bottom-color: #211e2a; }}
QPushButton#navBtn:pressed {{ background: #211e2b; padding-top: 13px; padding-bottom: 9px; border-top-color: #17151f; border-bottom: 1px solid #4b4359; }}
QPushButton#navBtn:checked {{
    background: #17151F; color: #FFFFFF; border: 1px solid #111017;
    border-left: 5px solid {ACCENT}; border-top: 1px solid #111017;
    border-bottom: 2px solid #4D4165; padding: 15px 12px 7px 13px; font-weight: 700;
}}
QPushButton#navBtn:checked:hover {{ background: #252130; border-bottom-color: #62557B; }}
QPushButton#navBtn:checked:pressed {{ background: #191720; padding-top: 16px; padding-bottom: 6px; }}
QPushButton#navBtn:disabled {{ color: #4d5563; }}
/* 新导航条目（自绘 hover/选中/指示条，QSS 只负责清空默认背景与描边） */
QPushButton#navItem {{
    background: transparent; border: none; padding: 0;
    text-align: left; color: {TEXT_MUTED};
}}
QPushButton#navItem:focus {{ outline: none; background: transparent; border: none; }}
QPushButton#navItem:focus-visible {{ outline: none; border: 1px solid {ACCENT}; border-radius: 10px; }}
QPushButton#navItem:disabled {{ color: #4d5563; }}
QLabel#navSection {{
    color: #4d5563; font-size: 11px; padding: 10px 14px 2px 14px;
}}

/* ---------------- 侧栏 / 信息面板 ---------------- */
QFrame#sidePanel {{
    background: {BG_PANEL}; border-right: 1px solid {BORDER_SOFT};
}}
QFrame#infoPanel {{
    background: {BG_PANEL}; border-left: 1px solid {BORDER_SOFT};
}}
QLabel#panelTitle {{
    color: {TEXT}; font-size: 14px; font-weight: 700;
}}
QLabel#muted {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#mutedSmall {{ color: #5d6570; font-size: 11px; }}
QLabel#charListName {{ color: #e8ebf1; font-size: 13px; font-weight: 600; }}
QLabel#charListDesc {{ color: #5d6570; font-size: 11px; }}
QLabel#charUnread {{ color: {ACCENT}; font-size: 11px; font-weight: 700; }}
QLabel#charName {{ color: {TEXT}; font-size: 16px; font-weight: 700; }}
QLabel#stateLabel {{ color: {TEXT_MUTED}; font-size: 13px; }}
QLabel#stateError {{ color: {DANGER}; font-size: 13px; }}

QListWidget, QListView, QTreeWidget, QTableWidget {{
    background: #1c2027; border: 1px solid {BORDER}; border-radius: 8px;
}}
QListView::item {{ padding: 5px 6px; }}
QListView::item:selected {{ background: {BG_SELECTED}; color: {TEXT}; }}
QListView::item:hover:!selected {{ background: {BG_HOVER}; }}

QListWidget#charList {{
    background: transparent; border: none;
}}
QListWidget#charList::item {{
    padding: 2px; margin: 2px 6px; border-radius: 8px;
}}
QListWidget#charList::item:selected {{ background: {BG_SELECTED}; }}
QListWidget#charList::item:hover:!selected {{ background: {BG_HOVER}; }}

/* ---------------- 焦点框 ----------------
   鼠标点击后文字周围那圈刺眼的白色虚线框，是控件样式没接管焦点框绘制
   （Qt 会退回画原生 focus rect）。这里显式给 :focus 状态上色，
   鼠标点击就只剩正常的"按下/选中"反馈；
   键盘操作（:focus-visible）仍然保留一圈品牌色描边，Tab 导航不瞎。 */
QPushButton:focus, QPushButton:focus-visible {{ outline: none; }}
QPushButton#navBtn:focus {{ border: none; background: {BG_HOVER}; color: {TEXT}; }}
QPushButton#navBtn:focus-visible {{
    border: 1px solid {ACCENT}; background: {BG_HOVER}; color: {TEXT};
}}
QPushButton#navBtn:checked:focus {{
    border: 1px solid #111017; border-left: 5px solid {ACCENT};
    background: #17151F; color: #FFFFFF; border-bottom: 2px solid #4D4165;
    padding: 15px 12px 7px 13px;
}}
QPushButton#navBtn:checked:focus-visible {{
    border: 1px solid {ACCENT}; border-left: 5px solid {ACCENT};
    background: #17151F; color: #FFFFFF; border-bottom: 2px solid #4D4165;
    padding: 15px 12px 7px 13px;
}}
QPushButton#ghost:focus {{ border: none; background: {BG_HOVER}; color: {TEXT}; }}
QListWidget#charList::item:focus {{
    border: none; background: {BG_HOVER}; color: {TEXT};
}}
QListWidget#charList::item:selected:focus {{
    border: none; background: {BG_SELECTED}; color: {TEXT};
}}
QListWidget::item:focus {{ border: none; }}
QAbstractItemView:focus {{ outline: none; }}

/* ---------------- 顶栏与状态 ---------------- */
QFrame#topBar {{
    background: transparent; border-bottom: 1px solid {BORDER_SOFT};
}}
QStackedWidget#pageStack {{ background: {BG_WINDOW}; border: none; }}
QLabel#pageTitle {{ color: {TEXT}; font-size: 15px; font-weight: 700; }}
QLabel#pageTitle {{ font-size: 25px; font-weight: 700; padding-bottom: 2px; }}
QLabel#mutedSmall {{ font-size: 12px; }}
QFrame#memoryCard, QFrame#candidateCard, QFrame#relCard,
QFrame#journalReader, QFrame#personaEditor, QFrame#personaPreview {{ border-radius: 16px; }}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{ min-height: 22px; padding: 8px 12px; border-radius: 10px; }}
QPushButton {{ min-height: 20px; border-radius: 10px; padding: 9px 15px; }}
QLabel#statChip, QLabel#statChipAccent {{ padding: 6px 12px; border-radius: 12px; }}

QFrame#statusPill {{
    border-radius: 11px; padding: 3px 10px;
}}
QFrame#statusPill[state="connected"] {{
    background: rgba(76, 175, 125, 0.14); border: 1px solid #2f6b4f;
}}
QFrame#statusPill[state="connecting"] {{
    background: rgba(224, 168, 60, 0.14); border: 1px solid #7a6224;
}}
QFrame#statusPill[state="disconnected"] {{
    background: rgba(139, 147, 161, 0.12); border: 1px solid {BORDER};
}}
QFrame#statusPill[state="error"] {{
    background: rgba(224, 92, 92, 0.14); border: 1px solid #7a3a3a;
}}
QLabel#pillText {{ font-size: 11px; color: {TEXT_MUTED}; }}

/* ---------------- 聊天区 ---------------- */
QScrollArea#chatScroll {{ background: transparent; border: none; }}
QWidget#chatContainer {{ background: {BG_WINDOW}; }}
QLabel#emptyState {{
    color: {TEXT_MUTED}; font-size: 14px; background: transparent;
}}
QLabel#emptyIcon {{ font-size: 34px; background: transparent; }}

QFrame#bubbleAssistant {{
    background: {BG_ELEVATED}; border: 1px solid {BORDER_SOFT}; border-radius: 14px;
    border-top-left-radius: 5px;
}}
QFrame#bubbleUser {{
    background: {USER_BUBBLE}; border: 1px solid #56466F; border-radius: 14px;
    border-top-right-radius: 5px;
}}
QFrame#bubbleAssistant[error="true"], QFrame#bubbleUser[error="true"] {{
    background: {ERROR_BUBBLE_BG}; border: 1px solid {ERROR_BUBBLE_BORDER};
}}
QTextEdit#bubbleText {{
    background: transparent; color: {TEXT}; border: none;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
    font-size: 14px;
}}
QTextEdit#bubbleThinking {{
    background: transparent; color: {TEXT_MUTED}; border: none;
    font-size: 12px; line-height: 1.4;
}}
QLabel#bubbleThinkingTag {{
    color: {TEXT_MUTED}; font-size: 11px; background: transparent;
}}
QLabel#bubbleMeta {{ color: {TEXT_MUTED}; font-size: 11px; }}
QLabel#bubbleMetaUser {{ color: #b9c4e6; font-size: 11px; }}

QFrame#errorBanner {{
    background: {ERROR_BUBBLE_BG}; border: 1px solid {ERROR_BUBBLE_BORDER};
    border-radius: 8px;
}}
QLabel#errorBannerText {{ color: #f0b0b0; font-size: 12px; }}

/* ---------------- 输入区 ---------------- */
QFrame#inputBar {{
    background: {BG_CARD}; border: 1px solid {BORDER}; border-radius: 18px;
}}
QPushButton#inputToolButton {{ background: {BG_ELEVATED}; border: 1px solid {BORDER}; border-radius: 9px; padding: 6px 11px; color: {TEXT}; font-size: 12px; }}
QPushButton#inputToolButton:hover {{ background: {BG_HOVER}; border-color: {ACCENT}; }}
QPushButton#inputToolButton:checked {{ background: {ACCENT_SOFT}; color: {ACCENT_TEXT}; border-color: {ACCENT}; }}
QFrame#voiceInputPanel {{ background: transparent; border: none; }}
QWidget#attachmentTray {{ background: transparent; }}
QTextEdit#chatInput {{
    background: transparent; border: none; color: {TEXT}; font-size: 14px;
    padding: 6px 8px; selection-background-color: {ACCENT_SOFT};
}}

/* ---------------- 按钮 ---------------- */
QPushButton {{
    background: {BG_ELEVATED}; color: {TEXT};
    border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 16px;
}}
QPushButton:hover {{ background: {BG_HOVER}; }}
QPushButton:disabled {{ color: #565e6b; background: #1b1e24; border-color: #23262d; }}

QPushButton#primary {{
    background: {ACCENT}; color: #ffffff; border: none;
    font-weight: 600; padding: 8px 20px;
}}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#primary:pressed {{ background: #4a6ae0; }}
QPushButton#primary:disabled {{ background: #2a3350; color: #6b7280; }}

QPushButton#dangerOutline {{
    background: transparent; color: {DANGER}; border: 1px solid #5c3a3a;
}}
QPushButton#dangerOutline:hover {{ background: {ERROR_BUBBLE_BG}; }}
QPushButton#dangerOutline:disabled {{ color: #5c3a3a; }}

QPushButton#ghost {{
    background: transparent; border: none; color: {TEXT_MUTED}; padding: 6px 10px;
}}
QPushButton#ghost:hover {{ color: {TEXT}; background: {BG_HOVER}; border-radius: 8px; }}

QPushButton#navIconButton {{
    background: transparent; border: none; font-size: 15px;
    color: {TEXT_MUTED}; padding: 6px 10px; border-radius: 8px;
}}
QPushButton#navIconButton:hover {{ background: {BG_HOVER}; color: {TEXT}; }}
QPushButton#navIconButton:checked {{ color: {ACCENT_TEXT}; background: {ACCENT_SOFT}; }}

/* ---------------- 表单 ---------------- */
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: #20242c; border: 1px solid {BORDER}; border-radius: 6px;
    padding: 6px 9px; color: {TEXT}; selection-background-color: {ACCENT_SOFT};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background: {BG_CARD}; border: 1px solid {BORDER};
    selection-background-color: {BG_SELECTED};
}}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: 24px; background: {BG_ELEVATED};
    border: none; border-left: 1px solid {BORDER};
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    width: 8px; height: 8px; image: none;
    border-left: 2px solid {TEXT_MUTED}; border-top: 2px solid {TEXT_MUTED};
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    width: 8px; height: 8px; image: none;
    border-right: 2px solid {TEXT_MUTED}; border-bottom: 2px solid {TEXT_MUTED};
}}

QLabel#fieldLabel {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#formError {{ color: {DANGER}; font-size: 12px; }}

QGroupBox {{
    border: 1px solid {BORDER}; border-radius: 10px;
    margin-top: 16px; padding: 12px 10px 10px 10px;
    background: {BG_PANEL}; font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin; left: 14px; top: 2px;
    color: {ACCENT_TEXT}; font-size: 12px;
}}

QCheckBox {{ color: {TEXT}; spacing: 10px; }}
QCheckBox::indicator {{
    width: 42px; height: 23px; border-radius: 11px;
    border: 1px solid {BORDER}; background: #45404f;
}}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QSlider::groove:horizontal {{
    height: 5px; background: #2a2f38; border-radius: 2px;
}}
QSlider::handle:horizontal {{
    width: 14px; height: 14px; margin: -5px 0; border-radius: 7px;
    background: {ACCENT};
}}
QSlider::sub-page:horizontal {{ background: {ACCENT_SOFT}; border-radius: 2px; }}

/* ---------------- 滚动条 ----------------
   纤细、低干扰：默认只有一条暗淡的滑块，鼠标移到滚动条上才明显。
   注意必须把 groove / add-line / sub-line 都写全——只写 handle 的话，
   Windows 主题的浅色底槽会漏出来（正是"滚动条看起来没做"的原因）。 */
QScrollBar:vertical {{
    background: transparent; width: 7px; margin: 6px 3px 6px 0;
    border: none;
}}
QScrollBar::groove:vertical {{
    background: transparent; border: none;
}}
QScrollBar::handle:vertical {{
    background: #514866; border-radius: 3px; min-height: 34px;
}}
QScrollBar::handle:vertical:hover {{ background: {ACCENT}; }}
QScrollBar:vertical:hover::handle:vertical {{ background: {ACCENT}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0; width: 0; border: none; background: transparent;
}}
QScrollBar:horizontal {{
    background: transparent; height: 10px; margin: 0 2px 3px 2px;
    border: none;
}}
QScrollBar::groove:horizontal {{ background: transparent; border: none; }}
QScrollBar::handle:horizontal {{
    background: #39404c; border-radius: 4px; min-width: 36px;
}}
QScrollBar::handle:horizontal:hover {{ background: #525c6d; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0; height: 0; border: none; background: transparent;
}}
/* 滚动区的视口默认是浅色，必须一起压暗 */
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}

/* ---------------- 其它 ---------------- */
QSplitter::handle {{ background: {BORDER_SOFT}; width: 1px; }}
QStatusBar {{
    background: #121418; color: {TEXT_MUTED};
    border-top: 1px solid {BORDER_SOFT}; font-size: 11px;
}}
QProgressBar {{
    background: #20242c; border: none; border-radius: 4px; height: 8px;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}

/* ---------------- 记忆管理页 ---------------- */
QFrame#memoryCard {{
    background: {BG_CARD};
    border: 1px solid {BORDER_SOFT};
    border-radius: 10px;
}}
QFrame#memoryCard:hover {{ border-color: {BORDER}; }}
QFrame#candidateCard {{
    background: {BG_ELEVATED};
    border: 1px solid {ACCENT_SOFT};
    border-radius: 10px;
}}
QGroupBox {{
    background: {BG_CARD}; border: 1px solid {BORDER_SOFT};
    border-radius: 14px; margin-top: 12px; padding: 20px 18px 16px 18px;
    font-size: 14px; font-weight: 600;
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 16px; padding: 0 7px; color: {ACCENT_TEXT}; }}
QFormLayout QLabel {{ min-height: 26px; }}
QLabel#memoryBadge {{
    background: {ACCENT_SOFT}; color: {ACCENT_TEXT};
    border-radius: 4px; padding: 1px 7px; font-size: 11px; font-weight: 600;
}}
QLabel#memoryBadgePref {{ background: #2b2734; color: #c9b3f0; }}
QLabel#memoryBadgeRel  {{ background: #26322b; color: #93d6ae; }}
QLabel#memoryBadgeEvt  {{ background: #332b26; color: #e0b98c; }}
QLabel#memoryText {{ color: {TEXT}; font-size: 13px; }}
QLabel#memoryMeta {{ color: {TEXT_MUTED}; font-size: 11px; }}
QLabel#statChip {{
    background: {BG_PANEL}; border: 1px solid {BORDER_SOFT};
    border-radius: 11px; padding: 3px 11px; color: {TEXT_MUTED}; font-size: 12px;
}}
QLabel#statChipAccent {{
    background: {ACCENT_SOFT}; border: 1px solid {ACCENT_SOFT};
    border-radius: 11px; padding: 3px 11px; color: {ACCENT_TEXT};
    font-size: 12px; font-weight: 600;
}}
QPushButton#iconAction {{
    background: transparent; border: none; border-radius: 6px;
    padding: 3px 7px; color: {TEXT_MUTED}; font-size: 13px;
}}
QPushButton#iconAction:hover {{ background: {BG_ELEVATED}; color: {TEXT}; }}
QPushButton#iconActionDanger:hover {{ background: {ERROR_BUBBLE_BG}; color: {DANGER}; }}
QPushButton#characterRowAction, QPushButton#characterRowActionDanger {{ background: transparent; border: none; padding: 2px; min-width: 24px; max-width: 24px; min-height: 26px; max-height: 26px; }}
QPushButton#characterRowAction:hover {{ background: {BG_HOVER}; }}
QPushButton#characterRowActionDanger:hover {{ background: {ERROR_BUBBLE_BG}; }}
QFrame#memSep {{ background: {BORDER_SOFT}; max-height: 1px; border: none; }}

/* ---------------- 轻提示 / 错误横幅（通用） ---------------- */
QLabel#flashLabel {{
    color: {TEXT_MUTED}; font-size: 12px;
    padding: 5px 10px; border-radius: 6px;
    background: {BG_CARD}; border: 1px solid {BORDER_SOFT};
}}
QLabel#flashLabel[tone="error"] {{
    color: {DANGER}; background: {ERROR_BUBBLE_BG}; border-color: {ERROR_BUBBLE_BORDER};
}}
QLabel#flashLabel[tone="ok"] {{
    color: {SUCCESS}; background: #1f2a24; border-color: #2f4438;
}}
QLabel#flashLabel[tone="warn"] {{
    color: {WARNING}; background: #2b2620; border-color: #46392a;
}}

/* ---------------- 关系图谱页 ---------------- */
QFrame#relCard {{
    background: {BG_CARD}; border: 1px solid {BORDER_SOFT}; border-radius: 10px;
}}
QFrame#relCard:hover {{ border-color: {BORDER}; }}
QFrame#relCard {{ padding: 4px; }}
QLabel#relName {{ color: {TEXT}; font-size: 14px; font-weight: 600; }}
QLabel#relNote {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#relBarLabel {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#relBarValue {{ color: {TEXT}; font-size: 12px; }}
QLabel#relBadgeStranger {{
    background: #262b33; color: #9aa3b2; border-radius: 4px;
    padding: 1px 8px; font-size: 11px; font-weight: 600;
}}
QLabel#relBadgeAcquaintance {{
    background: #1f2a3a; color: #8ab6f0; border-radius: 4px;
    padding: 1px 8px; font-size: 11px; font-weight: 600;
}}
QLabel#relBadgeFriend {{
    background: #1f2a24; color: #7fd0a4; border-radius: 4px;
    padding: 1px 8px; font-size: 11px; font-weight: 600;
}}
QLabel#relBadgeClose {{
    background: #26213a; color: #b79cf0; border-radius: 4px;
    padding: 1px 8px; font-size: 11px; font-weight: 600;
}}
QLabel#relBadgeIntimate {{
    background: #33222a; color: #f0a0c0; border-radius: 4px;
    padding: 1px 8px; font-size: 11px; font-weight: 600;
}}

/* ---------------- 角色日记页 ---------------- */
QListWidget#journalDateList {{
    background: {BG_PANEL}; border: 1px solid {BORDER_SOFT};
    border-radius: 10px; padding: 4px; outline: none;
}}
QListWidget#journalDateList::item {{
    padding: 7px 10px; border-radius: 6px; color: {TEXT_MUTED}; font-size: 12px;
}}
QListWidget#journalDateList::item:hover {{ background: {BG_HOVER}; color: {TEXT}; }}
QListWidget#journalDateList::item:selected {{
    background: {BG_SELECTED}; color: {TEXT};
}}
QFrame#journalReader {{
    background: {BG_CARD}; border: 1px solid {BORDER_SOFT}; border-radius: 10px;
}}
QListWidget#journalDateList::item {{ margin: 3px 2px; padding: 10px 12px; border-radius: 8px; }}
QLabel#journalDate {{ color: {TEXT}; font-size: 16px; font-weight: 600; }}
QTextBrowser#journalBody {{
    background: transparent; border: none; color: {TEXT};
    font-family: "Songti SC", "SimSun", "Georgia", serif; font-size: 15px;
    line-height: 180%;
}}
QLabel#moodHappy {{ color: #7fd0a4; font-size: 12px; }}
QLabel#moodCalm  {{ color: #9aa3b2; font-size: 12px; }}
QLabel#moodLow   {{ color: #e0a83c; font-size: 12px; }}

/* ---------------- 生活时间线页 ---------------- */
QLabel#timelineNow {{
    color: {TEXT}; font-size: 30px; font-weight: 600; padding: 2px 0 4px 0;
}}
QLabel#timelineTime {{ color: {TEXT_MUTED}; font-size: 11px; }}
QLabel#timelineText {{ color: {TEXT}; font-size: 13px; }}
QLabel#timelineDot {{ color: {ACCENT}; font-size: 10px; }}
QFrame#timelineRail {{
    background: transparent; border-left: 1px solid {BORDER_SOFT};
}}

/* ---------------- 人格调试器页 ---------------- */
QFrame#personaEditor, QFrame#personaPreview {{
    background: {BG_CARD}; border: 1px solid {BORDER_SOFT}; border-radius: 10px;
}}
QTextBrowser#personaPrompt {{
    background: {BG_WINDOW}; border: 1px solid {BORDER_SOFT}; border-radius: 8px;
    color: {TEXT}; font-family: "Consolas", "Courier New", monospace; font-size: 12px;
}}
QTextBrowser#voiceTranscript {{ background: {BG_CARD}; border: 1px solid {BORDER_SOFT}; border-radius: 14px; padding: 12px; }}
QLabel#voiceBrand {{ font-size: 13px; letter-spacing: 3px; color: {ACCENT_TEXT}; font-weight: 700; }}
QLabel#voiceCharacterName {{ font-size: 18px; font-weight: 650; color: {TEXT}; }}

/* ---------------- 右侧角色资料面板 ----------------
   QTabWidget 的 pane / QScrollArea 视口在 Fusion 风格下默认是浅色，
   若不显式压成面板底色，页签内容区会出现一块突兀的白底。 */
QTabWidget#profileSections {{ background: transparent; border: none; }}
QTabWidget#profileSections::pane {{ border: none; background: {BG_PANEL}; }}
QScrollArea#profileBody {{ background: {BG_PANEL}; }}
QScrollArea#profileBody > QWidget > QWidget {{ background: {BG_PANEL}; }}
QLabel#profileCopy {{ background: transparent; color: {TEXT}; }}
/* 页签栏：Fusion 默认给 QTabBar 浅色底（#f0f0f0），而全局文字色是浅色，
   结果是"白底白字"——整条页签看起来就是一块白色空条。这里显式压成面板色。 */
QTabWidget#profileSections QTabBar {{ background: transparent; }}
QTabWidget#profileSections QTabBar::tab {{
    background: transparent; color: {TEXT_MUTED}; border: none;
    border-bottom: 2px solid transparent; padding: 5px 10px; margin-right: 4px;
}}
QTabWidget#profileSections QTabBar::tab:hover {{ color: {TEXT}; }}
QTabWidget#profileSections QTabBar::tab:selected {{
    color: {TEXT}; border-bottom: 2px solid {ACCENT}; font-weight: 600;
}}
QFrame#profileIdentity {{ background: {BG_CARD}; }}
"""
    if theme == "light":
        qss += f"""
/* Light aurora palette overrides */
QMainWindow, QDialog, QWidget {{ color: #302A3C; }}
QMainWindow, QDialog {{ background: #F4F1F8; }}
QScrollArea, QScrollArea > QWidget > QWidget, QWidget#chatContainer,
QStackedWidget#pageStack {{ background: #F4F1F8; }}
QFrame#navBar {{ background: #E9E4F0; border-right: 1px solid #D8D1E2; }}
QLabel#appLogo, QLabel#pageTitle, QLabel#charName, QLabel#panelTitle,
QLabel#timelineNow, QLabel#timelineText {{ color: #302A3C; }}
QPushButton#navBtn {{ background: #F1EDF6; color: #655D70; border-color: #DAD4E3; border-bottom-color: #C9C1D4; }}
QPushButton#navBtn:hover {{ background: #E8E2F0; color: #302A3C; }}
QPushButton#navBtn:checked, QPushButton#navBtn:checked:focus,
QPushButton#navBtn:checked:focus-visible {{ background: #D8CDEE; color: #35264F; border: 1px solid #A58DC9; border-left: 5px solid #8263B4; border-bottom: 2px solid #B7A6D1; }}
QPushButton#navBtn:checked:hover {{ background: #D1C4E5; }}
QPushButton#navItem {{ background: transparent; border: none; color: #655D70; }}
QPushButton#navItem:focus, QPushButton#navItem:checked {{ background: transparent; border: none; }}
QFrame#sidePanel, QFrame#infoPanel {{ background: #ECE8F2; border-color: #D8D1E2; }}
QFrame#topBar {{ background: #F4F1F8; border-color: #DED8E7; }}
QStatusBar {{ background: #ECE8F2; color: #655D70; border-color: #D8D1E2; }}
QFrame#inputBar, QGroupBox, QFrame#relCard, QFrame#journalReader,
QFrame#personaEditor, QFrame#personaPreview, QFrame#memoryCard,
QFrame#candidateCard {{ background: #FBFAFD; border-color: #DDD7E6; }}
QGroupBox {{ color: #51485F; }}
QGroupBox::title {{ color: #705A91; }}
QTextBrowser#voiceTranscript {{ background: #FBFAFD; border-color: #DDD7E6; color: #302A3C; }}
QLabel#voiceBrand, QLabel#voiceCharacterName {{ color: #5B4776; }}
QFrame#relCard:hover, QFrame#memoryCard:hover {{ border-color: #C4B3D9; }}
QProgressBar {{ background: #EAE6F0; }}
QFrame#memoryCard, QFrame#candidateCard, QFrame#relCard,
QFrame#journalReader, QFrame#personaEditor, QFrame#personaPreview {{ border-radius: 16px; }}
QLabel#pageTitle {{ color: #302A3C; }}
QPushButton#inputToolButton {{ background: #F1EDF6; color: #51485F; border-color: #D8D1E2; }}
QPushButton#inputToolButton:hover, QPushButton#inputToolButton:checked {{ background: #E5DDF0; color: #35264F; border-color: #A58DC9; }}
QPushButton#characterRowAction:hover {{ background: #E8E2F0; }}
QPushButton#characterRowActionDanger:hover {{ background: #F7E7EE; }}
QFrame#bubbleAssistant {{ background: #E8E3F0; }}
QFrame#bubbleUser {{ background: #DDD3EF; }}
/* 浅色主题：资料面板页签内容与面板同色，避免白底割裂 */
QTabWidget#profileSections::pane, QScrollArea#profileBody,
QScrollArea#profileBody > QWidget > QWidget {{ background: #ECE8F2; }}
QFrame#profileIdentity {{ background: #FBFAFD; }}
QLabel#profileCopy {{ color: #302A3C; }}
/* 浅色主题：页签栏保留浅底，但文字要压深，避免"浅底浅字" */
QTabWidget#profileSections QTabBar::tab {{ color: #6B6279; }}
QTabWidget#profileSections QTabBar::tab:hover {{ color: #302A3C; }}
QTabWidget#profileSections QTabBar::tab:selected {{ color: #35264F; border-bottom-color: #8263B4; }}
QTextEdit#bubbleText, QTextEdit#chatInput, QTextBrowser#journalBody,
QTextBrowser#personaPrompt {{ background: #FFFFFF; color: #302A3C; }}
QLabel#charListName, QLabel#charListDesc, QLabel#memoryText,
QLabel#memoryMeta {{ color: #302A3C; }}
QLabel#memoryBadge {{ background: #EAE4F2; color: #5B4776; }}
QLabel#memoryBadgePref {{ background: #EEE7F8; color: #654A8B; }}
QLabel#memoryBadgeRel {{ background: #E3F1E8; color: #3E7452; }}
QLabel#memoryBadgeEvt {{ background: #F5EAE0; color: #8A5B36; }}
QLabel#statChip, QLabel#statChipAccent {{ background: #EEEAF3; color: #655D70; }}
QListWidget#charList::item {{ background: transparent; }}
QListWidget#charList::item:selected, QListWidget#charList::item:selected:focus {{ background: #D8CDEE; }}
QListWidget#charList::item:hover:!selected, QListWidget#charList::item:focus {{ background: #E8E2F0; }}
QListWidget#journalDateList {{ background: #FBFAFD; color: #302A3C; border-color: #DDD7E6; }}
QListWidget#journalDateList::item {{ color: #655D70; }}
QListWidget#journalDateList::item:selected {{ background: #D8CDEE; color: #35264F; }}
QTextBrowser#personaPrompt {{ border-color: #DDD7E6; }}
QListWidget, QListView, QTreeWidget, QTableWidget {{ background: #FBFAFD; border-color: #DDD7E6; color: #302A3C; }}
QListWidget#charList {{ background: transparent; border: none; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ background: #FFFFFF; color: #302A3C; border-color: #D4CCDF; selection-background-color: #D8CDEE; selection-color: #302A3C; }}
QComboBox QAbstractItemView {{ background: #FBFAFD; color: #302A3C; border-color: #D4CCDF; selection-background-color: #D8CDEE; selection-color: #302A3C; }}
QPushButton {{ background: #EAE6F0; color: #302A3C; border-color: #D4CCDF; }}
QPushButton:hover {{ background: #DED7E9; }}
QPushButton#primary {{ background: #8263B4; color: #FFFFFF; }}
QPushButton#ghost {{ color: #655D70; }}
QLabel#muted, QLabel#mutedSmall, QLabel#stateLabel, QLabel#charListDesc,
QLabel#timelineTime, QLabel#bubbleMeta {{ color: #756D80; }}
QScrollBar::handle:vertical {{ background: #B8A9CB; }}
QScrollBar::handle:vertical:hover {{ background: #8263B4; }}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{ background: #EAE6F0; border-left-color: #D4CCDF; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ border-left-color: #756D80; border-top-color: #756D80; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ border-right-color: #756D80; border-bottom-color: #756D80; }}
"""
    return qss
