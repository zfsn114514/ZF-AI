"""设置工作区：分组设置卡片 / 对话生成 / 语音 / 关于。

所有改动即时通过 SettingsService 保存（右下角显示自动保存反馈）。
"""
from __future__ import annotations

import re
import threading

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QApplication,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

import nexus_ai
from nexus_ai.ui.pages.backup_card import BackupCard
from nexus_ai.ui.viewmodels.settings_vm import SettingsViewModel
from nexus_ai.ui.widgets.switch import AnimatedSwitch
from nexus_ai.ui.theme import build_qss

#: 免打扰时段格式（与 settings/schema.py 的 QUIET_HOURS_PATTERN 一致）
QUIET_RE = re.compile(r"^\d{2}:\d{2}-\d{2}:\d{2}$")


class SettingsPage(QWidget):
    def __init__(
        self,
        settings_vm: SettingsViewModel,
        parent: QWidget | None = None,
        voice_service=None,
        character_service=None,
        web_server=None,
        provider_vm=None,
        model_router=None,
    ) -> None:
        super().__init__(parent)
        self._vm = settings_vm
        self._voice_service = voice_service
        self._character_service = character_service
        self._web_server = web_server
        self._provider_vm = provider_vm
        self._model_router = model_router
        self._loading = True

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(44, 32, 44, 36)
        layout.setSpacing(14)
        content.setMaximumWidth(1080)

        title = QLabel("设置")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        subtitle = QLabel("把 ZF 调整成适合你的交流空间")
        subtitle.setObjectName("muted")
        layout.addWidget(subtitle)
        layout.addSpacing(10)

        # ---- 外观 ----
        appearance = QGroupBox("外观")
        form1 = QFormLayout(appearance)
        self._theme_combo = QComboBox()
        self._theme_combo.addItem("暗色极光", "dark")
        self._theme_combo.addItem("浅色极光", "light")
        saved_theme = str(settings_vm.get("ui.theme", "dark") or "dark")
        theme_index = self._theme_combo.findData(saved_theme)
        self._theme_combo.setCurrentIndex(theme_index if theme_index >= 0 else 0)
        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_qss(str(self._theme_combo.currentData() or "dark")))
        form1.addRow(QLabel("主题"), self._theme_combo)
        note = QLabel("主题会立即应用，并自动保存到下次启动。")
        note.setObjectName("mutedSmall")
        form1.addRow(note)
        layout.addWidget(appearance)
        layout.addWidget(BackupCard())

        # ---- 对话生成 ----
        chat = QGroupBox("对话生成")
        form2 = QFormLayout(chat)
        temp_row = QHBoxLayout()
        self._temp_slider = QSlider(Qt.Orientation.Horizontal)
        self._temp_slider.setRange(0, 20)  # 0.0 - 2.0，步长 0.1
        self._temp_slider.setValue(int(float(settings_vm.get("chat.temperature", 0.7)) * 10))
        self._temp_value = QLabel(f"{self._temp_slider.value() / 10:.1f}")
        self._temp_value.setObjectName("muted")
        self._temp_slider.valueChanged.connect(
            lambda v: self._temp_value.setText(f"{v / 10:.1f}")
        )
        temp_row.addWidget(self._temp_slider, 1)
        temp_row.addWidget(self._temp_value)
        form2.addRow(QLabel("温度（创造性）"), temp_row)

        self._max_tokens = QSpinBox()
        self._max_tokens.setRange(64, 32768)
        self._max_tokens.setSingleStep(256)
        self._max_tokens.setValue(int(settings_vm.get("chat.max_tokens", 2048)))
        form2.addRow(QLabel("单次回复上限（tokens）"), self._max_tokens)

        self._streaming = AnimatedSwitch("启用流式输出（打字机效果）")
        self._streaming.setChecked(bool(settings_vm.get("chat.streaming", True)))
        form2.addRow(self._streaming)

        self._first_byte_timeout = QSpinBox()
        self._first_byte_timeout.setRange(10, 600)
        self._first_byte_timeout.setSingleStep(10)
        self._first_byte_timeout.setSuffix(" 秒")
        self._first_byte_timeout.setValue(
            int(settings_vm.get("chat.first_byte_timeout", 120))
        )
        form2.addRow(QLabel("首字节超时"), self._first_byte_timeout)
        timeout_note = QLabel(
            "本地模型服务首次请求需要把权重加载进显存，可能要几十秒；"
            "超时太短会被误判成“服务挂了”。"
        )
        timeout_note.setObjectName("mutedSmall")
        timeout_note.setWordWrap(True)
        form2.addRow(timeout_note)

        # ---- 联网搜索 / 深度思考 ----
        self._web_search = AnimatedSwitch("启用联网搜索")
        self._web_search.setChecked(bool(settings_vm.get("chat.web_search", False)))
        self._web_search.toggled.connect(self._persist_web_search)
        form2.addRow(self._web_search)
        search_note = QLabel(
            "允许模型先搜索互联网、再打开网页正文来回答（需要模型支持工具调用；"
            "直接贴网址时也会自动读取页面）。"
            "搜索走 Bing 网页版，无需 API Key；每次最多读 3 个网页。"
        )
        search_note.setObjectName("mutedSmall")
        search_note.setWordWrap(True)
        form2.addRow(search_note)

        self._web_auto_fetch = AnimatedSwitch("搜索后自动打开第一条网页")
        self._web_auto_fetch.setChecked(
            bool(settings_vm.get("chat.web_auto_fetch", True))
        )
        self._web_auto_fetch.toggled.connect(self._persist_web_auto_fetch)
        self._web_auto_fetch.setEnabled(self._web_search.isChecked())
        self._web_search.toggled.connect(self._web_auto_fetch.setEnabled)
        form2.addRow(self._web_auto_fetch)
        auto_note = QLabel(
            "小模型常常搜完不读，打开这个开关可以保证回答里至少有一页真实正文。"
        )
        auto_note.setObjectName("mutedSmall")
        auto_note.setWordWrap(True)
        form2.addRow(auto_note)

        self._deep_thinking = AnimatedSwitch("启用深度思考")
        self._deep_thinking.setChecked(bool(settings_vm.get("chat.deep_thinking", False)))
        self._deep_thinking.toggled.connect(self._persist_deep_thinking)
        form2.addRow(self._deep_thinking)
        thinking_note = QLabel(
            "让模型先推理再作答，推理过程会单独显示在气泡里"
            "（需要模型支持思考模式，如 DeepSeek-R1 / Qwen3）。"
        )
        thinking_note.setObjectName("mutedSmall")
        thinking_note.setWordWrap(True)
        form2.addRow(thinking_note)

        self._thinking_effort = QComboBox()
        self._thinking_effort.addItems(["low", "medium", "high"])
        current_effort = str(settings_vm.get("chat.thinking_effort", "medium") or "medium")
        if current_effort not in ("low", "medium", "high"):
            current_effort = "medium"
        self._thinking_effort.setCurrentText(current_effort)
        self._thinking_effort.currentTextChanged.connect(self._persist_thinking_effort)
        form2.addRow(QLabel("思考强度"), self._thinking_effort)

        layout.addWidget(chat)

        # ---- 角色与模型 ----
        role_model = QGroupBox("角色与模型")
        role_model.setObjectName("roleModelGroup")
        role_layout = QVBoxLayout(role_model)
        role_note = QLabel(
            "每个角色可以单独指定用哪个模型：轻量角色绑本地小模型响应更快，"
            "重要角色绑云端大模型质量更高。选「跟随默认」就用 Provider 的默认配置。"
        )
        role_note.setObjectName("mutedSmall")
        role_note.setWordWrap(True)
        role_layout.addWidget(role_note)

        self._role_model_box = QVBoxLayout()
        self._role_model_box.setSpacing(8)
        role_layout.addLayout(self._role_model_box)
        self._role_model_empty = QLabel("还没有角色；创建角色后可以在这里给它指定模型。")
        self._role_model_empty.setObjectName("mutedSmall")
        self._role_model_empty.setWordWrap(True)
        role_layout.addWidget(self._role_model_empty)
        layout.addWidget(role_model)

        # ---- 上下文压缩 ----
        compact = QGroupBox("上下文压缩")
        form_compact = QFormLayout(compact)
        self._context_compress = AnimatedSwitch("自动压缩较早的对话（长聊不丢关键信息）")
        self._context_compress.setChecked(bool(settings_vm.get("chat.context_compress", True)))
        self._context_compress.toggled.connect(self._persist_context_compress)
        form_compact.addRow(self._context_compress)

        compact_threshold_row = QHBoxLayout()
        self._context_threshold = QSpinBox()
        self._context_threshold.setRange(3000, 60000)
        self._context_threshold.setSingleStep(1000)
        self._context_threshold.setSuffix(" 字符")
        self._context_threshold.setValue(
            max(3000, min(60000, int(settings_vm.get("chat.context_compact_chars", 12000) or 12000)))
        )
        self._context_threshold.valueChanged.connect(self._persist_context_threshold)
        compact_threshold_row.addWidget(QLabel("未压缩对话超过"))
        compact_threshold_row.addWidget(self._context_threshold)
        compact_threshold_row.addStretch(1)
        form_compact.addRow(compact_threshold_row)

        compact_keep_row = QHBoxLayout()
        self._context_keep = QSpinBox()
        self._context_keep.setRange(2, 20)
        self._context_keep.setSuffix(" 轮")
        self._context_keep.setValue(
            max(2, min(20, int(settings_vm.get("chat.context_keep_rounds", 6) or 6)))
        )
        self._context_keep.valueChanged.connect(self._persist_context_keep)
        compact_keep_row.addWidget(QLabel("压缩后保留最近"))
        compact_keep_row.addWidget(self._context_keep)
        compact_keep_row.addStretch(1)
        form_compact.addRow(compact_keep_row)

        compact_len_row = QHBoxLayout()
        self._context_summary_chars = QSpinBox()
        self._context_summary_chars.setRange(400, 4000)
        self._context_summary_chars.setSingleStep(100)
        self._context_summary_chars.setSuffix(" 字符")
        self._context_summary_chars.setValue(
            max(400, min(4000, int(settings_vm.get("chat.context_summary_chars", 1200) or 1200)))
        )
        self._context_summary_chars.valueChanged.connect(self._persist_context_summary_chars)
        compact_len_row.addWidget(QLabel("摘要长度上限"))
        compact_len_row.addWidget(self._context_summary_chars)
        compact_len_row.addStretch(1)
        form_compact.addRow(compact_len_row)

        compact_note = QLabel(
            "回复结束后，较早的对话会在后台整理成摘要（保留事实、约定、情绪与未解决的话题），"
            "最近几轮仍保留原文。摘要随聊天一起存档，重启软件也不丢；点「清空聊天」会一并清除。"
        )
        compact_note.setObjectName("mutedSmall")
        compact_note.setWordWrap(True)
        form_compact.addRow(compact_note)
        self._sync_context_controls(bool(settings_vm.get("chat.context_compress", True)))
        layout.addWidget(compact)

        # ---- 角色日记 ----
        journal = QGroupBox("角色日记")
        form_journal = QFormLayout(journal)
        self._journal_interval = QSpinBox()
        self._journal_interval.setRange(5, 1440)
        self._journal_interval.setSingleStep(5)
        self._journal_interval.setSuffix(" 分钟")
        self._journal_interval.setValue(
            max(5, min(1440, int(settings_vm.get("journal.interval_minutes", 60) or 60)))
        )
        self._journal_interval.valueChanged.connect(self._persist_journal_interval)
        form_journal.addRow(QLabel("自动总结频率"), self._journal_interval)
        journal_note = QLabel("仅当这个时间段内与角色有过对话时，才生成一篇日记。")
        journal_note.setObjectName("mutedSmall")
        journal_note.setWordWrap(True)
        form_journal.addRow(journal_note)
        layout.addWidget(journal)

        # ---- 角色表现：分段回复 / 主动消息 ----
        lively = QGroupBox("角色表现")
        form_lively = QFormLayout(lively)

        self._segment_reply = AnimatedSwitch("分段回复（长回复拆成多条气泡）")
        self._segment_reply.setChecked(bool(settings_vm.get("chat.segment_reply", True)))
        self._segment_reply.toggled.connect(self._persist_segment_reply)
        form_lively.addRow(self._segment_reply)

        self._proactive_enabled = AnimatedSwitch("角色主动消息（久不联系会主动找你）")
        self._proactive_enabled.setChecked(bool(settings_vm.get("proactive.enabled", False)))
        self._proactive_enabled.toggled.connect(self._persist_proactive_enabled)
        form_lively.addRow(self._proactive_enabled)

        self._proactive_idle = QSpinBox()
        self._proactive_idle.setRange(5, 1440)
        self._proactive_idle.setSingleStep(5)
        self._proactive_idle.setSuffix(" 分钟")
        self._proactive_idle.setValue(
            max(5, min(1440, int(settings_vm.get("proactive.idle_minutes", 45) or 45)))
        )
        self._proactive_idle.valueChanged.connect(self._persist_proactive_idle)
        form_lively.addRow(QLabel("多久没聊就主动开口"), self._proactive_idle)

        self._proactive_followup = QSpinBox()
        self._proactive_followup.setRange(3, 240)
        self._proactive_followup.setSuffix(" 分钟")
        self._proactive_followup.setValue(
            max(3, min(240, int(settings_vm.get("proactive.followup_minutes", 12) or 12)))
        )
        self._proactive_followup.valueChanged.connect(self._persist_proactive_followup)
        form_lively.addRow(QLabel("你没回时的追问间隔"), self._proactive_followup)

        self._proactive_nudges = QSpinBox()
        self._proactive_nudges.setRange(0, 5)
        self._proactive_nudges.setSuffix(" 条")
        self._proactive_nudges.setValue(
            max(0, min(5, int(settings_vm.get("proactive.max_nudges", 2) or 0)))
        )
        self._proactive_nudges.valueChanged.connect(self._persist_proactive_nudges)
        form_lively.addRow(QLabel("最多连续追问"), self._proactive_nudges)

        self._proactive_daily = QSpinBox()
        self._proactive_daily.setRange(0, 20)
        self._proactive_daily.setSuffix(" 条")
        self._proactive_daily.setValue(
            max(0, min(20, int(settings_vm.get("proactive.max_per_day", 3) or 0)))
        )
        self._proactive_daily.valueChanged.connect(self._persist_proactive_daily)
        form_lively.addRow(QLabel("每日主动上限"), self._proactive_daily)

        self._proactive_quiet = QLineEdit(
            str(settings_vm.get("proactive.quiet_hours", "23:00-08:00") or "")
        )
        self._proactive_quiet.setPlaceholderText("23:00-08:00")
        self._proactive_quiet.editingFinished.connect(self._persist_proactive_quiet)
        form_lively.addRow(QLabel("免打扰时段"), self._proactive_quiet)

        lively_note = QLabel(
            "开启后：你很久没说话，角色会主动发一条；你一直不回，它会先琢磨你可能在忙/"
            "上一句不合适，再换种更轻松的方式问一句。受「每日上限」和「免打扰时段」约束，"
            "追问次数用完就安静等你。"
        )
        lively_note.setObjectName("mutedSmall")
        lively_note.setWordWrap(True)
        form_lively.addRow(lively_note)

        self._proactive_enabled.toggled.connect(self._sync_proactive_controls)
        self._sync_proactive_controls(self._proactive_enabled.isChecked())
        layout.addWidget(lively)

        # ---- 表情包 ----
        meme = QGroupBox("表情包")
        form_meme = QFormLayout(meme)
        self._meme_global = AnimatedSwitch("启用表情包（角色可以自己发图）")
        self._meme_global.setChecked(bool(settings_vm.get("meme.enabled", True)))
        self._meme_global.toggled.connect(self._persist_meme_global)
        form_meme.addRow(self._meme_global)
        meme_note = QLabel(
            "开启后，角色会按对话语境在回复里挑一张表情包发给你；"
            "关掉某个角色，它就只发文字。你在输入栏点「表情」也可以自己发。"
        )
        meme_note.setObjectName("mutedSmall")
        meme_note.setWordWrap(True)
        form_meme.addRow(meme_note)

        self._meme_character_switches: dict[str, AnimatedSwitch] = {}
        characters = []
        if character_service is not None:
            try:
                characters = list(character_service.list_characters())
            except Exception:  # noqa: BLE001 - 角色读取失败只影响这一块
                characters = []
        if characters:
            for character in characters:
                row = QHBoxLayout()
                name_label = QLabel(getattr(character, "name", "") or "未命名角色")
                name_label.setObjectName("muted")
                switch = AnimatedSwitch("允许")
                switch.setChecked(
                    bool(settings_vm.get(f"meme.enabled.{character.id}", True))
                )
                switch.toggled.connect(
                    lambda checked, cid=character.id: self._persist_meme_character(cid, checked)
                )
                row.addWidget(name_label, 1)
                row.addWidget(switch)
                form_meme.addRow(row)
                self._meme_character_switches[character.id] = switch
        else:
            empty_note = QLabel("还没有角色；创建角色后可以在这里逐个开关。")
            empty_note.setObjectName("mutedSmall")
            empty_note.setWordWrap(True)
            form_meme.addRow(empty_note)
        self._sync_meme_controls(bool(settings_vm.get("meme.enabled", True)))
        layout.addWidget(meme)

        # ---- 网页聊天（把角色映射到一个网页）----
        web = QGroupBox("网页聊天（映射网页）")
        form_web = QFormLayout(web)
        self._web_enabled = AnimatedSwitch("开启网页聊天（浏览器里也能和角色聊天）")
        self._web_enabled.setChecked(bool(settings_vm.get("web.enabled", True)))
        self._web_enabled.toggled.connect(self._persist_web_enabled)
        form_web.addRow(self._web_enabled)
        web_note = QLabel(
            "软件启动时会顺带开一个本地网页，人格、历史、模型都和桌面端共用；"
            "网页里还能切换角色、发表情包。关掉总开关就释放端口。\n"
            "手机装上 ZF AI 安卓版后，填下面的局域网地址就能接着同一份对话聊。"
        )
        web_note.setObjectName("mutedSmall")
        web_note.setWordWrap(True)
        form_web.addRow(web_note)

        port_row = QHBoxLayout()
        self._web_port = QSpinBox()
        self._web_port.setRange(1024, 65535)
        self._web_port.setValue(int(settings_vm.get("web.port", 8777) or 8777))
        self._web_port.editingFinished.connect(self._persist_web_port)
        self._web_lan = AnimatedSwitch("允许同一 WiFi 下的手机 / 平板访问")
        self._web_lan.setChecked(bool(settings_vm.get("web.lan", False)))
        self._web_lan.toggled.connect(self._persist_web_lan)
        port_row.addWidget(QLabel("端口"))
        port_row.addWidget(self._web_port)
        port_row.addSpacing(16)
        port_row.addWidget(self._web_lan, 1)
        form_web.addRow(port_row)

        self._web_token = QLineEdit(str(settings_vm.get("web.token", "") or ""))
        self._web_token.setPlaceholderText("留空则不需要口令；填写后打开网页要带 ?token=…")
        self._web_token.editingFinished.connect(self._persist_web_token)
        form_web.addRow(QLabel("访问口令（可选）"), self._web_token)

        self._web_status = QLabel("")
        self._web_status.setObjectName("mutedSmall")
        self._web_status.setWordWrap(True)
        self._web_status.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        form_web.addRow(self._web_status)

        web_buttons = QHBoxLayout()
        self._web_open_btn = QPushButton("打开网页")
        self._web_open_btn.setObjectName("primary")
        self._web_open_btn.clicked.connect(self._open_web_page)
        self._web_copy_btn = QPushButton("复制地址")
        self._web_copy_btn.clicked.connect(self._copy_web_url)
        self._web_phone_btn = QPushButton("手机连接")
        self._web_phone_btn.setToolTip("复制手机能用的局域网地址，填进 ZF AI 安卓版")
        self._web_phone_btn.clicked.connect(self._copy_phone_url)
        self._web_restart_btn = QPushButton("重启服务")
        self._web_restart_btn.clicked.connect(self._restart_web_server)
        web_buttons.addWidget(self._web_open_btn)
        web_buttons.addWidget(self._web_copy_btn)
        web_buttons.addWidget(self._web_phone_btn)
        web_buttons.addWidget(self._web_restart_btn)
        web_buttons.addStretch(1)
        form_web.addRow(web_buttons)
        self._sync_web_controls(bool(settings_vm.get("web.enabled", True)))
        layout.addWidget(web)

        # ---- 语音 ----
        voice = QGroupBox("语音交互")
        form3 = QFormLayout(voice)
        self._voice_enabled = AnimatedSwitch("启用语音输入")
        self._voice_enabled.setChecked(bool(settings_vm.get("voice.enabled", True)))
        form3.addRow(self._voice_enabled)
        self._auto_tts = AnimatedSwitch("自动朗读回复（TTS）")
        self._auto_tts.setChecked(bool(settings_vm.get("voice.auto_tts", True)))
        self._auto_tts.toggled.connect(self._persist_auto_tts)
        form3.addRow(self._auto_tts)
        self._tts_note = QLabel("")
        self._tts_note.setObjectName("mutedSmall")
        self._tts_note.setWordWrap(True)
        form3.addRow(self._tts_note)

        # ---- 朗读引擎：本机语音，或接入自己的语音模型 ----
        self._tts_engine = QComboBox()
        self._tts_engine.addItem("本机语音（离线，系统音色）", "system")
        self._tts_engine.addItem("模型服务（OpenAI 兼容 /v1/audio/speech）", "model")
        saved_engine = str(settings_vm.get("voice.tts_backend", "system") or "system")
        engine_index = self._tts_engine.findData(saved_engine)
        self._tts_engine.setCurrentIndex(engine_index if engine_index >= 0 else 0)
        self._tts_engine.currentIndexChanged.connect(self._persist_tts_backend)
        form3.addRow(QLabel("朗读引擎"), self._tts_engine)
        engine_note = QLabel(
            "模型服务需兼容 OpenAI 语音接口（POST /v1/audio/speech）："
            "Kokoro-FastAPI、GPT-SoVITS、CosyVoice、OpenAI 官方接口都可以。"
        )
        engine_note.setObjectName("mutedSmall")
        engine_note.setWordWrap(True)
        form3.addRow(engine_note)

        self._tts_api_base = QLineEdit(
            str(settings_vm.get("voice.tts_api_base", "") or "")
        )
        self._tts_api_base.setPlaceholderText("http://127.0.0.1:8880/v1")
        self._tts_api_base.editingFinished.connect(self._persist_tts_api_base)
        form3.addRow(QLabel("语音服务地址"), self._tts_api_base)

        self._tts_model = QLineEdit(str(settings_vm.get("voice.tts_model", "tts-1") or ""))
        self._tts_model.setPlaceholderText("tts-1 / kokoro / tts")
        self._tts_model.editingFinished.connect(self._persist_tts_model)
        form3.addRow(QLabel("语音模型"), self._tts_model)

        self._tts_local_server = QLineEdit(
            str(settings_vm.get("voice.tts_local_server", "") or "")
        )
        self._tts_local_server.setPlaceholderText(
            "C:\\AI\\TTS\\environment\\Scripts\\python.exe C:\\AI\\TTS\\server.py --port 8890"
        )
        self._tts_local_server.editingFinished.connect(self._persist_tts_local_server)
        form3.addRow(QLabel("本地服务启动命令"), self._tts_local_server)
        local_note = QLabel(
            "留空则不自动拉起；填了就由 ZF 在后台无窗口启动它"
        )
        local_note.setObjectName("mutedSmall")
        form3.addRow(local_note)

        self._tts_api_key = QLineEdit(
            str(settings_vm.get("voice.tts_api_key", "") or "")
        )
        self._tts_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._tts_api_key.setPlaceholderText("服务端不校验就留空")
        self._tts_api_key.editingFinished.connect(self._persist_tts_api_key)
        form3.addRow(QLabel("API Key"), self._tts_api_key)

        probe_row = QHBoxLayout()
        self._tts_probe_btn = QPushButton("🔌 检测服务")
        self._tts_probe_btn.setObjectName("ghost")
        self._tts_probe_btn.clicked.connect(self._on_tts_probe)
        probe_row.addWidget(self._tts_probe_btn)
        probe_row.addStretch(1)
        form3.addRow(probe_row)
        self._tts_probe_result = QLabel("")
        self._tts_probe_result.setObjectName("mutedSmall")
        self._tts_probe_result.setWordWrap(True)
        form3.addRow(self._tts_probe_result)
        self._probe_state = None
        self._probe_timer = QTimer(self)
        self._probe_timer.setInterval(120)
        self._probe_timer.timeout.connect(self._poll_probe)

        # 音色 / 语速 / 音量（全局默认；单个角色可在「编辑角色」里覆盖）
        # 音色下拉**可手输**：模型服务的音色名各家不同，列不出来的照样能填
        self._voice_choice = QComboBox()
        self._voice_choice.setEditable(True)
        self._voice_choice.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._voice_choice.addItem("（默认音色）", "")
        self._voice_choice.setCurrentIndex(0)
        self._voice_choice.currentIndexChanged.connect(self._persist_tts_voice)
        self._voice_choice.lineEdit().editingFinished.connect(self._persist_tts_voice)
        form3.addRow(QLabel("朗读音色"), self._voice_choice)

        rate_row = QHBoxLayout()
        self._tts_rate = QSlider(Qt.Orientation.Horizontal)
        self._tts_rate.setRange(-10, 10)
        self._tts_rate.setValue(int(settings_vm.get("voice.tts_rate", 0)))
        self._tts_rate_value = QLabel(f"{self._tts_rate.value()}")
        self._tts_rate_value.setObjectName("muted")
        self._tts_rate.valueChanged.connect(self._on_rate_changed)
        rate_row.addWidget(self._tts_rate, 1)
        rate_row.addWidget(self._tts_rate_value)
        form3.addRow(QLabel("朗读语速"), rate_row)

        volume_row = QHBoxLayout()
        self._tts_volume = QSlider(Qt.Orientation.Horizontal)
        self._tts_volume.setRange(0, 100)
        self._tts_volume.setValue(int(settings_vm.get("voice.tts_volume", 80)))
        self._tts_volume_value = QLabel(f"{self._tts_volume.value()}")
        self._tts_volume_value.setObjectName("muted")
        self._tts_volume.valueChanged.connect(self._on_volume_changed)
        volume_row.addWidget(self._tts_volume, 1)
        volume_row.addWidget(self._tts_volume_value)
        form3.addRow(QLabel("朗读音量"), volume_row)

        tts_buttons = QHBoxLayout()
        self._tts_preview_btn = QPushButton("▶ 试听")
        self._tts_preview_btn.setObjectName("ghost")
        self._tts_preview_btn.clicked.connect(self._on_tts_preview)
        self._tts_stop_btn = QPushButton("⏹ 停止播放")
        self._tts_stop_btn.setObjectName("ghost")
        self._tts_stop_btn.clicked.connect(self._on_tts_stop)
        tts_buttons.addWidget(self._tts_preview_btn)
        tts_buttons.addWidget(self._tts_stop_btn)
        tts_buttons.addStretch(1)
        form3.addRow(tts_buttons)

        # 启动期不做网络 / 麦克风 / 后端探测：这些调用可能阻塞数秒（拉取
        # 音色列表、探活 TTS 后端），会卡主界面。改为后台线程探测，结果
        # 就绪后经定时器回写控件。
        self._voice_service = voice_service
        self._voices_state: list[str] | None = None
        self._note_state: tuple[bool, str, str] | None = None
        self._probe_async_timer = QTimer(self)
        self._probe_async_timer.setInterval(120)
        self._probe_async_timer.timeout.connect(self._poll_async_probes)
        self._refresh_tts_note_async(voice_service)
        self._load_voices_async(voice_service)
        self._apply_engine_state()
        layout.addWidget(voice)

        # ---- 关于 ----
        about = QGroupBox("关于")
        form4 = QFormLayout(about)
        version = QLabel(f"ZF AI  v{nexus_ai.__version__}")
        version.setObjectName("muted")
        stack = QLabel("PySide6 · Qt Widgets · qasync · Python 3.12+")
        stack.setObjectName("mutedSmall")
        form4.addRow(QLabel("版本"), version)
        form4.addRow(QLabel("技术栈"), stack)
        layout.addWidget(about)

        layout.addStretch(1)

        self._save_hint = QLabel("")
        self._save_hint.setObjectName("mutedSmall")
        hint_row = QHBoxLayout()
        hint_row.addStretch(1)
        hint_row.addWidget(self._save_hint)
        layout.addLayout(hint_row)

        scroll.setWidget(content)
        outer.addWidget(scroll)

        # ---- 改动即保存 ----
        self._temp_slider.sliderReleased.connect(self._persist_temp)
        self._temp_slider.valueChanged.connect(self._persist_temp)
        self._max_tokens.valueChanged.connect(self._persist_max_tokens)
        self._streaming.toggled.connect(self._persist_streaming)
        self._first_byte_timeout.valueChanged.connect(self._persist_first_byte_timeout)
        self._voice_enabled.toggled.connect(self._persist_voice)
        self._auto_tts.toggled.connect(self._persist_auto_tts)
        self.refresh_role_models()
        self._loading = False
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(lambda: self._save_hint.setText(""))

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # 启动期异步探测（后台线程，避免阻塞 GUI）
    # ------------------------------------------------------------------
    def _refresh_tts_note_async(self, voice_service) -> None:
        """后台线程读取 TTS 可用性，结果由 ``_poll_async_probes`` 回写。"""
        if voice_service is None:
            self._auto_tts.setEnabled(False)
            self._tts_note.setText("自动朗读需要语音服务（未装配）。")
            return

        def _work() -> None:
            try:
                ok, reason = voice_service.tts_available()
            except Exception as exc:  # noqa: BLE001 - 探测失败不该让设置页崩
                ok, reason = False, f"{type(exc).__name__}: {exc}"
            engine = str(getattr(voice_service, "tts_backend_name", "") or "")
            self._note_state = (bool(ok), str(reason), engine)

        threading.Thread(target=_work, daemon=True, name="nexus-tts-note").start()
        self._probe_async_timer.start()

    def _load_voices_async(self, voice_service) -> None:
        """后台线程拉取音色列表，结果由 ``_poll_async_probes`` 回写。"""
        self._voice_service = voice_service
        self._voice_choice.setEnabled(True)
        lister = getattr(voice_service, "list_voices", None)
        if not callable(lister):
            self._voices_state = []
            return

        def _work() -> None:
            try:
                self._voices_state = [str(v) for v in lister()]
            except Exception:  # noqa: BLE001 - 列举失败不影响手输音色
                self._voices_state = []

        threading.Thread(target=_work, daemon=True, name="nexus-voices").start()
        self._probe_async_timer.start()

    def _poll_async_probes(self) -> None:
        """轮询后台探测结果，就绪后回写对应控件；全部完成则停表。"""
        if not self._probe_async_timer:
            return
        try:
            if self._note_state is not None:
                ok, reason, engine = self._note_state
                self._note_state = None
                self._apply_tts_note(ok, reason, engine)
            if self._voices_state is not None:
                voices = self._voices_state
                self._voices_state = None
                self._fill_voice_choice(voices)
        except RuntimeError:
            # 页面已被销毁：后台探测结果不再回写，直接停表
            self._probe_async_timer.stop()
            return
        if self._note_state is None and self._voices_state is None:
            self._probe_async_timer.stop()

    def _apply_tts_note(self, ok: bool, reason: str, engine: str) -> None:
        label = {
            "model": "模型服务",
            "sapi": "本机语音（SAPI）",
            "pyttsx3": "本机语音（pyttsx3）",
        }.get(engine, engine or "未就绪")
        self._auto_tts.setEnabled(True)
        if ok:
            self._tts_note.setText(
                f"当前引擎：{label}。回复完成后会自动朗读（可随时关掉）。"
            )
        else:
            self._tts_note.setText(f"当前引擎：{label}。自动朗读不可用：{reason}")

    def _fill_voice_choice(self, voices: list[str]) -> None:
        current = str(self._vm.get("voice.tts_voice", "") or "")
        self._voice_choice.blockSignals(True)
        self._voice_choice.clear()
        self._voice_choice.addItem("（默认音色）", "")
        for voice in voices:
            self._voice_choice.addItem(voice, voice)
        if current and current not in voices:
            # 已保存的音色不在当前后端的列表里（换了引擎，或音色是手输的）
            self._voice_choice.addItem(current, current)
        index = self._voice_choice.findData(current)
        self._voice_choice.setCurrentIndex(index if index >= 0 else 0)
        if current and index < 0:
            self._voice_choice.setEditText(current)
        self._voice_choice.blockSignals(False)

    def _selected_voice(self) -> str:
        """当前音色：优先下拉项的 data，其次手输文本。"""
        data = self._voice_choice.currentData()
        if data:
            return str(data)
        text = self._voice_choice.currentText().strip()
        if not text or text.startswith("（"):
            return ""
        return text

    def _engine(self) -> str:
        return str(self._tts_engine.currentData() or "system")

    def _apply_engine_state(self) -> None:
        """只有「模型服务」引擎才需要地址 / 模型 / Key / 检测按钮。"""
        is_model = self._engine() == "model"
        for widget in (
            self._tts_api_base,
            self._tts_model,
            self._tts_api_key,
            self._tts_probe_btn,
        ):
            widget.setEnabled(is_model)
        if not is_model:
            self._tts_probe_result.setText("")
        self._voice_choice.setToolTip(
            "填该语音模型支持的音色名（各家不同）"
            if is_model
            else "系统已安装的 SAPI 音色"
        )

    def _after_tts_settings_changed(self) -> None:
        """设置一变就重建后端：不用重启应用也能听到新引擎/新音色。"""
        voice = getattr(self, "_voice_service", None)
        refresh = getattr(voice, "refresh_tts", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:  # noqa: BLE001 - 重建失败交给试听时报错
                pass
        self._apply_engine_state()
        self._refresh_tts_note_async(voice)
        self._load_voices_async(voice)

    def _on_rate_changed(self, value: int) -> None:
        self._tts_rate_value.setText(str(value))
        self._persist_tts_rate(value)

    def _on_volume_changed(self, value: int) -> None:
        self._tts_volume_value.setText(str(value))
        self._persist_tts_volume(value)

    def _on_tts_preview(self) -> None:
        """试听：用当前音色/语速/音量念一句示例。"""
        voice = getattr(self, "_voice_service", None)
        if voice is None:
            return
        speak = getattr(voice, "speak", None)
        if not callable(speak):
            return
        speak(
            "你好，我是你的聊天伙伴，这是朗读效果的试听。",
            voice=self._selected_voice(),
            rate=self._tts_rate.value(),
            volume=self._tts_volume.value(),
            on_error=lambda err: self._tts_probe_result.setText(f"⚠️ {err}"),
        )

    def _on_tts_stop(self) -> None:
        """停止当前朗读。"""
        voice = getattr(self, "_voice_service", None)
        stopper = getattr(voice, "stop_speaking", None)
        if callable(stopper):
            stopper()

    def _persist_tts_voice(self, *_args) -> None:
        if self._loading:
            return
        chosen = self._selected_voice()
        if chosen == str(self._vm.get("voice.tts_voice", "") or ""):
            return  # 可编辑下拉框在每次重建时都会触发 editingFinished
        self._vm.set("voice.tts_voice", chosen)
        self._after_tts_settings_changed()
        self._flash_saved()

    def _persist_tts_backend(self, _index: int) -> None:
        if self._loading:
            return
        self._vm.set("voice.tts_backend", self._engine())
        self._after_tts_settings_changed()
        self._flash_saved()

    def _persist_tts_api_base(self) -> None:
        if self._loading:
            return
        self._vm.set("voice.tts_api_base", self._tts_api_base.text().strip())
        self._after_tts_settings_changed()
        self._flash_saved()

    def _persist_tts_model(self) -> None:
        if self._loading:
            return
        self._vm.set("voice.tts_model", self._tts_model.text().strip() or "tts-1")
        self._after_tts_settings_changed()
        self._flash_saved()

    def _persist_tts_local_server(self) -> None:
        """保存"本地语音服务启动命令"（留空 = 不自动拉起）。"""
        if self._loading:
            return
        self._vm.set("voice.tts_local_server", self._tts_local_server.text().strip())
        self._after_tts_settings_changed()
        self._flash_saved()

    def _persist_tts_api_key(self) -> None:
        if self._loading:
            return
        self._vm.set("voice.tts_api_key", self._tts_api_key.text().strip())
        self._after_tts_settings_changed()
        self._flash_saved()

    # -- 检测模型语音服务（后台线程，避免卡住界面）----------------------
    def _on_tts_probe(self) -> None:
        voice = getattr(self, "_voice_service", None)
        probe = getattr(voice, "probe_tts", None)
        if not callable(probe):
            self._tts_probe_result.setText("当前语音服务不支持检测")
            return
        self._probe_state = None
        self._tts_probe_result.setText("检测中…（首次加载模型可能较慢）")
        self._probe_timer.start()
        threading.Thread(
            target=self._run_probe, args=(probe,), daemon=True, name="nexus-tts-probe"
        ).start()

    def _run_probe(self, probe) -> None:
        try:
            self._probe_state = probe(8.0)
        except Exception as exc:  # noqa: BLE001 - 诊断失败只显示原因
            self._probe_state = (False, f"{type(exc).__name__}: {exc}", [])

    def _poll_probe(self) -> None:
        state = self._probe_state
        if state is None:
            return
        self._probe_timer.stop()
        ok, message, _voices = state
        self._tts_probe_result.setText(("✅ " if ok else "⚠️ ") + str(message))

    def _persist_tts_rate(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("voice.tts_rate", int(value))
        self._flash_saved()

    def _persist_tts_volume(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("voice.tts_volume", int(value))
        self._flash_saved()

    def _persist_temp(self) -> None:
        if self._loading:
            return
        self._vm.set("chat.temperature", round(self._temp_slider.value() / 10, 1))
        self._flash_saved()

    def _on_theme_changed(self, _index: int) -> None:
        theme = str(self._theme_combo.currentData() or "dark")
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_qss(theme))
        self._vm.set("ui.theme", theme)
        self._flash_saved()

    def _persist_max_tokens(self) -> None:
        if self._loading:
            return
        self._vm.set("chat.max_tokens", self._max_tokens.value())
        self._flash_saved()

    def _persist_streaming(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("chat.streaming", checked)
        self._flash_saved()

    def _persist_first_byte_timeout(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("chat.first_byte_timeout", int(value))
        self._flash_saved()

    def _persist_journal_interval(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("journal.interval_minutes", int(value))
        self._flash_saved()

    # ---- 角色表现 -----------------------------------------------------
    def _sync_proactive_controls(self, enabled: bool) -> None:
        """关掉主动消息时，把参数置灰（保留数值，下次开启沿用）。"""
        for widget in (
            getattr(self, "_proactive_idle", None),
            getattr(self, "_proactive_followup", None),
            getattr(self, "_proactive_nudges", None),
            getattr(self, "_proactive_daily", None),
            getattr(self, "_proactive_quiet", None),
        ):
            if widget is not None:
                widget.setEnabled(bool(enabled))

    def _persist_segment_reply(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("chat.segment_reply", bool(checked))
        self._flash_saved()

    # ------------------------------------------------------------------
    # 上下文压缩
    # ------------------------------------------------------------------
    def _persist_context_compress(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("chat.context_compress", bool(checked))
        self._sync_context_controls(bool(checked))
        self._flash_saved()

    def _persist_context_threshold(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("chat.context_compact_chars", int(value))
        self._flash_saved()

    def _persist_context_keep(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("chat.context_keep_rounds", int(value))
        self._flash_saved()

    def _persist_context_summary_chars(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("chat.context_summary_chars", int(value))
        self._flash_saved()

    def _sync_context_controls(self, enabled: bool) -> None:
        for widget in (
            self._context_threshold,
            self._context_keep,
            self._context_summary_chars,
        ):
            widget.setEnabled(bool(enabled))

    def _persist_proactive_enabled(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("proactive.enabled", bool(checked))
        self._flash_saved()

    def _persist_proactive_idle(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("proactive.idle_minutes", int(value))
        self._flash_saved()

    def _persist_proactive_followup(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("proactive.followup_minutes", int(value))
        self._flash_saved()

    def _persist_proactive_nudges(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("proactive.max_nudges", int(value))
        self._flash_saved()

    def _persist_proactive_daily(self, value: int) -> None:
        if self._loading:
            return
        self._vm.set("proactive.max_per_day", int(value))
        self._flash_saved()

    def _persist_proactive_quiet(self) -> None:
        if self._loading:
            return
        text = self._proactive_quiet.text().strip()
        if text and not QUIET_RE.match(text):
            # 格式不对时给出提示，不写入非法值（避免保存后被 schema 回默认值）
            self._save_hint.setText("⚠ 免打扰格式应为 HH:MM-HH:MM，例如 23:00-08:00")
            return
        self._vm.set("proactive.quiet_hours", text or "23:00-08:00")
        self._flash_saved()

    def _persist_web_search(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("chat.web_search", bool(checked))
        self._flash_saved()

    def _persist_web_auto_fetch(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("chat.web_auto_fetch", bool(checked))
        self._flash_saved()

    def _persist_deep_thinking(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("chat.deep_thinking", bool(checked))
        self._flash_saved()

    def _persist_thinking_effort(self, text: str) -> None:
        if self._loading:
            return
        self._vm.set("chat.thinking_effort", str(text))
        self._flash_saved()

    def _persist_voice(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("voice.enabled", checked)
        self._flash_saved()

    def _persist_auto_tts(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("voice.auto_tts", checked)
        self._flash_saved()

    def _persist_meme_global(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("meme.enabled", bool(checked))
        self._sync_meme_controls(bool(checked))
        self._flash_saved()

    def _persist_meme_character(self, character_id: str, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set(f"meme.enabled.{character_id}", bool(checked))
        self._flash_saved()

    def _sync_meme_controls(self, enabled: bool) -> None:
        for switch in getattr(self, "_meme_character_switches", {}).values():
            switch.setEnabled(enabled)

    # ------------------------------------------------------------------
    # 网页聊天
    # ------------------------------------------------------------------
    def _persist_web_enabled(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("web.enabled", bool(checked))
        self._sync_web_controls(bool(checked))
        self._flash_saved()
        self._apply_web_config()

    def _persist_web_port(self) -> None:
        if self._loading:
            return
        self._vm.set("web.port", int(self._web_port.value()))
        self._flash_saved()
        self._apply_web_config()

    def _persist_web_lan(self, checked: bool) -> None:
        if self._loading:
            return
        self._vm.set("web.lan", bool(checked))
        self._flash_saved()
        self._apply_web_config()

    def _persist_web_token(self) -> None:
        if self._loading:
            return
        self._vm.set("web.token", self._web_token.text().strip())
        self._flash_saved()
        self._apply_web_config()

    def _sync_web_controls(self, enabled: bool) -> None:
        for widget in (
            self._web_port,
            self._web_lan,
            self._web_token,
            self._web_open_btn,
            self._web_copy_btn,
            self._web_restart_btn,
        ):
            widget.setEnabled(enabled)
        self._refresh_web_status()

    def _apply_web_config(self) -> None:
        """设置改动后立刻让服务端生效（重启端口 / 开关）。"""
        server = self._web_server
        if server is None:
            self._refresh_web_status()
            return
        try:
            if self._web_enabled.isChecked():
                server.restart()
            else:
                server.stop()
        except Exception as exc:  # noqa: BLE001 - 配置失败只提示，不崩界面
            self._web_status.setText(f"网页服务启动失败：{exc}")
            return
        self._refresh_web_status()

    def refresh_web_status(self) -> None:
        """外部（主窗口启动服务后）刷新状态文字。"""
        self._refresh_web_status()

    def _refresh_web_status(self) -> None:
        if not hasattr(self, "_web_status"):
            return
        server = self._web_server
        if server is None:
            self._web_status.setText("网页服务未装配：当前构建不含网页聊天模块。")
            return
        if not self._web_enabled.isChecked():
            self._web_status.setText("网页聊天已关闭（打开开关后会立刻在本地开端口）。")
            return
        status = server.status()
        if status.get("running"):
            text = f"运行中 · 本机地址：{status['local_url']}"
            if status.get("lan"):
                text += f" · 局域网：{status['lan_url']}"
            if status.get("token_required"):
                text += " · 需要访问口令"
            elif status.get("lan"):
                text += " · ⚠ 未设口令：同一 WiFi 下任何人都能打开"
            self._web_status.setText(text)
        else:
            error = status.get("error") or "未启动（端口可能被占用）"
            self._web_status.setText(f"未运行：{error}")

    def _open_web_page(self) -> None:
        server = self._web_server
        if server is None or not server.running:
            self._apply_web_config()
            if server is None or not server.running:
                return
        QDesktopServices.openUrl(QUrl(server.page_url()))

    def _copy_web_url(self) -> None:
        server = self._web_server
        if server is None or not server.running:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(server.page_url())

    def _copy_phone_url(self) -> None:
        """把手机能用的局域网地址复制走，配合 ZF AI 安卓版。"""
        server = self._web_server
        if server is None or not server.running:
            self._apply_web_config()
            if server is None or not server.running:
                return
        status = server.status()
        if not status.get("lan"):
            if hasattr(self, "_web_status"):
                self._web_status.setText(
                    "手机连不上：先打开上面的「允许同一 WiFi 下的手机 / 平板访问」，再点「手机连接」。"
                )
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(server.page_url(lan=True))
        if hasattr(self, "_web_status"):
            self._web_status.setText(
                f"已复制手机地址：{status['lan_url']}　把它填进 ZF AI 安卓版即可。"
            )

    def _restart_web_server(self) -> None:
        self._apply_web_config()


    # ------------------------------------------------------------------
    # 角色 → 模型
    # ------------------------------------------------------------------
    def _role_providers(self) -> list:
        vm = self._provider_vm
        if vm is None:
            return []
        try:
            return [p for p in vm.list_providers() if getattr(p, "enabled", True)]
        except Exception:  # noqa: BLE001 - 读不到 Provider 只影响这一块
            return []

    def _role_binding(self, character_id: str):
        router = self._model_router
        if router is None:
            return None
        getter = getattr(router, "get_binding", None)
        if not callable(getter):
            return None
        try:
            return getter(character_id)
        except Exception:  # noqa: BLE001
            return None

    def _role_state_text(self, character_id: str, providers: list) -> str:
        router = self._model_router
        if router is None:
            return "未接入 Provider 服务"
        binding = self._role_binding(character_id)
        if binding is not None:
            alive = any(
                getattr(p, "id", "") == getattr(binding, "provider_id", "") for p in providers
            )
            if not alive:
                model = self._shorten(getattr(binding, "model_id", "") or "—")
                return f"原绑定（{model}）已失效，先按默认走"
        try:
            resolved = router.resolve(character_id)
        except Exception:  # noqa: BLE001
            return "解析失败"
        names = {getattr(p, "id", ""): getattr(p, "name", "") for p in providers}
        source = getattr(resolved, "source", "fallback")
        model = self._shorten(getattr(resolved, "model_id", "") or "—")
        owner = names.get(getattr(resolved, "provider_id", ""), "")
        label = f"{owner} · {model}" if owner else model
        if source == "binding":
            return f"正在使用：{label}（角色专属）"
        if source == "provider_default":
            return f"跟随默认：{label}"
        return "还没配置可用模型，去「Provider」页添加一个"

    def refresh_role_models(self) -> None:
        """重建角色 → 模型列表（角色增删、改名、Provider 变化后调用）。"""
        box = getattr(self, "_role_model_box", None)
        if box is None:
            return
        characters = []
        if self._character_service is not None:
            try:
                characters = list(self._character_service.list_characters())
            except Exception:  # noqa: BLE001
                characters = []
        providers = self._role_providers()
        signature = (
            tuple((getattr(c, "id", ""), getattr(c, "name", "")) for c in characters),
            tuple((getattr(p, "id", ""), getattr(p, "model_id", "")) for p in providers),
        )
        if signature == getattr(self, "_role_model_signature", None) and box.count():
            return  # 结构没变：绑定变化由每行自己就地刷新
        self._role_model_signature = signature
        self._clear_layout(box)
        self._role_model_empty.setVisible(not characters)
        if not characters:
            return
        for character in characters:
            box.addWidget(self._build_role_model_row(character, providers))

    def _build_role_model_row(self, character, providers: list) -> QWidget:
        character_id = getattr(character, "id", "")
        row = QWidget()
        column = QVBoxLayout(row)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)

        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(10)
        name = QLabel(getattr(character, "name", "") or "未命名角色")
        name.setMinimumWidth(92)
        line.addWidget(name)

        combo = QComboBox()
        combo.setObjectName("roleModelCombo")
        combo.setProperty("characterId", character_id)
        combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        combo.setMinimumContentsLength(18)
        combo.addItem("跟随默认", None)
        binding = self._role_binding(character_id)
        selected = 0
        for provider in providers:
            model_id = getattr(provider, "model_id", "") or ""
            provider_name = getattr(provider, "name", "") or getattr(provider, "id", "")
            label = (
                f"{provider_name} · {self._shorten(model_id)}" if model_id else provider_name
            )
            combo.addItem(label, (provider.id, model_id))
            if binding is not None and binding.provider_id == provider.id:
                selected = combo.count() - 1
        combo.setCurrentIndex(selected)
        if combo.currentIndex() > 0:
            combo.setToolTip(combo.currentText())
        if not providers:
            combo.setEnabled(False)
        line.addWidget(combo, 1)
        column.addLayout(line)

        state = self._role_state_text(character_id, providers)
        hint = QLabel(state)
        hint.setObjectName("mutedSmall")
        hint.setWordWrap(True)
        column.addWidget(hint)
        combo._state_label = hint  # noqa: SLF001 - 刷新状态行时直接复用，避免整表重建

        combo.currentIndexChanged.connect(
            lambda _index, cid=character_id, cb=combo: self._on_role_model_changed(cid, cb)
        )
        return row

    def _on_role_model_changed(self, character_id: str, combo: QComboBox) -> None:
        if self._loading:
            return
        router = self._model_router
        if router is None:
            return
        data = combo.currentData()
        try:
            if data is None:
                unbind = getattr(router, "unbind", None)
                if callable(unbind):
                    unbind(character_id)
            else:
                provider_id, model_id = data
                binder = getattr(router, "bind", None)
                if not callable(binder):
                    return
                # 绑定要把当前的全局温度/上限一起写进去：一旦绑定，请求只认绑定里的值
                binder(
                    character_id,
                    provider_id,
                    model_id,
                    float(self._vm.get("chat.temperature", 0.7) or 0.7),
                    int(self._vm.get("chat.max_tokens", 2048) or 2048),
                )
        except Exception as exc:  # noqa: BLE001 - 绑定失败要让人知道
            self._save_hint.setText(f"绑定失败：{exc}")
            self._hint_timer.start(3200)
            return
        self._flash_saved()
        # 只在原地刷新状态行：重建整表会在信号处理中销毁 combo 自己
        label = getattr(combo, "_state_label", None)
        if label is not None:
            try:
                label.setText(self._role_state_text(character_id, self._role_providers()))
            except RuntimeError:  # noqa: BLE001 - 页面已关闭
                pass
        combo.setToolTip(combo.currentText() if combo.currentIndex() > 0 else "")

    @staticmethod
    def _shorten(text: str, limit: int = 30) -> str:
        """模型 id 常常很长（带仓库路径、量化后缀），下拉里截中段留头尾。"""
        if len(text) <= limit:
            return text
        head = max(6, limit // 2)
        tail = max(6, limit - head - 1)
        return f"{text[:head]}…{text[-tail:]}"

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 只 hide + deleteLater：setParent(None) 会让它短暂变成顶层窗口
                widget.hide()
                widget.deleteLater()

    def _flash_saved(self) -> None:
        self._save_hint.setText("✓ 已自动保存")
        self._hint_timer.start(1600)
