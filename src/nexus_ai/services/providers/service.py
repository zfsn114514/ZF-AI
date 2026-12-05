"""``ProviderServiceImpl``：实现 UI 契约中的 ``ProviderService`` 协议。

语义基准为 ``mocks.MockProviderService``，替换后 UI 无需改动：

* ``test_connection`` 立即返回 ``test_id``，后台线程探测，结果经 ``on_result``
  回调投递**恰好一次**（成功 / 失败 / 取消三选一）。
* 状态机：保存/切换启用配置 → ``connecting`` → 探活成功 ``connected`` /
  失败 ``error``；状态变化广播给所有 ``subscribe_status`` 的回调。
* 多 Provider：以 ``enabled`` 的第一个为"当前生效"，状态跟随生效配置。
* 可选心跳监控（默认关闭）：定期探活维持 ``connected``/``error``。

线程契约：``on_result`` 与状态回调可能来自任意线程（UI 侧负责 marshal）；
``test_connection`` / ``save_provider`` / ``subscribe_status`` 均立即返回。
"""
from __future__ import annotations

import logging
import re
import threading
import uuid
from typing import Callable, Sequence

logger = logging.getLogger(__name__)

from nexus_ai.core.models import (
    ConnectionTestResult,
    LocalServer,
    ProviderConfig,
    ProviderStatus,
)
from nexus_ai.ui.viewmodels.interfaces import ProviderService

from .client import ProviderProbeError, fetch_model_list, probe_provider
from .discovery import detect_local_servers, is_loopback_url, probe_endpoint
from .repository import InMemoryProviderRepository, ProviderRepository

__all__ = ["ProviderServiceImpl", "pick_default_model"]


#: 非聊天模型的标识词（嵌入 / 重排 / 语音 / 审核）——不能拿来做对话默认模型。
_NON_CHAT_TOKENS = frozenset(
    {
        "embed", "embedding", "embeddings", "rerank", "retrieval",
        "clip", "whisper", "tts", "speech", "stt", "asr",
        "moderation", "bge", "gte", "e5", "minilm",
    }
)

#: 纯视觉模型的标识词。
#:
#: 为什么必须避开：Ollama 的视觉模型**不支持工具调用**，实测
#: ``qwen2.5vl:3b`` 收到 ``tools`` 会直接回 400
#: ``does not support tools``——默认模型选成它，"联网搜索"就一次都跑不起来。
_VISION_TOKENS = frozenset({"vl", "vlm", "vision", "llava", "bakllava", "mminstruct"})


def _model_tokens(name: str) -> list[str]:
    """把模型名切成小写词元（``qwen2.5vl:3b`` → ``["qwen2", "5vl", "3b"]``）。"""
    return [token for token in re.split(r"[^a-z0-9]+", name.lower()) if token]


def pick_default_model(models: Sequence[str]) -> str:
    """从模型列表里挑一个最适合做**聊天默认模型**的。

    为什么不能直接取第一个
    ----------------------
    模型列表的顺序是服务端决定的（Ollama 是"最近使用优先"），实测常常把
    **视觉模型** ``qwen2.5vl:3b`` 排在最前。而视觉模型不支持工具调用，
    一旦默认模型选成它，"联网搜索"会直接报 ``does not support tools``——
    用户以为开了搜索，其实一次都没搜过。

    规则（依次）：

    1. 跳过非聊天模型（嵌入 / 重排 / 语音 / 审核）；
    2. 跳过纯视觉模型（名字里带 ``vl`` / ``vision`` / ``llava``）；
    3. 剩下的取第一个；全被过滤掉就退回原始第一个。
    """
    if not models:
        return ""
    fallback = models[0]
    for model in models:
        tokens = _model_tokens(model)
        if any(token in _NON_CHAT_TOKENS for token in tokens):
            continue
        # "qwen2.5vl" → "5vl"；"qwen3-vl" → "vl"；"internvl" → "internvl"
        if any(token in _VISION_TOKENS or token.endswith("vl") for token in tokens):
            continue
        return model
    return fallback


class ProviderServiceImpl:
    """Provider 服务的真实实现（内存仓储兜底，可注入 SQLite 仓储）。"""

    def __init__(
        self,
        repository: ProviderRepository | None = None,
        *,
        probe_timeout: float = 10.0,
        chat_probe: bool = False,
        heartbeat_interval: float | None = None,
        probe: Callable[..., object] = probe_provider,
    ) -> None:
        self._repo: ProviderRepository = repository or InMemoryProviderRepository()
        self._probe_timeout = probe_timeout
        self._chat_probe = chat_probe
        self._probe = probe

        self._lock = threading.Lock()
        self._status = ProviderStatus(state="disconnected")
        self._status_callbacks: list[Callable[[ProviderStatus], None]] = []
        self._tests: dict[str, tuple[threading.Event, bool]] = {}
        self._seq = 0

        # 当前生效 Provider：保存启用的配置即切换为生效；初始取仓储里第一个 enabled
        self._current_id: str | None = None
        for existing in self._repo.list_all():
            if existing.enabled:
                self._current_id = existing.id
                break

        self._heartbeat_stop: threading.Event | None = None
        self._heartbeat_thread: threading.Thread | None = None
        if heartbeat_interval is not None and heartbeat_interval > 0:
            self._start_heartbeat(heartbeat_interval)
        elif self._current_id is not None:
            # 启动即有启用中的 Provider（上次配好的）：后台探活一次，
            # 否则状态永远停在 "disconnected"，界面上的状态药丸会误导用户
            # ——明明配好了模型，却显示"未连接"。
            active = self._active_config()
            if active is not None:
                self._spawn_probe_for_status(active)

    # ------------------------------------------------------------------
    # ProviderService 协议
    # ------------------------------------------------------------------
    def get_status(self) -> ProviderStatus:
        with self._lock:
            return self._status

    def subscribe_status(self, callback: Callable[[ProviderStatus], None]) -> None:
        with self._lock:
            self._status_callbacks.append(callback)

    def list_providers(self) -> list[ProviderConfig]:
        return self._repo.list_all()

    def save_provider(self, config: ProviderConfig) -> ProviderConfig:
        """保存配置；启用的配置成为当前生效并进入 connecting 后台探活。

        保存禁用配置时，若它原是生效配置，则回退到下一个 enabled 或 disconnected。
        """
        if not config.id:
            config.id = uuid.uuid4().hex[:12]
        self._repo.save(config)

        if config.enabled:
            self._current_id = config.id
        elif self._current_id == config.id:
            self._current_id = None

        active = self._active_config()
        if active is None:
            self._set_status(
                ProviderStatus(
                    state="disconnected",
                    provider_name=config.name,
                    model_id=config.model_id,
                    detail="没有已启用的 Provider",
                )
            )
        elif active.id == config.id:
            # 保存的正是当前生效配置 → 状态机进入 connecting，后台探活
            self._set_status(
                ProviderStatus(
                    state="connecting",
                    provider_name=active.name,
                    model_id=active.model_id,
                    detail="正在验证连接",
                )
            )
            self._spawn_probe_for_status(active)
        return config

    def delete_provider(self, provider_id: str) -> bool:
        """删除一条配置；删掉当前生效的配置时让下一个 enabled 接管。

        删除后必须同步状态机：否则界面还会显示"已连接"，而实际已经没有
        可用的 Provider 了。
        """
        if not provider_id:
            return False
        if self._repo.get(provider_id) is None:
            return False
        if not self._repo.delete(provider_id):
            return False
        if self._current_id == provider_id:
            self._current_id = None
        active = self._active_config()
        if active is None:
            self._set_status(
                ProviderStatus(state="disconnected", detail="没有已启用的 Provider")
            )
        elif self._current_id is None:
            self._current_id = active.id
            self._set_status(
                ProviderStatus(
                    state="connecting",
                    provider_name=active.name,
                    model_id=active.model_id,
                    detail="正在验证连接",
                )
            )
            self._spawn_probe_for_status(active)
        return True

    def test_connection(
        self, config: ProviderConfig, on_result: Callable[[ConnectionTestResult], None]
    ) -> str:
        """立即返回 test_id；后台线程探测，on_result 恰好回调一次。"""
        with self._lock:
            self._seq += 1
            test_id = f"test-{self._seq:04d}-{uuid.uuid4().hex[:6]}"
            cancel_event = threading.Event()
            self._tests[test_id] = (cancel_event, False)

        thread = threading.Thread(
            target=self._test_worker,
            args=(test_id, config, cancel_event, on_result),
            daemon=True,
            name=f"provider-test-{test_id}",
        )
        thread.start()
        return test_id

    def cancel_test(self, test_id: str) -> None:
        with self._lock:
            entry = self._tests.get(test_id)
        if entry is not None:
            entry[0].set()

    def fetch_models(self, config: ProviderConfig, *, timeout: float = 8.0) -> list[str]:
        """只拉取该地址下**真实可用**的模型列表（供「扫描模型」按钮）。

        与 ``test_connection`` 的区别：这里不探测连接状态、不写状态推送、
        不缓存结果——纯粹"问一下服务端有哪些模型"，失败时把服务端原因原样抛出。
        """
        if not (config.base_url or "").strip():
            raise ValueError("请先填写接口地址")
        try:
            return list(fetch_model_list(config, timeout=timeout))
        except ProviderProbeError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一成可读错误
            raise ProviderProbeError(f"拉取模型列表失败：{type(exc).__name__}: {exc}") from exc

    # ------------------------------------------------------------------
    # 本地模型服务探测
    # ------------------------------------------------------------------
    def detect_local_servers(
        self,
        *,
        timeout: float = 2.0,
        scan: bool = True,
    ) -> list[LocalServer]:
        """探测本机上的模型服务（LM Studio / Ollama / llama.cpp 等）。

        用于"一键接入本地模型"：用户不必手填地址与模型 ID。
        ``scan=True`` 时额外扫描回环监听端口——桌面端模型应用常换端口。
        探测失败（没装 httpx、服务没开）时返回空列表，**绝不抛异常**。
        """
        try:
            return detect_local_servers(timeout=timeout, scan=scan)
        except Exception as exc:  # noqa: BLE001 - 探测失败不应影响启动
            logger.warning("本地模型服务探测失败：%s: %s", type(exc).__name__, exc)
            return []

    def auto_configure_local(self) -> ProviderConfig | None:
        """自动接入本地模型服务（已配置则尽量不打扰用户）。

        两种情况：

        1. **没有已启用的 Provider** → 新建一个，指向探测到的本地服务；
        2. **已配置但指向本机且已经连不上**（桌面端模型应用换了端口、
           或者服务还没启动）→ **自愈**：把地址换成探测到的本地服务，
           并把模型换成该服务真实提供的模型。

        返回新建/更新后的配置；不需要改动时返回 None。
        云端 Provider（api.openai.com 之类）永远不会被本地服务覆盖。
        """
        servers = self.detect_local_servers(timeout=2.0)
        # 需要 API Key 的服务无法自动接入（拿不到密钥），跳过它
        usable = [s for s in servers if not s.requires_api_key]

        active = self._active_config()
        if active is None:
            if not usable:
                return None
            server = usable[0]
            config = ProviderConfig(
                id="",
                name=f"{server.name}（本地）",
                provider_type=server.provider_type,
                base_url=server.base_url,
                api_key="",
                model_id=pick_default_model(server.models),
                enabled=True,
            )
            saved = self.save_provider(config)
            logger.info(
                "已自动接入本地模型服务：%s（模型 %s）",
                saved.base_url,
                saved.model_id or "未指定",
            )
            return saved

        # 已有配置：只有"指向本机 + 已经连不上"才自愈
        if not is_loopback_url(active.base_url):
            return None
        models, _needs_key = probe_endpoint(active.base_url, timeout=2.0)
        if models:
            return None  # 地址仍然有效，不动用户配置
        if not usable:
            logger.info(
                "本机 Provider %s 当前不可达，且没有探测到可用的本地服务", active.base_url
            )
            return None

        server = usable[0]
        model_id = active.model_id
        if server.models and model_id not in server.models:
            model_id = pick_default_model(server.models)
        updated = ProviderConfig(
            id=active.id,
            # 地址换了，名字也跟着改（否则会出现"LM Studio（本地）"指向 Ollama）
            name=f"{server.name}（本地）",
            provider_type=active.provider_type,
            base_url=server.base_url,
            api_key=active.api_key,
            model_id=model_id,
            enabled=active.enabled,
        )
        saved = self.save_provider(updated)
        logger.info(
            "本地模型服务地址已自愈：%s → %s（模型 %s）",
            active.base_url,
            saved.base_url,
            saved.model_id or "未指定",
        )
        return saved

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    def _active_config(self) -> ProviderConfig | None:
        if self._current_id:
            config = self._repo.get(self._current_id)
            if config is not None and config.enabled:
                return config
        for config in self._repo.list_all():
            if config.enabled:
                return config
        return None

    def _set_status(self, status: ProviderStatus) -> None:
        """更新状态并广播（在锁外回调，避免死锁）。"""
        with self._lock:
            self._status = status
            callbacks = list(self._status_callbacks)
        for callback in callbacks:
            try:
                callback(status)
            except Exception:  # noqa: BLE001 - 单个回调异常不影响广播
                pass

    def _spawn_probe_for_status(self, config: ProviderConfig) -> None:
        """后台探活并把结果写进全局状态（connecting → connected / error）。

        只有完成时该配置仍是"当前生效"才写状态，避免慢探测覆盖新状态。
        """

        def _worker() -> None:
            try:
                result = self._run_probe(config)
            except ProviderProbeError as exc:
                if self._still_active(config):
                    self._set_status(
                        ProviderStatus(
                            state="error",
                            provider_name=config.name,
                            model_id=config.model_id,
                            detail=exc.message,
                        )
                    )
                return
            if self._still_active(config):
                self._set_status(
                    ProviderStatus(
                        state="connected",
                        provider_name=config.name,
                        model_id=config.model_id,
                        detail=result.message,
                    )
                )

        threading.Thread(target=_worker, daemon=True, name="provider-status-probe").start()

    def _still_active(self, config: ProviderConfig) -> bool:
        active = self._active_config()
        return active is not None and active.id == config.id

    def _run_probe(self, config: ProviderConfig):
        """执行探测；失败抛 ProviderProbeError（已映射中文信息）。"""
        return self._probe(
            config,
            timeout=self._probe_timeout,
            cancel_event=None,
            chat_probe=self._chat_probe,
        )

    def _test_worker(
        self,
        test_id: str,
        config: ProviderConfig,
        cancel_event: threading.Event,
        on_result: Callable[[ConnectionTestResult], None],
    ) -> None:
        """test_connection 的后台线程。"""
        # 若测试的是当前生效配置，状态机同步进入 connecting
        active = self._active_config()
        touches_status = bool(
            active is not None
            and config.id == active.id
            and config.enabled
        )
        if touches_status:
            self._set_status(
                ProviderStatus(
                    state="connecting",
                    provider_name=config.name,
                    model_id=config.model_id,
                    detail="正在测试连接",
                )
            )

        result = ConnectionTestResult(ok=False, message="")
        try:
            probed = self._probe(
                config,
                timeout=self._probe_timeout,
                cancel_event=cancel_event,
                chat_probe=self._chat_probe,
            )
            result = ConnectionTestResult(
                ok=True,
                message=probed.message or "连接成功",
                latency_ms=probed.latency_ms,
                model_list=list(probed.model_list),
            )
            if touches_status and self._still_active(config):
                self._set_status(
                    ProviderStatus(
                        state="connected",
                        provider_name=config.name,
                        model_id=config.model_id,
                        detail=result.message,
                    )
                )
        except ProviderProbeError as exc:
            if exc.kind == "cancelled":
                result = ConnectionTestResult(ok=False, message="已取消", cancelled=True)
            else:
                result = ConnectionTestResult(
                    ok=False, message=exc.message, latency_ms=0.0
                )
            if touches_status and self._still_active(config) and exc.kind != "cancelled":
                self._set_status(
                    ProviderStatus(
                        state="error",
                        provider_name=config.name,
                        model_id=config.model_id,
                        detail=exc.message,
                    )
                )
        except Exception as exc:  # noqa: BLE001 - 兜底，保证回调恰好一次
            result = ConnectionTestResult(
                ok=False, message=f"测试失败：{type(exc).__name__}"
            )

        with self._lock:
            self._tests.pop(test_id, None)
        try:
            on_result(result)
        except Exception:  # noqa: BLE001 - 回调异常不影响服务
            pass

    # ------------------------------------------------------------------
    # 可选心跳
    # ------------------------------------------------------------------
    def _start_heartbeat(self, interval: float) -> None:
        self._heartbeat_stop = threading.Event()

        def _loop() -> None:
            stop = self._heartbeat_stop
            assert stop is not None
            while not stop.wait(interval):
                active = self._active_config()
                if active is None:
                    self._set_status(
                        ProviderStatus(
                            state="disconnected", detail="没有已启用的 Provider"
                        )
                    )
                    continue
                try:
                    result = self._run_probe(active)
                except ProviderProbeError as exc:
                    self._set_status(
                        ProviderStatus(
                            state="error",
                            provider_name=active.name,
                            model_id=active.model_id,
                            detail=exc.message,
                        )
                    )
                    continue
                self._set_status(
                    ProviderStatus(
                        state="connected",
                        provider_name=active.name,
                        model_id=active.model_id,
                        detail=result.message,
                    )
                )

        self._heartbeat_thread = threading.Thread(
            target=_loop, daemon=True, name="provider-heartbeat"
        )
        self._heartbeat_thread.start()

    def close(self) -> None:
        """停止心跳线程（不销毁服务本身）。"""
        if self._heartbeat_stop is not None:
            self._heartbeat_stop.set()
