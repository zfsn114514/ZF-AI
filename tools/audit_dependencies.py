"""扫描 src/ 的第三方 import，输出「已声明 / 未声明」对照表。

用途：依赖声明审计（V0.2 Agent 10 职责 6）。任何在 src/ 中被 import 的
第三方包，都必须在 pyproject.toml 的 dependencies 或 optional-dependencies
中声明，否则新用户安装后即崩溃。

用法::

    python tools/audit_dependencies.py            # 人读报告
    python tools/audit_dependencies.py --json     # 机读
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

# 标准库白名单（Python 3.12+）——用 sys.stdlib_module_names 判定
STDLIB = set(getattr(sys, "stdlib_module_names", set()))

# 顶层第三方包名 → PyPI 发行名映射（import 名与安装名不同的情形）
DIST_NAMES = {
    "PySide6": "PySide6",
    "qasync": "qasync",
    "httpx": "httpx",
    "numpy": "numpy",
    "sounddevice": "sounddevice",
    "vosk": "vosk",
    "pyttsx3": "pyttsx3",
    "faster_whisper": "faster-whisper",
    "pytest": "pytest",
    "pytestqt": "pytest-qt",
    "sqlalchemy": "SQLAlchemy",
    "alembic": "alembic",
    "pydantic": "pydantic",
    "PIL": "pillow",
    "PyInstaller": "pyinstaller",
    "yaml": "pyyaml",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
}


def _iter_imports() -> dict[str, set[str]]:
    """返回 {顶层包名: {相对路径}}，只统计 src 内的第三方 import。"""
    found: dict[str, set[str]] = {}
    for path in sorted(SRC.rglob("*.py")):
        rel = str(path.relative_to(SRC))
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            print(f"[WARN] 解析失败 {rel}: {exc}", file=sys.stderr)
            continue
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:  # 相对导入（包内）→ 忽略
                    continue
                if node.module:
                    names = [node.module]
            for name in names:
                top = name.split(".")[0]
                if top in STDLIB or top == "nexus_ai" or top.startswith("_"):
                    continue
                found.setdefault(top, set()).add(rel)
    return found


def _declared() -> dict[str, set[str]]:
    """从 pyproject.toml 读取已声明的发行名 → 所在分组。"""
    try:
        import tomllib
    except ImportError:  # pragma: no cover
        import tomli as tomllib  # type: ignore

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data.get("project", {})
    declared: dict[str, set[str]] = {}
    for req in project.get("dependencies", []):
        declared.setdefault(_dist_name(req), set()).add("runtime")
    for group, reqs in project.get("optional-dependencies", {}).items():
        for req in reqs:
            declared.setdefault(_dist_name(req), set()).add(group)
    return declared


def _dist_name(requirement: str) -> str:
    name = requirement.split(";")[0].strip()
    for sep in ("[", "<", ">", "=", "!", "~", " "):
        name = name.split(sep)[0]
    return name.strip()


def audit() -> dict:
    imports = _iter_imports()
    declared = _declared()
    used = {DIST_NAMES.get(name, name): (name, files) for name, files in imports.items()}
    rows = []
    for dist, (import_name, files) in sorted(used.items()):
        groups = sorted(declared.get(dist, set()))
        rows.append(
            {
                "import": import_name,
                "distribution": dist,
                "declared": bool(groups),
                "groups": groups,
                "files": sorted(files),
            }
        )
    undeclared = [r for r in rows if not r["declared"]]
    # 已声明但 src 未使用（供人工判断是否保留）
    unused = [
        {"distribution": dist, "groups": sorted(groups)}
        for dist, groups in sorted(declared.items())
        if dist not in used
    ]
    return {"rows": rows, "undeclared": undeclared, "unused": unused}


def main() -> int:
    parser = argparse.ArgumentParser(description="依赖声明审计")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    result = audit()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if not result["undeclared"] else 1

    print(f"src/ 检出第三方 import: {len(result['rows'])} 个")
    for row in result["rows"]:
        mark = "OK  " if row["declared"] else "MISS"
        groups = ",".join(row["groups"]) if row["groups"] else "-"
        print(f"  [{mark}] {row['import']:<16} -> {row['distribution']:<18} 分组={groups}")
    if result["undeclared"]:
        print("\n未声明（必须补进 pyproject.toml）：")
        for row in result["undeclared"]:
            print(f"  - {row['distribution']}（import {row['import']}）被 {len(row['files'])} 个文件使用")
    if result["unused"]:
        print("\n已声明但 src 未 import（可能仅测试/打包用）：")
        for row in result["unused"]:
            print(f"  - {row['distribution']} 分组={','.join(row['groups'])}")
    return 0 if not result["undeclared"] else 1


if __name__ == "__main__":
    sys.exit(main())
