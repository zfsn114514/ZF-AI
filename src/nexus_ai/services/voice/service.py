"""``VoiceServiceImpl`` —— 实现 UI 契约 ``VoiceService`` 协议。

流水线::

    音频回调(PortAudio 线程, 只做拷贝入队)
        → queue → 流水线线程(唯一) → VAD(能量+过零率)
            → 说话中每 ≥0.3s 新音频 → backend.partial → on_partial(文本或 "…" 实时提示)
            → 静音 0.8s / 超时 60s / stop → 整段识别 → on_final
            → 静音自动断句后自动结束录音（无需用户点停止）

朗读（speak）::

    speak(text) → 后台线程：按标点切句 → 逐句合成 → 逐句播放（边合成边出声）
        → 新 speak() 会打断上一段（barge-in）

关键语义
--------
* 已在聆听时 ``start_listening`` 返回 ``""``（幂等，不重复启动）。
* 启动失败（缺模型/缺麦克风）时返回**可操作提示文本**，并异步 ``on_error``。
* ``stop_listening`` 立即停止采集（不阻塞、不 join），已在途识别在后台
  正常收尾并照常投递 ``on_final``。
* 所有回调均从后台线程发起；识别与播放绝不占用 GUI 线程。
"""

from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from typing import Any, Callable, Protocol, Sequence

from .asr import ASRBackend, model_hint, probe_asr
from .audio_utils import frame_level, to_int16_bytes
from .player import AudioPlayer, create_default_player
from .recorder import (
    MicrophoneRecorder,
    RecorderConfig,
    RecorderUnavailableError,
    probe_input_device,
)
from .tts import (
    TTSBackend,
    TTS_INSTALL_HINT,
    TTSOptions,
    create_default_tts,
    create_tts_from_settings,
    split_sentences,
)
from .vad import VAD, SILENCE, SPEECH, SPEECH_END, SPEECH_START

PartialCallback = Callable[[str], None]
FinalCallback = Callable[[str], None]
ErrorCallback = Callable[[str], None]
DoneCallback = Callable[[], None]
#: 麦克风电平回调（0..1），用于界面上的语音球指示
LevelCallback = Callable[[float], None]

_SENTINEL = object()

logger = logging.getLogger(__name__)

#: 最长录音时长硬上限（秒）——防止忘记关导致无限录音
MAX_SESSION_S = 60.0
#: 持续聆听（实时语音模式）的时长上限（秒）
CONTINUOUS_MAX_SESSION_S = 1800.0
#: 静音多久判定一句话结束（秒）
SILENCE_END_S = 0.8
#: partial 之间至少新增的音频量（秒）
_MIN_NEW_AUDIO_S = 0.3
#: 单句话最长录音时长（秒）——VAD 被环境噪声卡在 speech 时也要强制断句
MAX_UTTERANCE_S = 10.0
#: 实时提示点号每多少秒增加一个
_DOT_PERIOD_S = 0.3
_MAX_DOTS = 20
#: 朗读失败原因保留多久（秒）——界面 400ms 轮询一次，够它拿到并弹提示
_SPEECH_FAILURE_TTL_S = 30.0


class RecorderLike(Protocol):
    """服务对采集器的最小要求（``MicrophoneRecorder`` 与测试替身均满足）。"""

    def start(self, on_frame: Callable[[Sequence[float]], None], on_error) -> None: ...

    def stop(self) -> None: ...


class _Pipeline:
    """单次聆听会话的流水线线程。"""

    def __init__(
        self,
        backend: ASRBackend | None,
        *,
        recorder: RecorderLike | None,
        vad: VAD,
        sample_rate: int,
        partial_interval_s: float,
        max_session_s: float,
        on_partial: PartialCallback,
        on_final: FinalCallback,
        on_error: ErrorCallback,
        on_auto_stop: Callable[[], None] | None = None,
        on_finished: Callable[["_Pipeline"], None] | None = None,
        continuous: bool = False,
    ) -> None:
        self.backend = backend
        self.recorder = recorder
        self.vad = vad
        self.sample_rate = sample_rate
        self.partial_interval_s = partial_interval_s
        self.max_session_s = max_session_s
        self.on_partial = on_partial
        self.on_final = on_final
        self.on_error = on_error
        self.on_auto_stop = on_auto_stop
        self.on_finished = on_finished
        #: 持续聆听：说完一句后不停下来，继续等下一句
        self.continuous = continuous

        self.queue: queue.SimpleQueue = queue.SimpleQueue()
        self.stop_requested = threading.Event()
        self.done = threading.Event()
        self.thread = threading.Thread(
            target=self._run,
            daemon=True,
            name=f"nexus-voice-{uuid.uuid4().hex[:6]}",
        )
        self._speech: list[float] = []
        self._started_at = 0.0

    # -- 供音频回调 / 服务调用（非阻塞） -----------------------------------

    def push_frame(self, frame: Sequence[float]) -> None:
        self.queue.put(("frame", frame))

    def push_error(self, message: str) -> None:
        self.queue.put(("error", message))

    def close(self) -> None:
        """投递结束哨兵：流水线处理完剩余帧并收尾后退出。"""
        self.queue.put(_SENTINEL)

    # -- 主循环 ------------------------------------------------------------

    def _run(self) -> None:
        try:
            self._loop()
        finally:
            self.done.set()
            if self.on_finished is not None:
                try:
                    self.on_finished(self)
                except Exception:
                    pass

    def _loop(self) -> None:
        last_partial_at = 0.0
        last_partial_samples = 0
        empty_grace = 20  # stop 后最多再等 20×50ms=1s，等待哨兵与尾帧
        empty_streak = 0
        self._started_at = time.monotonic()

        while True:
            try:
                item = self.queue.get(timeout=0.05)
            except queue.Empty:
                if self.stop_requested.is_set():
                    empty_streak += 1
                    if empty_streak >= empty_grace:
                        # 哨兵迟迟未到（异常路径）：兜底收尾退出
                        self._finalize_pending()
                        break
                continue
            empty_streak = 0

            if item is _SENTINEL:
                self._finalize_pending()
                break

            kind, payload = item
            if kind == "error":
                self.on_error(payload)
                continue

            now = time.monotonic()
            verdict = self.vad.feed(to_int16_bytes(payload))

            if verdict == SPEECH_START:
                self._speech = []
                _safe_reset(self.backend)
            if verdict in (SPEECH_START, SPEECH) or (self._speech and verdict == SILENCE):
                self._speech.extend(payload)

            # 实时提示：识别文本优先，没有文本时给出累积的 "…" 音量提示
            if verdict in (SPEECH_START, SPEECH):
                new_samples = len(self._speech) - last_partial_samples
                if (
                    new_samples >= int(_MIN_NEW_AUDIO_S * self.sample_rate)
                    and now - last_partial_at >= self.partial_interval_s
                ):
                    text = _safe_call(self.backend.partial, self._speech)
                    if not text:
                        text = _dots(len(self._speech) / self.sample_rate)
                    self.on_partial(text)
                    last_partial_at = now
                    last_partial_samples = len(self._speech)

            # 环境噪声/连续说话可能让 VAD 一直停在 speech，永远等不到
            # SPEECH_END。这里给单句话一个硬上限，到点强制识别并收尾，
            # 保证用户说完最多 10 秒内一定会有回复，而不是卡到 60 秒。
            if (
                self._speech
                and len(self._speech) / self.sample_rate >= MAX_UTTERANCE_S
            ):
                self._finalize_pending()
                self.vad.reset()
                if self.continuous:
                    self._speech = []
                    continue
                self._auto_stop()
                break

            if verdict == SPEECH_END:
                # 静音 0.8s：自动断句 → 识别 → 自动结束录音
                self._finalize_pending()
                if self.continuous:
                    # 持续聆听模式：说完一句继续等下一句
                    self._speech = []
                    continue
                self._auto_stop()
                break

            if now - self._started_at >= self.max_session_s:
                # 硬上限：一次性聆听 60 秒；持续聆听（实时语音模式）给 30 分钟
                limit = self.max_session_s
                message = "录音已达最长时长（60 秒），已自动结束"
                if self.continuous:
                    limit = CONTINUOUS_MAX_SESSION_S
                    message = "语音对话已达最长时长（30 分钟），已自动结束"
                if now - self._started_at >= limit:
                    self._finalize_pending()
                    self.on_error(message)
                    self._auto_stop()
                    break

    def _finalize_pending(self) -> None:
        """把尚未结束的语句识别为 final。"""
        if not self._speech:
            return
        pcm = self._speech
        self._speech = []
        text = _safe_call(self.backend.transcribe_segment, pcm)
        _safe_reset(self.backend)
        if text:
            self.on_final(text)

    def _auto_stop(self) -> None:
        """静音/超时自动结束：停止采集并复位服务状态。"""
        recorder = self.recorder
        if recorder is not None:
            try:
                recorder.stop()
            except Exception:
                pass
        if self.on_auto_stop is not None:
            try:
                self.on_auto_stop()
            except Exception:
                pass


def _dots(duration_s: float) -> str:
    """实时状态提示：按说话时长累积的省略号。"""
    count = int(duration_s / _DOT_PERIOD_S)
    return "." * max(1, min(_MAX_DOTS, count))


def _safe_call(func, pcm: Sequence[float]) -> str:
    """识别异常一律吞掉返回空串，绝不把异常抛给 UI。"""
    if func is None:
        return ""
    try:
        return func(pcm) or ""
    except Exception:
        return ""


def _safe_reset(backend: object | None) -> None:
    """通知支持流式状态的识别后端：这句话结束了。"""
    reset = getattr(backend, "reset", None)
    if callable(reset):
        try:
            reset()
        except Exception:
            pass


class VoiceServiceImpl:
    """``VoiceService`` 协议的真实实现。"""

    def __init__(
        self,
        backend: ASRBackend | None = None,
        *,
        recorder_factory: Callable[[], RecorderLike] | None = None,
        recorder_config: RecorderConfig | None = None,
        partial_interval_s: float = 0.3,
        prefer_backend: str | None = None,
        tts_backend: TTSBackend | None = None,
        player: AudioPlayer | None = None,
        settings: Any | None = None,
        max_session_s: float = MAX_SESSION_S,
        silence_end_s: float = SILENCE_END_S,
    ) -> None:
        self._backend = backend
        self._prefer = prefer_backend
        #: 注入固定后端（测试替身）时永远用它，不随设置热切换
        self._asr_pinned = backend is not None
        self._backend_prefer = prefer_backend
        self._recorder_factory = recorder_factory or (
            lambda: MicrophoneRecorder(recorder_config or RecorderConfig())
        )
        # 注入了自定义采集器（如测试替身 / 远程音频源）时，不再探测本机麦克风
        self._probe_mic = recorder_factory is None
        self._recorder_config = recorder_config or RecorderConfig()
        self._partial_interval_s = partial_interval_s
        self._max_session_s = max_session_s
        self._silence_end_s = silence_end_s
        #: 注入了固定后端（测试替身）时永远用它；否则按设置动态构造
        self._tts = tts_backend
        self._tts_pinned = tts_backend is not None
        self._settings = settings
        self._player = player
        self._lock = threading.Lock()
        self._active = False
        self._listen_id: str | None = None
        self._pipeline: _Pipeline | None = None
        self._sessions: set[_Pipeline] = set()
        self._speak_id: str | None = None
        self._speak_cancel: threading.Event | None = None
        self._speak_thread: threading.Thread | None = None
        #: 气泡朗读的进度快照（界面轮询它画进度）
        self._speech: dict[str, object] = {}
        #: 最近一次朗读失败的原因（保留一会儿，界面轮询到就弹提示）
        self._speech_failure: dict[str, object] = {}

    # ------------------------------------------------------------------
    # VoiceService 协议：语音输入
    # ------------------------------------------------------------------

    def is_available(self) -> bool:
        ok, _reason = self.availability()
        return ok

    def availability(self) -> tuple[bool, str]:
        """``(是否可用, 原因)``。原因包含安装/下载指引，可直接展示给用户。"""
        backend, reason = self._ensure_backend()
        if backend is None:
            self._log_unavailable("语音识别", reason or model_hint())
            return (False, reason or model_hint())
        ok, backend_reason = backend.is_available()
        if not ok:
            self._log_unavailable("语音识别", backend_reason)
            return (False, backend_reason)
        if self._probe_mic:
            mic_ok, mic_reason = probe_input_device()
            if not mic_ok:
                self._log_unavailable("麦克风", mic_reason)
            return (mic_ok, mic_reason)
        return (True, "")

    @staticmethod
    def _log_unavailable(what: str, reason: str) -> None:
        """不可用原因写进日志——界面上的提示可能被忽略，日志不会。"""
        logger.warning("%s不可用：%s", what, reason or "未知原因")

    def tts_available(self) -> tuple[bool, str]:
        """``(朗读是否可用, 原因)``。

        与 :meth:`availability` **分开判断**：ASR 不可用（没装麦克风依赖）
        并不妨碍 TTS——Windows 自带语音引擎，开箱就能朗读。
        """
        backend = self._ensure_tts()
        if backend is None:
            return (False, TTS_INSTALL_HINT)
        ok, reason = backend.is_available()
        if not ok:
            return (False, reason or TTS_INSTALL_HINT)
        player = self._ensure_player()
        ok, player_reason = player.is_available()
        if not ok:
            return (False, f"音频播放不可用：{player_reason}")
        return (True, "")

    def start_listening(
        self,
        on_partial: PartialCallback,
        on_final: FinalCallback,
        on_error: ErrorCallback,
        *,
        continuous: bool = False,
        on_level: LevelCallback | None = None,
    ) -> str:
        """开始聆听。

        返回值语义：
        * 正常启动 → ``listen_id``（8 位十六进制）；
        * 已在聆听 → ``""``（幂等，对齐 Mock）；
        * 启动失败 → **可操作提示文本**（去哪下载、放哪个目录），同时异步
          ``on_error`` 投递同一条信息。

        Args:
            continuous: ``True`` 时**持续聆听**——一句话说完（静音判段）后
                不结束会话，而是接着听下一句，直到 ``stop_listening()``。
                实时语音模式需要它；普通的一次性语音输入用默认的 ``False``。
        """
        with self._lock:
            if self._active:
                # 语义对齐 Mock：已在聆听时拒绝，返回空串
                return ""
            self._active = True
            listen_id = uuid.uuid4().hex[:8]
            self._listen_id = listen_id

        backend, reason = self._ensure_backend()
        ok, reason = self.availability()
        pipeline = self._make_pipeline(
            backend if ok else None,
            on_partial=on_partial,
            on_final=on_final,
            on_error=on_error,
            listen_id=listen_id,
            continuous=continuous,
        )

        if not ok:
            self._reset_state()
            pipeline.thread.start()
            pipeline.push_error(reason)
            pipeline.close()
            return reason

        try:
            recorder = self._recorder_factory()
        except RecorderUnavailableError as exc:
            self._reset_state()
            pipeline.thread.start()
            pipeline.push_error(str(exc))
            pipeline.close()
            return str(exc)
        except Exception as exc:
            self._reset_state()
            pipeline.thread.start()
            pipeline.push_error(f"采集器创建失败: {exc}")
            pipeline.close()
            return f"采集器创建失败: {exc}"

        pipeline.recorder = recorder
        with self._lock:
            self._pipeline = pipeline
            self._sessions.add(pipeline)

        # 电平回调：从采集帧直接算 RMS（真实反映麦克风收到多少声音），
        # 按 ~25 次/秒节流，避免把 GUI 事件队列打满。
        last_level_at = 0.0

        def _frame_sink(frame: Sequence[float]) -> None:
            nonlocal last_level_at
            if on_level is not None:
                now = time.monotonic()
                if now - last_level_at >= 0.04:
                    last_level_at = now
                    try:
                        on_level(frame_level(frame))
                    except Exception:  # noqa: BLE001 - 电平只是装饰，不能影响采集
                        pass
            pipeline.push_frame(frame)

        pipeline.thread.start()
        try:
            recorder.start(_frame_sink, pipeline.push_error)
        except RecorderUnavailableError as exc:
            pipeline.push_error(str(exc))
            pipeline.close()
            self._reset_state()
            return str(exc)
        except Exception as exc:
            pipeline.push_error(f"麦克风启动失败: {exc}")
            pipeline.close()
            self._reset_state()
            return f"麦克风启动失败: {exc}"

        return listen_id

    def stop_listening(self) -> None:
        """立即停止采集并通知流水线收尾；不 join，保证 <100ms 返回。"""
        with self._lock:
            if not self._active:
                return
            self._active = False
            self._listen_id = None
            pipeline = self._pipeline
            self._pipeline = None
        if pipeline is None:
            return
        pipeline.stop_requested.set()
        recorder = pipeline.recorder
        if recorder is not None:
            try:
                recorder.stop()
            except Exception:
                pass
        pipeline.close()

    # ------------------------------------------------------------------
    # 朗读（自动朗读闭环）
    # ------------------------------------------------------------------

    def speak(
        self,
        text: str,
        *,
        voice: str = "",
        rate: int = 0,
        volume: int = 80,
        on_done: DoneCallback | None = None,
        on_error: ErrorCallback | None = None,
    ) -> str:
        """朗读一段文本，返回 ``speak_id``。

        * 长文本按标点切句，**边合成边播放**；
        * 新 ``speak()`` 会打断正在播放的上一段（barge-in）；
        * ``voice`` / ``rate`` / ``volume`` 决定音色与语速音量
          （``voice`` 为空 = 用系统默认音色）；
        * TTS 后端不可用 → 立即 ``on_error``（不阻塞），返回 ``""``；
        * 正常启动返回 ``speak_id``，播放完成后回调 ``on_done``。
        """
        if not text or not text.strip():
            return ""

        self.stop_speaking()  # barge-in：打断上一段

        backend = self._ensure_tts()
        if backend is None:
            if on_error:
                on_error(TTS_INSTALL_HINT)
            return ""
        ok, reason = backend.is_available()
        if not ok:
            if on_error:
                on_error(reason or TTS_INSTALL_HINT)
            return ""

        player = self._ensure_player()
        ok, player_reason = player.is_available()
        if not ok:
            if on_error:
                on_error(f"音频播放不可用：{player_reason}")
            return ""

        if volume <= 0:
            if on_error:
                on_error("朗读已静音，无法确认播放")
            return ""
        options = TTSOptions(voice=voice, rate=rate, volume=volume)
        speak_id = uuid.uuid4().hex[:8]
        cancel = threading.Event()
        with self._lock:
            self._speech = {
                "speak_id": speak_id,
                "phase": "starting",
                "index": 0,
                "total": 0,
                "started_at": time.monotonic(),
            }
            self._speech_failure = {}
        thread = threading.Thread(
            target=self._speak_loop,
            args=(speak_id, text, backend, player, cancel, options, on_done, on_error),
            daemon=True,
            name=f"nexus-tts-{speak_id}",
        )
        with self._lock:
            self._speak_id = speak_id
            self._speak_cancel = cancel
            self._speak_thread = thread
        thread.start()
        return speak_id

    def list_voices(self) -> list[str]:
        """列出可用的朗读音色（后端不支持时返回空列表）。"""
        backend = self._ensure_tts()
        if backend is None:
            return []
        lister = getattr(backend, "list_voices", None)
        if not callable(lister):
            return []
        try:
            return [str(v) for v in lister()]
        except Exception:  # noqa: BLE001 - 列举失败不该影响对话
            return []

    def synthesize(
        self,
        text: str,
        *,
        voice: str = "",
        rate: int = 0,
        volume: int = 80,
    ) -> bytes:
        """把文本合成为**音频字节**（不经过本机扬声器）。

        网页端「朗读这条回复」用：浏览器拿到 WAV 自己播，声音从用户
        当前这台设备出来——手机打开网页时也听得到。
        本地引擎一次合成整段；模型后端本来就按整段请求，行为一致。
        """
        text = (text or "").strip()
        if not text:
            return b""
        backend = self._ensure_tts()
        if backend is None:
            raise RuntimeError(TTS_INSTALL_HINT)
        ok, reason = backend.is_available()
        if not ok:
            raise RuntimeError(reason or TTS_INSTALL_HINT)
        options = TTSOptions(voice=voice or "", rate=int(rate or 0), volume=int(volume or 80)).clamped()
        chunks = [chunk for chunk in backend.synthesize(text, options) if chunk]
        return b"".join(chunks)

    def transcribe_pcm(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        """识别一段已采集好的 PCM（网页上传的录音走这里）。

        与麦克风实时链路共用同一个 ASR 后端选择逻辑，只是音频来源
        从本机声卡换成浏览器上传的字节。
        """
        samples = list(pcm or [])
        if not samples:
            return ""
        backend, reason = self._ensure_backend()
        if backend is None:
            raise RuntimeError(reason or model_hint())
        ok, backend_reason = backend.is_available()
        if not ok:
            raise RuntimeError(backend_reason or reason or model_hint())
        return str(backend.transcribe_segment(samples, sample_rate) or "").strip()

    def attach_settings(self, settings: Any) -> None:
        """接入设置服务，让「朗读引擎（系统 / 模型服务）」随设置生效。

        由装配层（``bootstrap._wire_cross_slot_dependencies``）调用；
        之后每次重建后端都会重新读一遍设置，**改完设置不需要重启**。
        """
        self._settings = settings
        self.refresh_tts()
        self.refresh_asr()

    def refresh_asr(self) -> None:
        """丢弃缓存的识别后端，下次聆听按最新设置重新选择。

        设置页切换「Streaming Paraformer / Vosk / Whisper」后调用；
        正在进行的会话不受影响，下一次开始语音对话生效。
        """
        if self._asr_pinned:
            return  # 测试注入的固定后端不参与热切换
        self._backend = None
        self._backend_prefer = None

    def refresh_tts(self) -> None:
        """丢弃已构造的 TTS 后端，下次朗读按最新设置重建。

        设置页保存引擎 / 地址 / 模型 / 音色后调用——否则用户改完设置
        还得重启应用才听得到变化（这正是"接入了却没反应"的典型来源）。
        """
        if self._tts_pinned:
            return  # 测试注入的固定后端不参与热切换
        self._tts = None

    def probe_tts(self, timeout_s: float = 8.0) -> tuple[bool, str, list[str]]:
        """诊断当前朗读引擎（设置页「检测服务」按钮）。

        Returns:
            ``(是否可用, 人话说明, 音色列表)``。模型引擎会真的发一次 HTTP 探活，
            因此能把"地址写错 / 端口没开 / Key 不对"直接说清楚。
        """
        backend = self._ensure_tts()
        if backend is None:
            return (False, TTS_INSTALL_HINT, [])
        probe = getattr(backend, "probe", None)
        if callable(probe):
            try:
                return probe(timeout_s)
            except Exception as exc:  # noqa: BLE001 - 诊断失败不该崩设置页
                return (False, f"{type(exc).__name__}: {exc}", [])
        ok, reason = backend.is_available()
        name = str(getattr(backend, "name", "") or "?")
        if ok:
            return (True, f"本机引擎 {name} 可用", self.list_voices())
        return (False, reason, [])

    @property
    def tts_backend_name(self) -> str:
        """当前朗读引擎标识（``sapi`` / ``pyttsx3`` / ``model`` / ``none``）。"""
        backend = self._ensure_tts()
        return str(getattr(backend, "name", "") or "none") if backend else "none"

    def stop_speaking(self) -> None:
        """打断当前朗读（幂等）。"""
        with self._lock:
            cancel = self._speak_cancel
            player = self._player
            self._speech = {}
        if cancel is not None:
            cancel.set()
        if player is not None:
            try:
                player.stop()
            except Exception:
                pass

    @property
    def is_speaking(self) -> bool:
        """当前是否正在朗读。"""
        thread = self._speak_thread
        return thread is not None and thread.is_alive()

    def speech_state(self) -> dict[str, Any]:
        """气泡朗读的进度快照，供界面轮询。

        返回 ``{running, speak_id, phase, index, total, elapsed}``：
        ``phase`` 为 ``starting`` / ``synthesizing`` / ``playing``，
        ``index`` / ``total`` 是「第几段 / 共几段」（模型后端按 ~120 字合并成段）。
        """
        with self._lock:
            state = dict(self._speech)
            failure = dict(self._speech_failure)
            if failure and time.monotonic() - float(failure.get("at", 0.0)) > _SPEECH_FAILURE_TTL_S:
                failure = {}
                self._speech_failure = {}
        if not state:
            if failure:
                # 失败也要让界面知道为什么，否则进度条只会静默消失
                return {
                    "running": False,
                    "speak_id": str(failure.get("speak_id", "")),
                    "phase": "failed",
                    "index": 0,
                    "total": 0,
                    "elapsed": 0.0,
                    "error": str(failure.get("message", "")),
                }
            return {
                "running": False,
                "speak_id": "",
                "phase": "idle",
                "index": 0,
                "total": 0,
                "elapsed": 0.0,
            }
        started = state.get("started_at")
        state["elapsed"] = (
            round(time.monotonic() - float(started), 1)
            if isinstance(started, (int, float))
            else 0.0
        )
        state.pop("started_at", None)
        state["running"] = True
        return state

    def _set_speech_progress(self, speak_id: str, phase: str, index: int, total: int) -> None:
        """更新进度（只对当前这次朗读生效，旧线程不许覆盖新朗读）。"""
        with self._lock:
            if self._speech.get("speak_id") == speak_id:
                started = self._speech.get("started_at", time.monotonic())
            else:
                started = time.monotonic()
            self._speech = {
                "speak_id": speak_id,
                "phase": phase,
                "index": int(index),
                "total": int(total),
                "started_at": started,
            }

    def _speak_loop(
        self,
        speak_id: str,
        text: str,
        backend: TTSBackend,
        player: AudioPlayer,
        cancel: threading.Event,
        options: TTSOptions,
        on_done: DoneCallback | None,
        on_error: ErrorCallback | None,
    ) -> None:
        try:
            # HTTP model backends pay setup/network overhead per request.
            # 模型后端：把句子合并成 ~120 字的段，既尽早出声，也能给出真实进度；
            # 本地引擎：逐句合成，第一句就能播。
            utterances = split_sentences(text) or [text]
            if getattr(backend, "name", "") == "model":
                merged: list[str] = []
                for sentence in utterances:
                    if merged and len(merged[-1]) + len(sentence) <= 120:
                        merged[-1] += sentence
                    else:
                        merged.append(sentence)
                utterances = merged
            total = len(utterances)
            for position, utterance in enumerate(utterances, 1):
                if cancel.is_set():
                    break
                self._set_speech_progress(speak_id, "synthesizing", position, total)
                played = False
                for chunk in backend.synthesize(utterance, options):
                    if cancel.is_set():
                        break
                    if chunk:
                        player.play(chunk)
                        played = True
                if not played and not cancel.is_set():
                    raise RuntimeError("未生成可播放的音频")
            if not cancel.is_set():
                self._set_speech_progress(speak_id, "playing", total, total)
                if on_done is not None:
                    on_done()
        except Exception as exc:
            message = f"朗读失败：{exc}"
            logger.warning("朗读失败（speak_id=%s）：%s", speak_id, exc, exc_info=True)
            with self._lock:
                self._speech_failure = {
                    "speak_id": speak_id,
                    "message": message,
                    "at": time.monotonic(),
                }
            if on_error is not None:
                on_error(message)
        finally:
            with self._lock:
                if self._speak_id == speak_id:
                    self._speak_id = None
                    self._speak_cancel = None
                    self._speak_thread = None
                if self._speech.get("speak_id") == speak_id:
                    self._speech = {}

    # ------------------------------------------------------------------
    # 诊断 / 生命周期
    # ------------------------------------------------------------------

    @property
    def listening(self) -> bool:
        with self._lock:
            return self._active

    @property
    def listen_id(self) -> str | None:
        with self._lock:
            return self._listen_id

    def pending_sessions(self) -> int:
        """仍在收尾（线程未退出）的会话数，用于泄漏检查。"""
        return sum(1 for s in self._sessions if not s.done.is_set())

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """等待全部后台会话线程退出。测试用。"""
        deadline = time.monotonic() + timeout
        for session in list(self._sessions):
            remaining = max(0.0, deadline - time.monotonic())
            if not session.done.wait(remaining):
                return False
        return True

    def close(self) -> None:
        """释放全部资源（供 registry 的 close_real_services 调用）。"""
        try:
            self.stop_listening()
        except Exception:
            pass
        try:
            self.stop_speaking()
        except Exception:
            pass
        self.wait_idle(timeout=2.0)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _make_pipeline(
        self,
        backend: ASRBackend | None,
        *,
        on_partial: PartialCallback,
        on_final: FinalCallback,
        on_error: ErrorCallback,
        listen_id: str,
        continuous: bool = False,
    ) -> _Pipeline:
        config = self._recorder_config
        frame_ms = max(1, config.frame_ms)
        silence_frames = max(1, round(self._silence_end_s * 1000 / frame_ms))
        vad = VAD(
            threshold=config.silence_threshold,
            min_speech_frames=3,
            silence_frames=silence_frames,
        )
        return _Pipeline(
            backend,
            recorder=None,
            vad=vad,
            sample_rate=config.sample_rate,
            partial_interval_s=self._partial_interval_s,
            max_session_s=self._max_session_s,
            on_partial=on_partial,
            on_final=on_final,
            on_error=on_error,
            on_auto_stop=self._on_auto_stop,
            on_finished=self._on_thread_finished,
            continuous=continuous,
        )

    def _on_auto_stop(self) -> None:
        """静音/超时自动结束后复位状态（UI 收到 final 后会取消勾选麦克风）。"""
        self._reset_state()

    def _reset_state(self) -> None:
        with self._lock:
            self._active = False
            self._listen_id = None
            self._pipeline = None

    def _ensure_backend(self) -> tuple[ASRBackend | None, str]:
        if self._asr_pinned:
            return self._backend, ""
        prefer = self._prefer
        if self._settings is not None:
            try:
                value = self._settings.get("voice.asr_backend", "")
                if isinstance(value, str) and value.strip():
                    prefer = value.strip().lower()
            except Exception:  # noqa: BLE001 - 设置读取失败不影响默认探测
                pass
        if self._backend is not None and self._backend_prefer == prefer:
            return self._backend, ""
        self._backend, reason = probe_asr(prefer=prefer)
        self._backend_prefer = prefer
        return self._backend, reason

    def _ensure_tts(self) -> TTSBackend | None:
        """按设置构造 TTS 后端（未接设置时退回本机引擎探测）。

        注意：选了「模型服务」却填错地址时，这里**不会**悄悄退回 SAPI——
        那样用户会以为模型生效了，实际听到的还是系统音。
        """
        if self._tts is None:
            self._tts = (
                create_tts_from_settings(self._settings)
                if self._settings is not None
                else create_default_tts()
            )
        return self._tts

    def _ensure_player(self) -> AudioPlayer:
        if self._player is None:
            self._player = create_default_player()
        return self._player

    def _on_thread_finished(self, pipeline: _Pipeline) -> None:
        self._sessions.discard(pipeline)


__all__ = ["VoiceServiceImpl", "RecorderLike"]
