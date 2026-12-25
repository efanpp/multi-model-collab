#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键查看 / 恢复 Codex 会话（配合 dispatch_codex.py 的文件总线）。

从目标项目根目录运行（或设置 COLLAB_PROJECT_ROOT）。

用法：
  python <skill>/scripts/show_session.py            # 列出所有工单会话
  python scripts/show_session.py TASK-002           # 查看该工单的完整对话记录
  python scripts/show_session.py TASK-002 --full    # 附带思考过程与命令输出
  python scripts/show_session.py TASK-002 --only messages   # 只看工单与 Codex 回复
  python scripts/show_session.py --path TASK-002    # 打印原生 rollout 文件路径
  python scripts/show_session.py --resume           # 恢复最近一轮工单会话
  python scripts/show_session.py --resume TASK-001  # 恢复指定工单会话
  python scripts/show_session.py --resume <UUID>    # 恢复任意 Codex 会话
  python scripts/show_session.py --resume TASK-002 --command  # 只打印恢复命令，不启动
"""

import argparse
import glob
import json
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.environ.get("COLLAB_PROJECT_ROOT") or os.getcwd())
RUNS = os.path.join(ROOT, ".collab", "runs")
SESSIONS_HOME = os.path.join(os.path.expanduser("~"), ".codex", "sessions")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def resolve_codex():
    """复用派发器的可执行文件解析，绕开 Windows codex.cmd 的 WinError 2。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from dispatch_codex import resolve_codex as _resolve
    return _resolve()


def read_summary(path):
    text = open(path, encoding="utf-8", errors="replace").read()
    def grab(key):
        m = re.search(r"^- " + key + r":\s*(.+)$", text, re.M)
        return m.group(1).strip().strip("`") if m else ""
    return {
        "mode": grab("mode"),
        "session_id": grab("session_id"),
        "exit_code": grab("exit_code"),
        "elapsed": grab("elapsed"),
        "allowed": grab("allowed"),
    }


def find_rollout(session_id):
    if not session_id:
        return ""
    hits = glob.glob(os.path.join(SESSIONS_HOME, "**", "*" + session_id + "*.jsonl"), recursive=True)
    return hits[0] if hits else ""


def discover_tasks():
    """按修改时间倒序返回 [(task_id, info)]。"""
    out = []
    for summary in glob.glob(os.path.join(RUNS, "*.summary.md")):
        task_id = os.path.basename(summary)[:-len(".summary.md")]
        info = read_summary(summary)
        info["task_id"] = task_id
        info["summary_path"] = summary
        info["jsonl_path"] = os.path.join(RUNS, task_id + ".jsonl")
        wo = os.path.join(ROOT, ".collab", "tasks", task_id + ".md")
        if not os.path.isfile(wo):
            wo = os.path.join(RUNS, task_id + ".md")
        info["workorder_path"] = wo
        info["rollout_path"] = find_rollout(info["session_id"])
        info["mtime"] = os.path.getmtime(summary)
        out.append(info)
    return sorted(out, key=lambda x: x["mtime"], reverse=True)


def pick_task(token):
    """接受 TASK-001、001、完整 UUID 或会话文件名的模糊片段。"""
    tasks = discover_tasks()
    token = token.strip()
    if UUID_RE.match(token):
        return {"session_id": token, "task_id": "UUID",
                "rollout_path": find_rollout(token), "jsonl_path": "",
                "workorder_path": "", "summary_path": "", "exit_code": "", "elapsed": ""}
    norm = token.lower()
    for t in tasks:
        if t["task_id"].lower() == norm or norm in t["session_id"].lower():
            return t
    digits = norm.lstrip("task-")
    for t in tasks:
        if t["task_id"].lower().endswith("-" + digits):
            return t
    return None


def cmd_list():
    tasks = discover_tasks()
    if not tasks:
        print("未找到任何工单会话，先跑一次 dispatch_codex.py。")
        return
    print(f"共 {len(tasks)} 个工单会话（按最近执行排序）：\n")
    for t in tasks:
        sid = t["session_id"] or "(无)"
        native = "原生会话 OK" if t["rollout_path"] else "原生会话缺失"
        print(f"  {t['task_id']}  |  {sid}")
        print(f"      exit={t['exit_code'] or '?'}  用时={t['elapsed'] or '?'}  {native}")
    self_cmd = os.path.basename(sys.argv[0])
    print(f"\n查看：python {self_cmd} {tasks[0]['task_id']}")
    print(f"恢复：python {self_cmd} --resume {tasks[0]['task_id']}")


def clip(text, limit, indent="    "):
    lines = [indent + ln for ln in text.splitlines() if ln.strip()]
    if limit and len(lines) > limit:
        lines = lines[:limit] + [indent + f"...（省略 {len(lines) - limit} 行，用 --full 展开）"]
    return "\n".join(lines)


def cmd_show(task, mode, full, limit):
    print("=" * 72)
    print(f"工单：{task['task_id']}    session_id: {task['session_id'] or '(无)'}")
    print(f"模式：{task.get('mode') or 'exec (headless)'}    exit_code: {task['exit_code'] or '?'}    用时: {task['elapsed'] or '?'}")
    if task["rollout_path"]:
        print(f"原生会话：{task['rollout_path']}")
    if task["summary_path"]:
        print(f"摘要文件：{task['summary_path']}")
    print("=" * 72)

    if mode in ("all", "messages") and task["workorder_path"] and os.path.isfile(task["workorder_path"]):
        print("\n【我 → Codex：工单输入】")
        print(clip(open(task["workorder_path"], encoding="utf-8", errors="replace").read(),
                   limit if not full else 0, "  "))

    jsonl = task["jsonl_path"]
    if not jsonl or not os.path.isfile(jsonl):
        print("\n(未找到对应的 .collab/runs/*.jsonl 事件流)")
        return

    events = []
    for ln in open(jsonl, encoding="utf-8", errors="replace"):
        try:
            events.append(json.loads(ln))
        except json.JSONDecodeError:
            continue

    is_app = any(e.get("type") in ("session_meta", "response_item", "event_msg", "turn_context")
                 for e in events)
    if is_app:
        # 桌面 App / queue-live 的 rollout 事件格式
        messages = []
        for e in events:
            pl = e.get("payload") or {}
            if e.get("type") == "response_item" and pl.get("type") == "message" and pl.get("role") == "assistant":
                text = "\n".join(c.get("text", "") for c in (pl.get("content") or [])
                                 if isinstance(c, dict) and c.get("type") in ("output_text", "text")).strip()
                if text:
                    messages.append({"text": text, "phase": pl.get("phase")})
    else:
        messages = [e["item"] for e in events
                    if e.get("type") == "item.completed"
                    and (e.get("item") or {}).get("type") == "agent_message"]
    if mode in ("all", "messages"):
        print(f"\n【Codex → 我：过程与结论消息（{len(messages)} 条）】")
        for i, m in enumerate(messages, 1):
            phase = m.get("phase") or "commentary"
            tag = "最终回复" if phase in ("final", "final_answer") else f"进度 {i}"
            print(f"\n--- {tag} ---")
            print(clip(m.get("text") or "", 0, "  "))

    if mode == "all":
        print("\n【执行轨迹】")
        cmd_n = reasoning_n = change_n = 0
        for e in events:
            if is_app:
                pl = e.get("payload") or {}
                if e.get("type") != "event_msg" or pl.get("type") != "item_completed":
                    continue
                it = pl.get("item") or {}
                t = str(it.get("type", "")).lower()
                if t == "commandexecution" or t == "command_execution":
                    cmd_n += 1
                    print(f"\n  [{cmd_n}] $ {it.get('command', '')}")
                    print(f"      exit={it.get('exit_code')} status={it.get('status')}")
                    if full and it.get("aggregated_output"):
                        print(clip(it["aggregated_output"], 200, "      "))
                elif t == "reasoning" and full:
                    reasoning_n += 1
                    txt = " ".join(it.get("summary_text") or []) or str(it.get("text") or "")
                    print(f"\n  [思考 {reasoning_n}] {clip(txt, 0, '      ')}")
                elif t == "filechange" or t == "file_change":
                    change_n += 1
                    for ch in it.get("changes") or []:
                        rel = str(ch.get("path", "")).replace(ROOT + "\\", "").replace(ROOT + "/", "")
                        print(f"  [变更] {ch.get('kind', '?')}  {rel}")
                continue
            if e.get("type") != "item.completed":
                continue
            it = e.get("item") or {}
            t = it.get("type")
            if t == "command_execution":
                cmd_n += 1
                status = it.get("status") or ("ok" if it.get("exit_code") == 0 else "failed")
                print(f"\n  [{cmd_n}] $ {it.get('command', '')}")
                print(f"      exit={it.get('exit_code')} status={status}")
                if full and it.get("aggregated_output"):
                    print(clip(it["aggregated_output"], 200, "      "))
            elif t == "file_change":
                change_n += 1
                if it.get("status") != "completed":
                    continue
                for ch in it.get("changes") or []:
                    rel = str(ch.get("path", "")).replace(ROOT + "\\", "").replace(ROOT + "/", "")
                    print(f"  [变更] {ch.get('kind', '?')}  {rel}")
            elif t == "reasoning" and full:
                reasoning_n += 1
                print(f"\n  [思考 {reasoning_n}] {clip(it.get('text') or '', 0, '      ')}")
        print(f"\n轨迹统计：命令 {cmd_n} 次，文件变更 {change_n} 次"
              + (f"，推理片段 {reasoning_n} 段" if full else ""))

    print("\n恢复交互会话：")
    print(f"  python {os.path.basename(sys.argv[0])} --resume {task['task_id']}")


def cmd_resume(token, dry=False):
    task = pick_task(token) if token else None
    if token and task is None:
        task = {"session_id": token, "task_id": "UUID", "rollout_path": find_rollout(token)}
    if task is None:
        tasks = discover_tasks()
        if not tasks:
            print("没有可恢复的工单会话。", file=sys.stderr)
            sys.exit(1)
        task = tasks[0]
    sid = task["session_id"]
    if not sid:
        print("该工单没有 session_id，无法恢复。", file=sys.stderr)
        sys.exit(1)
    exe = resolve_codex()
    cmd = (exe if isinstance(exe, list) else [exe]) + ["resume", sid]
    # 非交互 exec 会话在部分版本需要显式放行才能被 resume 定位
    help_out = subprocess.run((exe if isinstance(exe, list) else [exe]) + ["resume", "--help"],
                              capture_output=True, text=True, errors="replace")
    if "--include-non-interactive" in (help_out.stdout + help_out.stderr):
        cmd.insert(-1, "--include-non-interactive")
    if dry:
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        return
    print(f"恢复会话 {task['task_id']} -> {sid}", flush=True)
    print("（退出交互界面：输入 /exit 或 Ctrl+C）\n", flush=True)
    proc = subprocess.run(cmd, cwd=ROOT)
    sys.exit(proc.returncode)


def main():
    ap = argparse.ArgumentParser(description="一键查看 / 恢复 Codex 会话")
    ap.add_argument("target", nargs="?", help="工单号（如 TASK-002）或 session UUID")
    ap.add_argument("--task", dest="task_flag", help="同 target，显式指定工单")
    ap.add_argument("--list", action="store_true", help="列出所有工单会话（默认）")
    ap.add_argument("--full", action="store_true", help="展开命令输出与推理片段")
    ap.add_argument("--only", choices=("all", "messages"), default="all",
                    help="all=对话+轨迹，messages=仅工单与 Codex 回复")
    ap.add_argument("--limit", type=int, default=60, help="工单输入最多显示行数，0 为不截断")
    ap.add_argument("--path", action="store_true", help="只打印原生 rollout 文件路径")
    ap.add_argument("--resume", nargs="?", const="", default=None,
                    help="恢复交互会话；省略参数时恢复最近一轮")
    ap.add_argument("--command", action="store_true", help="配合 --resume：只打印命令，不启动")
    args = ap.parse_args()

    if args.resume is not None:
        cmd_resume(args.resume or args.target or args.task_flag or "", args.command)
        return
    if args.list or not (args.target or args.task_flag):
        cmd_list()
        return
    task = pick_task(args.target or args.task_flag)
    if task is None:
        print(f"找不到会话：{args.target or args.task_flag}", file=sys.stderr)
        sys.exit(1)
    if args.path:
        print(task["rollout_path"] or "(未找到原生 rollout 文件)")
        return
    cmd_show(task, args.only, args.full, args.limit)


if __name__ == "__main__":
    main()
