"""识别后端抽象。

* ``ParaformerBackend``：sherpa-onnx 的 Streaming Paraformer Bilingual（中英双语，
  流式 partial 最快，默认首选）。
* ``WhisperBackend``：faster-whisper（CTranslate2），模型 small，zh/en 自动。
* ``VoskBackend``：轻量离线备选，需要本地模型目录。
* 全部 **懒加载**：依赖缺失绝不影响模块 import；
  ``is_available()`` 返回 ``(bool, 原因)``，原因中包含安装/下载指引。
* 任何后端异常都转换为空文本/错误说明，**绝不抛异常给 UI**。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol, Sequence, runtime_checkable

from nexus_ai.core.config import CACHE_DIR_NAME, default_data_dir, get_app_paths

from .audio_utils import to_int16_bytes

WHISPER_MODEL = "small"
VOSK_MODEL_URL = "https://alphacephei.com/vosk/models"
PARAFORMER_MODEL_DIR = "sherpa-onnx-streaming-paraformer-bilingual-zh-en"
PARAFORMER_MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    f"{PARAFORMER_MODEL_DIR}.tar.bz2"
)
PARAFORMER_MODEL_FILES = ("tokens.txt", "encoder.int8.onnx", "decoder.int8.onnx")

#: 显式指定模型目录的环境变量（便携部署 / 特殊路径）
ENV_MODEL_DIR = "NEXUS_ASR_MODEL_DIR"


def asr_model_dir() -> Path:
    """ASR 模型目录（当前数据目录下）。"""
    return get_app_paths().cache_dir / "models" / "asr"


def asr_model_dirs() -> tuple[Path, ...]:
    """模型目录的**查找顺序**。

    模型是**共享资产**（几十 MB 的下载物），不应该只跟着当前数据目录走：
    测试用 ``NEXUS_AI_HOME`` 隔离出临时目录后，那里当然没有模型，
    "真实引擎联调"就会误判成"没装引擎"。所以顺序是：

    1. ``NEXUS_ASR_MODEL_DIR`` 显式指定；
    2. 当前数据目录下的模型目录；
    3. **默认用户目录**下的模型目录（忽略 ``NEXUS_AI_HOME``）。
    """
    dirs: list[Path] = []
    env_dir = os.environ.get(ENV_MODEL_DIR)
    if env_dir:
        dirs.append(Path(env_dir).expanduser())
    dirs.append(asr_model_dir())
    shared = default_data_dir() / CACHE_DIR_NAME / "models" / "asr"
    if shared not in dirs:
        dirs.append(shared)
    return tuple(dirs)


def model_hint() -> str:
    """模型缺失时给用户的可操作指引（去哪下载、放哪个目录）。"""
    target = asr_model_dir()
    return (
        "未找到语音识别模型。推荐 Streaming Paraformer Bilingual（中英双语、流式识别）："
        f"下载 {PARAFORMER_MODEL_URL} 并解压到 {target}；"
        "同时执行 pip install sherpa-onnx。"
        "也可以改用 Vosk 中文模型（"
        f"{VOSK_MODEL_URL}），"
        f"或执行 pip install faster-whisper 由程序自动下载到 {target / 'whisper'}。"
    )


class ASRError(RuntimeError):
    """识别失败（携带面向用户/日志的说明，不含堆栈）。"""


#: 中日韩表意文字的码点区间（用于去掉词间空格）
_CJK_RANGES: tuple[tuple[int, int], ...] = (
    (0x3400, 0x4DBF),   # 扩展 A
    (0x4E00, 0x9FFF),   # 基本区
    (0xF900, 0xFAFF),   # 兼容表意文字
    (0x20000, 0x2A6DF),  # 扩展 B
)


def _is_cjk(char: str) -> bool:
    """是否是中日韩表意文字。"""
    code = ord(char)
    return any(low <= code <= high for low, high in _CJK_RANGES)


def normalize_cjk_spacing(text: str) -> str:
    """去掉中文之间的空格。

    Vosk 的中文输出是**按词切分**的（"今晚 的 星空 像是 …"），
    直接填进输入框会很别扭。这里只在两边都是中日韩字符时删空格，
    英文单词之间的空格保持不动。
    """
    if not text:
        return ""
    out: list[str] = []
    for index, char in enumerate(text):
        if char == " " and 0 < index < len(text) - 1:
            if _is_cjk(text[index - 1]) and _is_cjk(text[index + 1]):
                continue
        out.append(char)
    return "".join(out).strip()


@runtime_checkable
class ASRBackend(Protocol):
    """识别后端最小契约。实现必须线程安全（同一实例只被一个流水线线程调用）。"""

    name: str

    def is_available(self) -> tuple[bool, str]:
        """返回 ``(是否可用, 面向用户的原因/指引)``。"""
        ...

    def transcribe_segment(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        """识别一段完整语句。失败返回空串（不抛异常）。"""
        ...

    def partial(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        """增量识别（正在说话时的中间结果）。默认退化为整段识别。"""
        ...


class ParaformerBackend:
    """sherpa-onnx Streaming Paraformer Bilingual（中英双语，流式）。

    与 Vosk 一样，一句话内复用同一个 ``OnlineStream``，只把新增音频喂进去；
    句末 ``input_finished()`` 后取最终结果。模型文件约 237 MB（int8）。
    """

    name = "streaming-paraformer"

    def __init__(self, model_path: str | Path | None = None, num_threads: int = 2) -> None:
        self._model_path = Path(model_path) if model_path else None
        self._num_threads = max(1, int(num_threads))
        self._recognizer: object | None = None
        self._stream: object | None = None
        self._fed_samples = 0
        self._stream_rate = 16000
        self._load_failed = False

    def _resolve_model_path(self) -> Path | None:
        candidates: list[Path] = []
        if self._model_path is not None:
            candidates.append(self._model_path)
        for root in asr_model_dirs():
            candidates.append(root / PARAFORMER_MODEL_DIR)
            try:
                candidates.extend(sorted(root.glob("sherpa-onnx-streaming-paraformer*")))
            except Exception:  # noqa: BLE001 - 目录不可读就当没有
                continue
        for path in candidates:
            if not path.is_dir():
                continue
            if all((path / name).is_file() for name in PARAFORMER_MODEL_FILES):
                return path
            if (
                (path / "tokens.txt").is_file()
                and (path / "encoder.onnx").is_file()
                and (path / "decoder.onnx").is_file()
            ):
                return path
        return None

    def is_available(self) -> tuple[bool, str]:
        try:
            import sherpa_onnx  # noqa: F401, PLC0415
        except Exception as exc:
            return (
                False,
                "ASR 后端 sherpa-onnx 未安装。请执行: pip install sherpa-onnx。原因: "
                + str(exc),
            )
        if self._resolve_model_path() is None:
            return (False, model_hint())
        if self._load_failed:
            return (False, "Streaming Paraformer 模型加载失败，请检查模型文件是否完整")
        return (True, "")

    def _ensure_recognizer(self) -> object | None:
        if self._recognizer is not None or self._load_failed:
            return self._recognizer
        path = self._resolve_model_path()
        if path is None:
            return None
        try:
            from sherpa_onnx import OnlineRecognizer  # noqa: PLC0415

            if (path / "encoder.int8.onnx").is_file():
                encoder = path / "encoder.int8.onnx"
                decoder = path / "decoder.int8.onnx"
            else:
                encoder = path / "encoder.onnx"
                decoder = path / "decoder.onnx"
            self._recognizer = OnlineRecognizer.from_paraformer(
                tokens=str(path / "tokens.txt"),
                encoder=str(encoder),
                decoder=str(decoder),
                num_threads=self._num_threads,
                sample_rate=16000,
                feature_dim=80,
                enable_endpoint_detection=False,
                decoding_method="greedy_search",
                provider="cpu",
            )
        except Exception:
            self._load_failed = True
            self._recognizer = None
        return self._recognizer

    def reset(self) -> None:
        """一句话结束/新一句话开始：丢弃旧流状态。"""
        self._stream = None
        self._fed_samples = 0

    def _ensure_stream(self, sample_rate: int) -> object | None:
        recognizer = self._ensure_recognizer()
        if recognizer is None:
            return None
        if self._stream is None or self._stream_rate != sample_rate:
            try:
                self._stream = recognizer.create_stream()
            except Exception:
                self._stream = None
                return None
            self._stream_rate = sample_rate
            self._fed_samples = 0
        return self._stream

    def _feed_new(self, pcm: Sequence[float], sample_rate: int) -> object | None:
        stream = self._ensure_stream(sample_rate)
        recognizer = self._recognizer
        if stream is None or recognizer is None:
            return None
        length = len(pcm)
        if length < self._fed_samples:
            self.reset()
            stream = self._ensure_stream(sample_rate)
            recognizer = self._recognizer
            if stream is None or recognizer is None:
                return None
        if length > self._fed_samples:
            try:
                stream.accept_waveform(sample_rate, list(pcm[self._fed_samples : length]))
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)
            except Exception:
                return None
            self._fed_samples = length
        return stream

    def partial(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        stream = self._feed_new(pcm, sample_rate)
        if stream is None or self._recognizer is None:
            return ""
        try:
            return normalize_cjk_spacing(str(self._recognizer.get_result(stream)))
        except Exception:
            return ""

    def transcribe_segment(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        stream = self._feed_new(pcm, sample_rate)
        recognizer = self._recognizer
        if stream is None or recognizer is None:
            return ""
        try:
            stream.input_finished()
            while recognizer.is_ready(stream):
                recognizer.decode_stream(stream)
            return normalize_cjk_spacing(str(recognizer.get_result(stream)))
        except Exception:
            return ""
        finally:
            self.reset()


class WhisperBackend:
    """faster-whisper 后端（lazy import，模型首次使用时自动下载）。"""

    name = "faster-whisper"

    def __init__(self, model_size: str = WHISPER_MODEL, device: str = "cpu") -> None:
        self._model_size = model_size
        self._device = device
        self._model: object | None = None
        self._load_failed = False
        self._download_root = asr_model_dir() / "whisper"

    def is_available(self) -> tuple[bool, str]:
        try:
            import faster_whisper  # noqa: F401, PLC0415
        except Exception as exc:
            return (
                False,
                "ASR 后端 faster-whisper 未安装。请执行: "
                "pip install faster-whisper （首次使用会自动下载 "
                f"{self._model_size} 模型到 {self._download_root}）。原因: {exc}",
            )
        if self._load_failed:
            return (False, "faster-whisper 模型加载失败，请检查磁盘空间与网络后重试")
        return (True, "")

    def _ensure_model(self) -> object | None:
        if self._model is not None or self._load_failed:
            return self._model
        try:
            from faster_whisper import WhisperModel  # noqa: PLC0415

            self._download_root.mkdir(parents=True, exist_ok=True)
            self._model = WhisperModel(
                self._model_size,
                device=self._device,
                compute_type="int8",
                download_root=str(self._download_root),
            )
        except Exception:
            self._load_failed = True
            self._model = None
        return self._model

    def transcribe_segment(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        model = self._ensure_model()
        if model is None:
            return ""
        try:
            segments, _info = model.transcribe(
                list(pcm),
                language=None,  # zh / en 自动
                beam_size=1,
                vad_filter=False,
                condition_on_previous_text=False,
            )
            return "".join(segment.text for segment in segments).strip()
        except Exception:
            return ""

    def partial(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        return self.transcribe_segment(pcm, sample_rate)


class VoskBackend:
    """Vosk 后端（流式 partial 友好），需要本地模型目录。"""

    name = "vosk"

    def __init__(self, model_path: str | Path | None = None) -> None:
        if model_path is None:
            model_path = os.environ.get("NEXUS_VOSK_MODEL") or str(
                asr_model_dir() / "vosk-model-small-cn"
            )
        self._model_path = Path(model_path)
        self._model: object | None = None
        #: 一句话内复用同一个 KaldiRecognizer；只把新增音频喂进去。
        #: 之前每次 partial 都新建识别器并重放整段音频，长句会越来越慢。
        self._recognizer: object | None = None
        self._fed_samples = 0
        self._recognizer_rate = 16000

    def _resolve_model_path(self) -> Path | None:
        """找到实际的模型目录。

        用户下载的版本目录名可能带版本号（``vosk-model-small-cn-0.22``），
        所以除了约定的名字，再在各个模型目录里找任意 ``vosk-model*`` 子目录。
        """
        if self._model_path.is_dir():
            return self._model_path
        for root in asr_model_dirs():
            try:
                for child in sorted(root.glob("vosk-model*")):
                    if child.is_dir():
                        return child
            except Exception:  # noqa: BLE001 - 目录不可读就当没有
                continue
        return None

    def is_available(self) -> tuple[bool, str]:
        try:
            import vosk  # noqa: F401, PLC0415
        except Exception as exc:
            return (
                False,
                "ASR 后端 vosk 未安装。请执行: pip install vosk。原因: " + str(exc),
            )
        if self._resolve_model_path() is None:
            return (False, model_hint())
        return (True, "")

    def _ensure_model(self) -> object | None:
        if self._model is not None:
            return self._model
        path = self._resolve_model_path()
        if path is None:
            return None
        try:
            from vosk import Model, SetLogLevel  # noqa: PLC0415

            SetLogLevel(-1)
            self._model = Model(str(path))
        except Exception:
            self._model = None
        return self._model

    def _ensure_recognizer(self, sample_rate: int) -> object | None:
        model = self._ensure_model()
        if model is None:
            return None
        if self._recognizer is None or self._recognizer_rate != sample_rate:
            try:
                from vosk import KaldiRecognizer  # noqa: PLC0415

                self._recognizer = KaldiRecognizer(model, sample_rate)
                self._recognizer_rate = sample_rate
                self._fed_samples = 0
            except Exception:
                self._recognizer = None
        return self._recognizer

    def reset(self) -> None:
        """一句话结束/新一句话开始：丢掉旧识别器，避免把两段音频接在一起。"""
        self._recognizer = None
        self._fed_samples = 0

    def _feed_new(self, pcm: Sequence[float], sample_rate: int) -> object | None:
        """只喂新音频；调用方传入的始终是同一句话的累计 PCM。"""
        recognizer = self._ensure_recognizer(sample_rate)
        if recognizer is None:
            return None
        length = len(pcm)
        if length < self._fed_samples:
            # 调用方换了新的一句话（PCM 变短），自动重开识别器。
            self.reset()
            recognizer = self._ensure_recognizer(sample_rate)
            if recognizer is None:
                return None
        if length > self._fed_samples:
            try:
                recognizer.AcceptWaveform(to_int16_bytes(pcm[self._fed_samples : length]))
            except Exception:
                return None
            self._fed_samples = length
        return recognizer

    def transcribe_segment(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        import json  # noqa: PLC0415

        recognizer = self._feed_new(pcm, sample_rate)
        if recognizer is None:
            return ""
        try:
            result = json.loads(recognizer.FinalResult())
            return normalize_cjk_spacing(str(result.get("text", "")))
        except Exception:
            return ""
        finally:
            self.reset()

    def partial(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        import json  # noqa: PLC0415

        recognizer = self._feed_new(pcm, sample_rate)
        if recognizer is None:
            return ""
        try:
            result = json.loads(recognizer.PartialResult())
            return normalize_cjk_spacing(str(result.get("partial", "")))
        except Exception:
            return ""


def create_default_backend(prefer: str | None = None) -> ASRBackend | None:
    """按优先级探测可用后端；都不可用时返回 ``None``。

    ``prefer``: ``"paraformer"`` | ``"vosk"`` | ``"whisper"``。
    默认先 Streaming Paraformer（流式快、中英双语），再 Vosk、Whisper。
    """
    backend, _reason = probe_asr(prefer)
    return backend


def probe_asr(prefer: str | None = None) -> tuple[ASRBackend | None, str]:
    """探测可用后端并返回 ``(后端, 不可用原因)``。

    原因文本包含**可操作指引**（去哪下载、放哪个目录），可直接展示给用户。
    """
    prefer = (prefer or "paraformer").strip().lower()
    paraformer = ParaformerBackend()
    vosk = VoskBackend()
    whisper = WhisperBackend()
    if prefer == "whisper":
        candidates: tuple[ASRBackend, ...] = (whisper, paraformer, vosk)
    elif prefer == "vosk":
        candidates = (vosk, paraformer, whisper)
    else:
        candidates = (paraformer, vosk, whisper)

    reasons: list[str] = []
    for backend in candidates:
        ok, reason = backend.is_available()
        if ok:
            return backend, ""
        reasons.append(reason)
    detail = "；".join(r for r in reasons if r)
    return None, detail or model_hint()


__all__ = [
    "ASRBackend",
    "ASRError",
    "ParaformerBackend",
    "WhisperBackend",
    "VoskBackend",
    "create_default_backend",
    "probe_asr",
    "model_hint",
    "asr_model_dir",
    "asr_model_dirs",
    "normalize_cjk_spacing",
    "WHISPER_MODEL",
    "VOSK_MODEL_URL",
    "PARAFORMER_MODEL_DIR",
    "PARAFORMER_MODEL_URL",
    "ENV_MODEL_DIR",
]
