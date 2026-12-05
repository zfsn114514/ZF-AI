"""模型 Provider 配置 + 连接测试窗口。

* 连接测试由 ProviderService 在自身线程执行（V0.1 Mock 用后台线程模拟），
  UI 全程可交互：按钮进入 loading 态、状态区显示「正在连接…」，
  结果（成功/失败/取消）经 ViewModel 信号回到 GUI 线程。
* 测试成功后把可用模型列表填入模型下拉框。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from nexus_ai.ui.viewmodels.interfaces import ProviderConfig
from nexus_ai.ui.viewmodels.provider_vm import ProviderViewModel

_PROVIDER_TYPES = [
    ("openai_compatible", "OpenAI 兼容接口"),
    ("ollama", "Ollama 本地服务"),
    ("custom", "自定义"),
]


class ProviderConfigDialog(QDialog):
    def __init__(self, vm: ProviderViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._current: ProviderConfig | None = None
        self.setWindowTitle("模型 Provider 配置")
        self.setMinimumSize(720, 480)

        root = QVBoxLayout(self)
        body = QHBoxLayout()
        body.setSpacing(16)
        root.addLayout(body, 1)

        # ---- 左：Provider 列表 ----
        left = QVBoxLayout()
        left_title = QLabel("已配置 Provider")
        left_title.setObjectName("panelTitle")
        self._list = QListWidget()
        self._list.itemSelectionChanged.connect(self._on_select_provider)
        self._new_btn = QPushButton("＋ 新建 Provider")
        self._new_btn.clicked.connect(self._on_new)
        left.addWidget(left_title)
        left.addWidget(self._list, 1)
        left.addWidget(self._new_btn)
        left_widget = QWidget()
        left_widget.setLayout(left)
        left_widget.setFixedWidth(200)
        body.addWidget(left_widget)

        # ---- 右：表单 ----
        form_box = QVBoxLayout()
        form_box.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(10)

        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("例如：OpenAI 官方 / 本地 Ollama")
        form.addRow(QLabel("名称"), self._name_edit)

        self._type_combo = QComboBox()
        for _code, label in _PROVIDER_TYPES:
            self._type_combo.addItem(label)
        form.addRow(QLabel("类型"), self._type_combo)

        self._url_edit = QLineEdit()
        self._url_edit.setPlaceholderText("https://api.example.com/v1")
        # 填完地址自动扫一次（模型框空着时才扫，避免每改一个字就发请求）
        self._url_edit.editingFinished.connect(self._maybe_auto_scan)
        form.addRow(QLabel("接口地址"), self._url_edit)

        # 一键接入本地模型：探测 LM Studio / Ollama / llama.cpp
        self._detect_btn = QPushButton("🔍 检测本地模型服务")
        self._detect_btn.setObjectName("ghost")
        self._detect_btn.setToolTip(
            "自动探测本机 LM Studio(1234) / Ollama(11434) / llama.cpp(8080) 并填入地址"
        )
        self._detect_btn.clicked.connect(self._on_detect_local)
        form.addRow(QLabel(""), self._detect_btn)

        self._key_edit = QLineEdit()
        self._key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_edit.setPlaceholderText("sk-…（本地服务可留空）")
        form.addRow(QLabel("API Key"), self._key_edit)

        # 默认模型：填完地址点「扫描模型」，从服务端真实返回的列表里选
        model_row = QHBoxLayout()
        self._model_combo = QComboBox()
        self._model_combo.setEditable(True)
        self._model_combo.setPlaceholderText("模型 ID，可点右侧「扫描模型」")
        self._scan_btn = QPushButton("扫描模型")
        self._scan_btn.setObjectName("ghost")
        self._scan_btn.setToolTip("用当前接口地址拉取可用模型列表，选一个作为默认模型")
        self._scan_btn.clicked.connect(self._on_scan_models)
        model_row.addWidget(self._model_combo, 1)
        model_row.addWidget(self._scan_btn)
        form.addRow(QLabel("默认模型"), model_row)

        self._enabled_check = QCheckBox("启用该 Provider")
        self._enabled_check.setChecked(True)
        form.addRow(self._enabled_check)

        form_box.addLayout(form)

        # ---- 连接测试区 ----
        self._test_status = QLabel("尚未测试连接。")
        self._test_status.setObjectName("muted")
        self._test_status.setWordWrap(True)
        self._test_detail = QLabel("")
        self._test_detail.setObjectName("mutedSmall")
        self._test_detail.setWordWrap(True)
        form_box.addWidget(self._test_status)
        form_box.addWidget(self._test_detail)

        test_row = QHBoxLayout()
        self._test_btn = QPushButton("测试连接")
        self._test_btn.clicked.connect(self._on_test)
        self._cancel_test_btn = QPushButton("取消测试")
        self._cancel_test_btn.setObjectName("ghost")
        self._cancel_test_btn.clicked.connect(self._vm.cancel_connection_test)
        self._cancel_test_btn.setVisible(False)
        test_row.addWidget(self._test_btn)
        test_row.addWidget(self._cancel_test_btn)
        test_row.addStretch(1)
        form_box.addLayout(test_row)

        form_box.addStretch(1)

        bottom_row = QHBoxLayout()
        self._error_label = QLabel("")
        self._error_label.setObjectName("formError")
        bottom_row.addWidget(self._error_label, 1)
        self._save_btn = QPushButton("保存配置")
        self._save_btn.setObjectName("primary")
        self._save_btn.clicked.connect(self._on_save)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        bottom_row.addWidget(close_btn)
        bottom_row.addWidget(self._save_btn)
        form_box.addLayout(bottom_row)

        form_widget = QWidget()
        form_widget.setLayout(form_box)
        body.addWidget(form_widget, 1)

        # ---- ViewModel 接线 ----
        self._vm.test_started.connect(self._on_test_started)
        self._vm.test_finished.connect(self._on_test_finished)
        self._vm.provider_saved.connect(self._on_provider_saved)
        self._vm.save_failed.connect(
            lambda err: self._error_label.setText(f"保存失败：{err}")
        )
        self._vm.local_servers_detected.connect(self._on_local_servers_detected)
        self._vm.local_detection_failed.connect(self._on_local_detection_failed)
        self._vm.models_scanning.connect(self._on_models_scanning)
        self._vm.models_scanned.connect(self._on_models_scanned)
        self._vm.model_scan_failed.connect(self._on_model_scan_failed)

        #: 上次扫描过的地址——同一地址不重复自动扫
        self._last_scanned_url = ""
        self._reload_list()

    # ------------------------------------------------------------------
    # 扫描模型（填完地址 → 拿到真实模型列表 → 选择）
    # ------------------------------------------------------------------
    def _on_scan_models(self) -> None:
        url = self._url_edit.text().strip()
        if not url:
            self._error_label.setText("请先填写接口地址，再扫描模型")
            self._url_edit.setFocus()
            return
        self._error_label.setText("")
        self._last_scanned_url = url
        self._vm.scan_models(self._collect_config())

    def _maybe_auto_scan(self) -> None:
        """地址填完自动扫一次（仅当模型框还空着，且这个地址没扫过）。"""
        url = self._url_edit.text().strip()
        if not url or self._model_combo.currentText().strip():
            return
        if url == self._last_scanned_url:
            return
        self._last_scanned_url = url
        self._vm.scan_models(self._collect_config())

    def _on_models_scanning(self) -> None:
        self._scan_btn.setEnabled(False)
        self._scan_btn.setText("扫描中…")
        self._test_status.setText("正在从该地址拉取模型列表…")
        self._test_detail.setText("")

    def _on_models_scanned(self, models: list) -> None:
        self._scan_btn.setEnabled(True)
        self._scan_btn.setText("扫描模型")
        names = [str(m).strip() for m in models if str(m).strip()]
        if not names:
            self._test_status.setText("✗ 该地址没有返回任何模型")
            self._test_detail.setText(
                "服务端可能还没加载模型：Ollama 先 `ollama pull`，"
                "LM Studio 先加载模型；地址要写到 /v1。"
            )
            return
        current = self._model_combo.currentText().strip()
        self._model_combo.clear()
        self._model_combo.addItems(names)
        if current in names:
            self._model_combo.setCurrentText(current)
        else:
            self._model_combo.setCurrentIndex(0)
        self._test_status.setText(
            f"✓ 发现 {len(names)} 个模型，请在「默认模型」里选择"
        )
        preview = "、".join(names[:12])
        if len(names) > 12:
            preview += " …"
        self._test_detail.setText(f"可选：{preview}")

    def _on_model_scan_failed(self, error: str) -> None:
        self._scan_btn.setEnabled(True)
        self._scan_btn.setText("扫描模型")
        self._test_status.setText(f"✗ 扫描失败：{error}")
        self._test_detail.setText(
            "请检查接口地址（要写到 /v1）、API Key，以及模型服务是否已启动。"
        )

    # ------------------------------------------------------------------
    # 本地模型服务探测
    # ------------------------------------------------------------------
    def _on_detect_local(self) -> None:
        self._detect_btn.setEnabled(False)
        self._detect_btn.setText("检测中…")
        self._test_status.setText("正在探测本机模型服务…")
        self._vm.detect_local_servers()

    def _on_local_servers_detected(self, servers: list) -> None:
        self._detect_btn.setEnabled(True)
        self._detect_btn.setText("🔍 检测本地模型服务")
        if not servers:
            self._test_status.setText("✗ 没有探测到本地模型服务")
            self._test_detail.setText(
                "请确认 LM Studio / Ollama 已启动并已加载模型"
                "（LM Studio 默认 http://127.0.0.1:1234/v1，"
                "Ollama 默认 http://127.0.0.1:11434/v1）。"
            )
            return
        server = servers[0]
        self._url_edit.setText(server.base_url)
        type_index = next(
            (i for i, (code, _) in enumerate(_PROVIDER_TYPES) if code == server.provider_type),
            0,
        )
        self._type_combo.setCurrentIndex(type_index)
        if not self._name_edit.text().strip():
            self._name_edit.setText(f"{server.name}（本地）")
        if server.models:
            self._model_combo.clear()
            self._model_combo.addItems(list(server.models))
            self._model_combo.setCurrentIndex(0)
            self._test_status.setText(f"✓ 探测到 {server.name}")
            self._test_detail.setText(
                f"地址 {server.base_url} · 可用模型 {len(server.models)} 个："
                f"{', '.join(server.models)}"
            )
        else:
            self._test_status.setText(f"✓ 探测到 {server.name}（暂无已加载的模型）")
            self._test_detail.setText(f"地址 {server.base_url} · 请在服务端加载模型后再测试")
        # 探测到就直接保存并启用——用户点一次就能开始对话
        self._vm.save_provider(self._collect_config())

    def _on_local_detection_failed(self, error: str) -> None:
        self._detect_btn.setEnabled(True)
        self._detect_btn.setText("🔍 检测本地模型服务")
        self._test_status.setText(f"✗ 探测失败：{error}")
        self._test_detail.setText("请手动填写接口地址，或确认本地模型服务已启动。")

    # ------------------------------------------------------------------
    def _reload_list(self) -> None:
        self._list.blockSignals(True)
        self._list.clear()
        providers = self._vm.list_providers()
        for cfg in providers:
            item = QListWidgetItem(cfg.name or cfg.id)
            item.setData(Qt.ItemDataRole.UserRole, cfg.id)
            self._list.addItem(item)
        self._list.blockSignals(False)
        if providers and self._current is None:
            self._list.setCurrentRow(0)

    def _on_select_provider(self) -> None:
        items = self._list.selectedItems()
        if not items:
            return
        pid = items[0].data(Qt.ItemDataRole.UserRole)
        for cfg in self._vm.list_providers():
            if cfg.id == pid:
                self._fill_form(cfg)
                return

    def _fill_form(self, cfg: ProviderConfig) -> None:
        self._current = cfg
        self._name_edit.setText(cfg.name)
        type_index = next(
            (i for i, (code, _) in enumerate(_PROVIDER_TYPES) if code == cfg.provider_type), 0
        )
        self._type_combo.setCurrentIndex(type_index)
        self._url_edit.setText(cfg.base_url)
        self._key_edit.setText(cfg.api_key)
        self._model_combo.setCurrentText(cfg.model_id)
        self._enabled_check.setChecked(cfg.enabled)
        self._test_status.setText("尚未测试连接。")
        self._test_detail.setText("")

    def _on_new(self) -> None:
        self._current = None
        self._name_edit.clear()
        self._type_combo.setCurrentIndex(0)
        self._url_edit.clear()
        self._key_edit.clear()
        self._model_combo.clear()
        # 可编辑下拉框 clear() 只清选项，输入框里的旧文字还在——不清掉的话
        # 「新建 Provider → 填地址」会被判成"已有模型"，自动扫描就不触发了
        self._model_combo.setCurrentIndex(-1)
        self._model_combo.clearEditText()
        self._enabled_check.setChecked(True)
        self._test_status.setText("尚未测试连接。")
        self._test_detail.setText("")
        self._name_edit.setFocus()

    # ------------------------------------------------------------------
    def _collect_config(self) -> ProviderConfig:
        type_index = self._type_combo.currentIndex()
        base = self._current
        return ProviderConfig(
            id=base.id if base else "",
            name=self._name_edit.text().strip() or "未命名 Provider",
            provider_type=_PROVIDER_TYPES[type_index][0],
            base_url=self._url_edit.text().strip(),
            api_key=self._key_edit.text().strip(),
            model_id=self._model_combo.currentText().strip(),
            enabled=self._enabled_check.isChecked(),
        )

    def _on_test(self) -> None:
        self._error_label.setText("")
        self._vm.start_connection_test(self._collect_config())

    def _on_test_started(self) -> None:
        self._test_btn.setEnabled(False)
        self._test_btn.setText("测试中…")
        self._cancel_test_btn.setVisible(True)
        self._test_status.setText("正在连接…（可随时取消，UI 不会卡住）")

    def _on_test_finished(self, result) -> None:
        self._test_btn.setEnabled(True)
        self._test_btn.setText("测试连接")
        self._cancel_test_btn.setVisible(False)
        if result.cancelled:
            self._test_status.setText("测试已取消。")
            self._test_detail.setText("")
            return
        if result.ok:
            self._test_status.setText(f"✓ {result.message}")
            self._test_detail.setText(
                f"延迟 {result.latency_ms:.0f}ms · 可用模型 {len(result.model_list)} 个："
                f"{', '.join(result.model_list) or '（无）'}"
            )
            current = self._model_combo.currentText().strip()
            self._model_combo.clear()
            self._model_combo.addItems(result.model_list)
            if current:
                idx = self._model_combo.findText(current)
                self._model_combo.setCurrentIndex(idx if idx >= 0 else 0)
        else:
            self._test_status.setText(f"✗ {result.message}")
            self._test_detail.setText("请检查接口地址、密钥与本地服务状态。")

    # ------------------------------------------------------------------
    def _on_save(self) -> None:
        self._error_label.setText("")
        self._save_btn.setEnabled(False)
        self._save_btn.setText("保存中…")
        self._vm.save_provider(self._collect_config())

    def _on_provider_saved(self, cfg: ProviderConfig) -> None:
        self._save_btn.setEnabled(True)
        self._save_btn.setText("保存配置")
        self._current = cfg
        self._reload_list()
        # 重新选中刚保存的项
        for row in range(self._list.count()):
            item = self._list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == cfg.id:
                self._list.setCurrentRow(row)
                break
