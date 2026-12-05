"""Provider 管理 ViewModel：状态订阅 + 连接测试。"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from nexus_ai.ui.async_runner import AsyncRunner
from nexus_ai.ui.viewmodels.interfaces import (
    ConnectionTestResult,
    ProviderConfig,
    ProviderService,
    ProviderStatus,
)


class ProviderViewModel(QObject):
    status_changed = Signal(object)            # ProviderStatus
    test_started = Signal()
    test_finished = Signal(object)             # ConnectionTestResult
    provider_saved = Signal(object)            # ProviderConfig
    save_failed = Signal(str)
    local_servers_detected = Signal(list)      # list[LocalServer]
    local_detection_failed = Signal(str)
    models_scanning = Signal()
    models_scanned = Signal(list)              # list[str] 该地址下真实可用的模型
    model_scan_failed = Signal(str)

    def __init__(self, service: ProviderService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._service = service
        self._runner = AsyncRunner(self)
        self.current_test_id: str | None = None
        self.status: ProviderStatus = ProviderStatus()
        # 订阅 Provider 状态推送（回调可能来自任意线程，靠信号 marshal）
        service.subscribe_status(self._on_service_status)
        self.status = service.get_status()

    def _on_service_status(self, status: ProviderStatus) -> None:
        """记录最新状态再广播。

        状态可能在订阅者接上之前就变了（例如后台探活很快连上），
        所以这里先把最新状态存下来——晚到的订阅者读 ``self.status``
        就能拿到真值，而不是永远停在 "disconnected"。
        """
        self.status = status
        self.status_changed.emit(status)

    # ------------------------------------------------------------------
    def list_providers(self) -> list[ProviderConfig]:
        return self._service.list_providers()

    def refresh_status(self) -> None:
        self.status = self._service.get_status()
        self.status_changed.emit(self.status)

    def save_provider(self, config: ProviderConfig) -> None:
        self._runner.run(
            lambda: self._service.save_provider(config),
            on_success=self.provider_saved.emit,
            on_error=self.save_failed.emit,
        )

    # ------------------------------------------------------------------
    def start_connection_test(self, config: ProviderConfig) -> None:
        if self.current_test_id is not None:
            return  # 已有测试进行中
        self.test_started.emit()
        self.current_test_id = self._service.test_connection(config, self._on_result)

    def cancel_connection_test(self) -> None:
        if self.current_test_id is not None:
            self._service.cancel_test(self.current_test_id)

    # ------------------------------------------------------------------
    # 扫描模型（填完接口地址就能选模型）
    # ------------------------------------------------------------------
    def scan_models(self, config: ProviderConfig, *, timeout: float = 8.0) -> None:
        """按当前接口地址拉取模型列表（后台执行，结果经信号回到 GUI 线程）。"""
        fetch = getattr(self._service, "fetch_models", None)
        if not callable(fetch):
            self.model_scan_failed.emit("当前服务实现不支持扫描模型")
            return
        self.models_scanning.emit()
        self._runner.run(
            lambda: fetch(config, timeout=timeout),
            on_success=self.models_scanned.emit,
            on_error=lambda err: self.model_scan_failed.emit(str(err)),
        )

    # ------------------------------------------------------------------
    # 本地模型服务探测
    # ------------------------------------------------------------------
    def detect_local_servers(self, timeout: float = 2.0) -> None:
        """探测本机模型服务（异步，结果经信号回到 GUI 线程）。"""
        detect = getattr(self._service, "detect_local_servers", None)
        if not callable(detect):
            self.local_detection_failed.emit("当前服务实现不支持本地探测")
            return
        self._runner.run(
            lambda: detect(timeout=timeout),
            on_success=self.local_servers_detected.emit,
            on_error=lambda err: self.local_detection_failed.emit(str(err)),
        )

    def _on_result(self, result: ConnectionTestResult) -> None:
        self.current_test_id = None
        self.test_finished.emit(result)
