"""工厂与优雅降级测试。

验收要求：没装 sounddevice / 缺模型的环境里，
``import nexus_ai.services.voice``、``create_voice_service()`` 都必须成功，
``is_available()`` 返回 False，且不抛异常。
"""

from __future__ import annotations

import importlib

from tests.voice.support import CallbackCollector, UnavailableBackend

from nexus_ai.services.voice import create_voice_service
from nexus_ai.services.voice.asr import asr_model_dir, model_hint, probe_asr
from nexus_ai.services.voice.service import VoiceServiceImpl


class TestFactory:
    def test_module_imports_without_optional_dependencies(self):
        module = importlib.import_module("nexus_ai.services.voice")
        assert module.VoiceServiceImpl is VoiceServiceImpl
        assert callable(module.create_voice_service)

    def test_factory_returns_service_without_raising(self):
        service = create_voice_service()
        assert isinstance(service, VoiceServiceImpl)
        assert isinstance(service.is_available(), bool)

    def test_factory_service_satisfies_ui_protocol(self):
        from nexus_ai.ui.viewmodels.interfaces import VoiceService

        assert isinstance(create_voice_service(), VoiceService)

    def test_registry_can_probe_voice_slot(self):
        """runtime.registry 约定探测 ``create_voice_service``。"""
        from nexus_ai.runtime.registry import ServiceRegistry

        registry = ServiceRegistry()
        services = registry.build_services()
        report = next(r for r in registry.reports if r.slot == "voice")
        assert report.source in ("real", "mock")
        assert services.voice is not None

    def test_availability_reason_is_actionable(self):
        service = create_voice_service()
        ok, reason = service.availability()
        if not ok:
            assert reason, "不可用时必须给出原因"
            assert "pip install" in reason or "模型" in reason or "设备" in reason


class TestDegradation:
    def test_unavailable_asr_reports_install_hint(self):
        backend, reason = probe_asr()
        if backend is not None:
            assert reason == ""
            return
        assert reason
        assert "pip install" in reason or "模型" in reason

    def test_model_hint_points_at_app_data_dir(self):
        hint = model_hint()
        assert str(asr_model_dir()) in hint
        assert "pip install faster-whisper" in hint

    def test_start_listening_returns_hint_without_exception(self):
        service = VoiceServiceImpl(UnavailableBackend("请执行 pip install faster-whisper"))
        callbacks = CallbackCollector()
        result = service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        assert result != ""
        assert "pip install" in result
        assert callbacks.error_event.wait(5.0)
        assert "pip install" in callbacks.errors[0]

    def test_close_is_safe_when_idle(self):
        service = create_voice_service()
        service.close()  # 不应抛异常
        service.close()
