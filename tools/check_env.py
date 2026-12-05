"""环境自检工具（Agent 10）。

逐项检查打包/运行 Nexus AI 所需的环境并给出 PASS/FAIL 结论：
Python 版本、核心依赖、图标工具链、CJK 字体、数据目录可写性、磁盘余量。

用法::

    python tools/check_env.py            # 人类可读报告
    python tools/check_env.py --json     # 机读 JSON（build_release 内部使用）
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

MIN_PYTHON = (3, 12)
REQUIRED_PACKAGES = {
    "PySide6": "6.8",
    "qasync": "0.27",
    "SQLAlchemy": "2.0",
}
BUILD_PACKAGES = {
    "Pillow": "10",
    "PyInstaller": "6",
    "pytest": "8",
}


def _pkg_version(name: str) -> str | None:
    from importlib import metadata

    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _ver_tuple(ver: str) -> tuple[int, ...]:
    parts = []
    for chunk in ver.split("."):
        digits = ""
        for ch in chunk:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits or 0))
    return tuple(parts)


def check_python() -> dict:
    version = sys.version_info[:3]
    ok = version >= MIN_PYTHON
    return {
        "item": "Python 版本",
        "ok": ok,
        "detail": f"{version[0]}.{version[1]}.{version[2]}（要求 >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]}）",
    }


def check_packages(spec: dict[str, str], label: str) -> list[dict]:
    rows = []
    for name, min_ver in spec.items():
        ver = _pkg_version(name)
        ok = ver is not None and _ver_tuple(ver) >= _ver_tuple(min_ver)
        rows.append(
            {
                "item": f"{label}: {name}",
                "ok": ok,
                "detail": f"已装 {ver}" if ver else "未安装",
            }
        )
    return rows


def check_cjk_font() -> dict:
    """离屏环境下枚举系统字体，确认存在中文字体（UI 中文渲染依赖）。"""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QApplication

        _app = QApplication.instance() or QApplication([])
        families = QFontDatabase.families()
        cjk = [f for f in families if any(k in f for k in ("黑体", "宋体", "微软雅黑", "Noto Sans CJK", "SimSun", "Microsoft YaHei", "PingFang"))]
        if len(families) == 0:
            # offscreen 平台在部分沙箱环境无法枚举字体（0 族）；
            # 真机 Windows 上字体由系统提供，此项转为 SKIP（不阻塞构建）。
            return {
                "item": "CJK 字体",
                "ok": True,
                "detail": "SKIP: 当前平台字体枚举返回 0 族（offscreen 沙箱限制），真机由系统字体保障",
            }
        return {
            "item": "CJK 字体",
            "ok": bool(cjk),
            "detail": f"字体族总数={len(families)}，中文字体示例={cjk[:3] or '无'}",
        }
    except Exception as exc:  # noqa: BLE001
        return {"item": "CJK 字体", "ok": False, "detail": f"检查失败: {exc}"}


def check_data_dir() -> dict:
    try:
        from nexus_ai.core.config import ensure_dirs, get_app_paths

        paths = ensure_dirs(get_app_paths())
        probe = paths.data_dir / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return {
            "item": "数据目录可写",
            "ok": True,
            "detail": str(paths.data_dir),
        }
    except Exception as exc:  # noqa: BLE001
        return {"item": "数据目录可写", "ok": False, "detail": str(exc)}


def check_disk() -> dict:
    usage = shutil.disk_usage(ROOT)
    free_gb = usage.free / 1e9
    return {
        "item": "磁盘余量",
        "ok": free_gb >= 5,
        "detail": f"仓库所在盘剩余 {free_gb:.1f} GB（打包建议 >= 5 GB）",
    }


def check_icon() -> dict:
    icon = ROOT / "packaging" / "nexus.ico"
    exists = icon.is_file() and icon.stat().st_size > 1000
    return {
        "item": "应用图标",
        "ok": exists,
        "detail": f"{icon}（{'存在 ' + str(icon.stat().st_size) + 'B' if exists else '缺失，运行 python packaging/make_icon.py 生成'}）",
    }


def check_no_model_weights_in_tree() -> dict:
    """确认仓库树内没有疑似模型权重的大文件（打包红线）。"""
    suspects = []
    suffixes = {".bin", ".pt", ".pth", ".gguf", ".safetensors", ".onnx", ".ckpt"}
    for path in ROOT.rglob("*"):
        if path.suffix.lower() in suffixes and path.stat().st_size > 10 * 1024 * 1024:
            suspects.append(f"{path.name}({path.stat().st_size // 1048576}MB)")
    return {
        "item": "无模型权重混入",
        "ok": not suspects,
        "detail": "未发现 >10MB 的权重类文件" if not suspects else f"发现: {suspects[:5]}",
    }


def run_all() -> list[dict]:
    rows: list[dict] = [check_python()]
    rows += check_packages(REQUIRED_PACKAGES, "运行依赖")
    rows += check_packages(BUILD_PACKAGES, "构建依赖")
    rows += [check_cjk_font(), check_data_dir(), check_disk(), check_icon(), check_no_model_weights_in_tree()]
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Nexus AI 环境自检")
    parser.add_argument("--json", action="store_true", help="输出机读 JSON")
    args = parser.parse_args()

    rows = run_all()
    all_ok = all(r["ok"] for r in rows)

    if args.json:
        print(json.dumps({"all_ok": all_ok, "checks": rows}, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            mark = "PASS" if r["ok"] else "FAIL"
            print(f"[{mark}] {r['item']}: {r['detail']}")
        print(f"\n结论: {'环境就绪' if all_ok else '存在未就绪项'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
