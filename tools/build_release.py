"""一键构建发布（Agent 10）。

流程：全部测试门禁 → 生成图标 → PyInstaller onedir 打包 → 产物校验 →
GUI 冒烟（启动 exe 并确认进程存活， offscreen 平台）。

用法::

    python tools/build_release.py                # 完整流程
    python tools/build_release.py --skip-tests   # 跳过测试门禁（调试用）
    python tools/build_release.py --smoke-seconds 12

产出：
* ``dist/ZF-AI-<版本>/``（onedir）
* ``dist/build_report.json``（本脚本的真实执行记录）
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PACKAGING = ROOT / "packaging"
DIST = ROOT / "dist"
BUILD = ROOT / "build"


def _version() -> str:
    import re

    text = (SRC / "nexus_ai" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', text, re.M)
    if not m:
        raise SystemExit("无法解析 __version__")
    return m.group(1)


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    print(f"\n$ {' '.join(str(c) for c in cmd)}", flush=True)
    return subprocess.run(cmd, cwd=str(ROOT), **kw)


def run_test_gate() -> tuple[bool, str]:
    """测试门禁：tests/ui + tests/audit + tests/perf。"""
    import os

    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONPATH"] = str(SRC)
    proc = _run(
        [sys.executable, "-m", "pytest", "tests/ui", "tests/audit", "tests/perf", "-q"],
        env=env,
    )
    return proc.returncode == 0, f"pytest exit={proc.returncode}"


def make_icon() -> tuple[bool, str]:
    icon = PACKAGING / "nexus.ico"
    if icon.is_file():
        return True, f"已存在 {icon.name}"
    proc = _run([sys.executable, str(PACKAGING / "make_icon.py")])
    return proc.returncode == 0, f"make_icon exit={proc.returncode}"


def run_pyinstaller(version: str) -> tuple[bool, str]:
    proc = _run(
        [
            sys.executable, "-m", "PyInstaller",
            str(PACKAGING / "nexus_ai.spec"),
            "--noconfirm", "--clean",
            "--distpath", str(DIST),
            "--workpath", str(BUILD),
        ]
    )
    artifact = DIST / f"ZF-AI-{version}" / "ZFAI.exe"
    ok = proc.returncode == 0 and artifact.is_file()
    return ok, f"pyinstaller exit={proc.returncode}, artifact={'存在' if artifact.is_file() else '缺失: ' + str(artifact)}"


def smoke_test(version: str, seconds: int) -> tuple[bool, str]:
    """冒烟：启动打包后的 exe，seconds 秒后确认进程仍存活（窗口未崩溃）。"""
    import os

    exe = DIST / f"ZF-AI-{version}" / "ZFAI.exe"
    if not exe.is_file():
        return False, f"产物缺失: {exe}"
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env.setdefault("NEXUS_AI_HOME", str(DIST / "_smoke_data"))
    proc = subprocess.Popen([str(exe)], env=env, cwd=str(exe.parent))
    try:
        time.sleep(seconds)
        alive = proc.poll() is None
        detail = f"启动 {seconds}s 后进程{'存活（窗口正常）' if alive else '已退出 code=' + str(proc.returncode)}"
        return alive, detail
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description="Nexus AI 一键构建发布")
    parser.add_argument("--skip-tests", action="store_true", help="跳过测试门禁")
    parser.add_argument("--smoke-seconds", type=int, default=10)
    args = parser.parse_args()

    version = _version()
    steps: dict[str, dict] = {}

    if args.skip_tests:
        steps["test_gate"] = {"ok": True, "detail": "已跳过（--skip-tests）"}
    else:
        ok, detail = run_test_gate()
        steps["test_gate"] = {"ok": ok, "detail": detail}

    ok, detail = make_icon()
    steps["icon"] = {"ok": ok, "detail": detail}

    ok, detail = run_pyinstaller(version)
    steps["pyinstaller"] = {"ok": ok, "detail": detail}

    artifact = DIST / f"ZF-AI-{version}"
    exe = artifact / "ZFAI.exe"
    if exe.is_file():
        size_mb = sum(f.stat().st_size for f in artifact.rglob("*") if f.is_file()) / 1e6
        files = sum(1 for f in artifact.rglob("*") if f.is_file())
        steps["artifact"] = {"ok": True, "detail": f"{artifact} 共 {files} 文件 / {size_mb:.1f} MB"}
        ok, detail = smoke_test(version, args.smoke_seconds)
        steps["smoke"] = {"ok": ok, "detail": detail}
    else:
        steps["artifact"] = {"ok": False, "detail": f"产物缺失: {artifact}"}
        steps["smoke"] = {"ok": False, "detail": "产物缺失，跳过冒烟"}

    all_ok = all(s["ok"] for s in steps.values())
    report = {
        "version": version,
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "all_ok": all_ok,
        "steps": steps,
    }
    DIST.mkdir(exist_ok=True)
    (DIST / "build_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\n===== 构建报告 =====")
    for name, s in steps.items():
        print(f"[{'PASS' if s['ok'] else 'FAIL'}] {name}: {s['detail']}")
    print(f"结论: {'构建成功' if all_ok else '构建未通过'}（报告: {DIST / 'build_report.json'}）")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
