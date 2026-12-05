"""端到端冒烟：offscreen 启动主窗口（注入 registry 产物）→ 选角色 →
发消息 → 流式完成 → 切角色 → 历史保持 → 关闭无异常退出。

* Mock 模式全绿（验收标准 1）。
* 注入假「真实 CharacterService」演示自动升级（验收标准 2）。
* 子进程运行完整 应用启动→关闭 生命周期并断言退出码 0（验收标准 3）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from nexus_ai.runtime.registry import ServiceRegistry
from nexus_ai.ui.viewmodels.interfaces import Character
from nexus_ai.ui.viewmodels.mocks import MockCharacterService

SRC = Path(__file__).resolve().parents[2] / "src"

_REAL_SERVICE_MODULES = (
    "nexus_ai.services.characters",
    "nexus_ai.services.chat",
    "nexus_ai.services.providers",
    "nexus_ai.services.settings",
    "nexus_ai.services.voice",
    "nexus_ai.services.memory",
    "nexus_ai.services.relationship",
    "nexus_ai.services.journal",
    "nexus_ai.services.simulation",
    "nexus_ai.services.characters.persona",
)


@pytest.fixture
def isolated_real_modules(monkeypatch: pytest.MonkeyPatch):
    """让 ``ServiceRegistry`` 的探测看不到真实服务模块（模拟「服务尚未交付」）。

    不能像早期实现那样把父包直接置 ``None``：界面层导入时会解析
    ``nexus_ai.services.voice.realtime`` 这类**子模块**，父包一被封，
    正常的界面导入都会连带失败（冒烟用例因此在建窗口阶段就崩）。
    这里改为只拦截 registry 的模块解析（``importlib.import_module``）：
    已经加载在 ``sys.modules`` 里的真实模块一律视为「未交付」；而用例
    自己注入的替身模块（``sys.modules`` 条目被替换过）仍然可见，供
    「自动升级」类用例使用。
    """
    import importlib

    blocked = set(_REAL_SERVICE_MODULES)
    baseline = {name: sys.modules.get(name) for name in blocked}
    real_import = importlib.import_module

    def _guarded_import(name: str, package: str | None = None):
        if name in blocked:
            current = sys.modules.get(name)
            if current is not None and current is not baseline[name]:
                return current  # 用例注入的替身：放行
            raise ModuleNotFoundError(f"No module named {name!r}（测试隔离屏蔽）")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", _guarded_import)
    yield


def _make_window(qtbot, services):
    from nexus_ai.ui.app import create_main_window

    window = create_main_window(services)
    qtbot.addWidget(window)
    window.show()
    # 追踪在途历史加载数（ChatPage 会在 characters_loaded 时自动 set_character，
    # 其异步加载结果可能晚到并覆盖消息列表，驱动前必须收敛）
    counts = {"loading": 0, "loaded": 0}
    window.chat_vm.history_loading.connect(
        lambda: counts.__setitem__("loading", counts["loading"] + 1)
    )
    window.chat_vm.history_loaded.connect(
        lambda _m: counts.__setitem__("loaded", counts["loaded"] + 1)
    )
    window._hist_counts = counts
    return window


def _wait_characters(qtbot, window):
    """等待角色列表非空（waitUntil 轮询，规避线程池加载的信号竞态）。"""
    window.character_vm.refresh()
    qtbot.waitUntil(lambda: bool(window.character_vm.characters), timeout=5000)
    assert window.character_vm.characters, "角色列表不应为空"


def _wait_history(qtbot, window, min_count: int = 1) -> None:
    """等待历史加载收敛：所有在途 set_character 的加载全部落地，
    且消息数达到 min_count（基于状态轮询，不依赖信号捕获时序）。"""
    counts = window._hist_counts
    qtbot.waitUntil(
        lambda: counts["loaded"] >= counts["loading"]
        and len(window.chat_vm.messages) >= min_count
        and not window.chat_vm.is_generating,
        timeout=5000,
    )


def _wait_generation_done(qtbot, window) -> None:
    """等待一次流式生成收敛（最后一条消息不再 streaming）。"""
    qtbot.waitUntil(
        lambda: bool(window.chat_vm.messages)
        and not window.chat_vm.is_generating
        and not window.chat_vm.messages[-1].streaming,
        timeout=10000,
    )


# ---------------------------------------------------------------------------
# 验收 1：Mock 模式全绿
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.gui
def test_mock_mode_full_smoke(qtbot, isolated_real_modules) -> None:
    registry = ServiceRegistry(force_mock=True)
    services = registry.build_services()
    assert registry.real_service_slots() == ()

    window = _make_window(qtbot, services)
    _wait_characters(qtbot, window)

    # 选角色（历史加载为异步线程，轮询等待）
    first = window.character_vm.characters[0]
    window.chat_vm.set_character(first)
    _wait_history(qtbot, window)
    assert any(m.content for m in window.chat_vm.messages)  # Mock 预置开场白

    # 发消息 → 流式完成
    window.chat_vm.send("你好")
    assert window.chat_vm.is_generating is True
    _wait_generation_done(qtbot, window)
    replies = [m for m in window.chat_vm.messages if m.role == "assistant" and not m.streaming]
    assert any(m.content for m in replies[1:])  # 开场白之外有真实回复
    assert window.chat_vm.is_generating is False

    # 切角色 → 历史保持
    second = window.character_vm.characters[1]
    window.chat_vm.set_character(second)
    _wait_history(qtbot, window)
    assert all("你好" != m.content for m in window.chat_vm.messages)

    window.chat_vm.set_character(first)
    _wait_history(qtbot, window)
    contents = [m.content for m in window.chat_vm.messages]
    assert "你好" in contents  # 用户消息仍在
    assert contents[-1] and not window.chat_vm.messages[-1].streaming

    # 关闭窗口无异常
    window.close()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=3000)


# ---------------------------------------------------------------------------
# 验收 2：真实 CharacterService + Mock 其余，自动升级
# ---------------------------------------------------------------------------

def _install_fake_real_characters(monkeypatch: pytest.MonkeyPatch) -> None:
    class RealCharacterService:
        def list_characters(self) -> list[Character]:
            return [
                Character(id="real-a", name="真实甲", greeting="你好，我是真实服务。"),
                Character(id="real-b", name="真实乙", greeting="乙在此。"),
            ]

        def get_character(self, character_id):
            return next(
                (c for c in self.list_characters() if c.id == character_id), None
            )

        def save_character(self, character):
            return character

        def delete_character(self, character_id):
            return None

    module = types.ModuleType("nexus_ai.services.characters")
    module.create_character_service = lambda repository=None: RealCharacterService()
    monkeypatch.setitem(sys.modules, "nexus_ai.services.characters", module)


@pytest.mark.integration
@pytest.mark.gui
def test_real_character_service_auto_upgrade_smoke(qtbot, monkeypatch, isolated_real_modules) -> None:
    """一个真实服务在位：registry 自动升级接入，其余槽位 Mock，端到端仍绿。"""
    _install_fake_real_characters(monkeypatch)
    registry = ServiceRegistry()  # 不 force_mock —— 走真实探测
    services = registry.build_services()

    assert registry.real_service_slots() == ("characters",)
    assert not isinstance(services.characters, MockCharacterService)

    window = _make_window(qtbot, services)
    _wait_characters(qtbot, window)
    names = [c.name for c in window.character_vm.characters]
    assert "真实甲" in names and "真实乙" in names  # 角色来自真实服务

    first = window.character_vm.characters[0]
    window.chat_vm.set_character(first)
    # 真实角色 id 在 Mock chat 中无预置开场白，历史为空属预期
    _wait_history(qtbot, window, min_count=0)

    window.chat_vm.send("来自升级模式的问候")
    _wait_generation_done(qtbot, window)
    assert window.chat_vm.messages[-1].role == "assistant"
    assert window.chat_vm.messages[-1].content

    window.close()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=3000)
    registry.close_real_services()


# ---------------------------------------------------------------------------
# 验收 2（补充）：默认探测——无论并行交付到什么程度，启动/关闭都安全
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_default_registry_build_and_lifecycle_roundtrip() -> None:
    """不对交付进度做假设：默认探测装配 + 生命周期往返必须成功。"""
    from nexus_ai.runtime.lifecycle import AppLifecycle

    lc = AppLifecycle(ServiceRegistry())
    services = lc.startup()
    for slot in ("characters", "chat", "providers", "settings", "voice"):
        assert getattr(services, slot) is not None
    lc.shutdown()
    assert lc.state == "shut_down"


# ---------------------------------------------------------------------------
# 验收 3：完整应用生命周期子进程冒烟（退出码 0，无残留异常）
# ---------------------------------------------------------------------------

_SUBPROCESS_SCRIPT = """\
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from nexus_ai.runtime.lifecycle import AppLifecycle
from nexus_ai.runtime.registry import ServiceRegistry
from nexus_ai.ui.app import create_application, create_main_window

app = create_application([])
lifecycle = AppLifecycle(ServiceRegistry(force_mock=True))
services = lifecycle.startup()
window = create_main_window(services=services)
window.show()


def finish() -> None:
    window.close()
    lifecycle.shutdown()
    QTimer.singleShot(0, app.quit)


QTimer.singleShot(300, finish)
code = app.exec()
print("exit_code:", code, "lifecycle:", lifecycle.state)
sys.exit(0 if code == 0 and lifecycle.state == "shut_down" else 1)
"""


@pytest.mark.integration
def test_app_exits_cleanly_with_code_zero() -> None:
    """完整启动→关闭子进程冒烟：退出码 0，lifecycle 收敛为 shut_down。"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _SUBPROCESS_SCRIPT],
        capture_output=True,
        text=True,
        timeout=90,
        env=env,
        cwd=str(SRC.parent),
    )
    assert proc.returncode == 0, (
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert "lifecycle: shut_down" in proc.stdout
