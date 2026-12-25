#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""豆包协作桥：把豆包客户端（CDP 9333）或 Ark API 封装成可编程问答接口。

用法：
  python scripts/doubao_bridge.py --ensure-cdp      # 重启客户端并开启 CDP
  python scripts/doubao_bridge.py --inspect         # 探测豆包聊天页 DOM（校准选择器）
  python scripts/doubao_bridge.py --health          # 检查通道可用性
  python scripts/doubao_bridge.py --ask-file F --out O
  python scripts/doubao_bridge.py --serve --port 15733   # HTTP: POST /ask, GET /health
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 9333
CHAT_HOST = "doubao.com"
CLIENT_CANDIDATES = [
    os.path.join(os.path.expanduser("~"), r"AppData\Local\Doubao\Application\app\Doubao.exe"),
    os.path.join(os.path.expanduser("~"), r"AppData\Local\Doubao\Application\Doubao.exe"),
    r"D:\SunApp\Program\Doubao\Doubao.exe",
    r"C:\Program Files\Doubao\Doubao.exe",
]
LAUNCH_FLAGS = [
    f"--remote-debugging-port={PORT}",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--disable-background-timer-throttling",
    "--disable-features=CalculateNativeWinOcclusion,IntensiveWakeUpThrottling",
]


def port_alive(port=PORT):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def find_client():
    return next((p for p in CLIENT_CANDIDATES if os.path.isfile(p)), "")


def ensure_cdp():
    if port_alive():
        print("CDP: already alive")
        return True
    exe = find_client()
    if not exe:
        print("CDP: client exe not found", file=sys.stderr)
        return False
    print("CDP: restarting Doubao client with debugging port...")
    subprocess.run(["taskkill", "/F", "/IM", "Doubao.exe", "/T"], capture_output=True)
    time.sleep(3)
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([exe] + LAUNCH_FLAGS, cwd=os.path.dirname(exe),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)
    for _ in range(60):
        if port_alive():
            print(f"CDP: ready on 127.0.0.1:{PORT}")
            return True
        time.sleep(1)
    print("CDP: failed to start within 60s", file=sys.stderr)
    return False


def connect_pages():
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
    pages = [p for ctx in browser.contexts for p in ctx.pages]
    return pw, browser, pages


def pick_chat_page(pages):
    for p in pages:
        u = p.url or ""
        if ("doubao-chat" in u or (CHAT_HOST in u and "agent-explore" not in u)):
            return p
    return None


def inspect(wait=30):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        deadline = time.time() + wait
        page = None
        while time.time() < deadline:
            pages = [p for ctx in browser.contexts for p in ctx.pages]
            page = pick_chat_page(pages)
            if page is not None:
                break
            time.sleep(2)
        pages = [p for ctx in browser.contexts for p in ctx.pages]
        print(f"PAGES: {len(pages)}")
        for p in pages:
            print(f"  - {p.url} | {p.title()}")
        if page is None:
            print("CHAT_PAGE: none")
            return
        info = page.evaluate(r"""() => {
          const vis = el => {
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
          };
          const inputs = [...document.querySelectorAll('textarea, [contenteditable="true"], input[type="text"]')]
            .filter(vis).slice(0, 8).map(el => ({
              tag: el.tagName, id: el.id, cls: String(el.className).slice(0, 120),
              ph: el.getAttribute('placeholder') || '', testid: el.getAttribute('data-testid') || ''
            }));
          const buttons = [...document.querySelectorAll('button, [role="button"]')]
            .filter(vis).map(el => (el.innerText || el.getAttribute('aria-label') || '').trim())
            .filter(Boolean).slice(0, 50);
          const bubbles = [...document.querySelectorAll('[class*="message"], [class*="bubble"], [data-testid*="message"]')]
            .filter(vis).slice(-6).map(el => ({
              tag: el.tagName, cls: String(el.className).slice(0, 140),
              testid: el.getAttribute('data-testid') || '', text: (el.innerText || '').slice(0, 160)
            }));
          return { url: location.href, inputs, buttons, bubbles, textHead: document.body.innerText.slice(0, 600) };
        }""")
        print(json.dumps(info, ensure_ascii=False, indent=2))


def health():
    ok = port_alive()
    print(f"CDP: {'OK' if ok else 'DOWN'} (127.0.0.1:{PORT})")
    if not ok:
        return 1
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        pages = [p for ctx in browser.contexts for p in ctx.pages]
        chat = pick_chat_page(pages)
        print(f"CHAT_PAGE: {chat.url if chat else 'NONE'}")
        return 0 if chat else 1


def probe(prompt="请只回复：OK", wait=30):
    """发送测试 prompt 并 dump 回复区 DOM，用于校准提取规则。"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        pages = [p for ctx in browser.contexts for p in ctx.pages]
        page = pick_chat_page(pages)
        if page is None:
            raise RuntimeError("聊天页未找到")
        page.bring_to_front()
        editor = page.locator('.tiptap.ProseMirror, textarea:visible, [contenteditable="true"]:visible').first
        editor.click()
        page.keyboard.insert_text(prompt)
        page.keyboard.press("Enter")
        time.sleep(wait)
        info = page.evaluate(r"""() => {
          const els = [...document.querySelectorAll('[class*="message"], [class*="markdown"], [class*="assistant"], [class*="bubble"], [data-testid]')]
            .filter(el => el.getBoundingClientRect().height > 0 && (el.innerText || '').trim().length > 0);
          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          const hits = [];
          let n;
          while ((n = walker.nextNode())) {
            if ((n.textContent || '').trim() === 'OK') {
              const chain = [];
              let e = n.parentElement;
              for (let i = 0; i < 7 && e; i++, e = e.parentElement) {
                chain.push({ tag: e.tagName, cls: String(e.className).slice(0, 160), testid: e.getAttribute('data-testid') || '' });
              }
              hits.push(chain);
            }
          }
          return {
            okAncestors: hits.slice(-2),
            nodes: els.slice(-15).map(el => ({
              tag: el.tagName, cls: String(el.className).slice(0, 160),
              testid: el.getAttribute('data-testid') || '', text: (el.innerText || '').slice(0, 300)
            })),
            tail: document.body.innerText.slice(-600)
          };
        }""")
        print(json.dumps(info, ensure_ascii=False, indent=2))


def ask_cdp(prompt, timeout=180):
    """向豆包聊天页发送 prompt 并提取回复；返回 assistant 文本。"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        pages = [p for ctx in browser.contexts for p in ctx.pages]
        page = pick_chat_page(pages)
        if page is None:
            raise RuntimeError("豆包聊天页未找到，请先打开豆包对话窗口")
        page.bring_to_front()

        before = page.evaluate("() => document.querySelectorAll('[data-testid=\"message_text_content\"]').length")
        editor = page.locator('[data-testid="chat_input"] [contenteditable="true"], .tiptap.ProseMirror, textarea:visible, [contenteditable="true"]:visible').first
        editor.wait_for(timeout=15000)
        needle = "".join(prompt.strip().split())[:12]
        sent = False
        for attempt in range(3):
            editor.click()
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
            page.keyboard.insert_text(prompt)
            time.sleep(0.5)
            typed = "".join((editor.inner_text() or "").split())
            if needle not in typed:
                continue
            page.keyboard.press("Enter")
            time.sleep(0.8)
            if not (editor.inner_text() or "").strip():
                sent = True
                break
            page.keyboard.press("Enter")
            time.sleep(0.8)
            if not (editor.inner_text() or "").strip():
                sent = True
                break
        if not sent:
            raise RuntimeError("豆包输入框未能成功提交 prompt")

        t0 = time.time()
        stable = 0
        last_text = ""
        while time.time() - t0 < timeout:
            time.sleep(2)
            state = page.evaluate(r"""() => {
              const nodes = [...document.querySelectorAll('[data-testid="message_text_content"]')];
              const last = nodes.length ? nodes[nodes.length - 1].innerText.trim() : '';
              const generating = /停止生成|正在生成|正在回复/.test(document.body.innerText)
                || [...document.querySelectorAll('[aria-label*="停止"], [data-testid*="stop"]')]
                    .some(e => e.getBoundingClientRect().height > 0);
              return { count: nodes.length, last, generating };
            }""")
            if state["count"] > before and state["last"] and not state["generating"] and state["last"] == last_text:
                stable += 1
                if stable >= 2:
                    break
            else:
                stable = 0
            last_text = state["last"]
        else:
            # 长 prompt 可能超出等待阈值；若已有稳定文本则视为完成，避免整条链路中断
            if last_text and state["count"] > before:
                print(f"WARN: 豆包回复等待超过 {timeout}s，返回已稳定文本", file=sys.stderr)
            else:
                raise TimeoutError(f"豆包回复超时（{timeout}s）")
        if not last_text:
            raise RuntimeError("豆包回复为空")
        return last_text


def ask_ark(prompt, timeout=180):
    key = os.environ.get("ARK_API_KEY")
    model = os.environ.get("ARK_MODEL_ID", "doubao-seed-1-6-250615")
    base = os.environ.get("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
    if not key:
        raise RuntimeError("ARK_API_KEY 未设置")
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode())
    return data["choices"][0]["message"]["content"]


def ask(prompt, backend="cdp", timeout=180):
    return ask_cdp(prompt, timeout) if backend == "cdp" else ask_ark(prompt, timeout)


def serve(port, backend):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/health":
                ok = port_alive() if backend == "cdp" else bool(os.environ.get("ARK_API_KEY"))
                self.send_response(200 if ok else 503)
                self.end_headers()
                self.wfile.write(json.dumps({"backend": backend, "ok": ok}).encode())
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != "/ask":
                self.send_error(404)
                return
            n = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(n).decode())
            prompt = data.get("prompt", "")
            if not prompt:
                self.send_error(400, "prompt required")
                return
            try:
                answer = ask(prompt, backend, data.get("timeout", 180))
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(json.dumps({"answer": answer}, ensure_ascii=False).encode())
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}, ensure_ascii=False).encode())

        def log_message(self, fmt, *args):
            pass

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ensure-cdp", action="store_true")
    ap.add_argument("--inspect", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--health", action="store_true")
    ap.add_argument("--ask-file")
    ap.add_argument("--out")
    ap.add_argument("--backend", choices=["cdp", "ark"], default="cdp")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int, default=15733)
    ap.add_argument("--timeout", type=int, default=180)
    a = ap.parse_args()

    if a.ensure_cdp:
        sys.exit(0 if ensure_cdp() else 1)
    if a.inspect:
        inspect()
    elif a.probe:
        probe(a.ask_file or "请只回复：OK", a.timeout if a.timeout != 180 else 30)
    elif a.health:
        sys.exit(health() if a.backend == "cdp" else (0 if os.environ.get("ARK_API_KEY") else 1))
    elif a.serve:
        serve(a.port, a.backend)
    elif a.ask_file:
        with open(a.ask_file, encoding="utf-8") as f:
            prompt = f.read().strip()
        answer = ask(prompt, a.backend, a.timeout)
        if a.out:
            os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
            with open(a.out, "w", encoding="utf-8") as f:
                f.write(answer + "\n")
            print(f"WROTE: {a.out}")
        else:
            print(answer)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
