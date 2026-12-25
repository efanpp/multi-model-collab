#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""五段式工单 → Codex 派发器：全目录快照 → codex exec / queue → JSONL → 摘要。

从目标项目根目录运行（或设置 COLLAB_PROJECT_ROOT）。

用法：
  python <skill>/scripts/dispatch_codex.py .collab/tasks/TASK-001.md
  python <skill>/scripts/dispatch_codex.py --queue <APP_THREAD_ID> .collab/tasks/TASK-003.md
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.abspath(os.environ.get("COLLAB_PROJECT_ROOT") or os.getcwd())
RUNS = os.path.join(ROOT, ".collab", "runs")
IGNORE_DIRS = {".collab", ".workbuddy", ".git", "node_modules"}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot():
    out = {}
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]
        for name in filenames:
            p = os.path.join(dirpath, name)
            rel = os.path.relpath(p, ROOT).replace("\\", "/")
            out[rel] = sha256(p)
    return out


def parse_allowed(workorder):
    allowed = []
    in_section = False
    for line in workorder.splitlines():
        s = line.strip()
        if s.startswith("## "):
            in_section = s.startswith("## 允许文件")
            continue
        if in_section and s.startswith("- "):
            body = s[2:].strip()
            if body.startswith("`"):
                item = body.split("`", 2)[1] if len(body.split("`")) > 1 else ""
            else:
                item = body.split()[0] if body else ""
            if item:
                allowed.append(item)
    if not allowed:
        raise ValueError("工单缺少「## 允许文件」白名单")
    return allowed


def resolve_codex():
    exe = os.path.join(os.path.expanduser("~"),
                       r"AppData\Roaming\npm\node_modules\@openai\codex\node_modules"
                       r"\@openai\codex-win32-x64\vendor\x86_64-pc-windows-msvc\bin\codex.exe")
    if os.path.isfile(exe):
        return exe
    found = shutil.which("codex.exe") or shutil.which("codex")
    if found and found.lower().endswith(".cmd"):
        return ["cmd", "/c", found]
    return found or "codex"


def parse_jsonl(path, fallback_session=""):
    texts = []
    session = fallback_session
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            session = obj.get("session_id") or obj.get("thread_id") or session
            t = obj.get("type")
            if t == "agent_message":
                msg = obj.get("message") or {}
                content = msg.get("content", [])
                for c in content:
                    if isinstance(c, dict) and c.get("type") == "text":
                        texts.append(c.get("text", ""))
            elif t == "item.completed":
                item = obj.get("item") or {}
                if item.get("type") == "agent_message" and item.get("text"):
                    texts.append(item["text"])
            elif t == "turn.completed":
                break
    return session, "\n".join(texts).strip()


def find_rollout(thread_id):
    """定位桌面 App 会话的原生 rollout 文件。"""
    base = os.path.join(os.path.expanduser("~"), ".codex", "sessions")
    hits = []
    for dirpath, _, filenames in os.walk(base):
        for name in filenames:
            if thread_id in name and name.endswith(".jsonl"):
                hits.append(os.path.join(dirpath, name))
    if not hits:
        raise FileNotFoundError(f"找不到会话 {thread_id} 的 rollout 文件，请先在 Codex 桌面 App 中发一条消息")
    return max(hits, key=os.path.getmtime)


def read_new_events(path, offset):
    """按完整行增量读取 rollout，返回 (新偏移, 事件列表)。"""
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n")
    if end < 0:
        return offset, []
    chunk = data[:end + 1].decode("utf-8", errors="replace")
    events = []
    for line in chunk.splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return offset + end + 1, events


def extract_queue_result(events):
    """从增量事件中取最终回复、过程消息与 session_id。"""
    session, final, progress = "", "", []
    for obj in events:
        t = obj.get("type")
        pl = obj.get("payload") or {}
        if t == "session_meta":
            session = pl.get("session_id") or session
        if t == "event_msg" and pl.get("type") == "task_complete":
            final = pl.get("last_agent_message") or final
        elif t == "event_msg" and pl.get("type") == "item_completed":
            it = pl.get("item") or {}
            if it.get("type") == "AgentMessage":
                parts = [c.get("text", "") for c in (it.get("content") or [])
                         if isinstance(c, dict) and c.get("type") == "Text"]
                text = "\n".join(parts).strip()
                if text:
                    progress.append(text)
    return session, final or "\n".join(progress), progress


def dispatch_queue(thread_id, workorder, jsonl, timeout):
    """通过 codex queue 把工单推入 Codex 桌面 App 会话，并等待其完成。"""
    if len(workorder) > 7000:
        raise ValueError("queue 模式单条消息受 Windows 命令行长度限制（工单请控制在 7000 字符内）")
    rollout = find_rollout(thread_id)
    offset = os.path.getsize(rollout)
    exe = resolve_codex()
    cmd = (exe if isinstance(exe, list) else [exe]) + [
        "queue", "--thread", thread_id, "--message", workorder
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"codex queue 失败: {proc.stderr.strip() or proc.stdout.strip()}")
    print(f"QUEUED: {proc.stdout.strip()}")

    marker = next((ln.strip() for ln in workorder.splitlines() if ln.strip()), "")
    t0 = time.time()
    all_events = []
    seen_user = False
    while time.time() - t0 < timeout:
        time.sleep(2)
        offset, events = read_new_events(rollout, offset)
        all_events.extend(events)
        if marker and not seen_user:
            seen_user = any(marker in json.dumps(o, ensure_ascii=False) for o in events)
        if seen_user and any(o.get("type") == "event_msg"
                             and (o.get("payload") or {}).get("type") == "task_complete"
                             for o in events):
            break
    else:
        raise TimeoutError(f"等待 Codex 桌面 App 完成任务超时（{timeout}s）")

    with open(jsonl, "w", encoding="utf-8") as f:
        for obj in all_events:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    session, answer, _ = extract_queue_result(all_events)
    return session or thread_id, answer, time.time() - t0, 0


def main():
    ap = argparse.ArgumentParser(description="五段式工单 → Codex 派发器")
    ap.add_argument("workorder", help="工单路径")
    ap.add_argument("--queue", metavar="THREAD_ID",
                    help="实时队列模式：推送到 Codex 桌面 App 的指定会话，界面实时显示")
    ap.add_argument("--timeout", type=int, default=600, help="queue 模式等待超时秒数")
    args = ap.parse_args()
    task_path = os.path.abspath(args.workorder)
    with open(task_path, encoding="utf-8") as f:
        workorder = f.read()
    allowed = parse_allowed(workorder)
    task_id = os.path.splitext(os.path.basename(task_path))[0]
    os.makedirs(RUNS, exist_ok=True)

    before = snapshot()
    before_path = os.path.join(RUNS, task_id + ".before.json")
    with open(before_path, "w", encoding="utf-8") as f:
        json.dump(before, f, ensure_ascii=False, indent=2)
    print(f"ALLOWED: {', '.join(allowed)}")

    jsonl = os.path.join(RUNS, task_id + ".jsonl")
    errlog = os.path.join(RUNS, task_id + ".stderr.log")
    if args.queue:
        session, answer, elapsed, retcode = dispatch_queue(args.queue, workorder, jsonl, args.timeout)
        mode = f"queue-live (thread `{args.queue}`)"
    else:
        exe = resolve_codex()
        cmd = (exe if isinstance(exe, list) else [exe]) + [
            "exec", "--skip-git-repo-check", "-C", ROOT, "-s", "workspace-write", "--json", "-"
        ]
        t0 = time.time()
        with open(jsonl, "w", encoding="utf-8") as fout, open(errlog, "w", encoding="utf-8") as ferr:
            proc = subprocess.run(cmd, input=workorder, text=True, encoding="utf-8",
                                  stdout=fout, stderr=ferr)
        elapsed = time.time() - t0
        session, answer = parse_jsonl(jsonl)
        retcode = proc.returncode
        mode = "exec (headless)"

    after = snapshot()
    after_path = os.path.join(RUNS, task_id + ".after.json")
    with open(after_path, "w", encoding="utf-8") as f:
        json.dump(after, f, ensure_ascii=False, indent=2)
    summary = os.path.join(RUNS, task_id + ".summary.md")
    with open(summary, "w", encoding="utf-8") as f:
        f.write(f"# {task_id} 执行摘要\n\n")
        f.write(f"- mode: {mode}\n- session_id: `{session}`\n- exit_code: {retcode}\n- elapsed: {elapsed:.1f}s\n")
        f.write(f"- allowed: {', '.join(allowed)}\n\n## Codex 回复\n\n{answer}\n")
    print(f"EXIT: {retcode} | ELAPSED: {elapsed:.1f}s")
    print(f"SESSION: {session}")
    print(f"SUMMARY: {summary}")
    sys.exit(retcode)


if __name__ == "__main__":
    main()
