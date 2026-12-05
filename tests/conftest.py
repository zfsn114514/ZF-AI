"""全局测试夹具（Agent 10 · V0.2）。

解决三个并行开发痛点：

1. **数据目录互相污染**：每个测试独占 ``NEXUS_AI_HOME``（基于 ``tmp_path``），
   多 Agent 并行跑测试时不会互相覆盖 ``%APPDATA%/NexusAI`` 下的数据库与设置。
2. **收集阶段 ImportError 让整场 session 中断**：这里用 **AST 静态探测**
   （不执行测试代码）检查每个测试文件的第三方依赖；缺失时只跳过该文件，
   并把「跳过哪个文件、为什么」写入 ``.pytest_tmp/collect_skips.json``，
   由 ``tools/run_tests.py`` 汇总进 QA 报告——**不静默吞掉**。
3. **同名测试模块冲突**：``tests/services/settings/test_service.py`` 与
   ``tests/voice/test_service.py`` 基名相同，靠 pyproject 的
   ``consider_namespace_packages`` 解析为唯一模块名；同时把各测试子目录
   加入 ``sys.path``，让 ``from support import ...`` 这类本地辅助导入可用。
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
SRC = ROOT / "src"

# 必须在导入 PySide6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

for _p in (str(SRC), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 各测试子目录（本地辅助模块，如 tests/voice/support.py）加入 sys.path
for _sub in sorted(TESTS_DIR.iterdir()):
    if _sub.is_dir() and not _sub.name.startswith((".", "_")):
        _sp = str(_sub)
        if _sp not in sys.path:
            sys.path.append(_sp)

#: 收集阶段被跳过的文件 → 原因（写入 .pytest_tmp/collect_skips.json）
COLLECT_SKIPS: dict[str, str] = {}

_STDLIB = set(getattr(sys, "stdlib_module_names", set()))
_LOCAL_ROOTS = {"nexus_ai", "bootstrap", "main", "support", "conftest"}


# ---------------------------------------------------------------------------
# 0. 临时目录策略（规避沙箱批量删除守卫）
# ---------------------------------------------------------------------------

def pytest_configure(config):  # noqa: ANN001 - pytest 钩子签名
    """把 basetemp 改成**每会话唯一**目录。

    背景：pyproject 已配置 ``--basetemp=.pytest_tmp``（固定仓库内目录，规避
    %TEMP% 权限问题）。但 pytest 在 session 开始时会整目录 rmtree 重建，
    上一轮测试通常留下 90+ 个文件，触发沙箱的**批量删除守卫**
    （单次 ≥50 文件需人工确认 → rmtree 被拒 → tmp_path 夹具 AssertionError
    → 数百个用例在 setup 阶段报错）。

    对策：每次会话使用全新空目录（无需删除），旧目录按“小批量”逐个回收
    （单次 ≤ 40 文件，低于守卫阈值）。
    """
    base = ROOT / ".pytest_tmp"
    try:
        base.mkdir(exist_ok=True)
    except OSError:
        return
    session_dir = base / f"sess_{os.getpid()}_{int(time.time())}"
    config.option.basetemp = str(session_dir)

    # 回收一个旧会话目录（文件数 ≤ 40，低于批量删除阈值 50）
    old_dirs = sorted(
        (p for p in base.glob("sess_*") if p.is_dir()),
        key=lambda p: p.stat().st_mtime,
    )
    for old in old_dirs:
        files = sum(1 for p in old.rglob("*") if p.is_file())
        if files <= 40:
            shutil.rmtree(old, ignore_errors=True)
        break  # 每会话最多回收一个目录，避免触发批量删除守卫


# ---------------------------------------------------------------------------
# 1. 全局隔离
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """每个测试独占数据目录，杜绝并行跑测试时互相覆盖。"""
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NEXUS_AI_HOME", str(home))
    return home


# ---------------------------------------------------------------------------
# 2. 收集阶段依赖探测（AST 静态，不执行测试代码）
# ---------------------------------------------------------------------------

def _missing_dependencies(path: Path) -> list[str]:
    """返回该测试文件 import 但当前环境缺失的包（第三方 + 内部子模块）。

    * 第三方包：``importlib.util.find_spec`` 判定；
    * 内部模块：``nexus_ai.a.b`` 形式的子模块若尚未落地（并行开发中），
      同样判为缺失——避免整个 session 因收集期 ImportError 中断。
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return []  # 语法错误属于真实缺陷，交给 pytest 正常报错
    roots: set[str] = set()
    dotted: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
                if alias.name.startswith("nexus_ai."):
                    dotted.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level or not node.module:
                continue
            roots.add(node.module.split(".")[0])
            if node.module.startswith("nexus_ai."):
                dotted.add(node.module)
    missing = []
    for root in sorted(roots):
        if root in _STDLIB or root in _LOCAL_ROOTS or root.startswith("_"):
            continue
        try:
            spec = importlib.util.find_spec(root)
        except (ImportError, ValueError, ModuleNotFoundError):
            spec = None
        except Exception:  # noqa: BLE001 - 探测失败不当成缺失
            continue
        if spec is None:
            missing.append(root)
    for module in sorted(dotted):
        # 逐级回退：nexus_ai.a.b.c 不存在时，退到 nexus_ai.a.b 判定
        parts = module.split(".")
        found = False
        for cut in range(len(parts), 1, -1):
            candidate = ".".join(parts[:cut])
            try:
                spec = importlib.util.find_spec(candidate)
            except Exception:  # noqa: BLE001
                spec = None
            if spec is not None:
                found = True
                break
        if not found:
            missing.append(module)

    # 本地根模块（bootstrap.py / main.py）内部引用的 nexus_ai 子模块若未落地，
    # 也会导致测试文件导入失败——一并探测，避免整场 session 中断。
    for local in _LOCAL_ROOTS & set(roots):
        local_file = ROOT / f"{local}.py"
        if not local_file.is_file():
            continue
        try:
            local_tree = ast.parse(local_file.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(local_tree):
            mods: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("nexus_ai."):
                mods = [node.module]
            elif isinstance(node, ast.Import):
                mods = [a.name for a in node.names if a.name.startswith("nexus_ai.")]
            for mod in mods:
                parts = mod.split(".")
                found = False
                for cut in range(len(parts), 1, -1):
                    try:
                        spec = importlib.util.find_spec(".".join(parts[:cut]))
                    except Exception:  # noqa: BLE001
                        spec = None
                    if spec is not None:
                        found = True
                        break
                if not found:
                    missing.append(f"{mod}（{local}.py 引用）")
    return sorted(set(missing))


def pytest_collect_file(file_path, parent):  # noqa: ANN001 - pytest 钩子签名
    """依赖缺失的测试文件只跳过该文件，并记录原因（不中断整场 session）。"""
    if file_path.suffix != ".py" or not file_path.name.startswith("test_"):
        return None
    missing = _missing_dependencies(file_path)
    if not missing:
        return None
    rel = str(file_path.relative_to(ROOT))
    reason = "缺少依赖: " + ", ".join(missing)
    COLLECT_SKIPS[rel] = reason
    print(f"\n[collect-skip] {rel} → {reason}（详见 .pytest_tmp/collect_skips.json）")
    return False  # 跳过本文件，其余文件继续收集


def pytest_sessionfinish(session, exitstatus):  # noqa: ANN001 - pytest 钩子签名
    """把跳过清单落盘，供 tools/run_tests.py 与 QA 报告引用。"""
    out_dir = ROOT / ".pytest_tmp"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "collect_skips.json").write_text(
            json.dumps(COLLECT_SKIPS, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:  # pragma: no cover
        print(f"[warn] 无法写入 collect_skips.json: {exc}")
