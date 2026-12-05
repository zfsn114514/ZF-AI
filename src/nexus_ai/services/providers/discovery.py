"""本地模型服务探测（LM Studio / Ollama / llama.cpp / 任意 OpenAI 兼容端点）。

为什么需要
----------
用户装好本地模型后最常见的状态是：**服务在跑，但软件里没有配置任何
Provider**——于是每次发消息都只会得到一句"尚未配置模型服务"，
看起来就是"这软件什么都干不了"。

本模块把"哪些地址算本地模型服务"这件事收在一处，
让装配层可以在启动时自动接上本地模型，让 UI 可以一键填写配置。

约定
----
* 只探测**回环地址**（127.0.0.1 / localhost），不碰外网；
* 统一用 OpenAI 兼容的 ``{base}/models`` 端点取模型列表；
* 任何失败都只是"没探测到"，绝不抛异常。

为什么要扫描端口
----------------
桌面端模型应用（LM Studio / Bionic / 各类"一键启动"壳）经常**不监听固定
端口**——重启一次就换一个（实测见过 2253 / 1235 / 18434）。只探几个写死的
端口等于赌运气，所以这里在候选端口之外，再扫一遍本机所有回环监听端口，
用严格的响应形状校验过滤掉误报（同一个端口上可能跑着别的 HTTP 服务）。
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from nexus_ai.core.models import LocalServer
from nexus_ai.core.ports import listening_loopback_ports

logger = logging.getLogger(__name__)

__all__ = [
    "LocalServer",
    "LOCAL_CANDIDATES",
    "detect_local_servers",
    "probe_endpoint",
    "shutdown_discovery",
    "resume_discovery",
    "shutdown_scan_executor",
]


@dataclass(frozen=True)
class _Candidate:
    """一个候选的本地服务地址。"""

    name: str
    base_url: str
    provider_type: str = "openai_compatible"


#: 常见的本地模型服务地址（按优先级排列）
#:
#: * ``1234`` / ``1235`` —— LM Studio / Bionic 这类**带桌面端**的本地模型应用
#:   的 OpenAI 兼容端口（桌面端重启后可能换到另一个端口，所以两个都试）；
#: * ``11434`` —— Ollama 默认端口（OpenAI 兼容层）；
#: * ``8080`` —— llama.cpp / llama-server 默认端口
LOCAL_CANDIDATES: tuple[_Candidate, ...] = (
    _Candidate("LM Studio / Bionic", "http://127.0.0.1:1234/v1"),
    _Candidate("LM Studio / Bionic", "http://127.0.0.1:1235/v1"),
    _Candidate("Ollama", "http://127.0.0.1:11434/v1"),
    _Candidate("llama.cpp", "http://127.0.0.1:8080/v1"),
)

#: 扫描回环监听端口时跳过的端口（系统服务 / 常见占用）
_SKIPPED_PORTS = frozenset(
    {
        135, 139, 445, 1433, 1536, 3306, 3389, 5432, 5985, 6379,
        7890, 8000, 8080, 8888, 9200, 9410, 27017,
    }
)

#: 扫描结果的缓存时长（秒）——启动自动接入与"检测本地服务"按钮
#: 常常连着触发，重复扫描会白白开几十条连接。
_CACHE_TTL_S = 30.0

_cache_lock = threading.Lock()
_scan_cache: dict[int, tuple[float, LocalServer | None]] = {}

#: 缓存未命中标记
_MISS = object()

#: **扫描全局串行锁**。
#:
#: 装配多个服务实例时，每个实例的"自动接入本地模型"线程都会触发一次扫描；
#: 并发扫描会同时开出几十条端口连接（每个端口一次 HTTP 探测），
#: 在 Windows 上足以把 Qt 主线程搞崩（access violation）。
#: 加锁后同一时刻只有一次扫描，其余调用直接复用缓存。
_scan_lock = threading.Lock()

_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()

#: 进程收尾信号。
#:
#: 解释器退出时，如果还有后台线程正卡在 ``socket.connect`` 里，
#: CPython 会先清空模块状态、再让线程继续跑——在 Python 3.14 上
#: 这会直接触发 ``Windows fatal exception: access violation``。
#: 所以收尾前必须先让所有探测停下来（见 :func:`shutdown_discovery`）。
_shutdown = threading.Event()


def shutdown_discovery() -> None:
    """请求停止所有正在进行的本地服务探测。

    置位后：

    * :func:`detect_local_servers` 立刻返回空列表；
    * 已经开始的探测会在当前这一次请求结束后停下（超时上限内）。

    之所以需要它：探测线程是后台线程，而解释器收尾时不会等 daemon 线程，
    线程里的 socket 连接就可能撞上模块状态清理（use-after-free）。

    信号是**全局**的，所以显式关停之后要用 :func:`resume_discovery` 恢复
    （否则同一个进程里后续的探测会一直被判成"已停机"）。
    """
    _shutdown.set()


def resume_discovery() -> None:
    """清除停机信号，让探测能力恢复可用。

    与 :func:`shutdown_discovery` 成对使用：显式关停（例如
    ``shutdown_services()``）之后调用它，进程若还要继续运行（例如测试
    里重新装配服务）就能再次探测。
    """
    _shutdown.clear()


def shutdown_scan_executor() -> None:
    """关闭共享的扫描线程池（退出路径调用）。

    线程池的线程是**非守护**线程，不关掉的话退出后仍然残留。
    关掉后 :func:`_shared_executor` 会在下次需要时重新创建。
    """
    global _executor
    with _executor_lock:
        executor = _executor
        _executor = None
    if executor is not None:
        executor.shutdown(wait=True)



def _cached_port(port: int) -> LocalServer | None | object:
    """取某个端口的缓存结果；没有缓存时返回 ``_MISS``。"""
    with _cache_lock:
        hit = _scan_cache.get(port)
        if hit is None:
            return _MISS
        at, server = hit
        if time.monotonic() - at > _CACHE_TTL_S:
            _scan_cache.pop(port, None)
            return _MISS
        return server


def _store_port(port: int, server: LocalServer | None) -> None:
    with _cache_lock:
        _scan_cache[port] = (time.monotonic(), server)


def _shared_executor() -> ThreadPoolExecutor:
    """全进程共用一个扫描线程池。

    每次扫描都新建线程池的话，装配多个服务实例时会同时开出几百条
    连接线程——没必要，而且容易把系统资源打满。
    """
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=8, thread_name_prefix="nexus-local-scan"
            )
        return _executor


@dataclass(frozen=True)
class _Probe:
    """一次探测的结果。"""

    models: tuple[str, ...]
    requires_api_key: bool
    is_model_server: bool


def _get_models_payload(base_url: str, timeout: float) -> tuple[object, bool]:
    """取回 ``{base}/models`` 的原始响应体。

    Returns:
        ``(payload, 是否需要 API Key)``。连接失败/非 2xx 抛异常。
    """
    import httpx

    from nexus_ai.core.net import cached_ssl_context, should_bypass_proxy

    with httpx.Client(
        base_url=base_url,
        timeout=httpx.Timeout(timeout),
        trust_env=not should_bypass_proxy(base_url),
        verify=cached_ssl_context(),
    ) as client:
        response = client.get("/models")
        if response.status_code in (401, 403):
            return None, True
        response.raise_for_status()
        return response.json(), False


def _looks_like_key_protected_model_server(base_url: str, timeout: float) -> bool:
    """401 之后的二次确认：这个地址到底是不是本地模型服务。

    单纯"401"不能作为判据——本机上任何需要鉴权的 HTTP 服务都会回 401。
    这里改用两个**本地模型服务的专属端点**来确认：

    * llama.cpp / llama-server：``GET /health`` → ``{"status":"ok"}``（免鉴权）
    * LM Studio / Bionic：``GET /api/v0/models`` → 原生模型列表 JSON（免鉴权）
    """
    import httpx

    from nexus_ai.core.net import cached_ssl_context, should_bypass_proxy

    root = base_url[: -len("/v1")] if base_url.rstrip("/").endswith("/v1") else base_url
    with httpx.Client(
        base_url=root,
        timeout=httpx.Timeout(timeout),
        trust_env=not should_bypass_proxy(root),
        verify=cached_ssl_context(),
    ) as client:
        try:
            response = client.get("/health")
            if response.status_code == 200:
                try:
                    if str(response.json().get("status", "")).lower() == "ok":
                        return True
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass
        try:
            response = client.get("/api/v0/models")
            if response.status_code == 200:
                payload = response.json()
                if isinstance(payload, dict) and payload.get("data"):
                    return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _models_of(payload: object) -> list[str]:
    """从 OpenAI 风格的响应体里取出模型 ID 列表。"""
    raw = payload.get("data") if isinstance(payload, dict) else payload
    models: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("id"):
                models.append(str(item["id"]))
            elif isinstance(item, str) and item:
                models.append(item)
    return models


def _looks_like_model_list(payload: object) -> bool:
    """校验响应体确实是 OpenAI 风格的模型列表（用来排除端口扫描的误报）。"""
    if isinstance(payload, dict):
        payload = payload.get("data")
    if not isinstance(payload, list) or not payload:
        return False
    for item in payload[:3]:
        if isinstance(item, dict) and item.get("id"):
            return True
        if isinstance(item, str) and item:
            return True
    return False


def _probe(base_url: str, timeout: float) -> _Probe:
    """探测一个地址，返回结构化结果（不抛异常）。"""
    if _shutdown.is_set():
        return _Probe(models=(), requires_api_key=False, is_model_server=False)
    try:
        payload, needs_key = _get_models_payload(base_url, timeout)
    except Exception as exc:  # noqa: BLE001 - 探测失败只是"没有"
        logger.debug("探测 %s 失败：%s", base_url, type(exc).__name__)
        return _Probe(models=(), requires_api_key=False, is_model_server=False)
    if needs_key:
        # 服务在，但需要 API Key：还要再确认它确实是模型服务
        if not _looks_like_key_protected_model_server(base_url, timeout):
            return _Probe(models=(), requires_api_key=False, is_model_server=False)
        return _Probe(models=(), requires_api_key=True, is_model_server=True)
    if not _looks_like_model_list(payload):
        return _Probe(models=(), requires_api_key=False, is_model_server=False)
    return _Probe(models=tuple(_models_of(payload)), requires_api_key=False, is_model_server=True)


def _probe_port(port: int, timeout: float) -> LocalServer | None:
    """探测单个回环端口；不是模型服务时返回 None。"""
    base_url = f"http://127.0.0.1:{port}/v1"
    result = _probe(base_url, timeout)
    if not result.is_model_server:
        return None
    return LocalServer(
        name=f"127.0.0.1:{port}",
        base_url=base_url,
        models=result.models,
        requires_api_key=result.requires_api_key,
    )


def _listening_loopback_ports() -> list[int]:
    """列出本机正在监听的回环端口（实现见 ``nexus_ai.core.ports``）。"""
    try:
        return listening_loopback_ports()
    except Exception:  # noqa: BLE001
        return []


def _port_of(base_url: str) -> int | None:
    """从 base_url 里取出端口号。"""
    try:
        from urllib.parse import urlparse

        return urlparse(base_url).port
    except Exception:  # noqa: BLE001
        return None


def probe_endpoint(base_url: str, timeout: float = 2.0) -> tuple[tuple[str, ...], bool]:
    """探测一个已知的 OpenAI 兼容地址。

    Returns:
        ``(模型列表, 是否需要 API Key)``；地址不可用时返回 ``((), False)``。
        **本函数永不抛异常。**
    """
    result = _probe(base_url, timeout)
    if not result.is_model_server:
        return (), False
    return result.models, result.requires_api_key


def is_loopback_url(base_url: str) -> bool:
    """地址是否指向本机回环（用于判断能否被"本地服务自愈"改写）。"""
    try:
        from urllib.parse import urlparse

        host = (urlparse(base_url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return False
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")


def detect_local_servers(timeout: float = 2.0, scan: bool = True) -> list[LocalServer]:
    """探测本机上的模型服务，返回可达的服务列表。

    Args:
        timeout: 单个端点的超时预算（秒）。默认 2 秒——启动时不能卡住。
        scan: 是否额外扫描回环监听端口（关闭则只探已知候选端口）。

    Returns:
        探测到的服务列表（已知候选优先，其次是扫描到的端口）；
        没有可达服务时返回空列表。
        **本函数永不抛异常。**
    """
    found: list[LocalServer] = []
    seen_ports: set[int] = set()

    if _shutdown.is_set():
        return found

    def _add(server: LocalServer | None) -> None:
        if server is None:
            return
        port = _port_of(server.base_url)
        if port is not None:
            if port in seen_ports:
                return
            seen_ports.add(port)
        found.append(server)

    # 1) 已知候选端口（优先，端口语义更清楚）——每次都重新探，
    #    这样用户刚改了配置立刻能看出结果
    for candidate in LOCAL_CANDIDATES:
        if _shutdown.is_set():
            break
        result = _probe(candidate.base_url, timeout)
        if not result.is_model_server:
            logger.debug("本地服务 %s(%s) 不可达", candidate.name, candidate.base_url)
            continue
        if not result.models and not result.requires_api_key:
            # 服务在但没有可用模型：仍然算探测到（用户可能正在加载模型）
            logger.info("本地服务 %s 可达，但当前没有可用模型", candidate.name)
        _add(
            LocalServer(
                name=candidate.name,
                base_url=candidate.base_url,
                provider_type=candidate.provider_type,
                models=result.models,
                requires_api_key=result.requires_api_key,
            )
        )

    # 2) 扫描其余回环监听端口（桌面端应用常换端口）
    if scan and not _shutdown.is_set():
        with _scan_lock:
            if _shutdown.is_set():
                return found
            extra_ports = [
                p
                for p in _listening_loopback_ports()
                if p not in seen_ports and p not in _SKIPPED_PORTS and p > 1024
            ]
            if extra_ports:
                short_timeout = min(timeout, 0.8)
                pool = _shared_executor()
                results = list(pool.map(lambda p: _probe_port(p, short_timeout), extra_ports))
                for server in results:
                    if server is not None:
                        _add(server)

    if found:
        logger.info(
            "探测到本地模型服务：%s",
            ", ".join(f"{s.name}({s.base_url})" for s in found),
        )
    return found


def _probe_ports(ports: list[int], timeout: float) -> list[LocalServer | None]:
    """批量探测端口（结果按端口缓存，避免重复开连接）。"""
    todo: list[int] = []
    cached: dict[int, LocalServer | None] = {}
    for port in ports:
        hit = _cached_port(port)
        if hit is _MISS:
            todo.append(port)
        else:
            cached[port] = hit  # type: ignore[assignment]

    if todo:
        pool = _shared_executor()
        for port, server in zip(todo, pool.map(lambda p: _probe_port(p, timeout), todo)):
            _store_port(port, server)
            cached[port] = server
    return [cached.get(p) for p in ports]
