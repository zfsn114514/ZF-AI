"""网页聊天服务：把本机的角色对话映射到一个 HTTP 页面上。

* 默认只监听 ``127.0.0.1``，可显式开启局域网访问；
* 支持可选的访问口令（设置里的 ``web.token``）；
* 生成过程用 SSE 推送增量文本，结束后附带表情/图片附件的 URL；
* 网页端与桌面端共用同一份角色、历史与模型配置，属于「同一个聊天」。
"""
from __future__ import annotations

import base64
import binascii
import hmac
import json
import logging
import mimetypes
import queue
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from nexus_ai.core.config import get_app_paths
from nexus_ai.services.memes import get_meme_library

logger = logging.getLogger(__name__)

__all__ = ["WebChatServer"]

_ASSETS = Path(__file__).resolve().parents[2] / "assets" / "webchat"
#: 新桌面界面（Tauri / WebView 共用同一份静态资源）
_APP_ASSETS = Path(__file__).resolve().parents[2] / "assets" / "app"
_APP_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}
_MAX_BODY = 1 * 1024 * 1024
#: 网页录音上传上限（16k / 单声道 / int16 ≈ 32KB/s，8MB 够录 4 分钟）
_MAX_AUDIO_BODY = 8 * 1024 * 1024
#: 头像上传上限（浏览器已裁成 512×512 PNG，正常远小于这个数）
_MAX_AVATAR_BODY = 4 * 1024 * 1024
_TIMEOUT = 300.0
#: 群聊一轮可能包含多条 AI 发言（每条各自一次生成），总时限要放宽
_GROUP_TIMEOUT = 1200.0


def _lan_ip() -> str:
    """取本机在局域网里的地址（拿不到就退回 127.0.0.1）。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return str(sock.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


class WebChatServer:
    """线程化的网页聊天服务（随软件启停）。"""

    def __init__(self, services: Any, *, port: int | None = None) -> None:
        self._services = services
        self._settings = getattr(services, "settings", None)
        self._port_override = port
        self._lock = threading.RLock()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._host = "127.0.0.1"
        self._port = 0
        self._token = ""
        self._last_error = ""
        self._generations: dict[str, str] = {}
        self._voice_bridge = None
        self._dictation_bridge = None
        self._group_service = None
        #: 网页端完成一轮后回调（GUI 层用它刷新桌面端气泡）
        self.on_message = None

    @property
    def voice_bridge(self):
        """实时语音桥（懒创建：只有打开语音页才会装配）。"""
        with self._lock:
            if self._voice_bridge is None:
                from nexus_ai.services.webchat.voice_bridge import VoiceBridge

                self._voice_bridge = VoiceBridge(self._services)
            return self._voice_bridge

    @property
    def dictation(self):
        """输入框麦克风听写桥（懒创建：只有点麦克风才会装配）。"""
        with self._lock:
            if self._dictation_bridge is None:
                from nexus_ai.services.webchat.dictation_bridge import DictationBridge

                self._dictation_bridge = DictationBridge(self._services, server=self)
            return self._dictation_bridge

    @property
    def group_service(self):
        """群聊服务（懒创建：共用聊天服务的模型配置与群聊仓储）。"""
        with self._lock:
            if self._group_service is None:
                chat = getattr(self._services, "chat", None)
                characters = getattr(self._services, "characters", None)
                if chat is None or characters is None:
                    return None
                from nexus_ai.services.groupchat import GroupChatService

                self._group_service = GroupChatService(
                    chat=chat,
                    characters=characters,
                    settings=getattr(self._services, "settings", None),
                )
            return self._group_service

    def notify_message(self, character_id: str) -> None:
        callback = self.on_message
        if callback is None:
            return
        try:
            callback(character_id)
        except Exception:  # noqa: BLE001 - 通知失败不影响网页响应
            logger.debug("网页消息回调失败", exc_info=True)

    # ------------------------------------------------------------------
    # 配置 / 生命周期
    # ------------------------------------------------------------------
    def config(self) -> dict[str, Any]:
        settings = self._settings
        enabled = bool(settings.get("web.enabled", True)) if settings else True
        port = int(settings.get("web.port", 8777) or 8777) if settings else 8777
        lan = bool(settings.get("web.lan", False)) if settings else False
        token = str(settings.get("web.token", "") or "") if settings else ""
        return {
            "enabled": enabled,
            "host": "0.0.0.0" if lan else "127.0.0.1",
            "port": max(
                0,
                min(
                    65535,
                    int(self._port_override)
                    if self._port_override is not None
                    else port,
                ),
            ),
            "token": token.strip(),
        }

    @property
    def running(self) -> bool:
        with self._lock:
            return self._httpd is not None

    def start(self, *, force: bool = False) -> bool:
        cfg = self.config()
        if not cfg["enabled"] and not force:
            return False
        with self._lock:
            if self._httpd is not None:
                return True
            try:
                httpd = _ThreadingHTTPServer((cfg["host"], cfg["port"]), _Handler)
            except OSError as exc:
                self._last_error = f"端口 {cfg['port']} 无法监听：{exc}"
                logger.warning("网页聊天启动失败：%s", self._last_error)
                return False
            httpd.daemon_threads = True
            httpd.app = self  # type: ignore[attr-defined]
            self._httpd = httpd
            self._host = cfg["host"]
            self._port = int(httpd.server_address[1])
            self._token = cfg["token"]
            self._last_error = ""
            self._thread = threading.Thread(
                target=httpd.serve_forever,
                name="nexus-webchat",
                daemon=True,
            )
            self._thread.start()
        logger.info(
            "网页聊天已启动：%s:%s%s",
            self._host,
            self._port,
            "（需要口令）" if self._token else "",
        )
        return True

    def stop(self) -> None:
        with self._lock:
            httpd, thread = self._httpd, self._thread
            self._httpd = None
            self._thread = None
            bridge = self._voice_bridge
        if bridge is not None:
            try:
                bridge.stop()
            except Exception:  # noqa: BLE001 - 关服务不因语音异常失败
                logger.debug("停止实时语音桥失败", exc_info=True)
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                httpd.server_close()
            except Exception:  # noqa: BLE001
                pass
        if thread is not None:
            thread.join(timeout=3)
        logger.info("网页聊天已停止")

    def restart(self) -> bool:
        self.stop()
        return self.start()

    def status(self) -> dict[str, Any]:
        cfg = self.config()
        with self._lock:
            running = self._httpd is not None
            port = self._port
            hidden = bool(self._token)
        ip = _lan_ip()
        return {
            "running": running,
            "enabled": cfg["enabled"],
            "port": port if running else cfg["port"],
            "host": cfg["host"],
            "lan": cfg["host"] == "0.0.0.0",
            "token_required": hidden,
            "local_url": f"http://127.0.0.1:{port if running else cfg['port']}/",
            "lan_url": f"http://{ip}:{port if running else cfg['port']}/",
            "error": self._last_error,
        }

    # ------------------------------------------------------------------
    # 生成任务登记（供 /api/cancel 使用）
    # ------------------------------------------------------------------
    def remember_generation(self, character_id: str, generation_id: str) -> None:
        with self._lock:
            self._generations[character_id] = generation_id

    def forget_generation(self, character_id: str, generation_id: str) -> None:
        with self._lock:
            if self._generations.get(character_id) == generation_id:
                self._generations.pop(character_id, None)

    def cancel(self, character_id: str) -> bool:
        with self._lock:
            generation_id = self._generations.get(character_id)
        if not generation_id:
            return False
        try:
            self._services.chat.cancel_generation(generation_id)
            return True
        except Exception:  # noqa: BLE001
            return False

    def cancel_group(self, group_id: str) -> bool:
        service = self.group_service
        if service is None:
            return False
        try:
            return bool(service.cancel(group_id))
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------
    def media_url(self, path: str) -> str:
        token = self._token
        base = "/api/media?path=" + quote(str(path))
        if token:
            base += "&token=" + quote(token)
        return base

    def page_url(self, *, lan: bool = False) -> str:
        status = self.status()
        url = status["lan_url"] if lan else status["local_url"]
        if self._token:
            url += "?token=" + quote(self._token)
        return url

    def app_url(self) -> str:
        """新界面（``/app``）地址，带访问口令。"""
        status = self.status()
        url = f"http://127.0.0.1:{status['port']}/app"
        if self._token:
            url += "?token=" + quote(self._token)
        return url


class _ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows 下 SO_REUSEADDR 允许两个进程绑同一端口（会静默抢端口），
    # 关掉它才能把"端口被占用"如实报给设置页。
    allow_reuse_address = False


class _Handler(BaseHTTPRequestHandler):
    server_version = "ZFAI/WebChat"
    protocol_version = "HTTP/1.0"

    # ------------------------------------------------------------------
    # 基础工具
    # ------------------------------------------------------------------
    @property
    def app(self) -> WebChatServer:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args) -> None:
        logger.debug("webchat %s - %s", self.address_string(), fmt % args)

    def _authorized(self, query: dict[str, list[str]]) -> bool:
        token = self.app._token
        if not token:
            return True
        header = self.headers.get("X-Access-Token", "")
        if header and hmac.compare_digest(header, token):
            return True
        provided = (query.get("token") or [""])[0]
        return bool(provided) and hmac.compare_digest(provided, token)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, text: str, status: int = 200) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, *, cache: str = "no-cache") -> None:
        try:
            body = path.read_bytes()
        except OSError:
            self._send_text("文件不可用", 404)
            return
        mime, _ = mimetypes.guess_type(path.name)
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > _MAX_BODY:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------
    # 路由
    # ------------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 (http.server 约定)
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        path = parts.path
        # 静态前端不校验口令（页内 JS 自己会带 token 调 API），
        # 否则 index.html 里的 app.css / app.js 会因为丢了查询参数而 401。
        is_static = (
            path in ("/", "/index.html", "/app.css", "/app.js", "/favicon.ico")
            or path == "/app"
            or path.startswith("/app/")
        )
        if not is_static and not self._authorized(query):
            if path.startswith("/api/"):
                self._send_json({"error": "需要访问口令"}, 401)
            else:
                self._send_text("需要访问口令：在地址后加 ?token=你的口令", 401)
            return
        try:
            if path in ("/", "/index.html"):
                self._send_file(_ASSETS / "index.html", cache="no-store")
            elif path in ("/app.css", "/app.js"):
                self._send_file(_ASSETS / path.lstrip("/"), cache="no-store")
            elif path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            elif path == "/app" or path.startswith("/app/"):
                self._serve_app(path)
            elif path == "/api/state":
                self._send_json(self._state_payload())
            elif path == "/api/history":
                self._send_json(self._history_payload(query))
            elif path == "/api/media":
                self._serve_media(query)
            elif path.startswith("/api/v2"):
                self._api_v2("GET", path, query)
            else:
                self._send_text("Not Found", 404)
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_POST(self) -> None:  # noqa: N802
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        if not self._authorized(query):
            self._send_json({"error": "需要访问口令"}, 401)
            return
        if parts.path.startswith("/api/v2"):
            self._api_v2("POST", parts.path, query)
        elif parts.path == "/api/chat":
            self._chat_stream()
        elif parts.path == "/api/group-chat":
            self._group_chat_stream()
        elif parts.path == "/api/tts":
            self._tts_audio()
        elif parts.path == "/api/asr":
            self._transcribe(query)
        elif parts.path == "/api/avatar":
            self._save_avatar()
        elif parts.path == "/api/cancel":
            data = self._read_json()
            group_id = str(data.get("group_id") or "")
            if group_id:
                self._send_json({"ok": self.app.cancel_group(group_id)})
                return
            ok = self.app.cancel(str(data.get("character_id") or ""))
            self._send_json({"ok": ok})
        else:
            self._send_text("Not Found", 404)

    def do_PUT(self) -> None:  # noqa: N802
        self._api_mutation("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._api_mutation("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._api_mutation("DELETE")

    def do_OPTIONS(self) -> None:  # noqa: N802 - Tauri 自定义协议预检
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Access-Token")
        self.end_headers()

    def _api_mutation(self, method: str) -> None:
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        if not self._authorized(query):
            self._send_json({"error": "需要访问口令"}, 401)
            return
        if parts.path.startswith("/api/v2"):
            self._api_v2(method, parts.path, query)
        else:
            self._send_text("Not Found", 404)

    def _api_v2(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        from nexus_ai.services.webchat.api_v2 import ApiV2

        if not ApiV2(self).dispatch(method, path, query):
            self._send_text("Not Found", 404)

    def _serve_app(self, path: str) -> None:
        """托管新界面静态资源（``/app`` → index.html）。"""
        rel = path[len("/app") :].strip("/")
        if not rel:
            rel = "index.html"
        root = _APP_ASSETS.resolve()
        try:
            target = (root / rel).resolve()
        except OSError:
            self._send_text("Not Found", 404)
            return
        if not _is_under(target, root) or not target.is_file():
            self._send_text("Not Found", 404)
            return
        try:
            body = target.read_bytes()
        except OSError:
            self._send_text("文件不可用", 404)
            return
        mime = _APP_MIME.get(target.suffix.lower()) or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "Cache-Control",
            "no-store" if target.suffix.lower() == ".html" else "public, max-age=30",
        )
        self.end_headers()
        self.wfile.write(body)

    # ------------------------------------------------------------------
    # API 实现
    # ------------------------------------------------------------------
    def _characters(self) -> list[Any]:
        characters = getattr(self.app._services, "characters", None)
        if characters is None:
            return []
        try:
            return list(characters.list_characters())
        except Exception:  # noqa: BLE001
            return []

    def _state_payload(self) -> dict[str, Any]:
        import nexus_ai

        characters = [
            {
                "id": str(getattr(c, "id", "")),
                "name": str(getattr(c, "name", "") or "未命名角色"),
                "greeting": str(getattr(c, "greeting", "") or ""),
                "persona": str(getattr(c, "persona", "") or "")[:120],
                "avatar_color": str(getattr(c, "avatar_color", "") or ""),
                # 头像图（网页与桌面端共用同一份文件；没有图时前端退回彩色首字）
                "avatar_url": (
                    self.app.media_url(str(getattr(c, "avatar_path", "") or ""))
                    if str(getattr(c, "avatar_path", "") or "")
                    else ""
                ),
                "tags": list(getattr(c, "tags", []) or []),
                "model_id": str(getattr(c, "model_id", "") or ""),
                "voice_name": str(getattr(c, "voice_name", "") or ""),
            }
            for c in self._characters()
        ]
        categories = []
        try:
            for key, meta in get_meme_library().categories.items():
                categories.append(
                    {
                        "key": key,
                        "label": meta.label,
                        "description": meta.description,
                        "count": meta.count,
                    }
                )
        except Exception:  # noqa: BLE001
            categories = []
        status = self.app.status()
        return {
            "version": getattr(nexus_ai, "__version__", ""),
            "characters": characters,
            "memes": categories,
            "web": {
                "token_required": status["token_required"],
                "lan": status["lan"],
            },
        }

    def _message_payload(self, message: Any) -> dict[str, Any]:
        attachments = []
        for attachment in getattr(message, "attachments", []) or []:
            if not isinstance(attachment, dict):
                continue
            if attachment.get("kind", "image") != "image":
                continue
            path = str(attachment.get("path") or "")
            if not path:
                continue
            attachments.append(
                {
                    "name": str(attachment.get("name") or "图片"),
                    "meme": bool(attachment.get("meme")),
                    "url": self.app.media_url(path),
                }
            )
        return {
            "id": str(getattr(message, "id", "")),
            "role": str(getattr(message, "role", "assistant")),
            "content": str(getattr(message, "content", "") or ""),
            "timestamp": str(getattr(message, "timestamp", "") or ""),
            "thinking": str(getattr(message, "thinking", "") or ""),
            "attachments": attachments,
        }

    def _history_payload(self, query: dict[str, list[str]]) -> dict[str, Any]:
        character_id = (query.get("character_id") or [""])[0]
        if not character_id:
            return {"messages": []}
        chat = getattr(self.app._services, "chat", None)
        if chat is None:
            return {"messages": []}
        try:
            messages = list(chat.get_history(character_id) or [])
        except Exception:  # noqa: BLE001
            return {"messages": []}
        return {"messages": [self._message_payload(m) for m in messages]}

    def _valid_character(self, character_id: str) -> bool:
        return any(
            str(getattr(c, "id", "")) == character_id for c in self._characters()
        )

    # ------------------------------------------------------------------
    # 朗读 / 语音输入 / 头像（网页端的新能力）
    # ------------------------------------------------------------------
    def _setting(self, key: str, default: Any) -> Any:
        settings = getattr(self.app._services, "settings", None)
        if settings is None:
            return default
        try:
            value = settings.get(key, default)
        except Exception:  # noqa: BLE001 - 设置读不到就用默认值
            return default
        return default if value is None else value

    def _character(self, character_id: str) -> Any:
        if not character_id:
            return None
        for character in self._characters():
            if str(getattr(character, "id", "")) == character_id:
                return character
        return None

    def _voice_options(self, character: Any) -> dict[str, Any]:
        """角色的音色/语速/音量，没配就退回全局设置。"""
        voice = str(getattr(character, "voice_name", "") or "") or str(
            self._setting("voice.tts_voice", "")
        )
        rate = getattr(character, "voice_rate", None)
        volume = getattr(character, "voice_volume", None)
        if rate is None:
            rate = self._setting("voice.tts_rate", 0)
        if volume is None:
            volume = self._setting("voice.tts_volume", 80)
        try:
            rate = int(rate or 0)
        except (TypeError, ValueError):
            rate = 0
        try:
            volume = int(volume if volume is not None else 80)
        except (TypeError, ValueError):
            volume = 80
        return {"voice": voice, "rate": rate, "volume": volume}

    def _tts_audio(self) -> None:
        """把一段文本合成音频返回给浏览器（网页气泡上的「朗读」）。"""
        data = self._read_json()
        text = str(data.get("text") or "").strip()
        if not text:
            self._send_json({"error": "没有可朗读的文本"}, 400)
            return
        if len(text) > 1200:
            text = text[:1200]
        voice_service = getattr(self.app._services, "voice", None)
        synthesize = getattr(voice_service, "synthesize", None)
        if not callable(synthesize):
            self._send_json({"error": "语音服务不可用"}, 503)
            return
        options = self._voice_options(self._character(str(data.get("character_id") or "")))
        try:
            audio = synthesize(text, **options)
        except Exception as exc:  # noqa: BLE001 - 合成失败原因要能显示在页面上
            self._send_json({"error": f"朗读失败：{exc}"}, 503)
            return
        if not audio:
            self._send_json({"error": "没有生成音频，请检查「设置 → 语音交互」里的朗读引擎"}, 503)
            return
        self.send_response(200)
        self.send_header("Content-Type", _audio_mime(audio))
        self.send_header("Content-Length", str(len(audio)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(audio)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _transcribe(self, query: dict[str, list[str]]) -> None:
        """浏览器上传的录音（16k / int16 / 单声道）→ 文本。"""
        raw = self._read_raw(_MAX_AUDIO_BODY)
        if len(raw) < 640:  # 20ms 都不到，基本是误触
            self._send_json({"error": "录音太短了"}, 400)
            return
        try:
            rate = int((query.get("rate") or ["16000"])[0])
        except (TypeError, ValueError):
            rate = 16000
        if rate < 8000 or rate > 48000:
            rate = 16000
        import array
        import sys

        pcm = array.array("h")
        pcm.frombytes(raw[: len(raw) // 2 * 2])
        if sys.byteorder == "big":
            pcm.byteswap()
        samples = [value / 32768.0 for value in pcm]
        voice_service = getattr(self.app._services, "voice", None)
        transcribe = getattr(voice_service, "transcribe_pcm", None)
        if not callable(transcribe):
            self._send_json({"error": "语音识别服务不可用"}, 503)
            return
        try:
            text = transcribe(samples, rate)
        except Exception as exc:  # noqa: BLE001 - 缺模型等提示直接给前端
            self._send_json({"error": f"识别失败：{exc}"}, 503)
            return
        self._send_json({"text": text, "bytes": len(raw), "rate": rate})

    def _save_avatar(self) -> None:
        """保存网页上传的角色头像（dataURL → cache/avatars/*.png）。"""
        data = self._read_json()
        character_id = str(data.get("character_id") or "")
        image = str(data.get("image") or "")
        clearing = bool(data.get("clear"))
        if not character_id or (not clearing and not image.startswith("data:image/")):
            self._send_json({"error": "缺少角色或图片"}, 400)
            return
        characters = getattr(self.app._services, "characters", None)
        if characters is None:
            self._send_json({"error": "角色服务不可用"}, 503)
            return
        character = self._character(character_id)
        if character is None:
            self._send_json({"error": "角色不存在"}, 404)
            return
        previous = str(getattr(character, "avatar_path", "") or "")
        if clearing:
            character.avatar_path = ""
            try:
                characters.save_character(character)
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": f"保存角色失败：{exc}"}, 500)
                return
            self._drop_avatar_file(previous)
            self._send_json({"avatar_url": ""})
            return
        _, _, payload = image.partition(",")
        if not payload:
            self._send_json({"error": "图片数据为空"}, 400)
            return
        try:
            raw = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError):
            self._send_json({"error": "图片数据不合法"}, 400)
            return
        if not raw or len(raw) > _MAX_AVATAR_BODY:
            self._send_json({"error": "图片太大，请换一张小一点的"}, 400)
            return
        suffix = _image_suffix(raw)
        if suffix is None:
            self._send_json({"error": "只支持 PNG / JPEG / WebP 图片"}, 400)
            return
        try:
            target_dir = get_app_paths().cache_dir / "avatars"
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / f"avatar-{uuid.uuid4().hex}{suffix}"
            target.write_bytes(raw)
        except OSError as exc:
            self._send_json({"error": f"保存头像失败：{exc}"}, 500)
            return
        character.avatar_path = str(target)
        try:
            characters.save_character(character)
        except Exception as exc:  # noqa: BLE001 - 写库失败要回滚文件
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            self._send_json({"error": f"保存角色失败：{exc}"}, 500)
            return
        self._drop_avatar_file(previous)
        self._send_json({"avatar_url": self.app.media_url(str(target))})

    def _drop_avatar_file(self, previous: str) -> None:
        """删除旧头像文件——只删我们自己生成在 cache/avatars 里的。"""
        if not previous:
            return
        try:
            old = Path(previous)
            avatar_dir = (get_app_paths().cache_dir / "avatars").resolve()
            if old.parent.resolve() == avatar_dir:
                old.unlink(missing_ok=True)
        except OSError:
            pass

    def _read_raw(self, limit: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return b""
        if length <= 0 or length > limit:
            return b""
        try:
            return self.rfile.read(length)
        except OSError:
            return b""

    def _chat_stream(self) -> None:
        data = self._read_json()
        character_id = str(data.get("character_id") or "")
        text = str(data.get("text") or "")
        meme_category = str(data.get("meme_category") or "")
        meme_name = str(data.get("meme_name") or "").strip()
        if not self._valid_character(character_id):
            self._send_json({"error": "角色不存在"}, 400)
            return
        attachments = []
        if meme_category:
            try:
                library = get_meme_library()
                descriptor = None
                if meme_name:
                    # 用户在小表情面板里点的那一张：按文件名精确匹配，绝不拼接路径
                    for candidate in library.files(meme_category):
                        if candidate.name == meme_name:
                            descriptor = library.descriptor(meme_category, candidate)
                            break
                if descriptor is None:
                    descriptor = library.descriptor(meme_category)
            except Exception:  # noqa: BLE001
                descriptor = None
            if descriptor is None:
                self._send_json({"error": "表情分类不存在"}, 400)
                return
            attachments = [descriptor]
        if not text.strip() and not attachments:
            self._send_json({"error": "消息不能为空"}, 400)
            return

        chat = getattr(self.app._services, "chat", None)
        if chat is None:
            self._send_json({"error": "聊天服务不可用"}, 503)
            return

        events: queue.Queue = queue.Queue()

        def on_chunk(delta: str) -> None:
            events.put(("chunk", delta))

        def on_thinking(delta: str) -> None:
            events.put(("thinking", delta))

        def on_finished(message: Any) -> None:
            events.put(("done", message))

        def on_error(error: str) -> None:
            events.put(("error", str(error)))

        try:
            history = list(chat.get_history(character_id) or [])
            generation_id = chat.send_message(
                character_id,
                history,
                text,
                on_chunk=on_chunk,
                on_thinking=on_thinking,
                on_finished=on_finished,
                on_error=on_error,
                attachments=attachments or None,
            )
        except Exception as exc:  # noqa: BLE001 - 直接告诉浏览器原因
            self._send_json({"error": f"发送失败：{exc}"}, 500)
            return

        self.app.remember_generation(character_id, generation_id)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        deadline = time.monotonic() + _TIMEOUT
        last_ping = time.monotonic()
        cancelled = False
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._write_event("error", {"error": "生成超时，已取消"})
                    self.app.cancel(character_id)
                    break
                try:
                    kind, payload = events.get(timeout=min(1.0, remaining))
                except queue.Empty:
                    if time.monotonic() - last_ping > 15:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        last_ping = time.monotonic()
                    continue
                if kind == "chunk":
                    self._write_event("chunk", {"text": payload})
                elif kind == "thinking":
                    self._write_event("thinking", {"text": payload})
                elif kind == "done":
                    self._write_event("done", {"message": self._message_payload(payload)})
                    self.app.notify_message(character_id)
                    break
                elif kind == "error":
                    self._write_event("error", {"error": payload})
                    self.app.notify_message(character_id)
                    break
        except (BrokenPipeError, ConnectionResetError):
            cancelled = True
            self.app.cancel(character_id)
        finally:
            self.app.forget_generation(character_id, generation_id)
            if not cancelled:
                try:
                    self.wfile.flush()
                except Exception:  # noqa: BLE001
                    pass

    @staticmethod
    def _group_message_payload(message: dict[str, Any]) -> dict[str, Any]:
        from nexus_ai.services.groupchat import GroupChatService

        return GroupChatService.message_payload(message)

    def _group_chat_stream(self) -> None:
        """群聊 SSE：用户消息 → 场记选人 → 多位成员依次发言（含 AI 互聊）。"""
        data = self._read_json()
        group_id = str(data.get("group_id") or "")
        text = str(data.get("text") or "").strip()
        service = self.app.group_service
        if service is None:
            self._send_json({"error": "群聊服务不可用"}, 503)
            return
        if not group_id:
            self._send_json({"error": "缺少群聊 id"}, 400)
            return
        if not text:
            self._send_json({"error": "消息不能为空"}, 400)
            return
        try:
            group = service.get_group(group_id)
        except Exception as exc:  # noqa: BLE001
            self._send_json({"error": f"读取群聊失败：{exc}"}, 500)
            return
        if group is None:
            self._send_json({"error": "群聊不存在"}, 404)
            return

        events: queue.Queue = queue.Queue()

        def emit(kind: str, payload: dict[str, Any]) -> None:
            events.put((kind, payload))

        try:
            service.start_turn(group_id, text, emit)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        except Exception as exc:  # noqa: BLE001
            self._send_json({"error": f"启动群聊失败：{exc}"}, 500)
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        deadline = time.monotonic() + _GROUP_TIMEOUT
        last_ping = time.monotonic()
        cancelled = False
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._write_event("error", {"error": "群聊生成超时，已取消"})
                    service.cancel(group_id)
                    break
                try:
                    kind, payload = events.get(timeout=min(1.0, remaining))
                except queue.Empty:
                    if time.monotonic() - last_ping > 15:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        last_ping = time.monotonic()
                    continue
                if kind in ("user_message", "message", "speaker_start"):
                    self._write_event(kind, {"message": self._group_message_payload(payload.get("message") or {})})
                elif kind == "done":
                    messages = [
                        self._group_message_payload(item) for item in (payload.get("messages") or [])
                    ]
                    self._write_event("done", {"spoken": payload.get("spoken") or [], "messages": messages})
                    break
                else:
                    self._write_event(kind, payload)
                    if kind == "error":
                        break
        except (BrokenPipeError, ConnectionResetError):
            cancelled = True
            service.cancel(group_id)
        finally:
            if not cancelled:
                try:
                    self.wfile.flush()
                except Exception:  # noqa: BLE001
                    pass

    def _write_event(self, event: str, payload: dict[str, Any]) -> None:
        line = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        self.wfile.write(line.encode("utf-8"))
        self.wfile.flush()

    def _serve_media(self, query: dict[str, list[str]]) -> None:
        raw = (query.get("path") or [""])[0]
        if not raw:
            self._send_text("缺少 path", 400)
            return
        target = Path(raw)
        if not target.is_absolute():
            self._send_text("非法路径", 400)
            return
        roots = [get_meme_library().root.resolve()]
        try:
            roots.append((get_app_paths().cache_dir / "images").resolve())
        except Exception:  # noqa: BLE001
            pass
        try:
            # 角色头像等用户上传的图片放在数据目录下
            roots.append(get_app_paths().data_dir.resolve())
        except Exception:  # noqa: BLE001
            pass
        try:
            resolved = target.resolve()
        except OSError:
            self._send_text("非法路径", 400)
            return
        if not any(_is_under(resolved, root) for root in roots):
            self._send_text("不允许访问该路径", 403)
            return
        if resolved.suffix.lower() not in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}:
            self._send_text("不是图片", 403)
            return
        if not resolved.is_file():
            self._send_text("文件不存在", 404)
            return
        self._send_file(resolved, cache="public, max-age=86400")


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _audio_mime(data: bytes) -> str:
    """按文件头判断音频格式（TTS 后端可能出 WAV，也可能出 MP3/Ogg）。"""
    head = bytes(data[:12])
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head[:3] == b"ID3" or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    if head[:4] == b"OggS":
        return "audio/ogg"
    if head[:4] == b"fLaC":
        return "audio/flac"
    return "application/octet-stream"


def _image_suffix(data: bytes) -> str | None:
    """按文件头判断图片格式，返回落盘后缀；不认识就返回 None。"""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:2] == b"\xff\xd8":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None
