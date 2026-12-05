"""ModelRouter 测试：解析优先级与静默降级。"""
from __future__ import annotations

import pytest

from nexus_ai.services.providers.router import ModelRouter

from .conftest import make_provider


# ---------------------------------------------------------------------------
# 级别 1：角色专属绑定
# ---------------------------------------------------------------------------

def test_binding_takes_priority(provider_repo, binding_repo):
    provider_repo.save(make_provider("p1", model_id="cloud-model"))
    router = ModelRouter(provider_repo, binding_repo)
    router.bind("char-lin", "p1", "qwen2.5:7b", temperature=0.8, max_tokens=1024)

    resolved = router.resolve("char-lin")
    assert resolved.source == "binding"
    assert resolved.provider_id == "p1"
    assert resolved.model_id == "qwen2.5:7b"
    assert resolved.temperature == 0.8
    assert resolved.max_tokens == 1024


def test_binding_honored_without_provider_directory(binding_repo):
    """没有 Provider 目录时无法判定绑定有效性 → 尊重绑定。"""
    router = ModelRouter(None, binding_repo)
    router.bind("char-lin", "p1", "qwen2.5:7b")
    assert router.resolve("char-lin").source == "binding"


# ---------------------------------------------------------------------------
# 级别 2 / 3：默认模型与未配置
# ---------------------------------------------------------------------------

def test_provider_default_used_when_unbound(provider_repo):
    provider_repo.save(make_provider("p1", model_id="cloud-model"))
    router = ModelRouter(provider_repo)
    resolved = router.resolve("char-lin")
    assert resolved.source == "provider_default"
    assert resolved.model_id == "cloud-model"
    assert resolved.temperature == 0.7
    assert resolved.max_tokens == 2048


def test_first_enabled_provider_wins(provider_repo):
    provider_repo.save(make_provider("p1", model_id="first"))
    provider_repo.save(make_provider("p2", model_id="second"))
    provider_repo.save(make_provider("p3", model_id="third", enabled=False))
    router = ModelRouter(provider_repo)
    assert router.resolve("char-lin").model_id == "first"


def test_fallback_when_nothing_configured(provider_repo):
    router = ModelRouter(provider_repo)
    resolved = router.resolve("char-lin")
    assert resolved.source == "fallback"
    assert resolved.provider_id == ""
    assert resolved.model_id == ""
    assert not resolved.is_configured


def test_fallback_when_enabled_provider_has_no_model(provider_repo):
    provider_repo.save(make_provider("p1", model_id=""))
    router = ModelRouter(provider_repo)
    assert router.resolve("char-lin").source == "fallback"


def test_fallback_when_no_enabled_provider(provider_repo):
    provider_repo.save(make_provider("p1", enabled=False))
    router = ModelRouter(provider_repo)
    assert router.resolve("char-lin").source == "fallback"


# ---------------------------------------------------------------------------
# 降级：绑定的 Provider 被删除 / 禁用
# ---------------------------------------------------------------------------

def test_degrade_when_bound_provider_deleted(provider_repo, binding_repo):
    provider_repo.save(make_provider("p1", model_id="cloud-model"))
    provider_repo.save(make_provider("p2", model_id="fallback-model"))
    router = ModelRouter(provider_repo, binding_repo)
    router.bind("char-lin", "p1", "qwen2.5:7b")

    provider_repo.delete("p1")  # Provider 被删除

    resolved = router.resolve("char-lin")
    assert resolved.source == "provider_default"  # 静默降级，不抛异常
    assert resolved.model_id == "fallback-model"


def test_degrade_when_bound_provider_disabled(provider_repo, binding_repo):
    provider_repo.save(make_provider("p1", model_id="cloud-model"))
    provider_repo.save(make_provider("p2", model_id="fallback-model"))
    router = ModelRouter(provider_repo, binding_repo)
    router.bind("char-lin", "p1", "qwen2.5:7b")

    provider_repo.get("p1").enabled = False  # Provider 被禁用

    resolved = router.resolve("char-lin")
    assert resolved.source == "provider_default"
    assert resolved.model_id == "fallback-model"


def test_degrade_to_fallback_when_no_other_provider(provider_repo, binding_repo):
    provider_repo.save(make_provider("p1", model_id="cloud-model"))
    router = ModelRouter(provider_repo, binding_repo)
    router.bind("char-lin", "p1", "qwen2.5:7b")

    provider_repo.delete("p1")
    assert router.resolve("char-lin").source == "fallback"


# ---------------------------------------------------------------------------
# 绑定维护
# ---------------------------------------------------------------------------

def test_bind_then_unbind(provider_repo, binding_repo):
    provider_repo.save(make_provider("p1"))
    router = ModelRouter(provider_repo, binding_repo)

    router.bind("char-lin", "p1", "m1")
    assert router.resolve("char-lin").source == "binding"

    router.unbind("char-lin")
    assert router.resolve("char-lin").source == "provider_default"
    assert router.get_binding("char-lin") is None


def test_unbind_is_idempotent(provider_repo, binding_repo):
    router = ModelRouter(provider_repo, binding_repo)
    router.unbind("never-bound")  # 不抛异常


def test_bind_overwrites_previous(provider_repo, binding_repo):
    provider_repo.save(make_provider("p1", model_id="a"))
    provider_repo.save(make_provider("p2", model_id="b"))
    router = ModelRouter(provider_repo, binding_repo)
    router.bind("char-lin", "p1", "m1", 0.5, 512)
    router.bind("char-lin", "p2", "m2", 0.9, 4096)

    resolved = router.resolve("char-lin")
    assert resolved.provider_id == "p2"
    assert resolved.model_id == "m2"
    assert resolved.temperature == 0.9
    assert resolved.max_tokens == 4096


def test_list_bindings_returns_resolved_models(provider_repo, binding_repo):
    provider_repo.save(make_provider("p1", model_id="cloud-model"))
    router = ModelRouter(provider_repo, binding_repo)
    router.bind("char-a", "p1", "m-a")
    router.bind("char-b", "p1", "m-b")

    bindings = router.list_bindings()
    assert set(bindings) == {"char-a", "char-b"}
    assert bindings["char-a"].model_id == "m-a"
    assert bindings["char-a"].source == "binding"


def test_list_bindings_reflects_degradation(provider_repo, binding_repo):
    provider_repo.save(make_provider("p1", model_id="cloud-model"))
    provider_repo.save(make_provider("p2", model_id="other-model"))
    router = ModelRouter(provider_repo, binding_repo)
    router.bind("char-a", "p1", "m-a")
    provider_repo.delete("p1")

    bindings = router.list_bindings()
    assert bindings["char-a"].source == "provider_default"
    assert bindings["char-a"].model_id == "other-model"


# ---------------------------------------------------------------------------
# 鲁棒性：Provider 不可用时不向 UI 抛异常
# ---------------------------------------------------------------------------

class _BrokenProviders:
    def list_all(self):
        raise RuntimeError("数据库炸了")

    def get(self, provider_id):
        raise RuntimeError("数据库炸了")


class _BrokenBindings:
    def list_all(self):
        raise RuntimeError("绑定表炸了")

    def get(self, character_id):
        raise RuntimeError("绑定表炸了")

    def put(self, binding):
        raise RuntimeError("绑定表炸了")

    def delete(self, character_id):
        raise RuntimeError("绑定表炸了")


def test_provider_failure_does_not_raise():
    router = ModelRouter(_BrokenProviders())
    resolved = router.resolve("char-lin")
    assert resolved.source == "fallback"


def test_binding_failure_does_not_raise():
    router = ModelRouter(_BrokenProviders(), _BrokenBindings())
    resolved = router.resolve("char-lin")
    assert resolved.source == "fallback"
    assert router.list_bindings() == {}


def test_bind_survives_broken_repository():
    """绑定写入失败不应把 Router 弄崩（读取仍返回降级结果）。"""
    router = ModelRouter(_BrokenProviders(), _BrokenBindings())
    with pytest.raises(RuntimeError):
        router.bind("char-lin", "p1", "m1")
    assert router.resolve("char-lin").source == "fallback"
