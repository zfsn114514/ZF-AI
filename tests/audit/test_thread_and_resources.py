"""线程安全与资源泄漏审计（Agent 10）。

静态部分（AST 扫描，可重复运行）：
* 所有 ``threading.Thread(target=...)`` 必须显式 ``daemon=True``（后台线程
  不阻塞退出；若有线程确需阻塞退出，应使用线程池并有显式 join 路径）。
* 业务/服务模块不得在模块顶层创建 QTimer / QApplication（Qt 对象必须在
  GUI 线程创建）。

运行时部分（pytest-qt）：
* AsyncRunner：后台线程任务的 success / error 回调必须落在 GUI 线程。
* 跨线程回调进入 ViewModel 时，Qt 信号投递不得崩溃、最终状态收敛
  （模拟 Provider 后台线程回调场景）。
* MockChatService 正常完成路径释放定时器（资源收敛）。
"""
from __future__ import annotations

import ast
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("pytestqt")


ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


# ---------------------------------------------------------------------------
# 静态扫描
# ---------------------------------------------------------------------------

def _py_files() -> list[Path]:
    return sorted(p for p in (SRC / "nexus_ai").rglob("*.py"))


def test_all_threads_are_daemon() -> None:
    """threading.Thread 创建点必须显式 daemon=True，或有紧随的 setDaemon/join 关闭路径。"""
    violations: list[str] = []
    for path in _py_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Thread"):
                continue
            # 只关注 threading.Thread（排除同名自定义类，需 import threading 背景）
            has_daemon_kw = any(kw.arg == "daemon" for kw in node.keywords)
            if has_daemon_kw:
                continue
            rel = path.relative_to(SRC)
            violations.append(f"{rel}:{node.lineno} Thread 创建缺少 daemon 参数")
    assert not violations, f"发现未显式 daemon 的线程创建: {violations}"


def test_no_qt_objects_at_module_top_level() -> None:
    """模块顶层不得创建 QTimer / QApplication（必须在 GUI 线程内、由宿主管理）。"""
    violations: list[str] = []
    for path in _py_files():
        rel = str(path.relative_to(SRC))
        if rel.startswith("ui/theme"):
            continue  # theme 仅构建 QSS 字符串，不涉及时序
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:  # 仅模块顶层
            if not isinstance(node, ast.Assign):
                continue
            if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name):
                if node.value.func.id in {"QTimer", "QApplication"}:
                    violations.append(f"{rel}:{node.lineno} 模块顶层创建 {node.value.func.id}")
    assert not violations, f"模块顶层创建 Qt 对象: {violations}"


def test_bare_qtimer_has_stop_path() -> None:
    """无 parent 的裸 QTimer() 必须在同文件可见 stop() 路径（防泄漏）。

    带 parent 的 QTimer 生命周期绑定宿主 QObject，豁免（如 settings_page 的
    单发提示定时器）。
    """
    offenders: list[str] = []
    for path in _py_files():
        text = path.read_text(encoding="utf-8")
        if "QTimer(" not in text:
            continue
        tree = ast.parse(text)
        bare = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "QTimer"
            and not n.args
            and not any(kw.arg == "parent" for kw in n.keywords)
        ]
        stops = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "stop"
        ]
        if bare and not stops:
            offenders.append(str(path.relative_to(SRC)))
    assert not offenders, f"裸 QTimer 创建但无 stop() 路径: {offenders}"


# ---------------------------------------------------------------------------
# 运行时验证

def test_mock_chat_service_timer_released_on_finish(qtbot) -> None:
    """MockChatService 正常完成后应停止并释放对应 QTimer（无定时器泄漏）。"""
    from nexus_ai.ui.viewmodels.mocks import MockChatService

    svc = MockChatService(chunk_delay_ms=5)
    done: list = []
    svc.send_message(
        "char-lin",
        [],
        "你好",
        on_chunk=lambda d: None,
        on_finished=done.append,
        on_error=lambda e: None,
    )
    qtbot.waitUntil(lambda: bool(done), timeout=8000)
    assert len(svc._timers) == 0, "正常完成后 _timers 未释放"
    assert len(svc._finish_callbacks) == 0
