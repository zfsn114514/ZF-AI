"""主窗口：左侧导航 + 页面栈。

导航项（V0.2 共 7 项，全部可点、无灰色占位）
------------------------------------------------
* 💬 对话 —— 聊天主界面
* 🧠 记忆 —— 角色记住的关于你的事
* 🕸 关系 —— 角色之间的关系状态
* 📔 日记 —— 角色用第一人称记录的日子
* ⏱ 时间线 —— 虚拟生活时间线
* 🧪 人格调试器 —— 结构化人格与 System Prompt 预览
* ⚙ 设置 —— Provider、语音与通用设置

新增一个页面的完整步骤：``XxxPage`` 类 + ``XxxViewModel`` + ``Services`` 槽位
（缺位时由 Mock 兜底），在页面栈里占一个索引，导航按钮改成可点即完成，
不需要改动其他页面。
"""
from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QEasingCurve, QObject, Qt, QPropertyAnimation, Signal
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
    QGraphicsOpacityEffect,
)

import nexus_ai
from nexus_ai.core.icons import app_icon
from nexus_ai.core.winproc import enable_dark_title_bar
from nexus_ai.services.webchat import WebChatServer
from nexus_ai.ui.dialogs.navigation_palette import NavigationPalette
from nexus_ai.ui.pages.chat_page import ChatPage
from nexus_ai.ui.pages.journal_page import JournalPage
from nexus_ai.ui.pages.memory_page import MemoryPage
from nexus_ai.ui.pages.persona_debugger_page import PersonaDebuggerPage
from nexus_ai.ui.pages.relationship_page import RelationshipPage
from nexus_ai.ui.pages.settings_page import SettingsPage
from nexus_ai.ui.pages.timeline_page import TimelinePage
from nexus_ai.ui.pages.voice_page import VoicePage
from nexus_ai.ui.viewmodels.realtime_vm import RealtimeVoiceViewModel
from nexus_ai.ui.viewmodels.interfaces import Services
from nexus_ai.ui.viewmodels.chat_vm import ChatViewModel
from nexus_ai.ui.viewmodels.character_vm import CharacterViewModel
from nexus_ai.ui.viewmodels.journal_vm import JournalViewModel
from nexus_ai.ui.viewmodels.memory_vm import MemoryViewModel
from nexus_ai.ui.viewmodels.persona_debugger_vm import PersonaDebuggerViewModel
from nexus_ai.ui.viewmodels.provider_vm import ProviderViewModel
from nexus_ai.ui.viewmodels.relationship_vm import RelationshipViewModel
from nexus_ai.ui.viewmodels.settings_vm import SettingsViewModel
from nexus_ai.ui.viewmodels.timeline_vm import TimelineViewModel
from nexus_ai.services.voice.realtime import RealtimeState
from nexus_ai.services.proactive import ProactiveService
from nexus_ai.ui.widgets.sidebar_nav import SidebarNav
from nexus_ai.ui.widgets.line_icons import line_icon

logger = logging.getLogger(__name__)

APP_VERSION = f"v{nexus_ai.__version__}"
APP_NAME = "ZF AI"


#: 尚未实现的扩展模块（保留禁用占位按钮，布局空间已预留）
FUTURE_MODULES: list[tuple[str, str]] = []


class _ProactiveBridge(QObject):
    """把主动消息服务工作线程的结果桥接回 Qt 主线程。"""

    message_received = Signal(str, object)


class _WebActivityBridge(QObject):
    """把网页聊天的完成回调桥接回 Qt 主线程（HTTP 线程不能碰控件）。"""

    activity = Signal(str)


class MainWindow(QMainWindow):
    PAGE_CHAT = 0
    PAGE_MEMORY = 1
    PAGE_RELATIONSHIP = 2
    PAGE_JOURNAL = 3
    PAGE_TIMELINE = 4
    PAGE_PERSONA = 5
    PAGE_SETTINGS = 6
    PAGE_VOICE = 7
    _PALETTE_LABEL = "快速导航    Ctrl+K"

    def __init__(self, services: Services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mock_warning: str = ""
        self.setWindowTitle(APP_NAME)
        self.resize(1440, 900)
        self.setMinimumSize(1100, 700)
        # 正式图标（不再显示 Python/Qt 的默认图标）+ 原生深色标题栏
        self.setWindowIcon(app_icon())
        enable_dark_title_bar(self)

        # ---- ViewModel 组装（未注入的业务槽位已在 Services 兜底为 Mock）----
        self.character_vm = CharacterViewModel(services.characters, self)
        self.chat_vm = ChatViewModel(services.chat, self)
        self.memory_vm = MemoryViewModel(services.memory, services.characters, self)
        self.provider_vm = ProviderViewModel(services.providers, self)
        self.settings_vm = SettingsViewModel(services.settings, self)
        self.settings_vm.value_changed.connect(self._on_setting_value_changed)

        # 网页聊天：独立线程的 HTTP 服务，与桌面端共用角色与聊天历史
        self.web_server = WebChatServer(services)
        self._web_activity = _WebActivityBridge(self)
        self._web_activity.activity.connect(self._on_web_activity)
        self.web_server.on_message = self._web_activity.activity.emit
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.web_server.stop)

        self.relationship_vm = RelationshipViewModel(
            services.relationship, services.characters, self
        )
        self.journal_vm = JournalViewModel(
            services.journal, services.characters, self
        )
        self.timeline_vm = TimelineViewModel(
            services.simulation, services.characters, services.settings, self
        )
        self.persona_debugger_vm = PersonaDebuggerViewModel(
            services.characters,
            services.persona,
            services.memory,
            services.relationship,
            services.simulation,
            self,
        )
        # 状态栏要尽早接上状态推送：后台探活可能在窗口搭好之前就返回了
        # "已连接"，晚接的订阅者会永远错过那一次变化（状态栏卡在
        # "disconnected"，而聊天页的徽标却显示已连接）。
        self.provider_vm.status_changed.connect(self._on_status_changed)

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setCentralWidget(central)

        # ---- 左侧导航（重置版：折叠动画 + 条目动效）----
        nav = SidebarNav()
        self._navigation = nav
        nav.toggle_requested.connect(self._toggle_navigation)
        nav.set_version(f"ZF AI {APP_VERSION}")
        self._nav_layout = nav.layout()
        self._nav_logo = nav._brand_text
        self._collapse_nav = nav.collapse_button
        self._palette_button = nav.palette_button

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)

        self._chat_nav = self._make_nav_button("对话", self.PAGE_CHAT, "chat")
        self._memory_nav = self._make_nav_button("记忆", self.PAGE_MEMORY, "memory")
        self._relationship_nav = self._make_nav_button("关系", self.PAGE_RELATIONSHIP, "relationship")
        self._journal_nav = self._make_nav_button("日记", self.PAGE_JOURNAL, "journal")
        self._timeline_nav = self._make_nav_button("时间线", self.PAGE_TIMELINE, "timeline")
        self._persona_nav = self._make_nav_button("人格工作室", self.PAGE_PERSONA, "persona")
        self._voice_nav = self._make_nav_button("实时语音", self.PAGE_VOICE, "voice")
        self._settings_nav = self._make_nav_button("设置", self.PAGE_SETTINGS, "settings")
        self._chat_nav.setChecked(True)
        for _btn in (
            self._chat_nav,
            self._memory_nav,
            self._relationship_nav,
            self._journal_nav,
            self._timeline_nav,
            self._persona_nav,
            self._voice_nav,
            self._settings_nav,
        ):
            self._nav_group.addButton(_btn, _btn.page_index())

        for label, tooltip in FUTURE_MODULES:
            nav.add_future_item(label, tooltip)

        root.addWidget(nav)

        # ---- 页面栈 ----
        self.stack = QStackedWidget()
        self.stack.setObjectName("pageStack")
        self._page_fade = QGraphicsOpacityEffect(self.stack)
        self.stack.setGraphicsEffect(self._page_fade)
        self._page_fade.setOpacity(1.0)
        self._page_animation = QPropertyAnimation(self._page_fade, b"opacity", self)
        self._page_animation.setDuration(110)
        self._page_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pending_page: int | None = None
        self._page_animation.finished.connect(self._finish_page_transition)
        self.chat_page = ChatPage(
            chat_vm=self.chat_vm,
            character_vm=self.character_vm,
            provider_vm=self.provider_vm,
            voice_service=services.voice,
            model_router=getattr(services, "router", None),
        )
        self.memory_page = MemoryPage(self.memory_vm)
        self.relationship_page = RelationshipPage(self.relationship_vm)
        self.journal_page = JournalPage(self.journal_vm)
        self.timeline_page = TimelinePage(self.timeline_vm)
        self.persona_page = PersonaDebuggerPage(self.persona_debugger_vm)
        self.settings_page = SettingsPage(
            self.settings_vm,
            voice_service=services.voice,
            character_service=getattr(services, "characters", None),
            web_server=self.web_server,
            provider_vm=self.provider_vm,
            model_router=getattr(services, "router", None),
        )
        self.voice_page = VoicePage()
        self.stack.addWidget(self.chat_page)            # PAGE_CHAT
        self.stack.addWidget(self.memory_page)          # PAGE_MEMORY
        self.stack.addWidget(self.relationship_page)    # PAGE_RELATIONSHIP
        self.stack.addWidget(self.journal_page)         # PAGE_JOURNAL
        self.stack.addWidget(self.timeline_page)        # PAGE_TIMELINE
        self.stack.addWidget(self.persona_page)         # PAGE_PERSONA
        self.stack.addWidget(self.settings_page)        # PAGE_SETTINGS
        self.stack.addWidget(self.voice_page)           # PAGE_VOICE
        root.addWidget(self.stack, 1)

        # ---- 角色"活起来"：分段回复开关 + 主动消息服务 ----
        self._apply_reply_segmentation_setting()
        self._proactive_service = self._setup_proactive(services)

        self._install_shortcuts()

        # 记忆变更后无需跨页刷新（聊天页在下一轮对话时自然读到新记忆），
        # 但保留信号以便未来接入状态提示。
        self.memory_page.memory_changed.connect(self._on_memory_changed)

        # **人物创建 / 删除后，其余模块必须立刻知道**。
        # 此前只有聊天页订阅了 ``characters_loaded``，记忆 / 关系 / 日记 /
        # 时间线 / 人格调试器 五个模块各存一份自己的列表快照，
        # 于是新建的人物在这五处永远看不到（要重启软件才对）。
        # 这里把"人物集合变了"广播给它们，各自重新加载。
        self.character_vm.character_saved.connect(self._on_characters_changed)
        self.character_vm.character_deleted.connect(self._on_characters_changed)

        # 自动朗读：回复落地后按设置朗读（装配层负责，界面不掺业务判断）
        self._voice_service = services.voice
        self.chat_vm.stream_finished.connect(self._on_reply_finished)
        self.chat_vm.history_loading.connect(self._on_character_history_loading)
        self.chat_vm.history_loaded.connect(self._on_character_history_loaded)

        # 实时语音对话：独立页面，与普通窗口的自动朗读**各用各的播放策略**
        self.realtime_vm = RealtimeVoiceViewModel(services.voice, services.chat, self)
        self.realtime_vm.state_changed.connect(self._on_realtime_state)
        self.realtime_vm.partial_changed.connect(self._on_realtime_partial)
        self.realtime_vm.user_text.connect(self._on_realtime_user_text)
        self.realtime_vm.reply_text.connect(self._on_realtime_reply_text)
        self.realtime_vm.reply_done.connect(self._on_realtime_reply_done)
        self.realtime_vm.failed.connect(self._on_realtime_error)
        # 麦克风电平 → 语音球（真实 RMS，不是拿识别文本长度猜的）
        self.realtime_vm.level_changed.connect(self.voice_page.set_level)
        self.voice_page.set_state(RealtimeState.IDLE)
        self.voice_page._on_toggle_requested = self._on_realtime_toggle
        self.voice_page._on_stop_speech_requested = self.realtime_vm.stop_speaking
        self.voice_page.exit_requested.connect(self._on_exit_voice_mode)

        self.statusBar().showMessage(
            f"就绪 · PySide6 + qasync · 模型状态：{self.provider_vm.status.state}"
        )
        self._warn_if_mock_slots(services)
        self._log_voice_capability(services.voice)

    # ------------------------------------------------------------------
    def start_web_server(self) -> bool:
        """真正开端口。放在 ``main.py`` 显示窗口后调用，UI 测试不占端口。"""
        started = False
        try:
            started = self.web_server.start()
        except Exception:  # noqa: BLE001 - 网页服务失败不能拖垮主界面
            logger.exception("网页聊天启动异常")
        try:
            self.settings_page.refresh_web_status()
        except Exception:  # noqa: BLE001
            pass
        return started

    def _on_web_activity(self, character_id: str) -> None:
        """网页端聊完之后，桌面端正开着同一角色就顺手刷新。"""
        current = self.chat_vm.current_character
        if current is None or current.id != character_id:
            return
        if self.chat_vm.is_generating:
            return
        try:
            self.chat_vm.reload_confirmed_history()
            self.statusBar().showMessage("网页端有新消息", 3000)
        except Exception:  # noqa: BLE001 - 刷新失败不影响网页端
            logger.debug("网页消息刷新桌面失败", exc_info=True)

    # ------------------------------------------------------------------
    def _log_voice_capability(self, voice) -> None:
        """启动时把**语音能力**写进日志（后台线程，不阻塞主界面）。

        语音不可用时，界面上的表现常常只是"麦克风没反应"，
        用户无从判断是缺依赖、没设备还是模型没装——日志里必须留痕。
        """
        if voice is None:
            logger.warning("语音能力：未装配语音服务")
            return

        def _work() -> None:
            try:
                asr_ok, asr_reason = voice.availability()
                tts_ok, tts_reason = voice.tts_available()
            except Exception as exc:  # noqa: BLE001 - 探测失败不应影响启动
                logger.warning("语音能力探测失败：%s", exc)
                return
            engine = ""
            try:
                engine = str(getattr(voice, "tts_backend_name", "") or "")
            except Exception:  # noqa: BLE001 - 只是日志点缀，失败不影响启动
                engine = ""
            logger.info(
                "语音能力：识别=%s｜朗读=%s%s",
                "可用" if asr_ok else f"不可用（{asr_reason}）",
                "可用" if tts_ok else f"不可用（{tts_reason}）",
                f"（引擎={engine}）" if engine else "",
            )

        threading.Thread(target=_work, daemon=True, name="nexus-voice-cap").start()

    # ------------------------------------------------------------------
    def _on_characters_changed(self, *_args) -> None:
        """人物集合变化 → 通知所有按人物分模块的 ViewModel 重新加载。

        统一数据源是 ``CharacterService.list_characters()``（内存缓存 + SQLite），
        各模块只持有自己的一份列表副本，所以这里只需让它们重新取一次。
        """
        for vm in (
            self.memory_vm,
            self.relationship_vm,
            self.journal_vm,
            self.timeline_vm,
            self.persona_debugger_vm,
        ):
            loader = getattr(vm, "load_characters", None)
            if not callable(loader):
                continue
            try:
                loader()
            except Exception as exc:  # noqa: BLE001 - 单个模块失败不影响其他
                logger.warning("刷新 %s 的人物列表失败：%s", type(vm).__name__, exc)

    # ------------------------------------------------------------------
    def _apply_reply_segmentation_setting(self) -> None:
        """把「分段回复」设置同步给聊天 ViewModel（失败不影响使用）。"""
        try:
            enabled = bool(self.settings_vm.get("chat.segment_reply", True))
        except Exception:  # noqa: BLE001
            enabled = True
        try:
            self.chat_vm.set_segmentation(enabled)
        except Exception:  # noqa: BLE001
            logger.warning("应用分段回复设置失败", exc_info=True)

    def _setup_proactive(self, services: Services):
        """创建主动消息服务并接线；后端不支持（Mock）时返回 None。"""
        chat = getattr(services, "chat", None)
        if chat is None or not callable(getattr(chat, "generate_unsolicited", None)):
            return None
        characters = getattr(services, "characters", None)
        if characters is None:
            return None
        bridge = _ProactiveBridge(self)
        bridge.message_received.connect(self.chat_page.apply_proactive_message)
        try:
            service = ProactiveService(
                chat,
                characters,
                services.settings,
                on_message=bridge.message_received.emit,
            )
        except Exception:  # noqa: BLE001
            logger.warning("主动消息服务创建失败", exc_info=True)
            return None
        # 用户发话 → 重置该角色的"追问链"
        try:
            self.chat_page.user_message_sent.connect(service.notify_user_message)
        except Exception:  # noqa: BLE001
            logger.warning("主动消息：用户发言信号接线失败", exc_info=True)
        try:
            if bool(self.settings_vm.get("proactive.enabled", False)):
                service.start()
        except Exception:  # noqa: BLE001
            logger.warning("主动消息服务启动失败", exc_info=True)
        return service

    def _on_setting_value_changed(self, key: str, value) -> None:
        if key == "journal.interval_minutes":
            setter = getattr(self.chat_vm._service, "set_journal_interval_minutes", None)
            if callable(setter):
                try:
                    setter(int(value))
                except (TypeError, ValueError):
                    logger.warning("忽略无效的日记汇总间隔：%r", value)
            return
        if key == "chat.segment_reply":
            self._apply_reply_segmentation_setting()
            return
        if key == "proactive.enabled":
            service = getattr(self, "_proactive_service", None)
            if service is not None:
                try:
                    if bool(value):
                        service.start()
                    else:
                        service.stop()
                except Exception:  # noqa: BLE001
                    logger.warning("切换主动消息开关失败", exc_info=True)

    # ------------------------------------------------------------------
    def _on_reply_finished(self, message_id: str) -> None:
        """回复完成后按「自动朗读」设置朗读一遍。"""
        voice = getattr(self, "_voice_service", None)
        if voice is None:
            return
        try:
            if not bool(self.settings_vm.get("voice.auto_tts", True)):
                return
        except Exception:  # noqa: BLE001 - 设置读取失败不该打断对话
            return
        message = next(
            (m for m in self.chat_vm.messages if getattr(m, "id", "") == message_id),
            None,
        )
        if message is None or message.role != "assistant":
            return
        text = (message.content or "").strip()
        if not text:
            return
        ok, reason = voice.tts_available()
        if not ok:
            self._set_status_message(f"自动朗读不可用：{reason}")
            return
        speak_id = voice.speak(
            text,
            **self._tts_options(),
            on_done=lambda: self._set_status_message("朗读完成"),
            on_error=lambda err: self._set_status_message(f"朗读失败：{err}"),
        )
        if speak_id:
            # 给用户一个"正在说话"的反馈——否则界面毫无动静，
            # 用户会以为根本没朗读
            self._set_status_message("🔊 正在朗读…")

    def _set_status_message(self, message: str) -> None:
        """写状态栏（窗口可能已经销毁——退出时朗读回调还在飞回来）。"""
        try:
            self.statusBar().showMessage(message)
        except RuntimeError:
            # 窗口已销毁：退出阶段的朗读回调，忽略即可
            pass

    # ------------------------------------------------------------------
    def _tts_options(self) -> dict:
        """朗读参数：**人物自己的设置优先**，没有就用全局默认。

        每个角色可以有自己的音色 / 语速 / 音量（角色编辑对话框里设置），
        没设置的那些项回落到「设置 → 语音交互」里的全局值。
        """
        def _global(key: str, default):
            try:
                value = self.settings_vm.get(key, default)
            except Exception:  # noqa: BLE001 - 设置读取失败不该打断朗读
                value = default
            return default if value is None else value

        character = getattr(self.chat_vm, "current_character", None)
        voice = str(getattr(character, "voice_name", "") or "") or str(
            _global("voice.tts_voice", "")
        )
        rate = getattr(character, "voice_rate", None)
        volume = getattr(character, "voice_volume", None)
        if rate is None:
            rate = _global("voice.tts_rate", 0)
        if volume is None:
            volume = _global("voice.tts_volume", 80)
        return {
            "voice": voice,
            "rate": int(rate or 0),
            "volume": int(volume if volume is not None else 80),
        }

    # ------------------------------------------------------------------
    # 实时语音对话（独立页面；与普通聊天的自动朗读互不影响）
    # ------------------------------------------------------------------
    def _on_realtime_toggle(self) -> None:
        """开始 / 结束实时语音对话。"""
        if self.realtime_vm.is_running:
            self.realtime_vm.stop()
            self.voice_page.set_running(False)
            return
        character = getattr(self.chat_vm, "current_character", None)
        if character is None:
            self.voice_page.append_error("请先在左侧选择一个角色")
            return
        if self.chat_vm.is_generating:
            self.voice_page.append_error("请等待当前文字回复结束，再开始语音对话")
            return
        self.realtime_vm.set_character(character.id, character.name)
        self.voice_page.set_character(character.id, character.name)
        self.realtime_vm.set_tts_options(self._tts_options())
        self.voice_page.clear_transcript()
        started = self.realtime_vm.start()
        self.voice_page.set_running(started)

    def _on_exit_voice_mode(self) -> None:
        """退出语音模式：结束会话并回到普通聊天（聊天仍然可用）。"""
        self.switch_page(self.PAGE_CHAT)

    def _on_realtime_state(self, state: str) -> None:
        self.voice_page.set_state(state)
        if state in (RealtimeState.IDLE, RealtimeState.ERROR):
            self.voice_page.set_running(False)

    def _on_realtime_partial(self, text: str) -> None:
        """识别中的中间结果。

        注意：**不要**再用"识别文本长度"去近似麦克风电平——那是旧实现
        的凑合办法（用户还没开口时电平恒为 0，一开口又直接跳满）。
        真实电平现在由采集帧的 RMS 直接驱动（见 ``realtime_vm.level_changed``）。
        """
        self.voice_page.append_partial_text(text)

    def _on_realtime_user_text(self, text: str) -> None:
        self.voice_page.append_user_text(text)
        # 最终结果已入对话记录，收起实时字幕
        self.voice_page.clear_partial_text()

    def _on_realtime_reply_text(self, text: str) -> None:
        self.voice_page.append_reply_text(text)

    def _on_realtime_reply_done(self, text: str) -> None:
        self.voice_page.set_level(0.0)

    def _on_realtime_error(self, message: str) -> None:
        self.voice_page.append_error(message)

    # ------------------------------------------------------------------
    def _warn_if_mock_slots(self, services: Services) -> None:
        """真实服务降级成 Mock 时**必须让用户看见**（质量报告 R-07）。

        此前打包漏掉了 httpx 与整个 services 包，产物启动后所有槽位
        静默降级为 Mock：状态栏显示"已连接"，回复却是假数据，
        用户自己的模型怎么都接不上，却没有任何提示。

        这里把 Mock 槽位点名写进状态栏（红色），一眼就能看出问题在哪。
        """
        labels = {
            "characters": "角色", "chat": "聊天", "providers": "模型服务",
            "settings": "设置", "voice": "语音", "memory": "记忆",
            "relationship": "关系", "journal": "日记", "simulation": "时间线",
            "persona": "人格工具",
        }
        mocked = [
            label for slot, label in labels.items()
            if type(getattr(services, slot, None)).__module__.endswith("viewmodels.mocks")
        ]
        if mocked:
            self._mock_warning = "⚠ 以下功能处于演示模式：" + "、".join(mocked)
            self.statusBar().showMessage(self._mock_warning)
            self.statusBar().setStyleSheet("color: #e0a83c;")

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        # 关闭窗口时结束未完成的生成，防止后台回调访问已销毁的控件
        try:
            self.chat_vm.stop_generation()
        except RuntimeError:
            pass
        try:
            self.realtime_vm.stop()
        except RuntimeError:
            pass
        try:
            self.web_server.stop()
        except Exception:  # noqa: BLE001
            pass
        service = getattr(self, "_proactive_service", None)
        if service is not None:
            try:
                service.stop()
            except Exception:  # noqa: BLE001
                pass
        super().closeEvent(event)

    # ------------------------------------------------------------------
    def _make_nav_button(self, text: str, page_index: int, icon_name: str):
        item = self._navigation.add_item(text, icon_name, page_index)
        item.clicked.connect(lambda: self.switch_page(page_index))
        return item

    def _toggle_navigation(self) -> None:
        self._navigation.set_expanded(not self._navigation.expanded)

    def switch_page(self, page_index: int) -> None:
        if not 0 <= page_index < self.stack.count():
            return
        if page_index == self.PAGE_SETTINGS:
            # 角色可能刚增删过，进设置页时重建"角色与模型"列表
            try:
                self.settings_page.refresh_role_models()
            except Exception:  # noqa: BLE001 - 刷新失败不影响页面切换
                pass
        self._nav_group.button(page_index).setChecked(True)
        if page_index == self.stack.currentIndex():
            return
        if self.stack.currentIndex() == self.PAGE_VOICE:
            self.realtime_vm.stop()
            if not self.chat_vm.is_generating:
                self.chat_vm.reload_confirmed_history()
            self.voice_page.set_running(False)
        # A page can be hidden while voice mode is active. Always restore the
        # shared stack effect before changing its current child; otherwise an
        # interrupted fade can leave the newly selected page fully transparent.
        self._page_animation.stop()
        self._page_fade.setOpacity(1.0)
        self.stack.setCurrentIndex(page_index)
        self._page_fade.setOpacity(0.0)
        self._page_animation.setStartValue(0.0)
        self._page_animation.setEndValue(1.0)
        self._page_animation.start()

    def _finish_page_transition(self) -> None:
        self._pending_page = None
        self._page_fade.setOpacity(1.0)

    def _on_character_history_loading(self) -> None:
        role = self.chat_vm.current_character
        role_id = role.id if role else ""
        if self.realtime_vm.character_id != role_id:
            self.realtime_vm.set_character(role_id)
            self.voice_page.clear_transcript()
            self.voice_page.set_character(role_id, role.name if role else "")
        if self.stack.currentWidget() is self.chat_page:
            self._page_animation.stop()
            self._page_fade.setOpacity(0.72)

    def _on_character_history_loaded(self, _messages) -> None:
        if self.stack.currentWidget() is self.chat_page:
            self._page_animation.stop()
            self._page_animation.setStartValue(self._page_fade.opacity())
            self._page_animation.setEndValue(1.0)
            self._page_animation.start()

    def _install_shortcuts(self) -> None:
        destinations = (
            (self._chat_nav, "聊天 会话 chat conversation"),
            (self._memory_nav, "回忆 记住 memory memories"),
            (self._relationship_nav, "人际 好感 relationship relationships bonds"),
            (self._journal_nav, "日志 手记 journal diary"),
            (self._timeline_nav, "经历 事件 timeline events"),
            (self._persona_nav, "人格调试器 人设 角色 persona studio debugger prompt"),
            (self._voice_nav, "通话 麦克风 realtime voice call microphone"),
            (self._settings_nav, "配置 偏好 settings preferences config provider"),
        )
        entries = []
        for number, (button, aliases) in enumerate(destinations, start=1):
            page = self._nav_group.id(button)
            entries.append((page, button.property("navText"), aliases, button.icon()))
            shortcut = QShortcut(QKeySequence(f"Ctrl+{number}"), self)
            shortcut.activated.connect(lambda p=page: self.switch_page(p))
        self._palette_entries = entries
        self._palette_obj: NavigationPalette | None = None
        self._palette_button.clicked.connect(self._open_palette)
        QShortcut(QKeySequence("Ctrl+K"), self).activated.connect(self._open_palette)

    @property
    def _palette(self) -> NavigationPalette:
        """惰性创建并返回快速导航对话框（兼容既有访问方式）。"""
        if self._palette_obj is None:
            dialog = NavigationPalette(self._palette_entries, self)
            dialog.page_requested.connect(self.switch_page)
            self._palette_obj = dialog
        return self._palette_obj

    @_palette.setter
    def _palette(self, value: NavigationPalette | None) -> None:
        self._palette_obj = value

    def _open_palette(self) -> None:
        """首次打开时才构造快速导航对话框（懒加载，避免启动期多开顶层窗口）。"""
        self._palette.present()


    def _on_status_changed(self, status) -> None:
        state_text = {
            "connected": "已连接",
            "connecting": "连接中",
            "disconnected": "未连接",
            "error": "错误",
        }.get(status.state, status.state)
        if getattr(self, "_mock_warning", ""):
            # Mock 降级提示优先——它才是用户真正需要看到的信息
            self.statusBar().showMessage(self._mock_warning)
            return
        self.statusBar().showMessage(f"模型状态：{state_text}")

    def _on_memory_changed(self) -> None:
        total = int(self.memory_vm.stats.get("total", 0))
        self.statusBar().showMessage(f"记忆已更新 · 当前共 {total} 条")
