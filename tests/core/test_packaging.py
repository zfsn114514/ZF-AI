"""打包元数据一致性测试。

守护三条容易漂移的约定：

1. **版本单源**：``nexus_ai.__version__`` 与 ``pyproject.toml`` 一致
   （Agent 10 的打包脚本从这里读版本号，不一致会产出错版本安装包）；
2. **依赖双写**：``pyproject.toml`` 与 ``requirements.txt`` 的运行时依赖一致；
3. **src 布局**：包目录在 ``src/`` 下，避免安装后源码混入仓库根。
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

import nexus_ai

ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "pyproject.toml"
REQUIREMENTS = ROOT / "requirements.txt"


def _pyproject() -> dict:
    with PYPROJECT.open("rb") as fh:
        return tomllib.load(fh)


def test_pyproject_exists():
    assert PYPROJECT.is_file(), "根目录缺少 pyproject.toml"
    assert REQUIREMENTS.is_file(), "根目录缺少 requirements.txt"


def test_version_single_source():
    """版本号只有一个来源：``nexus_ai.__version__``。

    pyproject 使用 ``dynamic = ["version"]`` + ``[tool.setuptools.dynamic]``
    指向包内属性，因此**不允许**在 pyproject 里再写死一个 version——
    写死就会出现两个真相，发布时必然对不上。
    """
    project = _pyproject()["project"]
    assert "version" not in project, (
        "pyproject 不应写死 version（dynamic 已指向 nexus_ai.__version__）"
    )
    dynamic = _pyproject()["tool"]["setuptools"]["dynamic"]["version"]
    assert dynamic["attr"] == "nexus_ai.__version__", (
        f"dynamic version 应指向 nexus_ai.__version__，实际 {dynamic}"
    )
    assert nexus_ai.__version__, "包内版本号不得为空"
    assert re.match(r"^\d+\.\d+\.\d+", nexus_ai.__version__), (
        f"版本号格式应为 x.y.z，实际 {nexus_ai.__version__!r}"
    )


def test_requires_python_matches_runtime():
    requirement = _pyproject()["project"]["requires-python"]
    assert "3.12" in requirement


def test_runtime_dependencies_declared_in_both_files():
    base = _pyproject()["project"]["dependencies"]
    text = REQUIREMENTS.read_text(encoding="utf-8")
    active_lines = {
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    missing = [dep for dep in base if dep not in active_lines]
    assert not missing, f"requirements.txt 缺少运行时依赖：{missing}"


@pytest.mark.parametrize("extra", ["dev", "http", "voice", "packaging"])
def test_optional_extras_are_declared(extra: str):
    extras = _pyproject()["project"]["optional-dependencies"]
    assert extra in extras and extras[extra], f"缺少 optional-dependency: {extra}"


def test_src_layout_configured():
    config = _pyproject()["tool"]["setuptools"]
    assert config["package-dir"][""] == "src"
    assert (ROOT / "src" / "nexus_ai" / "__init__.py").is_file()


def test_pytest_pythonpath_points_to_src():
    ini = _pyproject()["tool"]["pytest"]["ini_options"]
    assert ini["pythonpath"] == ["src"], "免安装跑测试依赖 pythonpath=src"
    assert ini["qt_api"] == "pyside6"
