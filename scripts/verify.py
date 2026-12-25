#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验收器：文件白名单比对 + 回归测试 + 可选单文件红线。

从目标项目根目录运行（或设置 COLLAB_PROJECT_ROOT）。

用法：
  python <skill>/scripts/verify.py .collab/tasks/TASK-001.md
  python <skill>/scripts/verify.py .collab/tasks/TASK-001.md --test-cmd "npm test"
  python <skill>/scripts/verify.py .collab/tasks/TASK-001.md --single-file index.html
  python <skill>/scripts/verify.py .collab/tasks/TASK-001.md --skip-single-file
"""

import argparse
import glob
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.environ.get("COLLAB_PROJECT_ROOT") or os.getcwd())
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dispatch_codex import parse_allowed, snapshot  # noqa: E402

RUNS = os.path.join(ROOT, ".collab", "runs")
EXT_REFS = ("<script src=", "<link rel=\"stylesheet\"")


def detect_test_cmd():
    """默认探测项目回归入口：tests/core.test.js → npm test → pytest。"""
    if os.path.isfile(os.path.join(ROOT, "tests", "core.test.js")):
        return "node tests/core.test.js"
    if os.path.isfile(os.path.join(ROOT, "package.json")):
        try:
            pkg = json.load(open(os.path.join(ROOT, "package.json"), encoding="utf-8"))
            if (pkg.get("scripts") or {}).get("test"):
                return "npm test"
        except (OSError, ValueError):
            pass
    if glob.glob(os.path.join(ROOT, "test_*.py")) or glob.glob(os.path.join(ROOT, "tests", "test_*.py")):
        return "pytest -q"
    return ""


def main():
    ap = argparse.ArgumentParser(description="工单验收：白名单 + 回归 + 单文件约束")
    ap.add_argument("workorder", help="工单路径")
    ap.add_argument("--test-cmd", default=None, help="回归命令；默认自动探测")
    ap.add_argument("--single-file", default="", help="单文件红线目标文件；留空则检查根目录所有 .html")
    ap.add_argument("--skip-single-file", action="store_true", help="跳过单文件红线检查（多文件项目适用）")
    args = ap.parse_args()

    task_path = os.path.abspath(args.workorder)
    with open(task_path, encoding="utf-8") as f:
        allowed = set(parse_allowed(f.read()))
    task_id = os.path.splitext(os.path.basename(task_path))[0]
    before_path = os.path.join(RUNS, task_id + ".before.json")
    if not os.path.isfile(before_path):
        print(f"缺少基线快照: {before_path}", file=sys.stderr)
        sys.exit(2)
    before = json.load(open(before_path, encoding="utf-8"))
    after_path = os.path.join(RUNS, task_id + ".after.json")
    after = json.load(open(after_path, encoding="utf-8")) if os.path.isfile(after_path) else snapshot()

    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    outside = sorted(changed - allowed)
    print(f"CHANGED ({len(changed)}): {', '.join(sorted(changed)) or 'none'}")
    if outside:
        print(f"GATE-6 FAIL（越界改动）: {', '.join(outside)}")

    test_cmd = args.test_cmd if args.test_cmd is not None else detect_test_cmd()
    if test_cmd:
        p = subprocess.run(test_cmd, shell=True, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        test_ok = p.returncode == 0
        test_out = (p.stdout + p.stderr).strip()
        print(test_out)
    else:
        test_ok = True
        test_out = "未配置回归测试命令"

    ext_refs = []
    if args.skip_single_file:
        print("GATE-5 单文件约束: SKIP")
    else:
        html_targets = ([os.path.join(ROOT, args.single_file)] if args.single_file
                        else sorted(glob.glob(os.path.join(ROOT, "*.html"))))
        for html in html_targets:
            if os.path.isfile(html):
                content = open(html, encoding="utf-8", errors="replace").read()
                hits = [n for n in EXT_REFS if n in content]
                if hits:
                    ext_refs.append((os.path.basename(html), hits))
        print(f"GATE-5 单文件约束: {'PASS' if not ext_refs else 'FAIL ' + str(ext_refs)}")

    audit = os.path.join(RUNS, task_id + ".audit.md")
    lines = [
        f"# {task_id} 验收结论", "",
        f"- 改动文件: {', '.join(sorted(changed)) or '无'}",
        f"- 白名单越界: {', '.join(outside) or '无'}",
        f"- 回归测试 ({test_cmd or '无'}): {'PASS' if test_ok else 'FAIL'}",
        f"- 单文件红线: {'PASS' if not ext_refs else 'FAIL'}", "",
        "## 测试输出", "```", test_out[-4000:], "```",
    ]
    os.makedirs(RUNS, exist_ok=True)
    with open(audit, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    ok = not outside and test_ok and not ext_refs
    print(f"VERDICT: {'PASS' if ok else 'FAIL'} | AUDIT: {audit}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
