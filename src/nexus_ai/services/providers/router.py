"""ModelRouter：角色 → 模型 的解析。

这是"不同角色用不同模型"的落地机制：林小柔可以绑本地 Ollama 小模型
（快、便宜），另一个角色绑云端大模型（质量高）。

解析优先级（严格按此顺序）
--------------------------
1. ``character_model_bindings`` 里该角色的绑定（且其 Provider 存在且 enabled）
   → ``source='binding'``
2. ``providers`` 表里第一个 enabled 的 Provider 的默认 ``model_id``
   → ``source='provider_default'``
3. 空 ``ResolvedModel``（``source='fallback'``）——调用方据此提示"未配置模型"

降级规则
--------
绑定指向的 Provider 被删除或禁用时，**不抛异常**，静默降级到第 2 级；
降级后的 ``source`` 立即反映真实来源（``provider_default`` / ``fallback``），
调用方无需再查询绑定表即可知道"当前用的不是角色专属模型"。

无法判定的情况
--------------
当路由**没有配置 Provider 目录**（``providers=None``，例如尚未接入持久层）
时，无从判断绑定是否有效，此时**尊重已有绑定**（``source='binding'``），
避免把"尚未配置"误判成"配置失效"。

铁律
----
* 解析过程绝不向调用方抛异常——Provider 不可用时返回带 ``source`` 的降级结果。
* 模型名只来自绑定或 Provider 配置，绝不硬编码在角色相关代码里。
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from nexus_ai.core.models import ProviderConfig

from .repository import (
    InMemoryModelBindingRepository,
    ModelBinding,
    ModelBindingRepository,
)

__all__ = ["ResolvedModel", "ModelRouter", "ProviderDirectory"]

logger = logging.getLogger(__name__)

ResolvedSource = Literal["binding", "provider_default", "fallback"]

DEFAULT_TEMPERATURE = 0.7
DEFAULT_MAX_TOKENS = 2048


@dataclass(frozen=True)
class ResolvedModel:
    """角色最终应使用的模型。"""

    provider_id: str
    model_id: str
    temperature: float
    max_tokens: int
    source: Literal["binding", "provider_default", "fallback"]

    @property
    def is_configured(self) -> bool:
        """是否解析到了可用模型。"""
        return self.source != "fallback" and bool(self.model_id)


@runtime_checkable
class ProviderDirectory(Protocol):
    """Provider 目录（ProviderRepository 协议的最小子集）。"""

    def list_all(self) -> list[ProviderConfig]: ...

    def get(self, provider_id: str) -> ProviderConfig | None: ...


class ModelRouter:
    """按角色解析出该用哪个 Provider + 哪个模型。"""

    def __init__(
        self,
        providers: ProviderDirectory | None = None,
        bindings: ModelBindingRepository | None = None,
        *,
        default_temperature: float = DEFAULT_TEMPERATURE,
        default_max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> None:
        self._providers = providers
        self._bindings: ModelBindingRepository = bindings or InMemoryModelBindingRepository()
        self._default_temperature = default_temperature
        self._default_max_tokens = default_max_tokens
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # 解析
    # ------------------------------------------------------------------
    def resolve(self, character_id: str) -> ResolvedModel:
        """解析角色应使用的模型；任何异常都被吸收为降级结果。"""
        try:
            binding = self._bindings.get(character_id)
        except Exception:  # noqa: BLE001 - 存储异常不得冒泡到 UI
            logger.warning("读取角色 %s 的绑定失败，降级解析", character_id, exc_info=True)
            binding = None

        # 级别 1：角色专属绑定
        if binding is not None:
            provider = self._lookup_provider(binding.provider_id)
            if provider is None:
                # 没有 Provider 目录 → 无法判定有效性，尊重绑定
                if self._providers is None:
                    return self._from_binding(binding)
                logger.info(
                    "角色 %s 绑定的 Provider %s 不存在，降级到默认模型",
                    character_id,
                    binding.provider_id,
                )
            elif not provider.enabled:
                logger.info(
                    "角色 %s 绑定的 Provider %s 已禁用，降级到默认模型",
                    character_id,
                    binding.provider_id,
                )
            else:
                return self._from_binding(binding)

        # 级别 2：第一个 enabled 的 Provider 的默认模型
        provider = self._first_enabled_provider()
        if provider is not None and provider.model_id:
            return ResolvedModel(
                provider_id=provider.id,
                model_id=provider.model_id,
                temperature=self._default_temperature,
                max_tokens=self._default_max_tokens,
                source="provider_default",
            )

        # 级别 3：未配置模型
        return ResolvedModel(
            provider_id="",
            model_id="",
            temperature=self._default_temperature,
            max_tokens=self._default_max_tokens,
            source="fallback",
        )

    def _from_binding(self, binding: ModelBinding) -> ResolvedModel:
        return ResolvedModel(
            provider_id=binding.provider_id,
            model_id=binding.model_id,
            temperature=binding.temperature,
            max_tokens=binding.max_tokens,
            source="binding",
        )

    def _lookup_provider(self, provider_id: str) -> ProviderConfig | None:
        if self._providers is None:
            return None
        try:
            return self._providers.get(provider_id)
        except Exception:  # noqa: BLE001
            logger.warning("读取 Provider %s 失败", provider_id, exc_info=True)
            return None

    def _first_enabled_provider(self) -> ProviderConfig | None:
        if self._providers is None:
            return None
        try:
            providers = self._providers.list_all()
        except Exception:  # noqa: BLE001
            logger.warning("读取 Provider 列表失败", exc_info=True)
            return None
        for provider in providers:
            if provider.enabled:
                return provider
        return None

    # ------------------------------------------------------------------
    # 绑定维护
    # ------------------------------------------------------------------
    def bind(
        self,
        character_id: str,
        provider_id: str,
        model_id: str,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> None:
        """为角色绑定模型（覆盖既有绑定）。"""
        binding = ModelBinding(
            character_id=character_id,
            provider_id=provider_id,
            model_id=model_id,
            temperature=float(temperature),
            max_tokens=int(max_tokens),
        )
        with self._lock:
            self._bindings.put(binding)

    def unbind(self, character_id: str) -> None:
        """解除角色绑定（幂等）。"""
        with self._lock:
            self._bindings.delete(character_id)

    def list_bindings(self) -> dict[str, ResolvedModel]:
        """返回所有已绑定角色的解析结果。

        结果走与 :meth:`resolve` 完全一致的降级逻辑，因此绑定失效的角色
        同样会显示为 ``provider_default`` / ``fallback``，UI 可据此提示。
        """
        try:
            bindings = self._bindings.list_all()
        except Exception:  # noqa: BLE001
            logger.warning("读取绑定列表失败", exc_info=True)
            return {}
        result: dict[str, ResolvedModel] = {}
        for binding in bindings:
            result[binding.character_id] = self.resolve(binding.character_id)
        return result

    def get_binding(self, character_id: str) -> ModelBinding | None:
        """读取原始绑定记录（不做解析降级）。"""
        try:
            return self._bindings.get(character_id)
        except Exception:  # noqa: BLE001
            logger.warning("读取绑定失败", exc_info=True)
            return None
