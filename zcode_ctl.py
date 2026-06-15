#!/usr/bin/env python3
"""
zcode-ctl: Control ZCode desktop app via Chrome DevTools Protocol.

Usage:
    zcode-ctl start [--cwd DIR]
    zcode-ctl send "prompt" [--cwd DIR]
    zcode-ctl ask "prompt" [--cwd DIR] [--timeout SECS]
    zcode-ctl read [--wait] [--timeout SECS]
    zcode-ctl status
    zcode-ctl stop
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request

DEFAULT_PORT = 9225
POLL_INTERVAL = 2

# ZCode 3.0.x DOM selectors — update here if ZCode upgrades break them
SEL_INPUT = '[contenteditable="true"]'
SEL_SEND = 'button[aria-label="发送"]'
SEL_STOP = 'button[aria-label="停止"]'
SEL_MODEL = 'button[aria-label="选择模型"]'
SEL_PROJECT = 'button[aria-label="选择项目"]'
SEL_ASSISTANT = '.is-assistant'
SEL_LATEST_MSG = '.latest-message'
SEL_CODE_BLOCK = 'div[data-language]'

SKIP_DIRS = {'.git', 'node_modules', '__pycache__', '.venv', 'vendor', 'dist', 'build', '.next'}


# ── CDP primitives ───────────────────────────────────────

def discover_page_id(port):
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/json", timeout=3) as resp:
            pages = json.loads(resp.read())
    except Exception:
        return None
    for page in pages:
        if page.get("type") == "page" and "ZCode" in page.get("title", ""):
            return page["id"]
    return None


def _ws_url(port, page_id):
    return f"ws://localhost:{port}/devtools/page/{page_id}"


def _import_ws():
    try:
        import websockets
        return websockets
    except ImportError:
        print("Error: pip3 install websockets", file=sys.stderr)
        sys.exit(1)


def cdp_eval(port, page_id, expression, await_promise=False):
    async def _run():
        ws_mod = _import_ws()
        async with ws_mod.connect(_ws_url(port, page_id), max_size=2**22) as ws:
            msg_id = 1
            await ws.send(json.dumps({
                "id": msg_id, "method": "Runtime.evaluate",
                "params": {"expression": expression, "returnByValue": True,
                           "awaitPromise": await_promise}
            }))
            while True:
                resp = json.loads(await ws.recv())
                if resp.get("id") == msg_id:
                    r = resp.get("result", {}).get("result", {})
                    if r.get("subtype") == "error":
                        raise RuntimeError(r.get("description", "CDP error"))
                    return r.get("value")
    return asyncio.run(_run())


def cdp_multi(port, page_id, commands):
    """Send multiple CDP commands, matching responses by id (skips events)."""
    async def _run():
        ws_mod = _import_ws()
        results = []
        async with ws_mod.connect(_ws_url(port, page_id), max_size=2**22) as ws:
            for i, cmd in enumerate(commands):
                msg_id = i + 1
                await ws.send(json.dumps({"id": msg_id, **cmd}))
                while True:
                    resp = json.loads(await ws.recv())
                    if resp.get("id") == msg_id:
                        results.append(resp)
                        break
        return results
    return asyncio.run(_run())


def ensure_page(port):
    page_id = discover_page_id(port)
    if not page_id:
        print(f"Error: ZCode not found on port {port}. Run: zcode-ctl start", file=sys.stderr)
        sys.exit(1)
    return page_id


def _safe_eval(port, page_id, js, await_promise=False):
    """cdp_eval with reconnect on stale page_id."""
    try:
        return cdp_eval(port, page_id, js, await_promise)
    except Exception:
        new_pid = discover_page_id(port)
        if new_pid and new_pid != page_id:
            return cdp_eval(port, new_pid, js, await_promise)
        raise


# ── File snapshot ────────────────────────────────────────

def snapshot_dir(path):
    snap = {}
    if not path or not os.path.isdir(path):
        return snap
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith('.')]
        for f in files:
            if f.startswith('.'):
                continue
            fp = os.path.join(root, f)
            try:
                snap[fp] = os.path.getmtime(fp)
            except OSError:
                pass
    return snap


def diff_snapshots(before, after):
    added = [f for f in after if f not in before]
    modified = [f for f in after if f in before and after[f] > before[f]]
    return added, modified


# ── Commands ─────────────────────────────────────────────

def cmd_start(args):
    page_id = discover_page_id(args.port)
    if not page_id:
        subprocess.Popen(
            ["open", "-a", "ZCode", "--args", f"--remote-debugging-port={args.port}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"Launching ZCode with CDP on port {args.port}...", file=sys.stderr)
        for _ in range(20):
            time.sleep(1)
            page_id = discover_page_id(args.port)
            if page_id:
                break
        if not page_id:
            print("Error: ZCode did not start within 20s", file=sys.stderr)
            sys.exit(1)

    if args.cwd:
        os.makedirs(os.path.abspath(args.cwd), exist_ok=True)
    print(f"ZCode ready (page {page_id})", file=sys.stderr)


def cmd_send(args):
    page_id = ensure_page(args.port)

    prompt = args.prompt
    if args.cwd:
        cwd = os.path.abspath(args.cwd)
        os.makedirs(cwd, exist_ok=True)
        prompt = f"请在目录 {cwd} 下工作（先 cd 到该目录）。\n\n{prompt}"

    commands = [
        {"method": "Runtime.evaluate", "params": {
            "expression": f"""
                const input = document.querySelector('{SEL_INPUT}');
                if (!input) throw new Error('chat input not found');
                input.click(); input.focus();
                document.execCommand('selectAll', false, null);
                document.execCommand('delete', false, null); 'ready'
            """, "returnByValue": True}},
        {"method": "Runtime.evaluate", "params": {
            "expression": f"document.querySelector('{SEL_INPUT}').focus(); 'ok'",
            "returnByValue": True}},
        {"method": "Input.insertText", "params": {"text": prompt}},
        {"method": "Runtime.evaluate", "params": {
            "expression": "new Promise(r => setTimeout(r, 300)).then(() => 'ok')",
            "returnByValue": True, "awaitPromise": True}},
        {"method": "Runtime.evaluate", "params": {
            "expression": f"""
                (() => {{
                    const btn = document.querySelector('{SEL_SEND}');
                    if (btn && !btn.disabled) {{ btn.click(); return 'sent'; }}
                    const inp = document.querySelector('{SEL_INPUT}');
                    if (inp) {{ inp.dispatchEvent(new KeyboardEvent('keydown',
                        {{key:'Enter',code:'Enter',bubbles:true}})); return 'sent-via-enter'; }}
                    return 'send failed';
                }})()
            """, "returnByValue": True}}
    ]

    results = cdp_multi(args.port, page_id, commands)
    status = results[-1].get("result", {}).get("result", {}).get("value", "unknown")
    if "sent" not in status:
        print(f"Send failed: {status}", file=sys.stderr)
        sys.exit(1)


def cmd_ask(args):
    page_id = ensure_page(args.port)
    cwd = os.path.abspath(args.cwd) if args.cwd else None

    if cwd:
        os.makedirs(cwd, exist_ok=True)

    snap_before = snapshot_dir(cwd) if cwd else {}

    msg_count_before = _count_assistant_msgs(args.port, page_id)

    args_send = argparse.Namespace(port=args.port, prompt=args.prompt, cwd=args.cwd)
    cmd_send(args_send)

    page_id = ensure_page(args.port)
    _wait_for_new_response(args.port, page_id, msg_count_before, timeout=15)
    _wait_for_completion(args.port, page_id, args.timeout)

    # tier 1: text explanation from DOM
    text = _read_text_only(args.port, page_id)
    if text:
        print(text)

    # tier 2: file changes from disk
    has_file_changes = False
    if cwd:
        snap_after = snapshot_dir(cwd)
        added, modified = diff_snapshots(snap_before, snap_after)
        if added or modified:
            has_file_changes = True
            print("\n--- File changes ---")
            for f in added:
                print(f"  + {os.path.relpath(f, cwd)}")
            for f in modified:
                print(f"  M {os.path.relpath(f, cwd)}")

    # tier 3: fallback to Shadow DOM code extraction
    if not has_file_changes:
        code_blocks = _read_code_blocks(args.port, page_id)
        if code_blocks:
            print("\n" + code_blocks)


def cmd_read(args):
    page_id = ensure_page(args.port)
    if args.wait:
        _wait_for_completion(args.port, page_id, args.timeout)
    text = _read_text_only(args.port, page_id)
    code = _read_code_blocks(args.port, page_id)
    if text:
        print(text)
    if code:
        print("\n" + code)
    if not text and not code:
        print("(no response found)", file=sys.stderr)


def cmd_status(args):
    page_id = discover_page_id(args.port)
    if not page_id:
        print(json.dumps({"running": False, "port": args.port}))
        return
    js = f"""
        (() => {{
            const m = document.querySelector('{SEL_MODEL}');
            const s = document.querySelector('{SEL_STOP}');
            const p = document.querySelector('{SEL_PROJECT}');
            const i = document.querySelector('{SEL_INPUT}');
            return {{
                model: m ? m.textContent.trim() : 'unknown',
                generating: !!s,
                workspace: p ? p.textContent.trim() : 'unknown',
                inputReady: !!i
            }};
        }})()
    """
    info = cdp_eval(args.port, page_id, js)
    info.update({"running": True, "port": args.port, "pageId": page_id})
    print(json.dumps(info, ensure_ascii=False))


def cmd_stop(args):
    subprocess.run(["pkill", "-x", "ZCode"], capture_output=True)
    print("ZCode stopped.", file=sys.stderr)


# ── Helpers ──────────────────────────────────────────────

def _count_assistant_msgs(port, page_id):
    return _safe_eval(port, page_id,
                      f"document.querySelectorAll('{SEL_ASSISTANT}').length")


def _wait_for_new_response(port, page_id, count_before, timeout=15):
    """Wait until a new assistant message appears (guards against reading stale response)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        current = _count_assistant_msgs(port, page_id)
        if current is not None and current > count_before:
            return
        time.sleep(0.5)


def _read_text_only(port, page_id):
    js = f"""
        (() => {{
            const msgs = document.querySelectorAll('{SEL_ASSISTANT}');
            if (!msgs.length) return null;
            const last = msgs[msgs.length - 1];
            const wrapper = last.querySelector('{SEL_LATEST_MSG} > div.flex.flex-col .space-y-4')
                         || last.querySelector('{SEL_LATEST_MSG} > div.flex.flex-col')
                         || last.querySelector('{SEL_LATEST_MSG}');
            if (!wrapper) return null;
            const parts = [];
            for (const child of wrapper.children) {{
                if (child.querySelector('{SEL_CODE_BLOCK}') || child.matches?.('{SEL_CODE_BLOCK}'))
                    continue;
                const cls = typeof child.className === 'string' ? child.className : '';
                if (/shrink-0.*opacity-0/.test(cls)) continue;
                const t = child.textContent.trim();
                if (t) parts.push(t);
            }}
            return parts.join('\\n\\n') || null;
        }})()
    """
    return _safe_eval(port, page_id, js)


def _read_code_blocks(port, page_id):
    js = f"""
        (async () => {{
            const msgs = document.querySelectorAll('{SEL_ASSISTANT}');
            if (!msgs.length) return null;
            const last = msgs[msgs.length - 1];
            const codeDivs = last.querySelectorAll('{SEL_CODE_BLOCK}');
            if (!codeDivs.length) return null;

            codeDivs.forEach(el => {{ el.style.contentVisibility = 'visible'; }});
            await new Promise(r => setTimeout(r, 300));

            const seen = new Set();
            const blocks = [];
            codeDivs.forEach(el => {{
                const lang = el.getAttribute('data-language') || '';
                const dc = el.querySelector('diffs-container');
                if (!dc || !dc.shadowRoot) return;
                const sr = dc.shadowRoot;
                const lines = sr.querySelectorAll('[data-line], tr');
                let code = '';
                if (lines.length) {{
                    const parts = [];
                    lines.forEach(l => {{
                        const cell = l.querySelector('td:last-child') || l;
                        parts.push(cell.textContent);
                    }});
                    code = parts.join('\\n');
                }} else {{
                    let raw = '';
                    sr.querySelectorAll('*').forEach(n => {{
                        if (n.tagName === 'STYLE') return;
                        if (!n.children.length && n.textContent.trim()
                            && !/^\\d+$/.test(n.textContent.trim()))
                            raw += n.textContent;
                    }});
                    const cut = raw.indexOf('@layer');
                    code = (cut > 0 ? raw.slice(0, cut) : raw).trim();
                }}
                if (code && !seen.has(code)) {{
                    seen.add(code);
                    blocks.push('```' + lang + '\\n' + code + '\\n```');
                }}
            }});
            return blocks.length ? blocks.join('\\n\\n') : null;
        }})()
    """
    return _safe_eval(port, page_id, js, await_promise=True)


def _is_generating(port, page_id):
    return _safe_eval(port, page_id,
                      f'!!document.querySelector(\'{SEL_STOP}\')')


def _wait_for_completion(port, page_id, timeout):
    deadline = time.time() + timeout
    dots = 0
    while time.time() < deadline:
        if not _is_generating(port, page_id):
            if dots:
                print(file=sys.stderr)
            return
        dots += 1
        print(".", end="", flush=True, file=sys.stderr)
        time.sleep(POLL_INTERVAL)
    if dots:
        print(file=sys.stderr)
    print(f"Warning: timed out after {timeout}s", file=sys.stderr)


# ── CLI ──────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        prog="zcode-ctl",
        description="Control ZCode desktop via Chrome DevTools Protocol")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    sub = parser.add_subparsers(dest="command")

    p_start = sub.add_parser("start")
    p_start.add_argument("--cwd", help="Working directory for ZCode")

    p_send = sub.add_parser("send")
    p_send.add_argument("prompt")
    p_send.add_argument("--cwd", help="Working directory for ZCode")

    p_ask = sub.add_parser("ask")
    p_ask.add_argument("prompt")
    p_ask.add_argument("--cwd", help="Working directory for ZCode")
    p_ask.add_argument("--timeout", type=int, default=180)

    p_read = sub.add_parser("read")
    p_read.add_argument("--wait", action="store_true")
    p_read.add_argument("--timeout", type=int, default=120)

    sub.add_parser("status")
    sub.add_parser("stop")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    {"start": cmd_start, "stop": cmd_stop, "status": cmd_status,
     "send": cmd_send, "read": cmd_read, "ask": cmd_ask}[args.command](args)


if __name__ == "__main__":
    main()
