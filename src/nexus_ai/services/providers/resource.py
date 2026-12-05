"""模型资源调度：租约、并发限额、优先级排队与"请求式"卸载。

ADR-07（铁律，写进代码注释）
----------------------------
**绝不**调用 ``os.kill`` / ``taskkill`` / ``TerminateProcess`` / ``SIGKILL``
等任何进程终止 API。LM Studio、Ollama 这类外部服务的模型加载状态由它们
自己管理；我们能做的只有**请求卸载**，结果���四态之一，不是布尔成功：

============  含义
============  ==================================================
``unloaded``  Provider 确认已卸载
``skipped``   未尝试卸载（不支持强载、或仍有其它租约占用）
``refused``   Provider 明确拒绝卸载
``deferred``  Provider 表示稍后再处理
============  ==================================================

因此本模块**不 import** ``os`` / ``subprocess`` / ``psutil`` 等任何具备
进程控制能力的库；卸载动作一律通过注入的 ``unload_requester`` 回调发起，
回调本身由上层决定如何与 Provider 通信。

并发策略
--------
* 同一 Provider 同时进行的请求数上限可配：本地（Ollama/LM Studio）默认 1，
  云端默认 4。
* 超出上限时**排队**，不抛错；只有排队超时才抛 ``ResourceBusyError``。
* 排队按 ``priority`` 排序（high > normal > low），同级按先来先到。
* 排队时长计入 :meth:`ModelResourceManager.status`，便于 UI 展示。
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Literal, Protocol, runtime_checkable

from nexus_ai.core.models import ProviderConfig

__all__ = [
    "UnloadOutcome",
    "Lease",
    "GateLease",
    "ProviderCapabilities",
    "ResourceBusyError",
    "ModelResourceManager",
    "ModelUsageGate",
    "global_model_gate",
]

logger = logging.getLogger(__name__)

UnloadOutcome = Literal["unloaded", "skipped", "refused", "deferred"]

_PRIORITY_RANK: dict[str, int] = {"high": 0, "normal": 1, "low": 2}

_LOCAL_PROVIDER_TYPES = {
    "ollama",
    "lmstudio",
    "lm_studio",
    "llamacpp",
    "llama_cpp",
    "local",
}


class ResourceBusyError(RuntimeError):
    """资源排队超时。"""

    def __init__(self, message: str, *, provider_id: str = "", model_id: str = "") -> None:
        super().__init__(message)
        self.provider_id = provider_id
        self.model_id = model_id


@dataclass(frozen=True)
class Lease:
    """一次模型使用的租约。"""

    provider_id: str
    model_id: str
    lease_id: str


@dataclass(frozen=True)
class GateLease:
    """一次模型占用（同步闸门的租约）。"""

    key: str
    model_id: str
    lease_id: str
    holder: str = ""
    waited: float = 0.0


class ModelUsageGate:
    """进程级的"同一模型同时只跑一个任务"闸门（**同步**、线程安全）。

    为什么已经有 :class:`ModelResourceManager` 还要再来一个
    ------------------------------------------------------
    ``ModelResourceManager`` 是**异步**接口（``asyncio.Condition`` + Future），
    而聊天生成、实时语音这些调用方都跑在**工作线程**里。把 async 语义接进
    线程池需要跨事件循环搭桥，既容易死锁，也让"一个任务等另一个"这种
    最简单的需求变得复杂。

    "同一个本地模型同时只跑一个任务"本身只需要一把线程锁，所以这里给出
    **同步**的最小实现：

    * **本机地址**（127.0.0.1 / localhost / ::1）→ 并发上限 1。其它任务
      排队等待，避免同时加载两份权重把显存吃光（8GB 卡上尤其致命）；
    * **云端地址** → 并发上限 4（基本不会排队）；
    * 排队超时抛 :class:`ResourceBusyError`，由调用方决定是等还是降级；
    * 排队按 ``priority`` 排序（high > normal > low），同级先来先到。

    全进程共用一个实例（:func:`global_model_gate`），因此**聊天窗口**与
    **实时语音会话**（两者共用同一个 ``ChatService``）天然互斥——
    这正是"语音功能不能挤占聊天模型资源"要的效果。
    """

    def __init__(self, *, local_limit: int = 1, cloud_limit: int = 4) -> None:
        self._local_limit = max(1, int(local_limit))
        self._cloud_limit = max(1, int(cloud_limit))
        self._cond = threading.Condition(threading.RLock())
        self._holders: dict[str, list[GateLease]] = {}
        self._waiters: list[tuple[int, int, str, str, float]] = []
        self._seq = 0
        self._wait_times: list[float] = []

    # -- 内部 ------------------------------------------------------------
    @staticmethod
    def _key(base_url: str) -> str:
        """把地址归一成"同一台服务器"的标识（忽略路径与末尾斜杠）。"""
        text = (base_url or "").strip()
        if not text:
            return ""
        try:
            from urllib.parse import urlparse

            parsed = urlparse(text)
            host = (parsed.hostname or "").lower()
            port = parsed.port
        except Exception:  # noqa: BLE001 - 地址异常时退回原串
            return text.rstrip("/")
        if not host:
            return text.rstrip("/")
        return f"{host}:{port}" if port else host

    @staticmethod
    def _is_local(key: str) -> bool:
        host = key.split(":", 1)[0]
        return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0", "")

    def _limit(self, key: str) -> int:
        return self._local_limit if self._is_local(key) else self._cloud_limit

    # -- 对外 ------------------------------------------------------------
    def acquire(
        self,
        base_url: str,
        model_id: str = "",
        *,
        timeout: float = 120.0,
        priority: str = "normal",
        holder: str = "",
    ) -> GateLease | None:
        """占用模型；返回 ``None`` 表示无需占用（地址为空）。

        Raises:
            ResourceBusyError: 排队超时仍没拿到名额。
        """
        key = self._key(base_url)
        if not key:
            return None
        rank = _PRIORITY_RANK.get((priority or "normal").lower(), 1)
        deadline = time.monotonic() + max(0.0, float(timeout))
        started = time.monotonic()
        with self._cond:
            waiter: tuple[int, int, str, str, float] | None = None
            while True:
                # 被唤醒后重新排队：先把旧的候补项摘掉，再看有没有名额
                if waiter is not None:
                    self._drop_waiter(waiter)
                    waiter = None
                limit = self._limit(key)
                if len(self._holders.get(key, ())) < limit:
                    lease = GateLease(
                        key=key,
                        model_id=model_id,
                        lease_id=uuid.uuid4().hex[:12],
                        holder=holder,
                        waited=round(time.monotonic() - started, 3),
                    )
                    self._holders.setdefault(key, []).append(lease)
                    if lease.waited > 0.05:
                        logger.info(
                            "等待模型空闲 %.1f 秒后继续（%s / %s）",
                            lease.waited,
                            key,
                            model_id or holder,
                        )
                    return lease
                self._seq += 1
                seq = self._seq
                waiter = (rank, seq, key, holder, started)
                self._waiters.append(waiter)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._drop_waiter(waiter)
                    raise ResourceBusyError(
                        f"模型 {key} 正被其它任务占用，排队 {timeout:.0f} 秒仍未空闲"
                    )
                self._cond.wait(remaining)

    def release(self, lease: GateLease | None) -> None:
        """释放占用（幂等）。"""
        if lease is None:
            return
        with self._cond:
            holders = self._holders.get(lease.key)
            if holders:
                self._holders[lease.key] = [h for h in holders if h.lease_id != lease.lease_id]
                if not self._holders[lease.key]:
                    self._holders.pop(lease.key, None)
            self._cond.notify_all()

    def _drop_waiter(self, waiter: tuple[int, int, str, str, float]) -> None:
        try:
            self._waiters.remove(waiter)
        except ValueError:
            pass

    def status(self) -> dict:
        """当前占用与排队情况（便于 UI 展示与排障）。"""
        with self._cond:
            return {
                "holders": {
                    key: [
                        {"model_id": h.model_id, "holder": h.holder, "waited": h.waited}
                        for h in leases
                    ]
                    for key, leases in self._holders.items()
                },
                "waiting": len(self._waiters),
                "limits": {key: self._limit(key) for key in self._holders},
            }

    def is_busy(self, base_url: str) -> bool:
        """该地址当前是否已被占用。"""
        key = self._key(base_url)
        with self._cond:
            return bool(self._holders.get(key))


_GLOBAL_MODEL_GATE = ModelUsageGate()


def global_model_gate() -> ModelUsageGate:
    """全进程共用的模型占用闸门。

    聊天窗口与实时语音会话都经过同一个 ``ChatService`` → 同一个客户端 →
    同一个闸门，因此两边的模型调用天然互斥。
    """
    return _GLOBAL_MODEL_GATE


@dataclass(frozen=True)
class ProviderCapabilities:
    """Provider 能力描述。

    ``supports_forced_unload`` 为 False 时，:meth:`ModelResourceManager.release`
    **不会尝试任何卸载动作**，直接返回 ``skipped``——这是 ADR-07 的落地闸门。
    """

    kind: Literal["local", "cloud"] = "cloud"
    max_concurrency: int = 4
    supports_forced_unload: bool = False


@runtime_checkable
class ProviderDirectory(Protocol):
    """Provider 目录（只读）。"""

    def list_all(self) -> list[ProviderConfig]: ...

    def get(self, provider_id: str) -> ProviderConfig | None: ...


@dataclass(order=True)
class _Waiter:
    """排队等待者。"""

    priority_rank: int
    seq: int
    provider_id: str = field(compare=False)
    future: asyncio.Future = field(compare=False, default=None)  # type: ignore[assignment]
    enqueued_at: float = field(compare=False, default=0.0)


def capabilities_for_provider(config: ProviderConfig) -> ProviderCapabilities:
    """按 Provider 类型推导能力（本地 1 并发、云端 4 并发、均不强载）。"""
    provider_type = (config.provider_type or "").strip().lower()
    if provider_type in _LOCAL_PROVIDER_TYPES:
        return ProviderCapabilities(kind="local", max_concurrency=1, supports_forced_unload=False)
    return ProviderCapabilities(kind="cloud", max_concurrency=4, supports_forced_unload=False)


class ModelResourceManager:
    """按 capability 管理模型的加载与释放。

    典型用法::

        manager = ModelResourceManager(providers=provider_repo)
        lease = await manager.acquire("p1", "qwen2.5:7b")
        try:
            ...  # 调用模型
        finally:
            outcome = await manager.release(lease)
    """

    def __init__(
        self,
        providers: ProviderDirectory | None = None,
        *,
        capabilities: dict[str, ProviderCapabilities] | None = None,
        concurrency: dict[str, int] | None = None,
        unload_requester: Callable[[str, str], object] | None = None,
        default_timeout: float = 30.0,
    ) -> None:
        self._providers = providers
        self._capabilities = dict(capabilities or {})
        self._concurrency = dict(concurrency or {})
        self._unload_requester = unload_requester
        self._default_timeout = default_timeout

        self._cond = asyncio.Condition()
        self._lock = threading.RLock()
        self._active: dict[tuple[str, str], int] = {}
        self._provider_active: dict[str, int] = {}
        self._provider_models: dict[str, set[str]] = {}
        self._waiters: list[_Waiter] = []
        self._seq = 0
        self._waits: dict[str, list[float]] = {}

    # ------------------------------------------------------------------
    # 租约
    # ------------------------------------------------------------------
    async def acquire(
        self,
        provider_id: str,
        model_id: str,
        *,
        priority: str = "normal",
        timeout: float = 30.0,
    ) -> Lease:
        """获取模型租约；超出并发上限时排队，超时抛 :class:`ResourceBusyError`。"""
        effective_timeout = self._default_timeout if timeout is None else timeout
        rank = _PRIORITY_RANK.get((priority or "normal").lower(), 1)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.0, float(effective_timeout))

        while True:
            # ── 锁内：判定容量、登记等待者 ────────────────────────────
            async with self._cond:
                limit = self._limit_for(provider_id)
                if self._provider_active.get(provider_id, 0) < limit:
                    lease = Lease(
                        provider_id=provider_id,
                        model_id=model_id,
                        lease_id=uuid.uuid4().hex[:12],
                    )
                    self._active[(provider_id, model_id)] = (
                        self._active.get((provider_id, model_id), 0) + 1
                    )
                    self._provider_active[provider_id] = (
                        self._provider_active.get(provider_id, 0) + 1
                    )
                    self._provider_models.setdefault(provider_id, set()).add(model_id)
                    return lease

                with self._lock:
                    self._seq += 1
                    seq = self._seq
                waiter = _Waiter(
                    priority_rank=rank,
                    seq=seq,
                    provider_id=provider_id,
                    future=loop.create_future(),
                    enqueued_at=time.monotonic(),
                )
                with self._lock:
                    self._waiters.append(waiter)

            # ── 锁外：等待名额释放（绝不能持锁 await，否则释放方拿不到锁）──
            remaining = deadline - loop.time()
            if remaining <= 0:
                self._drop_waiter(waiter)
                raise ResourceBusyError(
                    f"Provider {provider_id} 排队超时（{effective_timeout}s）",
                    provider_id=provider_id,
                    model_id=model_id,
                )
            try:
                await asyncio.wait_for(waiter.future, remaining)
            except (asyncio.TimeoutError, TimeoutError):
                self._drop_waiter(waiter)
                raise ResourceBusyError(
                    f"Provider {provider_id} 排队超时（{effective_timeout}s）",
                    provider_id=provider_id,
                    model_id=model_id,
                ) from None
            # 被唤醒后回到循环顶部重新判定容量（容量可能已被别人占用）

    async def release(self, lease: Lease) -> UnloadOutcome:
        """释放租约；该模型最后一个租约释放时尝试"请求式卸载"。"""
        key = (lease.provider_id, lease.model_id)
        async with self._cond:
            count = self._active.get(key, 0)
            if count <= 0:
                # 重复释放或未知租约：幂等，不报错
                logger.debug("租约 %s 已释放或不存在，忽略", lease.lease_id)
                return "skipped"
            self._active[key] = count - 1
            if count == 1:
                self._active.pop(key, None)
            self._provider_active[lease.provider_id] = max(
                0, self._provider_active.get(lease.provider_id, 0) - 1
            )
            if count == 1:
                models = self._provider_models.get(lease.provider_id)
                if models is not None:
                    models.discard(lease.model_id)
                    if not models:
                        self._provider_models.pop(lease.provider_id, None)
            self._wake_one(lease.provider_id)

        if count > 1:
            # 仍有其它租约占用该模型 → 不卸载
            return "skipped"
        return await self._try_unload(lease.provider_id, lease.model_id)

    # ------------------------------------------------------------------
    # 状态
    # ------------------------------------------------------------------
    def status(self) -> dict:
        """各 Provider 的模型数、活跃租约、排队数与排队时长统计。"""
        with self._lock:
            waiters = list(self._waiters)
            providers_active = dict(self._provider_active)
            models = {k: sorted(v) for k, v in self._provider_models.items()}
            waits = {k: list(v) for k, v in self._waits.items()}

        queued: dict[str, int] = {}
        for waiter in waiters:
            queued[waiter.provider_id] = queued.get(waiter.provider_id, 0) + 1

        provider_ids = set(providers_active) | set(queued) | set(models)
        detail: dict[str, dict] = {}
        for provider_id in sorted(provider_ids):
            caps = self._capability_for(provider_id)
            wait_list = waits.get(provider_id, [])
            detail[provider_id] = {
                "kind": caps.kind,
                "max_concurrency": self._limit_for(provider_id),
                "active_leases": providers_active.get(provider_id, 0),
                "queued": queued.get(provider_id, 0),
                "models": models.get(provider_id, []),
                "model_count": len(models.get(provider_id, [])),
                "avg_wait_ms": (sum(wait_list) / len(wait_list) * 1000) if wait_list else 0.0,
                "max_wait_ms": (max(wait_list) * 1000) if wait_list else 0.0,
            }

        return {
            "providers": detail,
            "totals": {
                "providers": len(detail),
                "active_leases": sum(providers_active.values()),
                "queued": len(waiters),
            },
        }

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _drop_waiter(self, waiter: _Waiter) -> None:
        with self._lock:
            if waiter in self._waiters:
                self._waiters.remove(waiter)

    def _wake_one(self, provider_id: str) -> None:
        """唤醒该 Provider 队列中优先级最高（同级最早）的等待者。"""
        with self._lock:
            candidates = [w for w in self._waiters if w.provider_id == provider_id]
            if not candidates:
                return
            best = min(candidates, key=lambda w: (w.priority_rank, w.seq))
            self._waiters.remove(best)
            waited = max(0.0, time.monotonic() - best.enqueued_at)
            self._waits.setdefault(provider_id, []).append(waited)
            if len(self._waits[provider_id]) > 100:
                del self._waits[provider_id][:-100]
        if not best.future.done():
            best.future.set_result(True)

    def _capability_for(self, provider_id: str) -> ProviderCapabilities:
        override = self._capabilities.get(provider_id)
        if override is not None:
            return override
        config = None
        if self._providers is not None:
            try:
                config = self._providers.get(provider_id)
            except Exception:  # noqa: BLE001
                logger.warning("读取 Provider %s 能力失败", provider_id, exc_info=True)
                config = None
        if config is None:
            return ProviderCapabilities()
        return capabilities_for_provider(config)

    def _limit_for(self, provider_id: str) -> int:
        explicit = self._concurrency.get(provider_id)
        if explicit is not None and explicit > 0:
            return int(explicit)
        caps = self._capability_for(provider_id)
        return max(1, int(caps.max_concurrency))

    async def _try_unload(self, provider_id: str, model_id: str) -> UnloadOutcome:
        """请求 Provider 卸载模型；**绝不**终止任何进程。"""
        caps = self._capability_for(provider_id)
        if not caps.supports_forced_unload:
            # 铁律：不支持强载时连尝试都不做，更不会去杀进程
            logger.debug(
                "Provider %s 不支持强制卸载，跳过卸载请求（模型 %s）",
                provider_id,
                model_id,
            )
            return "skipped"
        if self._unload_requester is None:
            return "skipped"
        try:
            result = self._unload_requester(provider_id, model_id)
            if inspect.isawaitable(result):
                result = await result
        except Exception:  # noqa: BLE001 - 卸载失败不得影响主流程
            logger.warning("请求 Provider %s 卸载模型 %s 失败", provider_id, model_id, exc_info=True)
            return "refused"
        return self._map_unload_result(result)

    @staticmethod
    def _map_unload_result(result: object) -> UnloadOutcome:
        if result is True:
            return "unloaded"
        if result is False or result is None:
            return "refused"
        if isinstance(result, str) and result in ("unloaded", "skipped", "refused", "deferred"):
            return result  # type: ignore[return-value]
        return "deferred"
