"""分套件测试入口（Agent 10 · V0.2）。

一套件一跑，互不干扰；输出通过/跳过/失败/耗时表格，并给出合计行。

用法::

    python tools/run_tests.py --suite core
    python tools/run_tests.py --suite ui
    python tools/run_tests.py --suite memory
    python tools/run_tests.py --suite all          # 汇总所有套件 + 表格
    python tools/run_tests.py --suite all --json   # 机读结果
    python tools/run_tests.py --suite all --keep-xml # 保留各套件 junit xml

套件定义见 SUITES；新增业务目录时在这里加一行即可。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
REPORT_DIR = ROOT / ".pytest_tmp"

#: 套件名 → pytest 路径（相对仓库根）
SUITES: dict[str, list[str]] = {
    "core": ["tests/core"],
    "db": ["tests/db"],
    "memory": ["tests/memory"],
    "services": ["tests/services"],
    "voice": ["tests/voice"],
    "integration": ["tests/integration"],
    "ui": ["tests/ui"],
    "audit": ["tests/audit"],
    "perf": ["tests/perf"],
    "qa": ["tests/qa"],
}


def _run_suite(name: str, paths: list[str], keep_xml: bool) -> dict:
    xml_path = REPORT_DIR / f"junit_{name}.xml"
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONPATH"] = str(SRC)
    cmd = [sys.executable, "-m", "pytest", *paths, "-q", "--junit-xml", str(xml_path)]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True)
    elapsed = time.perf_counter() - t0

    passed = skipped = failed = errored = xfailed = xpassed = 0
    if xml_path.is_file():
        passed, skipped, failed, errored, xfailed, xpassed = _parse_junit(xml_path)
        if not keep_xml:
            xml_path.unlink(missing_ok=True)
    else:
        # 兜底：解析 pytest 摘要行
        for line in proc.stdout.splitlines():
            if "passed" in line and ("error" in line or "failed" in line or "skipped" in line):
                passed = _grab(proc.stdout, "passed")
                skipped = _grab(proc.stdout, "skipped")
                failed = _grab(proc.stdout, "failed")
                errored = _grab(proc.stdout, "error")
                xfailed = _grab(proc.stdout, "xfailed")
                xpassed = _grab(proc.stdout, "xpassed")
                break

    return {
        "suite": name,
        "paths": paths,
        "passed": passed,
        "skipped": skipped,
        "failed": failed,
        "errors": errored,
        "xfailed": xfailed,
        "xpassed": xpassed,
        "seconds": round(elapsed, 2),
        "exit_code": proc.returncode,
        "ok": proc.returncode == 0,
        "stdout_tail": proc.stdout.splitlines()[-25:],
    }


def _grab(text: str, word: str) -> int:
    import re

    m = re.search(rf"(\d+)\s+{word}", text)
    return int(m.group(1)) if m else 0


def _parse_junit(path: Path) -> tuple[int, int, int, int, int, int]:
    """从 junit xml 统计 passed/skipped/failed/error/xfailed/xpassed。"""
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    passed = skipped = failed = errored = xfailed = xpassed = 0
    for ts in suites:
        for case in ts.iter("testcase"):
            children = list(case)
            kinds = {c.tag for c in children}
            if "error" in kinds:
                errored += 1
            elif "failure" in kinds:
                failed += 1
            elif "skipped" in kinds:
                msg = ""
                for c in children:
                    if c.tag == "skipped":
                        msg = (c.get("message") or "")
                if "expected failure" in msg.lower() or "xfail" in msg.lower():
                    xfailed += 1
                else:
                    skipped += 1
            else:
                passed += 1
    return passed, skipped, failed, errored, xfailed, xpassed


def _print_table(rows: list[dict]) -> None:
    header = f"{'套件':<12}{'通过':>6}{'跳过':>6}{'失败':>6}{'错误':>6}{'xfail':>6}{'耗时':>9}"
    print(header)
    print("-" * len(header.encode("gbk", errors="replace")))
    totals = {"passed": 0, "skipped": 0, "failed": 0, "errors": 0, "xfailed": 0, "xpassed": 0, "seconds": 0.0}
    for r in rows:
        print(
            f"{r['suite']:<12}{r['passed']:>6}{r['skipped']:>6}{r['failed']:>6}"
            f"{r['errors']:>6}{r['xfailed']:>6}{r['seconds']:>8.2f}s"
        )
        for key in totals:
            totals[key] += r[key]
    print("-" * len(header.encode("gbk", errors="replace")))
    print(
        f"{'合计':<12}{totals['passed']:>6}{totals['skipped']:>6}{totals['failed']:>6}"
        f"{totals['errors']:>6}{totals['xfailed']:>6}{totals['seconds']:>8.2f}s"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Nexus AI 分套件测试入口")
    parser.add_argument(
        "--suite",
        default="all",
        choices=[*SUITES.keys(), "all"],
        help="要运行的套件（默认 all）",
    )
    parser.add_argument("--json", action="store_true", help="输出机读 JSON")
    parser.add_argument("--keep-xml", action="store_true", help="保留各套件 junit xml")
    parser.add_argument("--verbose", action="store_true", help="打印各套件输出尾部")
    args = parser.parse_args()

    REPORT_DIR.mkdir(exist_ok=True)
    names = list(SUITES) if args.suite == "all" else [args.suite]
    rows = []
    for name in names:
        paths = [p for p in SUITES[name] if (ROOT / p).exists()]
        if not paths:
            print(f"[skip] 套件 {name} 对应目录不存在，跳过")
            continue
        print(f"\n=== 运行套件 {name} ({', '.join(paths)}) ===", flush=True)
        row = _run_suite(name, paths, args.keep_xml)
        rows.append(row)
        if args.verbose:
            print("\n".join(row["stdout_tail"]))

    # 收集阶段跳过的文件及原因（tests/conftest.py 写入）
    skips_file = REPORT_DIR / "collect_skips.json"
    collect_skips = {}
    if skips_file.is_file():
        collect_skips = json.loads(skips_file.read_text(encoding="utf-8"))

    total_fail = sum(r["failed"] + r["errors"] for r in rows)
    summary = {
        "suites": rows,
        "totals": {
            "passed": sum(r["passed"] for r in rows),
            "skipped": sum(r["skipped"] for r in rows),
            "failed": sum(r["failed"] for r in rows),
            "errors": sum(r["errors"] for r in rows),
            "xfailed": sum(r["xfailed"] for r in rows),
            "seconds": round(sum(r["seconds"] for r in rows), 2),
        },
        "collect_skips": collect_skips,
        "all_ok": total_fail == 0,
    }

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print()
        _print_table(rows)
        if collect_skips:
            print("\n收集阶段跳过的文件（原因已记录，未静默忽略）：")
            for path, reason in collect_skips.items():
                print(f"  - {path}: {reason}")
        failed_suites = [r["suite"] for r in rows if not r["ok"]]
        if failed_suites:
            print(f"\n失败套件: {', '.join(failed_suites)}（失败数 {total_fail}）")
        else:
            print("\n全部套件通过")

    (REPORT_DIR / "suite_results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0 if summary["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
