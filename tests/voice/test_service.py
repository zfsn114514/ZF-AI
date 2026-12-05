"""VoiceServiceImpl 生命周期、线程契约与稳定性测试。"""

from __future__ import annotations

import threading
import time

import pytest

from tests.voice.support import (
    SCRIPTED_TEXT,
    CallbackCollector,
    ScriptedBackend,
    SyntheticRecorder,
    UnavailableBackend,
    make_long_speech,
    make_service,
    make_utterance,
    wait_for,
)

from nexus_ai.ui.viewmodels.interfaces import VoiceService
from nexus_ai.services.voice.recorder import RecorderUnavailableError
from nexus_ai.services.voice.service import VoiceServiceImpl


def test_implements_ui_voice_service_protocol():
    service = VoiceServiceImpl(UnavailableBackend())
    assert isinstance(service, VoiceService)


class TestLifecycle:
    def test_start_returns_listen_id_and_is_idempotent(self):
        service, _recorder = make_service(ScriptedBackend(), make_utterance())
        callbacks = CallbackCollector()
        first = service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        assert first
        second = service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        assert second == ""  # 语义对齐 Mock：已在聆听时返回空串
        assert service.listening
        service.stop_listening()
        service.wait_idle()

    def test_stop_when_not_listening_is_noop(self):
        service, _recorder = make_service(ScriptedBackend(), make_utterance())
        service.stop_listening()  # 不应抛异常
        assert not service.listening


class TestCallbackContract:
    def test_partial_then_final_delivered(self):
        service, _recorder = make_service(ScriptedBackend(), make_utterance())
        callbacks = CallbackCollector()
        service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        assert wait_for(callbacks.final_event), "应收到 final"
        service.stop_listening()
        service.wait_idle()

        assert callbacks.finals == [SCRIPTED_TEXT]
        assert callbacks.partials, "说话过程中应有 partial"
        assert all(p != SCRIPTED_TEXT or len(callbacks.partials) > 1 for p in callbacks.partials)

    def test_callbacks_never_run_on_main_thread(self):
        service, _recorder = make_service(ScriptedBackend(), make_utterance())
        callbacks = CallbackCollector()
        service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        assert wait_for(callbacks.final_event)
        service.stop_listening()
        service.wait_idle()

        main_thread = threading.get_ident()
        assert callbacks.threads
        assert all(tid != main_thread for tid in callbacks.threads)

    def test_partial_cadence_within_contract_window(self):
        """partial 应按节奏持续到来（约等于配置的 partial_interval）。

        用 6 倍速灌入（10ms/帧）模拟实时说话，partial_interval 设 0.1s，
        断言两次 partial 间隔落在合理窗口内。
        """
        pcm = make_long_speech(3.0)
        backend = ScriptedBackend(SCRIPTED_TEXT * 3)  # 足够长，partial 不会提前饱和
        service, _recorder = make_service(
            backend, pcm, partial_interval_s=0.1, frame_delay_s=0.01
        )
        callbacks = CallbackCollector()
        service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        assert wait_for(callbacks.first_partial, timeout=5.0)

        count_before = len(callbacks.partials)
        started = time.monotonic()
        deadline = started + 2.0
        while len(callbacks.partials) < count_before + 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        elapsed = time.monotonic() - started
        service.stop_listening()
        service.wait_idle()

        assert len(callbacks.partials) >= count_before + 2, "partial 应按节奏持续到来"
        assert elapsed < 1.2, f"两次 partial 用时 {elapsed:.2f}s，节奏过慢"

    def test_unavailable_backend_fires_error_from_background_thread(self):
        service = VoiceServiceImpl(UnavailableBackend("请执行 pip install faster-whisper"))
        callbacks = CallbackCollector()
        listen_id = service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        # 返回值携带可操作提示（不是 listen_id）
        assert listen_id != ""
        assert "pip install" in listen_id
        assert wait_for(callbacks.error_event)
        assert "pip install" in callbacks.errors[0]
        assert threading.get_ident() not in callbacks.threads
        assert not service.listening

    def test_recorder_failure_fires_error_not_exception(self):
        def bad_factory():
            raise RecorderUnavailableError("设备被占用")

        service = VoiceServiceImpl(ScriptedBackend(), recorder_factory=bad_factory)
        callbacks = CallbackCollector()
        listen_id = service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        assert listen_id != ""
        assert "设备被占用" in listen_id
        assert wait_for(callbacks.error_event)
        assert "设备被占用" in callbacks.errors[0]
        assert not service.listening


class TestStopSemantics:
    def test_stop_returns_within_100ms_and_delivers_final(self):
        # min_segment_samples=0：任何长度的在途音频都应产出 final
        backend = ScriptedBackend(min_segment_samples=0)
        pcm = make_long_speech(10.0)
        service, _recorder = make_service(
            backend, pcm, partial_interval_s=0.05, frame_delay_s=0.003
        )
        callbacks = CallbackCollector()
        service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        assert wait_for(callbacks.first_partial, timeout=5.0)

        start = time.perf_counter()
        service.stop_listening()
        elapsed_ms = (time.perf_counter() - start) * 1000
        assert elapsed_ms < 100, f"stop_listening 耗时 {elapsed_ms:.1f}ms，应 <100ms"

        # 在途识别正常收尾：未结束的语句仍给出 final
        assert wait_for(callbacks.final_event, timeout=8.0)
        assert callbacks.finals[-1] == SCRIPTED_TEXT
        assert service.wait_idle(timeout=5.0)

    def test_no_error_after_clean_stop(self):
        service, _recorder = make_service(ScriptedBackend(), make_utterance())
        callbacks = CallbackCollector()
        service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        wait_for(callbacks.final_event)
        service.stop_listening()
        service.wait_idle()
        assert callbacks.errors == []


class TestResourceStability:
    def test_20_start_stop_cycles_do_not_leak_threads(self):
        pcm = make_utterance(speech_s=0.4, silence_s=0.5)
        baseline_threads = threading.active_count()
        for cycle in range(20):
            service, _recorder = make_service(ScriptedBackend(), pcm)
            callbacks = CallbackCollector()
            listen_id = service.start_listening(
                callbacks.on_partial, callbacks.on_final, callbacks.on_error
            )
            assert listen_id, f"第 {cycle} 次启动失败"
            service.stop_listening()
            assert service.wait_idle(timeout=5.0), f"第 {cycle} 次线程未退出"
            assert service.pending_sessions() == 0

        deadline = time.monotonic() + 3.0
        while threading.active_count() > baseline_threads and time.monotonic() < deadline:
            time.sleep(0.05)
        assert threading.active_count() <= baseline_threads + 1, (
            f"线程泄漏: baseline={baseline_threads}, now={threading.active_count()}"
        )
