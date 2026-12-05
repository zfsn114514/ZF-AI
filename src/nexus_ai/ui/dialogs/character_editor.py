"""角色创建 / 编辑对话框。

* 保存通过 CharacterViewModel 走线程池执行，按钮显示「保存中…」，
  成功后自动关闭，失败在对话框内展示错误（UI 不阻塞）。
* **模型绑定**（V0.2）：下拉列出 Provider + 模型；当前绑定来自
  ``ModelRouter.list_bindings()``（由主控注入，缺失时退化为「跟随默认」）。
* **结构化人格入口**：点「编辑结构化人格」打开人格调试器页并定位到该角色。
"""
from __future__ import annotations

import re
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
    QFileDialog,
)

from nexus_ai.ui.viewmodels.character_vm import CharacterViewModel
from nexus_ai.ui.viewmodels.interfaces import Character, ModelBinding
from nexus_ai.ui.viewmodels.provider_vm import ProviderViewModel
from nexus_ai.ui.widgets.line_icons import line_icon
from nexus_ai.ui.dialogs.avatar_crop import AvatarCropDialog


class CharacterEditorDialog(QDialog):
    #: 请求打开人格调试器（携带 character_id）
    persona_edit_requested = Signal(str)
    _voice_preview_status = Signal(str)

    def __init__(
        self,
        vm: CharacterViewModel,
        character: Character | None,
        parent: QWidget | None = None,
        provider_vm: ProviderViewModel | None = None,
        bindings: dict[str, ModelBinding] | None = None,
        on_bind: Callable[[str, str, str], bool] | None = None,
        voice_service: object | None = None,
    ) -> None:
        super().__init__(parent)
        self._vm = vm
        self._source = character
        self._pending = False
        self._provider_vm = provider_vm
        self._bindings = bindings or {}
        self._on_bind = on_bind
        self._voice_service = voice_service
        self._known_voice_ids: set[str] = set()
        self.setMinimumWidth(460)
        self.setWindowTitle("编辑角色" if character else "新建角色")

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self._name_edit = QLineEdit(character.name if character else "")
        self._name_edit.setPlaceholderText("给角色起个名字，例如：林小柔")
        form.addRow(QLabel("名称"), self._name_edit)
        self._avatar_path = character.avatar_path if character else ""
        self._avatar_button = QPushButton("选择头像图片…")
        self._avatar_button.clicked.connect(self._choose_avatar)
        form.addRow(QLabel("头像"), self._avatar_button)

        self._tags_edit = QLineEdit(
            "，".join(character.tags) if character else ""
        )
        self._tags_edit.setPlaceholderText("标签，用逗号分隔，例如：治愈，温柔")
        form.addRow(QLabel("标签"), self._tags_edit)

        self._persona_edit = QPlainTextEdit(character.persona if character else "")
        self._persona_edit.setPlaceholderText(
            "描述角色的性格、说话风格与背景设定…\n（人格逻辑由角色数据驱动，UI 不硬编码）"
        )
        self._persona_edit.setFixedHeight(120)
        form.addRow(QLabel("人格设定"), self._persona_edit)

        self._greeting_edit = QPlainTextEdit(character.greeting if character else "")
        self._greeting_edit.setPlaceholderText("角色的第一句话，例如：你来啦～")
        self._greeting_edit.setFixedHeight(64)
        form.addRow(QLabel("开场白"), self._greeting_edit)

        # ---- 模型绑定（V0.2）----
        self._model_combo = QComboBox()
        self._model_combo.setObjectName("modelBindingCombo")
        self._model_combo.currentIndexChanged.connect(self._on_model_changed)
        form.addRow(QLabel("模型"), self._model_combo)
        self._model_hint = QLabel("")
        self._model_hint.setObjectName("mutedSmall")
        self._model_hint.setWordWrap(True)
        form.addRow(QLabel(""), self._model_hint)
        self._fill_models()

        # ---- 专属音色（每个人物可以有自己的声音）----
        self._voice_choice = QComboBox()
        self._voice_choice.setEditable(True)
        self._voice_choice.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._voice_choice.addItem("（跟随全局设置）", "")
        self._voice_choice.setPlaceholderText("例如：温暖、低沉、语速舒缓的青年女声")
        self._voice_choice.currentIndexChanged.connect(self._on_voice_changed)
        form.addRow(QLabel("音色 / 声音描述"), self._voice_choice)
        self._voice_preview_btn = QPushButton("试听描述音色")
        self._voice_preview_btn.setObjectName("ghost")
        self._voice_preview_btn.clicked.connect(self._preview_voice_description)
        form.addRow(QLabel(""), self._voice_preview_btn)
        voice_design_note = QLabel("模型语音服务支持时，会根据这段描述即时生成音色；留空则跟随全局音色。")
        voice_design_note.setObjectName("mutedSmall")
        voice_design_note.setWordWrap(True)
        form.addRow(QLabel(""), voice_design_note)

        rate_row = QHBoxLayout()
        self._voice_rate = QSlider(Qt.Orientation.Horizontal)
        self._voice_rate.setRange(-10, 10)
        self._voice_rate.setValue(int(character.voice_rate) if character else 0)
        self._voice_rate_value = QLabel(str(self._voice_rate.value()))
        self._voice_rate_value.setObjectName("muted")
        self._voice_rate.valueChanged.connect(
            lambda v: self._voice_rate_value.setText(str(v))
        )
        rate_row.addWidget(self._voice_rate, 1)
        rate_row.addWidget(self._voice_rate_value)
        form.addRow(QLabel("语速"), rate_row)

        volume_row = QHBoxLayout()
        self._voice_volume = QSlider(Qt.Orientation.Horizontal)
        self._voice_volume.setRange(0, 100)
        self._voice_volume.setValue(int(character.voice_volume) if character else 80)
        self._voice_volume_value = QLabel(str(self._voice_volume.value()))
        self._voice_volume_value.setObjectName("muted")
        self._voice_volume.valueChanged.connect(
            lambda v: self._voice_volume_value.setText(str(v))
        )
        volume_row.addWidget(self._voice_volume, 1)
        volume_row.addWidget(self._voice_volume_value)
        form.addRow(QLabel("音量"), volume_row)

        self._voice_hint = QLabel("")
        self._voice_hint.setObjectName("mutedSmall")
        self._voice_hint.setWordWrap(True)
        self._voice_preview_status.connect(self._voice_hint.setText)
        form.addRow(QLabel(""), self._voice_hint)
        self._fill_voices(voice_service)

        layout.addLayout(form)

        # ---- 结构化人格入口 ----
        persona_btn = QPushButton("编辑结构化人格")
        persona_btn.setIcon(line_icon("persona"))
        persona_btn.setObjectName("ghost")
        persona_btn.setToolTip("在人格调试器里编辑身份 / 背景 / 说话风格，并实时预览 System Prompt")
        persona_btn.setEnabled(character is not None)
        persona_btn.clicked.connect(self._on_edit_persona)
        layout.addWidget(persona_btn)

        self._error_label = QLabel("")
        self._error_label.setObjectName("formError")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        layout.addWidget(self._error_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.clicked.connect(self.reject)
        self._save_btn = QPushButton("保存" if character else "创建")
        self._save_btn.setObjectName("primary")
        self._save_btn.clicked.connect(self._on_save)
        buttons.addWidget(self._cancel_btn)
        buttons.addWidget(self._save_btn)
        layout.addLayout(buttons)

        vm.character_saved.connect(self._on_character_saved)
        vm.save_failed.connect(self._on_save_failed)

    # ------------------------------------------------------------------
    # 模型绑定
    # ------------------------------------------------------------------
    def _fill_models(self) -> None:
        """列出 Provider + 模型，并把当前绑定设为选中项。"""
        self._model_combo.blockSignals(True)
        self._model_combo.clear()
        self._model_combo.addItem("（跟随 Provider 默认）", None)
        providers = []
        if self._provider_vm is not None:
            try:
                providers = list(self._provider_vm.list_providers())
            except Exception:  # noqa: BLE001 - Provider 服务不可用时静默降级
                providers = []
        for provider in providers:
            label = f"{provider.name} · {provider.model_id}" if provider.model_id else provider.name
            self._model_combo.addItem(label, (provider.id, provider.model_id))

        binding = self._bindings.get(self._source.id) if self._source else None
        if binding is not None and binding.provider_id:
            for index in range(self._model_combo.count()):
                data = self._model_combo.itemData(index)
                if isinstance(data, tuple) and data[0] == binding.provider_id:
                    self._model_combo.setCurrentIndex(index)
                    break
            self._model_hint.setText(
                f"当前绑定：{binding.provider_id} · {binding.model_id}"
                f"（来源 {binding.source}）"
            )
        elif self._source is not None and self._source.model_id:
            self._model_hint.setText(f"角色档案里的模型：{self._source.model_id}")
        else:
            self._model_hint.setText("尚未绑定具体模型，将使用 Provider 的默认模型。")
        self._model_combo.blockSignals(False)

    def _on_model_changed(self, _index: int) -> None:
        data = self._model_combo.currentData()
        if isinstance(data, tuple):
            self._model_hint.setText(f"将绑定：{data[0]} · {data[1]}")
        else:
            self._model_hint.setText("将使用 Provider 的默认模型。")

    def _selected_model(self) -> tuple[str, str] | None:
        data = self._model_combo.currentData()
        if isinstance(data, tuple):
            return str(data[0]), str(data[1] or "")
        return None

    def _on_edit_persona(self) -> None:
        if self._source is None:
            return
        self.persona_edit_requested.emit(self._source.id)
        self.accept()

    # ------------------------------------------------------------------
    def _collect_character(self) -> Character:
        base = self._source
        selected = self._selected_model()
        model_id = base.model_id if base else ""
        if selected is not None:
            model_id = selected[1] or model_id
        character = Character(
            id=base.id if base else "",
            name=self._name_edit.text().strip(),
            persona=self._persona_edit.toPlainText().strip(),
            greeting=self._greeting_edit.toPlainText().strip(),
            tags=[t.strip() for t in self._tags_edit.text().replace("，", ",").split(",") if t.strip()],
            avatar_color=base.avatar_color if base else "",
            avatar_path=self._avatar_path,
            model_id=model_id,
            voice_name=self._voice_setting_value(),
            voice_rate=int(self._voice_rate.value()),
            voice_volume=int(self._voice_volume.value()),
            created_at=base.created_at if base else "",
        )
        return character

    def _choose_avatar(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择角色头像", "", "图片 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            dialog = AvatarCropDialog(path, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._avatar_path = dialog.output_path
                self._avatar_button.setText("更换头像…")

    def _selected_voice(self) -> str:
        """当前音色：优先下拉项 data，其次手输文本（模型音色名可手填）。"""
        data = self._voice_choice.currentData()
        if data:
            return str(data)
        text = self._voice_choice.currentText().strip()
        if not text or text.startswith("（"):
            return ""
        return text

    def _voice_setting_value(self) -> str:
        """Route free-form descriptions to Qwen VoiceDesign explicitly."""
        value = self._selected_voice()
        if not value or value.startswith("nexus:voicedesign:"):
            return value
        if value in self._known_voice_ids or re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            return value  # A registered ID can select its configured checkpoint.
        return f"nexus:voicedesign:{value}"

    def _fill_voices(self, voice_service) -> None:
        """填充可用音色（保留已选的那个）。

        音色框**可编辑**：模型服务的音色（如 ``zf_xiaoxiao``）不一定能枚举出来，
        让用户直接输入比"选不到就禁掉"实用得多。
        """
        lister = getattr(voice_service, "list_voices", None)
        voices: list[str] = []
        if callable(lister):
            try:
                voices = [str(v) for v in lister()]
            except Exception:  # noqa: BLE001
                voices = []
        self._known_voice_ids = set(voices)
        current = self._source.voice_name if self._source else ""
        if current.startswith("nexus:voicedesign:"):
            current = current.removeprefix("nexus:voicedesign:")
        self._voice_choice.blockSignals(True)
        self._voice_choice.clear()
        self._voice_choice.addItem("（跟随全局设置）", "")
        for voice in voices:
            self._voice_choice.addItem(voice, voice)
        if current and current not in voices:
            self._voice_choice.addItem(current, current)
        index = self._voice_choice.findData(current or "")
        self._voice_choice.setCurrentIndex(index if index >= 0 else 0)
        self._voice_choice.blockSignals(False)
        if not voices:
            # 列不出音色不等于不能用：模型引擎照样可以手输
            self._voice_hint.setText(
                "当前引擎没有可枚举的音色，可直接输入音色名（留空跟随全局设置）。"
            )

    def _on_voice_changed(self, _index: int) -> None:
        self._voice_hint.setText("")

    def _preview_voice_description(self) -> None:
        voice_service = self._voice_service
        speak = getattr(voice_service, "speak", None)
        if not callable(speak):
            self._voice_hint.setText("当前语音服务不可用，无法试听。")
            return
        description = self._selected_voice()
        if not description:
            self._voice_hint.setText("先输入声音描述或选择音色，再试听。")
            return
        self._voice_hint.setText("正在生成试听语音…")
        speak(
            "你好，这是我为你生成的声音试听。",
            voice=self._voice_setting_value(),
            rate=int(self._voice_rate.value()),
            volume=int(self._voice_volume.value()),
            on_done=lambda: self._voice_preview_status.emit("试听完成。保存角色后，这个声音会用于 AI 回复。"),
            on_error=lambda error: self._voice_preview_status.emit(f"试听失败：{error}"),
        )

    def _on_save(self) -> None:
        character = self._collect_character()
        if not character.name:
            self._error_label.setText("名称不能为空，请给角色起个名字。")
            self._error_label.setVisible(True)
            self._name_edit.setFocus()
            return
        self._error_label.setVisible(False)
        self._pending = True
        self._save_btn.setEnabled(False)
        self._save_btn.setText("保存中…")
        # 模型绑定（若业务侧提供 ModelRouter）
        selected = self._selected_model()
        if selected is not None and self._on_bind is not None and character.id:
            try:
                self._on_bind(character.id, selected[0], selected[1])
            except Exception as exc:  # noqa: BLE001 - 绑定失败不影响角色保存
                self._model_hint.setText(f"绑定失败（不影响角色保存）：{exc}")
        self._vm.save_character(character)

    def _on_character_saved(self, saved: Character) -> None:
        if not self._pending:
            return  # 其他入口触发的保存，与本对话框无关
        self._pending = False
        self.saved_character = saved
        self.accept()

    def _on_save_failed(self, error: str) -> None:
        if not self._pending:
            return
        self._pending = False
        self._save_btn.setEnabled(True)
        self._save_btn.setText("保存")
        self._error_label.setText(f"保存失败：{error}")
        self._error_label.setVisible(True)
