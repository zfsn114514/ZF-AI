"""Provider HTTP 探活客户端（独立可导入，不依赖 service 状态）。

设计要点
--------
* 支持两类协议：
  - OpenAI 兼容：``GET {base}/models`` 验证 + 可选 ``POST {base}/chat/completions`` 探活
  - Ollama：``GET {base}/api/version`` + ``GET {base}/api/tags``（模型列表）
* 使用 httpx 同步客户端；``trust_env=True`` 默认尊重 ``HTTP_PROXY``/
  ``HTTPS_PROXY``/``NO_PROXY`` 等代理环境变量。
* API Key 通过 ``Authorization: Bearer <key>`` 携带。
* 总预算超时（``timeout`` 秒内必须给出结果）+ 连接/读超时，失败统一映射为
  中文可读信息（超时 / DNS / 401 / 403 / 404 / 5xx / SSL / 取消）。
* 取消：传入 ``threading.Event``，探测过程中以 ~50ms 粒度轮询；即使请求
  正在飞行中也能在 200ms 内返回"已取消"（飞行中的请求由守护线程自然结束）。

Agent 04（聊天引擎）可直接复用本模块发起真实请求的辅助函数；本模块不导入
service 状态，也不导入 nexus_ai.db。
"""
from __future__ import annotations

import json
import ssl
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol

import httpx

from nexus_ai.core.net import cached_ssl_context, should_bypass_proxy

__all__ = [
    "ProbeResult",
    "ProviderProbeError",
    "ProbeConfigLike",
    "normalize_base_url",
    "probe_provider",
    "probe_openai_compatible",
    "probe_ollama",
    "fetch_model_list",
]


# ---------------------------------------------------------------------------
# 错误与结果类型
# ---------------------------------------------------------------------------

_ERROR_KINDS = (
    "cancelled",
    "timeout",
    "dns",
    "connection",
    "auth",
    "forbidden",
    "not_found",
    "server",
    "ssl",
    "http",
    "invalid_url",
    "unknown",
)


class ProviderProbeError(Exception):
    """探活失败。``message`` 为中文可读信息；``kind`` 为机器可读分类。"""

    def __init__(self, message: str, *, kind: str = "unknown", detail: str = "") -> None:
        super().__init__(message)
        if kind not in _ERROR_KINDS:  # pragma: no cover - 防御
            kind = "unknown"
        self.message = message
        self.kind = kind
        self.detail = detail


class ProbeConfigLike(Protocol):
    """duck-type：兼容 ``ProviderConfig`` 或任意带同名字段的对象/dict。"""

    provider_type: str
    base_url: str
    api_key: str


@dataclass
class ProbeResult:
    """一次探活的结果。"""

    ok: bool
    message: str = ""
    latency_ms: float = 0.0
    model_list: list[str] = field(default_factory=list)
    detail: str = ""


def _get_field(config: Any, name: str, default: str = "") -> str:
    if isinstance(config, Mapping):
        return str(config.get(name, default) or default)
    return str(getattr(config, name, default) or default)


# ---------------------------------------------------------------------------
# URL 归一化
# ---------------------------------------------------------------------------

def normalize_base_url(base_url: str) -> str:
    """去除空白与末尾斜杠；空值按原样返回（由调用方报错）。"""
    return (base_url or "").strip().rstrip("/")


# ---------------------------------------------------------------------------
# 取消辅助：飞行中的请求也能快速取消
# ---------------------------------------------------------------------------

_CANCEL_POLL_INTERVAL = 0.05


def _run_cancellable(
    call: Callable[[], Any],
    cancel_event: threading.Event | None,
) -> Any:
    """在辅助线程中执行 ``call``，轮询 ``cancel_event``。

    未传 cancel_event 时同步执行。取消时抛出 ``ProviderProbeError(kind="cancelled")``，
    辅助线程为守护线程，飞行的 HTTP 请求会在自身超时后自然结束，不阻塞调用方。
    """
    if cancel_event is None:
        return call()
    if cancel_event.is_set():
        raise ProviderProbeError("已取消", kind="cancelled")

    done = threading.Event()
    box: dict[str, Any] = {}

    def _target() -> None:
        try:
            box["value"] = call()
        except BaseException as exc:  # noqa: BLE001 - 原样转交
            box["error"] = exc
        finally:
            done.set()

    threading.Thread(target=_target, daemon=True).start()
    while not done.wait(_CANCEL_POLL_INTERVAL):
        if cancel_event.is_set():
            raise ProviderProbeError("已取消", kind="cancelled")
    if "error" in box:
        raise box["error"]
    return box.get("value")


# ---------------------------------------------------------------------------
# 超时预算与失败映射
# ---------------------------------------------------------------------------

_DEFAULT_CONNECT_TIMEOUT = 5.0
_DEFAULT_READ_TIMEOUT = 8.0


def _request_timeout(remaining: float) -> httpx.Timeout:
    remaining = max(0.5, remaining)
    return httpx.Timeout(
        connect=min(_DEFAULT_CONNECT_TIMEOUT, remaining),
        read=min(_DEFAULT_READ_TIMEOUT, remaining),
        write=min(5.0, remaining),
        pool=min(5.0, remaining),
    )


def _check_deadline(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise ProviderProbeError("连接超时：探测总时间超限", kind="timeout")


def _describe_http_status(status_code: int, body_snippet: str) -> ProviderProbeError:
    if status_code == 401:
        return ProviderProbeError(
            "认证失败（401）：API Key 无效或缺失", kind="auth", detail=body_snippet
        )
    if status_code == 403:
        return ProviderProbeError(
            "无访问权限（403）：该密钥或来源被服务器拒绝", kind="forbidden", detail=body_snippet
        )
    if status_code == 404:
        return ProviderProbeError(
            "接口不存在（404）：请检查 base_url 是否正确（OpenAI 兼容地址通常以 /v1 结尾）",
            kind="not_found",
            detail=body_snippet,
        )
    if 500 <= status_code < 600:
        return ProviderProbeError(
            f"服务器错误（{status_code}）：Provider 端暂时不可用", kind="server", detail=body_snippet
        )
    return ProviderProbeError(
        f"请求被拒绝（{status_code}）", kind="http", detail=body_snippet
    )


def _describe_exception(exc: Exception) -> ProviderProbeError:
    """把 httpx / ssl 异常映射为中文可读信息。"""
    if isinstance(exc, ProviderProbeError):
        return exc

    text = str(exc).lower()
    if isinstance(exc, (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout)):
        return ProviderProbeError("连接超时：服务器长时间未响应", kind="timeout", detail=str(exc))
    if isinstance(exc, httpx.InvalidURL):
        return ProviderProbeError("地址无效：base_url 格式不正确", kind="invalid_url", detail=str(exc))
    if isinstance(exc, httpx.ConnectError):
        if "name or service not known" in text or "nodename" in text or "getaddrinfo" in text or "no address" in text:
            return ProviderProbeError(
                "域名解析失败：无法找到该服务器（请检查 base_url 与网络）",
                kind="dns",
                detail=str(exc),
            )
        if "certificate" in text or "ssl" in text:
            return ProviderProbeError("SSL 证书验证失败", kind="ssl", detail=str(exc))
        return ProviderProbeError(
            "无法连接到服务器：网络不可达或端口未开放", kind="connection", detail=str(exc)
        )
    if isinstance(exc, httpx.ReadError):
        return ProviderProbeError("网络读取失败：连接被中断", kind="connection", detail=str(exc))
    if isinstance(exc, ssl.SSLError) or "certificate verify failed" in text:
        return ProviderProbeError("SSL 证书验证失败", kind="ssl", detail=str(exc))
    if isinstance(exc, httpx.HTTPError):
        return ProviderProbeError("网络请求失败", kind="connection", detail=str(exc))
    if isinstance(exc, json.JSONDecodeError):
        return ProviderProbeError("响应格式错误：服务器返回了非 JSON 内容", kind="http", detail=str(exc))
    return ProviderProbeError(f"探测失败：{type(exc).__name__}", kind="unknown", detail=str(exc))


# ---------------------------------------------------------------------------
# 底层请求
# ---------------------------------------------------------------------------

def _request_json(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    deadline: float,
    cancel_event: threading.Event | None,
    json_body: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    _check_deadline(deadline)
    remaining = deadline - time.monotonic()

    def _call() -> dict[str, Any]:
        response = client.request(
            method,
            url,
            json=json_body,
            timeout=_request_timeout(remaining),
        )
        if response.status_code >= 400:
            snippet = response.text[:200] if response.text else ""
            raise _describe_http_status(response.status_code, snippet)
        return response.json()

    return _run_cancellable(_call, cancel_event)  # type: ignore[return-value]


def _client_for(base_url: str, api_key: str) -> httpx.Client:
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    # trust_env=True（默认）尊重 HTTP_PROXY / HTTPS_PROXY / NO_PROXY 环境变量
    # 与 Windows 系统代理设置；但**本地/内网地址一律直连**——否则本机
    # Ollama / LM Studio 的请求会被绕到代理上，直接不可用。
    trust_env = not should_bypass_proxy(base_url)
    return httpx.Client(
        base_url=base_url,
        headers=headers,
        trust_env=trust_env,
        follow_redirects=True,
        # 复用缓存的 SSL 上下文：新建 httpx.Client 默认要现建 SSL 上下文
        # （Windows 上加载系统证书库约 1.8 秒），探活会被拖成"卡住"。
        verify=cached_ssl_context(),
    )


# ---------------------------------------------------------------------------
# 各协议探测实现
# ---------------------------------------------------------------------------

def probe_openai_compatible(
    base_url: str,
    api_key: str = "",
    *,
    model_id: str = "",
    timeout: float = 10.0,
    cancel_event: threading.Event | None = None,
    chat_probe: bool = False,
) -> ProbeResult:
    """OpenAI 兼容协议：GET /models 验证；可选 POST /chat/completions 探活。"""
    base_url = normalize_base_url(base_url)
    if not base_url.startswith(("http://", "https://")):
        raise ProviderProbeError(
            "地址无效：base_url 必须以 http:// 或 https:// 开头", kind="invalid_url"
        )

    deadline = time.monotonic() + max(0.5, timeout)
    started = time.monotonic()

    def _probe() -> ProbeResult:
        # 建客户端放进可取消流程内：客户端初始化（含证书加载）不应拖慢取消响应
        with _client_for(base_url, api_key) as client:
            data = _request_json(
                client, "GET", "/models", deadline=deadline, cancel_event=cancel_event
            )
            raw_models = data.get("data") if isinstance(data, dict) else data
            model_list = []
            if isinstance(raw_models, list):
                for item in raw_models:
                    if isinstance(item, dict) and item.get("id"):
                        model_list.append(str(item["id"]))
                    elif isinstance(item, str):
                        model_list.append(item)

            if chat_probe:
                _check_deadline(deadline)
                payload = {
                    "model": model_id or (model_list[0] if model_list else "gpt-3.5-turbo"),
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 1,
                    "stream": False,
                }
                _request_json(
                    client,
                    "POST",
                    "/chat/completions",
                    deadline=deadline,
                    cancel_event=cancel_event,
                    json_body=payload,
                )

        latency_ms = (time.monotonic() - started) * 1000.0
        message = f"连接成功：发现 {len(model_list)} 个模型"
        if chat_probe:
            message = "连接成功：模型列表与对话探活均正常"
        return ProbeResult(
            ok=True, message=message, latency_ms=latency_ms, model_list=model_list
        )

    try:
        return _run_cancellable(_probe, cancel_event)
    except Exception as exc:  # noqa: BLE001 - 统一归一化
        raise _describe_exception(exc) from exc


def probe_ollama(
    base_url: str,
    *,
    timeout: float = 10.0,
    cancel_event: threading.Event | None = None,
    **_ignored: Any,
) -> ProbeResult:
    """Ollama 协议：GET /api/version 探活 + GET /api/tags 取模型列表。"""
    base_url = normalize_base_url(base_url)
    if not base_url.startswith(("http://", "https://")):
        raise ProviderProbeError(
            "地址无效：base_url 必须以 http:// 或 https:// 开头", kind="invalid_url"
        )

    deadline = time.monotonic() + max(0.5, timeout)
    started = time.monotonic()

    def _probe() -> ProbeResult:
        with _client_for(base_url, "") as client:
            # /api/version 为探活主端点；部分旧版本缺失时降级为仅 /api/tags
            try:
                _request_json(
                    client, "GET", "/api/version", deadline=deadline, cancel_event=cancel_event
                )
            except ProviderProbeError as exc:
                if exc.kind not in ("not_found", "http"):
                    raise
            tags = _request_json(
                client, "GET", "/api/tags", deadline=deadline, cancel_event=cancel_event
            )
            model_list = []
            models = tags.get("models") if isinstance(tags, dict) else None
            if isinstance(models, list):
                for item in models:
                    if isinstance(item, dict) and item.get("name"):
                        model_list.append(str(item["name"]))
                    elif isinstance(item, str):
                        model_list.append(item)

        latency_ms = (time.monotonic() - started) * 1000.0
        return ProbeResult(
            ok=True,
            message=f"连接成功：Ollama 可用，发现 {len(model_list)} 个模型",
            latency_ms=latency_ms,
            model_list=model_list,
        )

    try:
        return _run_cancellable(_probe, cancel_event)
    except Exception as exc:  # noqa: BLE001 - 统一归一化
        raise _describe_exception(exc) from exc


def probe_provider(
    config: ProbeConfigLike,
    *,
    timeout: float = 10.0,
    cancel_event: threading.Event | None = None,
    chat_probe: bool = False,
) -> ProbeResult:
    """按 provider_type 分发探测。任何失败都以 ``ProviderProbeError`` 抛出。"""
    provider_type = _get_field(config, "provider_type", "openai_compatible")
    base_url = _get_field(config, "base_url")
    api_key = _get_field(config, "api_key")
    model_id = _get_field(config, "model_id")

    if not base_url.strip():
        raise ProviderProbeError("base_url 为空：请先填写服务地址", kind="invalid_url")

    try:
        if provider_type == "ollama":
            return probe_ollama(base_url, timeout=timeout, cancel_event=cancel_event)
        # openai_compatible / custom / 其他未知类型均按 OpenAI 兼容处理
        return probe_openai_compatible(
            base_url,
            api_key,
            model_id=model_id,
            timeout=timeout,
            cancel_event=cancel_event,
            chat_probe=chat_probe,
        )
    except Exception as exc:  # noqa: BLE001 - 统一归一化
        raise _describe_exception(exc) from exc


def fetch_model_list(
    config: ProbeConfigLike,
    *,
    timeout: float = 10.0,
    cancel_event: threading.Event | None = None,
) -> list[str]:
    """便捷函数：仅获取模型列表（失败抛 ``ProviderProbeError``）。"""
    return probe_provider(config, timeout=timeout, cancel_event=cancel_event).model_list
