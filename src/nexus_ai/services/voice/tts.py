"""TTS 后端与文本切句。

实现三个后端（均**懒加载**，缺依赖不影响 import）：

* ``SapiTTSBackend``    —— Windows 自带 ``System.Speech``（经 PowerShell 调用），
  零第三方依赖，输出 WAV 字节。
* ``Pyttsx3Backend``    —— 可选，``pip install pyttsx3``。
* ``ModelTTSBackend``   —— **接入自己的语音模型**：走 OpenAI 兼容的
  ``POST /v1/audio/speech``（Kokoro-FastAPI / GPT-SoVITS-OpenAI-API /
  CosyVoice / openedai-speech / OpenAI 官方接口都是这套协议），
  用设置里的地址、模型名、API Key 合成。

播放由 :mod:`nexus_ai.services.voice.player` 负责，本模块只产出音频字节。

长文本按标点切句，**逐句合成、逐句播放**：不等全部合成完，边合成边出声。
"""

from __future__ import annotations

import atexit
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Protocol, runtime_checkable

from nexus_ai.core.net import should_bypass_proxy
from nexus_ai.core.winproc import run_hidden

from .audio_utils import apply_wav_volume

logger = logging.getLogger(__name__)

__all__ = [
    "TTSBackend",
    "TTSOptions",
    "TTSUnavailableError",
    "SapiTTSBackend",
    "Pyttsx3Backend",
    "ModelTTSBackend",
    "ModelTTSConfig",
    "create_default_tts",
    "create_tts_from_settings",
    "split_sentences",
    "TTS_INSTALL_HINT",
    "MODEL_TTS_HINT",
]

TTS_INSTALL_HINT = (
    "TTS 后端不可用。请执行: pip install pyttsx3（Windows 自带语音引擎，"
    "无需额外模型），或安装 SAPI 语音（Windows 设置 → 时间和语言 → 语音），"
    "或在「设置 → 语音交互」把朗读引擎切成「模型服务」。"
)

MODEL_TTS_HINT = (
    "请到「设置 → 语音交互 → 朗读引擎」选「模型服务」，填写兼容 OpenAI "
    "语音接口的地址（示例：Kokoro-FastAPI http://127.0.0.1:8880/v1 ；"
    "GPT-SoVITS-OpenAI-API http://127.0.0.1:9880/v1 ；CosyVoice 同理）。"
)

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;\n])|(?<=\.)\s+")
_MAX_SENTENCE_CHARS = 180


@dataclass(frozen=True)
class TTSOptions:
    """一次合成的参数（音色 / 语速 / 音量）。

    Attributes:
        voice: 音色名（如 "Microsoft Huihui Desktop"）；空 = 用系统默认音色。
        rate: 语速，-10~10（SAPI 的 Rate 取值范围）。
        volume: 音量 0~100。
    """

    voice: str = ""
    rate: int = 0
    volume: int = 80

    def clamped(self) -> "TTSOptions":
        """将语速/音量夹到合法范围。"""
        return TTSOptions(
            voice=self.voice,
            rate=max(-10, min(10, int(self.rate))),
            volume=max(0, min(100, int(self.volume))),
        )


@runtime_checkable
class TTSBackend(Protocol):
    """文字转语音协议。``synthesize`` 逐块产出音频字节。"""

    name: str

    def is_available(self) -> tuple[bool, str]:
        """返回 ``(是否可用, 原因/安装指引)``。"""
        ...

    def synthesize(self, text: str, options: TTSOptions | None = None) -> Iterator[bytes]:
        """把文本合成为音频字节流（分块产出，便于边合成边播放）。"""
        ...

    def list_voices(self) -> list[str]:
        """列出可用音色（空列表 = 后端不支持选音色）。"""
        ...


class TTSUnavailableError(RuntimeError):
    """TTS 后端未配置或不可用。"""


def split_sentences(text: str) -> list[str]:
    """按标点切句；超长句再按长度二次切分。"""
    if not text or not text.strip():
        return []
    parts = [p.strip() for p in _SENTENCE_SPLIT.split(text) if p and p.strip()]
    result: list[str] = []
    for part in parts:
        if len(part) <= _MAX_SENTENCE_CHARS:
            result.append(part)
            continue
        for index in range(0, len(part), _MAX_SENTENCE_CHARS):
            chunk = part[index : index + _MAX_SENTENCE_CHARS].strip()
            if chunk:
                result.append(chunk)
    return result


class SapiTTSBackend:
    """Windows ``System.Speech`` 合成（经 PowerShell，零第三方依赖）。"""

    name = "sapi"

    def __init__(self, *, timeout_s: float = 20.0) -> None:
        self._timeout = timeout_s
        self._powershell = shutil.which("powershell") or shutil.which("pwsh")

    def is_available(self) -> tuple[bool, str]:
        if os.name != "nt":
            return (False, "SAPI 合成仅在 Windows 可用")
        if not self._powershell:
            return (False, "未找到 PowerShell，无法调用系统语音合成")
        return (True, "")

    def list_voices(self) -> list[str]:
        """列出系统已安装的音色（走 PowerShell，免安装依赖）。"""
        if not self._powershell:
            return []
        script = (
            "Add-Type -AssemblyName System.Speech;"
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name };"
            "$s.Dispose();"
        )
        try:
            result = run_hidden(
                [self._powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                check=False,
                capture_output=True,
                timeout=self._timeout,
            )
        except (subprocess.TimeoutExpired, OSError):
            return []
        output = (result.stdout or b"").decode("utf-8", errors="replace")
        return [line.strip() for line in output.splitlines() if line.strip()]

    def synthesize(
        self, text: str, options: TTSOptions | None = None
    ) -> Iterator[bytes]:
        ok, _reason = self.is_available()
        if not ok or not text.strip():
            return
        opts = (options or TTSOptions()).clamped()
        workdir = Path(tempfile.mkdtemp(prefix="nexus_tts_"))
        text_file = workdir / "input.txt"
        wav_file = workdir / "output.wav"
        try:
            text_file.write_text(text, encoding="utf-8")
            script = (
                "Add-Type -AssemblyName System.Speech;"
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            )
            if opts.voice:
                # 选音色失败（例如系统里没这个音色）不影响合成，用默认音色继续
                script += (
                    f"try {{ $s.SelectVoice('{_ps_quote_str(opts.voice)}'); }} catch {{ }};"
                )
            script += (
                f"$s.Rate = {opts.rate};"
                f"$s.Volume = {opts.volume};"
                f"$s.SetOutputToWaveFile('{_ps_quote(wav_file)}');"
                f"$s.Speak((Get-Content -Raw -Encoding UTF8 '{_ps_quote(text_file)}'));"
                "$s.Dispose();"
            )
            try:
                # 无控制台窗口启动：GUI 程序没有控制台，PowerShell 默认会
                # **新开一个黑色控制台窗口**（用户反馈的"聊天时弹窗"）。
                run_hidden(
                    [self._powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                    check=False,
                    capture_output=True,
                    timeout=self._timeout,
                )
            except (subprocess.TimeoutExpired, OSError):
                return
            if wav_file.is_file() and wav_file.stat().st_size > 44:
                yield wav_file.read_bytes()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


class Pyttsx3Backend:
    """pyttsx3 后端（可选依赖）。"""

    name = "pyttsx3"

    def __init__(self) -> None:
        self._engine = None
        self._failed = False

    def is_available(self) -> tuple[bool, str]:
        if self._failed:
            return (False, "pyttsx3 初始化失败（未安装语音引擎？）")
        try:
            import pyttsx3  # noqa: F401, PLC0415
        except Exception as exc:
            return (False, f"未安装 pyttsx3。请执行: pip install pyttsx3。原因: {exc}")
        return (True, "")

    def _ensure_engine(self):  # pragma: no cover - 依赖可选
        if self._engine is not None or self._failed:
            return self._engine
        try:
            import pyttsx3

            self._engine = pyttsx3.init()
        except Exception:
            self._failed = True
            self._engine = None
        return self._engine

    def list_voices(self) -> list[str]:  # pragma: no cover - 依赖可选
        engine = self._ensure_engine()
        if engine is None:
            return []
        try:
            return [str(v) for v in engine.getProperty("voices")]
        except Exception:
            return []

    def synthesize(  # pragma: no cover - 依赖可选
        self, text: str, options: TTSOptions | None = None
    ) -> Iterator[bytes]:
        engine = self._ensure_engine()
        if engine is None or not text.strip():
            return
        opts = (options or TTSOptions()).clamped()
        workdir = Path(tempfile.mkdtemp(prefix="nexus_tts_"))
        wav_file = workdir / "output.wav"
        try:
            if opts.voice:
                try:
                    engine.setProperty("voice", opts.voice)
                except Exception:
                    pass
            try:
                # pyttsx3 的语速是 words-per-minute（默认 200）
                engine.setProperty("rate", 200 + opts.rate * 12)
            except Exception:
                pass
            try:
                engine.setProperty("volume", opts.volume / 100.0)
            except Exception:
                pass
            engine.save_to_file(text, str(wav_file))
            engine.runAndWait()
            if wav_file.is_file() and wav_file.stat().st_size > 44:
                yield wav_file.read_bytes()
        except Exception:
            return
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


@dataclass(frozen=True)
class ModelTTSConfig:
    """模型语音服务的连接参数（OpenAI 兼容 ``/v1/audio/speech``）。

    Attributes:
        base_url: 服务根地址，含 ``/v1``，例如 ``http://127.0.0.1:8880/v1``。
        api_key: 可选；服务端不校验就留空。
        model: 模型名（Kokoro 用 ``kokoro``，OpenAI 用 ``tts-1``，GPT-SoVITS 用 ``tts``）。
        response_format: 音频容器格式；**必须是 wav**（播放层只解析 16bit WAV）。
        timeout_s: 单句合成超时（模型首次加载可能十几秒）。
        default_voice: 未指定音色时使用的音色名；空 = 交给服务端默认。
        start_command: 可选的**本地服务启动命令**。留空则不自动拉起服务。
    """

    base_url: str = ""
    api_key: str = ""
    model: str = "tts-1"
    response_format: str = "wav"
    timeout_s: float = 120.0
    default_voice: str = ""
    #: 启动本地语音服务的命令（整行，按 shell 语义拆分）。例如
    #: ``C:\AI\TTS\environment\Scripts\python.exe C:\AI\TTS\server.py --port 8890``
    start_command: str = ""
    #: 等待本地服务就绪的最长时间（秒）
    start_timeout_s: float = 120.0

    def normalized_base(self) -> str:
        """去掉尾部斜杠；地址本身不做其它改写（路径可能带前缀）。"""
        return self.base_url.strip().rstrip("/")


#: rate(-10~10) → speed 倍率的斜率：-10 → 0.5x，+10 → 1.5x
_RATE_TO_SPEED = 0.05


def _speed_for_rate(rate: int) -> float:
    return round(max(0.5, min(2.0, 1.0 + int(rate) * _RATE_TO_SPEED)), 2)


def _looks_like_wav(data: bytes) -> bool:
    return len(data) > 44 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


def _sniff_audio_format(data: bytes) -> str:
    """粗判容器格式，用于给出"为什么放不出声"的具体原因。"""
    if not data:
        return "空响应"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "MP3"
    if data[:4] == b"OggS":
        return "OGG/Opus"
    if data[:4] == b"fLaC":
        return "FLAC"
    if data[:4] == b"\x1aE\xdf\xa3":
        return "WebM"
    return f"未知格式（前 4 字节 {data[:4]!r}）"


class ModelTTSBackend:
    """接入自己的语音模型（OpenAI 兼容 ``/v1/audio/speech``）。

    这是"用模型生成语音"的正路：不绑定某一家实现，只要服务端兼容
    OpenAI 的语音接口即可。设置改了之后由 ``VoiceServiceImpl`` 重新构造，
    因此**无需重启应用**。

    Args:
        config: 连接参数。
        transport: 仅测试用（``httpx.MockTransport``），生产留 ``None``。
    """

    name = "model"

    def __init__(
        self, config: ModelTTSConfig, *, transport: Any | None = None
    ) -> None:
        self._config = config
        self._transport = transport
        #: 自己拉起的本地服务进程（退出时随父进程一起回收）
        self._started_process: Any = None
        #: 服务端给的默认音色缓存（Qwen3-TTS 的 clone/voicedesign 必须带 voice）
        self._voice_cache: str = ""
        self._voice_cache_at: float = 0.0

    # -- 本地服务自动拉起 ----------------------------------------------
    def _service_alive(self, timeout: float = 3.0) -> bool:
        """服务是否已经在响应。"""
        try:
            with self._client(timeout) as client:
                response = client.get(self._url("/models"))
            return response.status_code < 500
        except Exception:  # noqa: BLE001 - 连不上就是"没起来"
            return False

    def _wait_for_service(self, timeout: float) -> bool:
        deadline = time.monotonic() + max(1.0, timeout)
        while time.monotonic() < deadline:
            if self._service_alive():
                return True
            time.sleep(1.0)
        return False

    def ensure_local_service(self) -> bool:
        """连不上时按配置的启动命令**拉起本地语音服务**。

        用户的语音模型往往是个"自己起的服务"（要单独的 Python 环境、
        要占显存），让用户每次手动开窗口很痛苦。这里按设置里的命令
        在后台无窗口拉起它，等它就绪后继续。

        Returns:
            服务是否已就绪。
        """
        command = self._config.start_command.strip()
        if not command:
            return False
        # The documented installation has one owner even if a read-aloud retry
        # races the Voice page or settings recreate this backend instance.
        from .qwen_launcher import local_qwen

        canonical = r"c:\ai\tts\environment\scripts\python.exe c:\ai\tts\server.py --port 8890"
        if (self._config.normalized_base() in {"http://127.0.0.1:8890/v1", "http://localhost:8890/v1"}
                and " ".join(command.replace('"', '').replace('/', '\\').lower().split()) == canonical):
            try:
                local_qwen.start()
                return True
            except (OSError, RuntimeError) as exc:
                logger.warning("Qwen3-TTS 启动失败：%s", exc)
                return False
        # 已经在跑就别再拉一个——新进程会因端口被占用而启动失败，
        # 反而让人以为"服务坏了"。
        if self._service_alive(timeout=2.0):
            logger.info("模型语音服务已在运行：%s", self._config.normalized_base())
            return True
        if self._started_process is not None and self._started_process.poll() is None:
            # 之前已经拉起来了，只是还没就绪
            return self._wait_for_service(self._config.start_timeout_s)
        logger.info("模型语音服务未响应，按启动命令拉起：%s", command)
        try:
            from nexus_ai.core.winproc import spawn_hidden

            self._started_process = spawn_hidden(command)
        except Exception as exc:  # noqa: BLE001 - 拉不起来要给出可读原因
            logger.warning("启动本地语音服务失败：%s: %s", type(exc).__name__, exc)
            return False
        atexit.register(self._stop_started_service)
        if self._wait_for_service(self._config.start_timeout_s):
            logger.info("本地语音服务已就绪：%s", self._config.normalized_base())
            return True
        logger.warning("本地语音服务启动后仍未就绪：%s", self._config.normalized_base())
        return False

    def _stop_started_service(self) -> None:
        """停掉**自己拉起**的本地语音服务（程序退出时调用）。

        用户自己启动的服务不在这里管——那不归我们管。
        """
        process = self._started_process
        if process is None:
            return
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except Exception:  # noqa: BLE001 - 停不掉就算了
                    pass
        except Exception:  # noqa: BLE001
            pass
        self._started_process = None

    # -- 配置 ---------------------------------------------------------
    @property
    def config(self) -> ModelTTSConfig:
        return self._config

    def _url(self, path: str) -> str:
        return f"{self._config.normalized_base()}{path}"

    def _headers(self) -> dict[str, str]:
        key = self._config.api_key.strip()
        return {"Authorization": f"Bearer {key}"} if key else {}

    def _client(self, timeout_s: float):
        import httpx  # noqa: PLC0415 - 懒加载，缺 httpx 不影响模块 import

        kwargs: dict[str, Any] = {
            "timeout": timeout_s,
            # 本地服务必须绕过系统代理（Clash 之类会把 127.0.0.1 也劫走）
            "trust_env": not should_bypass_proxy(self._url("/")),
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    # -- TTSBackend 协议 ----------------------------------------------
    def is_available(self) -> tuple[bool, str]:
        base = self._config.normalized_base()
        if not base:
            return (False, f"未配置模型语音服务地址。{MODEL_TTS_HINT}")
        if not base.lower().startswith(("http://", "https://")):
            return (
                False,
                f"模型语音服务地址需以 http:// 或 https:// 开头：{base}",
            )
        return (True, "")

    def list_voices(self) -> list[str]:
        """尽力列出服务端音色（Kokoro: ``GET /audio/voices``）。

        并非所有实现都提供该接口——取不到就返回空列表，UI 允许手动输入音色名。
        """
        ok, _reason = self.is_available()
        if not ok:
            return []
        try:
            with self._client(8.0) as client:
                response = client.get(
                    self._url("/audio/voices"), headers=self._headers()
                )
                if response.status_code >= 400:
                    return []
                payload = response.json()
        except Exception:  # noqa: BLE001 - 列举失败不影响朗读
            return []
        return _voices_from_payload(payload)

    def _default_voice_for_model(self) -> str:
        """给 Qwen3-TTS 的 clone / voicedesign 选一个服务端默认音色。

        这两类模型**没有内置音色**：请求里不带 ``voice`` 时服务端会直接 500
        （clone 缺 ref_audio、voicedesign 缺 instruct），表现为"识别到了但
        半天不回复"。这里从 ``/models`` 的 ``voices`` 里挑第一个。
        """
        model = self._config.model.strip() or "tts-1"
        if model not in ("qwen3-tts-clone", "qwen3-tts-voicedesign"):
            return ""
        now = time.monotonic()
        if self._voice_cache and now - self._voice_cache_at < 300:
            return self._voice_cache
        try:
            with self._client(5.0) as client:
                response = client.get(self._url("/models"), headers=self._headers())
                if response.status_code < 400:
                    payload = response.json()
                    data = payload.get("data") if isinstance(payload, dict) else None
                    for item in data or []:
                        if not isinstance(item, dict) or item.get("id") != model:
                            continue
                        voices = item.get("voices")
                        if isinstance(voices, list):
                            for voice in voices:
                                if isinstance(voice, str) and voice.strip():
                                    self._voice_cache = voice.strip()
                                    self._voice_cache_at = now
                                    logger.info(
                                        "模型语音服务未指定音色，自动选用 %s 的默认音色 %s",
                                        model,
                                        self._voice_cache,
                                    )
                                    return self._voice_cache
        except Exception as exc:  # noqa: BLE001 - 自动选音色失败不阻断手动配置
            logger.debug("读取模型默认音色失败：%s", exc)
        # 连不上 / 服务端没列出 voices 时，给 Qwen3-TTS 的已知默认音色兜底。
        if model == "qwen3-tts-clone":
            return "baotao-clone"
        if model == "qwen3-tts-voicedesign":
            return "baotao"
        return ""

    def synthesize(
        self, text: str, options: TTSOptions | None = None
    ) -> Iterator[bytes]:
        ok, reason = self.is_available()
        if not ok:
            raise TTSUnavailableError(reason)
        if not text.strip():
            return

        opts = (options or TTSOptions()).clamped()
        voice = opts.voice.strip() or self._config.default_voice.strip()
        model = self._config.model.strip() or "tts-1"
        # Role descriptions explicitly select the local Qwen VoiceDesign model.
        # Registered voice IDs keep using the server's voices.json mapping.
        if voice.startswith("nexus:voicedesign:"):
            model = "qwen3-tts-voicedesign"
            voice = voice.removeprefix("nexus:voicedesign:").strip()
        # Qwen3-TTS 的 clone / voicedesign 没有内置音色，空 voice 会 500。
        if not voice:
            voice = self._default_voice_for_model()
        payload: dict[str, Any] = {
            "model": model,
            "input": text,
            "response_format": self._config.response_format or "wav",
        }
        if voice:
            payload["voice"] = voice
        speed = _speed_for_rate(opts.rate)
        if abs(speed - 1.0) > 0.001:
            payload["speed"] = speed

        try:
            with self._client(self._config.timeout_s) as client:
                response = client.post(
                    self._url("/audio/speech"),
                    json=payload,
                    headers=self._headers(),
                )
        except Exception as exc:  # noqa: BLE001 - 网络错误要转成人话
            # 连不上 → 可能是"本地服务没起"：按配置的启动命令拉起它再试一次
            if self.ensure_local_service():
                try:
                    with self._client(self._config.timeout_s) as client:
                        response = client.post(
                            self._url("/audio/speech"),
                            json=payload,
                            headers=self._headers(),
                        )
                except Exception as exc2:  # noqa: BLE001
                    raise TTSUnavailableError(
                        f"连接模型语音服务失败（{self._config.normalized_base()}）："
                        f"{type(exc2).__name__}: {exc2}"
                    ) from exc2
            else:
                raise TTSUnavailableError(
                    f"连接模型语音服务失败（{self._config.normalized_base()}）："
                    f"{type(exc).__name__}: {exc}"
                ) from exc

        if response.status_code >= 400:
            raise TTSUnavailableError(
                _http_error_message(response, "语音合成", self._config)
            )

        audio = response.content
        if not _looks_like_wav(audio):
            raise TTSUnavailableError(
                "模型服务返回的不是 WAV："
                f"{_sniff_audio_format(audio)}（Content-Type="
                f"{response.headers.get('content-type', '?')}）。"
                "当前播放器只支持 16bit WAV——请把服务端的 response_format "
                "设为 wav（Kokoro / GPT-SoVITS / CosyVoice 都支持）。"
            )
        # 模型接口没有音量参数：按设置缩放 PCM（100% 时原样返回）
        yield apply_wav_volume(audio, opts.volume / 100.0)

    # -- 诊断 ---------------------------------------------------------
    def probe(self, timeout_s: float = 8.0) -> tuple[bool, str, list[str]]:
        """点「检测服务」时调用：探活 + 顺带把音色列一遍。"""
        ok, reason = self.is_available()
        if not ok:
            return (False, reason, [])
        model_count = 0
        try:
            with self._client(timeout_s) as client:
                response = client.get(self._url("/models"), headers=self._headers())
                if response.status_code >= 400:
                    return (
                        False,
                        _http_error_message(response, "探测模型列表", self._config),
                        [],
                    )
                payload = response.json()
                data = payload.get("data") if isinstance(payload, dict) else None
                model_count = len(data) if isinstance(data, list) else 0
        except Exception as exc:  # noqa: BLE001
            return (
                False,
                f"连接失败（{self._config.normalized_base()}）："
                f"{type(exc).__name__}: {exc}",
                [],
            )
        voices = self.list_voices()
        detail = f"连接成功：{model_count} 个模型"
        if voices:
            detail += f"，{len(voices)} 个音色（{', '.join(voices[:5])}"
            detail += "…）" if len(voices) > 5 else "）"
        else:
            detail += "（服务端未提供音色列表，可手动填写音色名）"
        return (True, detail, voices)


def _voices_from_payload(payload: Any) -> list[str]:
    """兼容各家 ``/audio/voices`` 的返回形状。"""
    raw: Any = payload
    if isinstance(payload, dict):
        for key in ("voices", "data", "items"):
            if key in payload:
                raw = payload[key]
                break
        else:
            raw = []
    if not isinstance(raw, list):
        return []
    names: list[str] = []
    for item in raw:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict):
            for key in ("name", "id", "voice", "voice_id"):
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    names.append(value.strip())
                    break
    return names


def _http_error_message(response: Any, action: str, config: ModelTTSConfig) -> str:
    """把服务端错误翻译成可操作的中文提示（保留服务端原话）。"""
    status = int(getattr(response, "status_code", 0) or 0)
    try:
        body = response.text or ""
    except Exception:  # noqa: BLE001
        body = ""
    body = " ".join(body.split())[:300]
    if status in (401, 403):
        head = "API Key 无效或没有权限"
    elif status == 404:
        head = (
            "接口不存在——确认地址以 /v1 结尾（例如 http://127.0.0.1:8880/v1），"
            "且服务端已开启 /audio/speech"
        )
    elif status == 422:
        head = "参数不被接受——检查模型名 / 音色名是否存在于该服务"
    elif status >= 500:
        head = "模型服务内部错误（模型可能未加载完成，稍后重试）"
    else:
        head = "请求被拒绝"
    detail = f"{head}（HTTP {status}，{action}）"
    if body:
        detail += f"：{body}"
    return detail


def create_default_tts() -> TTSBackend | None:
    """按优先级探测**本机** TTS 后端；都不可用返回 ``None``。"""
    for backend in (SapiTTSBackend(), Pyttsx3Backend()):
        ok, _reason = backend.is_available()
        if ok:
            return backend
    return None


def create_tts_from_settings(settings: Any | None) -> TTSBackend | None:
    """按设置选择 TTS 后端（``voice.tts_backend`` = system / model）。

    * ``model``：**严格**使用模型服务，配置不全时返回一个"报告未配置"的后端，
      而不是悄悄退回 SAPI——否则用户会以为接上了模型，实际听到的还是机器音。
    * ``system`` 或读不到设置：退回本机引擎（SAPI / pyttsx3）。
    """
    if settings is None:
        return create_default_tts()

    def _get(key: str, default: Any) -> Any:
        try:
            value = settings.get(key, default)
        except Exception:  # noqa: BLE001 - 设置读取失败按默认值处理
            return default
        return default if value is None else value

    engine = str(_get("voice.tts_backend", "system") or "system").strip().lower()
    if engine != "model":
        return create_default_tts()
    config = ModelTTSConfig(
        base_url=str(_get("voice.tts_api_base", "") or ""),
        api_key=str(_get("voice.tts_api_key", "") or ""),
        model=str(_get("voice.tts_model", "tts-1") or "tts-1"),
        default_voice=str(_get("voice.tts_voice", "") or ""),
        start_command=str(_get("voice.tts_local_server", "") or ""),
    )
    return ModelTTSBackend(config)


def _ps_quote(path: Path) -> str:
    """PowerShell 单引号转义。"""
    return str(path).replace("'", "''")


def _ps_quote_str(value: str) -> str:
    """PowerShell 单引号字符串转义（用于音色名）。"""
    return str(value).replace("'", "''")
