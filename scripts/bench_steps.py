#!/usr/bin/env python3
"""How long a many-screen task takes on the Codex path, end to end, offline.

    .venv/bin/python scripts/bench_steps.py --codex /path/to/codex [--runs 5] [--ttft-ms 1200]

Everything between the request and the last click is real: the brain, its
wire protocol, the safety gate, and the Codex CLI named with --codex. Two
things are stand-ins, on this computer and with no network:

- the model: a local server that speaks the Responses API to Codex, waits
  --ttft-ms before its first token and then writes --tps tokens a second. Its
  replies are scripted, so this says nothing about how well a model plans;
- the app: a six-screen "New project" wizard that shows a screen --render-ms
  after a click and its controls --ax-ms after that.

Three ways through the same task. `ahead` is one reply that names the controls
of the later screens. `turns` is one reply per screen, as the prompt asked for
before planning ahead existed. `remembered` is the task again after it worked
once (brain/recall.py): no model call.

`squares` is a different test: a square that jumps somewhere else each time it
is pressed, pressed as often as possible for --seconds. It is the shape of the
test OpenAI published for Skydive, not the same test: there the model finds
each square by looking, here it only says to press "Square" and Freefall finds
it by name.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import statistics
import struct
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

W, H = 872, 576
HEADER = struct.Struct(">BdI")
TASK = "Make a new blank project called Demo in Documents with a readme"

TURNS = [
    ["press #1"],
    ['type #1 "Demo"', "press #2"],
    ["press #1", "press #3"],
    ['type #1 "Documents"', "press #2"],
    ["press #1", "press #2"],
    ["press #1"],
    ['done "made the project"'],
]
AHEAD = [
    [
        "press #1",
        'fill "Project name" "Demo"',
        'tap "Next"',
        'tap "Blank"',
        'tap "Next"',
        'fill "Location" "Documents"',
        'tap "Next"',
        'tap "Add a readme"',
        'tap "Next"',
        'tap "Create"',
        'await "Project ready"',
        'done "made the project"',
    ]
]

# (first word ms, tokens a second): Artificial Analysis medians on the makers'
# own APIs, read December 24, 2026. Terra's first word was measured between 1.3
# and 3.7 s on different days: `terra-slow` is the worst of them. `terra-fast`
# is 1.5 times as quick, what Codex says of its Fast mode for this model.
PROFILES = {
    "terra": (2240, 68),
    "terra-slow": (3680, 58),
    "terra-fast": (1490, 102),
    "hydrogen": (5810, 186),
    "luna": (1910, 116),
}
LONG_TASK = "Fill in the twenty pages of the form"
LONG = [[line for i in range(1, 21) for line in (f'fill "Field {i}" "value {i}"', 'tap "Next"')] + ['await "All saved"', 'done "filled it in"']]
SQUARES = "Press the square, again and again"


# ------------------------------------------------------------------- the model
class Model:
    """A Responses API server for one run: scripted replies, real delays."""

    def __init__(self, replies, ttft_ms: float, tps: float):
        self.replies, self.ttft, self.gap = replies, ttft_ms / 1000, 4 / 4 / tps
        self.calls: list[dict] = []
        self.lock = threading.Lock()
        self.turn = 0
        model = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                body = b'{"data":[],"models":[]}'
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                model.answer(self, json.loads(raw), len(raw))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, http, body, size: int) -> None:
        items = body.get("input", [])
        # The second call of a tool step: Codex hands the result back and the
        # model says it is finished. Only the newest item says which this is.
        after_tool = bool(items) and "output" in str(items[-1].get("type"))
        tools = json.dumps([body.get("tools"), [i for i in items if i.get("type") == "additional_tools"]])
        by_tool = "freefall_commands" in tools
        with self.lock:
            look = bool(items) and "before you could see what they led to" in json.dumps(items[-1])
            lines = [] if after_tool else self.replies[min(self.turn, len(self.replies) - 1)]
            if look and not after_tool:
                lines = ['done "it is all there"']  # the last look at what a plan did
            self.turn += not after_tool and not look
            effort = (body.get("reasoning") or {}).get("effort")
            self.calls.append({"bytes": size, "after_tool": after_tool, "at": time.monotonic(), "effort": effort})
            n = len(self.calls)
        http.send_response(200)
        http.send_header("content-type", "text/event-stream")
        http.send_header("connection", "close")
        http.end_headers()
        http.close_connection = True

        def event(kind, **data):
            http.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())
            http.wfile.flush()

        def write(kind, item, text):
            event("response.output_item.added", output_index=0, item=item)
            for i in range(0, len(text), 4):
                time.sleep(self.gap)
                event(kind, item_id=item["id"], output_index=0, content_index=0, delta=text[i : i + 4])

        try:
            event("response.created", response={"id": f"r{n}"})
            time.sleep(self.ttft)
            if by_tool and lines:
                # The GPT-6 models reach a tool through a program Codex runs.
                js = f"const r = await tools.freefall_commands({json.dumps({'lines': lines})});\ntext(r);"
                item = {"type": "custom_tool_call", "id": f"c{n}", "call_id": f"call{n}", "name": "exec"}
                item.update(namespace="functions", input="", status="in_progress")
                write("response.custom_tool_call_input.delta", item, js)
                item = {**item, "input": js, "status": "completed"}
            else:
                text = "\n".join(lines) + "\n" if lines else "Done."
                item = {"type": "message", "id": f"m{n}", "role": "assistant", "content": []}
                write("response.output_text.delta", item, text)
                item = {**item, "content": [{"type": "output_text", "text": text}]}
            event("response.output_item.done", output_index=0, item=item)
            zero = {"input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}
            usage = {"input_tokens": 2000, "output_tokens": 60, "total_tokens": 2060, **zero}
            event("response.completed", response={"id": f"r{n}", "usage": usage})
        except OSError:
            pass  # Freefall stopped the turn

    def close(self) -> None:
        self.server.shutdown()


# --------------------------------------------------------------------- the app
class Wizard:
    """Six screens; the last one says "Project ready"."""

    NEXT = ("AXButton", "Next", 700, 500, 120, 40)
    SCREENS = [
        [("AXButton", "New project", 60, 80, 160, 40)],
        [("AXTextField", "Project name", 60, 120, 500, 36), NEXT],
        [("AXRow", "Blank", 60, 120, 300, 32), ("AXRow", "From a template", 60, 160, 300, 32), NEXT],
        [("AXTextField", "Location", 60, 120, 500, 36), NEXT],
        [("AXCheckBox", "Add a readme", 60, 120, 260, 28), NEXT],
        [("AXButton", "Create", 700, 500, 120, 40)],
        [("AXStaticText", "Project ready", 60, 120, 260, 28)],
    ]

    def __init__(self):
        self.screen, self.values = 0, {}

    def controls(self) -> list[dict]:
        out = []
        for n, (role, name, x, y, w, h) in enumerate(self.SCREENS[self.screen], 1):
            el = dict(n=n, role=role, title=name, x=x, y=y, w=w, h=h)
            if role == "AXCheckBox":  # it says whether it is ticked, as real ones do
                el["value"] = self.values.get(name, "0")
            elif (value := self.values.get(name)) is not None:
                el["value"] = value
            out.append(el)
        return out

    def render(self) -> bytes:
        im = Image.new("RGB", (W, H), (236, 236, 236 - 12 * self.screen))
        d = ImageDraw.Draw(im)
        d.rectangle((0, 0, W, 50), fill=(40 * self.screen % 255, 80, 160))
        for _, name, x, y, w, h in self.SCREENS[self.screen]:
            d.rectangle((x, y, x + w, y + h), outline=(40, 40, 40), fill=(255, 255, 255))
            d.text((x + 8, y + 10), f"{name} {self.values.get(name, '')}", fill=(0, 0, 0))
        buf = BytesIO()
        im.save(buf, "JPEG", quality=70)
        return buf.getvalue()

    def apply(self, line: str) -> bool:
        m = re.match(r'(press|type) #(\d+)(?: "(.*)")?$', line)
        if not m:
            return False
        _, name, *_ = self.SCREENS[self.screen][int(m.group(2)) - 1]
        if m.group(1) == "type":
            self.values[name] = m.group(3)
        elif name in ("Blank", "Add a readme"):
            self.values[name] = "chosen" if name == "Blank" else "1"
        elif name in ("New project", "Next", "Create"):
            self.screen += 1
        return True

    @property
    def right(self) -> bool:
        want = {"Project name": "Demo", "Blank": "chosen", "Location": "Documents", "Add a readme": "1"}
        return self.screen == len(self.SCREENS) - 1 and self.values == want


class Squares(Wizard):
    """One square; pressing it makes it jump."""

    def __init__(self):
        super().__init__()
        self.random = random.Random(7)
        self.at, self.hits = (400, 260), 0

    def controls(self) -> list[dict]:
        return [dict(n=1, role="AXButton", title="Square", x=self.at[0], y=self.at[1], w=60, h=60)]

    def render(self) -> bytes:
        im = Image.new("RGB", (W, H), (236, 236, 236))
        x, y = self.at
        ImageDraw.Draw(im).rectangle((x, y, x + 60, y + 60), fill=(200, 60, 40))
        buf = BytesIO()
        im.save(buf, "JPEG", quality=70)
        return buf.getvalue()

    def apply(self, line: str) -> bool:
        if line != "press #1":
            return False
        self.hits += 1
        self.at = (self.random.randrange(0, W - 60), self.random.randrange(0, H - 60))
        return True


class Long(Wizard):
    """Twenty pages with one field and Next each: forty actions."""

    SCREENS = [[("AXTextField", f"Field {i}", 60, 120, 500, 36), Wizard.NEXT] for i in range(1, 21)] + [
        [("AXStaticText", "All saved", 60, 120, 260, 28)]
    ]

    @property
    def right(self) -> bool:
        return self.screen == 20 and self.values == {f"Field {i}": f"value {i}" for i in range(1, 21)}


async def one_run(hub_port: int, args) -> dict:
    from websockets.asyncio.client import connect

    squares = args.script.startswith("squares")
    task = SQUARES if squares else LONG_TASK if args.script == "long" else TASK
    app, t0, seq = (Squares if squares else Long if args.script == "long" else Wizard)(), time.monotonic(), 0
    marks: dict[str, float] = {}
    acts: list[float] = []
    final: dict = {}
    background: set[asyncio.Task] = set()
    async with connect(f"ws://127.0.0.1:{hub_port}/v1/session", max_size=8 << 20) as ws:

        async def event(kind, **data):
            msg = dict(type=kind, id=uuid.uuid4().hex, session="", ts=time.monotonic() - t0, data=data)
            await ws.send(json.dumps(msg))

        async def frame(after_ms: float = 0):
            nonlocal seq
            await asyncio.sleep(after_ms / 1000)
            seq += 1
            mine = seq
            await ws.send(HEADER.pack(1, time.monotonic() - t0, mine) + app.render())
            await event("media.frame.meta", seq=mine, width=W, height=H, display=1, scale=2.0, changed_rect=[0, 0, W, H])
            shown = app.controls()
            await asyncio.sleep(args.ax_ms / 1000)
            await event("ax.elements", table=f"e{mine}", frame_seq=mine, frame=[W, H], elements=shown)

        def later(coro):
            task = asyncio.create_task(coro)
            background.add(task)
            task.add_done_callback(lambda t: (background.discard(t), t.cancelled() or t.exception()))

        await event(
            "session.create",
            client="bench-steps",
            displays=[],
            modes=["dry-run", "background"],
            mode="background",
            input_backend="sim",
            target_app="Wizard",
        )
        try:
            async with asyncio.timeout(args.seconds + args.idle_ms / 1000 if squares else args.timeout):
                async for raw in ws:
                    msg = json.loads(raw) if isinstance(raw, str) else {"type": ""}
                    kind, data = msg["type"], msg.get("data") or {}
                    if kind == "session.created":
                        await frame()
                        await asyncio.sleep(args.idle_ms / 1000)  # the user is still thinking or talking
                        marks["asked"] = time.monotonic()
                        await event("input.text.append", text=task)
                    elif kind == "computer.commands":
                        for c in data["cmds"]:
                            await asyncio.sleep(args.exec_ms / 1000)
                            changed = app.apply(c["line"])
                            result = dict(cmd_id=c["cmd_id"], ok=True, at=time.monotonic() - t0)
                            await event("computer.command.results", results=[result])
                            acts.append(time.monotonic())
                            if changed:
                                later(frame(args.render_ms))
                    elif kind == "confirm.request":
                        await event("confirm.reply", confirm_id=data["confirm_id"], approved=True)
                    elif kind == "error":
                        final["error"] = data.get("message")
                    elif kind == "task.updated" and data.get("state") in ("done", "stopped"):
                        if data.get("title") == task:
                            marks["done"] = time.monotonic()
                            final.update(state=data["state"], note=data.get("note"))
                            break
        except TimeoutError:
            final["state"] = "timeout"
        finally:
            for task in background:
                task.cancel()
    asked = marks.get("asked", t0)
    if squares:
        hits = [a for a in acts if a <= asked + args.seconds]
        return {
            "ok": len(hits) > 0,
            "state": final.get("state"),
            "error": final.get("error"),
            "per_minute": round(len(hits) * 60 / args.seconds),
            "first_action_ms": round((hits[0] - asked) * 1000) if hits else None,
            "gap_ms": round(statistics.median(b - a for a, b in zip(hits, hits[1:])) * 1000) if len(hits) > 1 else None,
        }
    ms = lambda at: None if at is None else round((at - asked) * 1000)  # noqa: E731
    return {
        "ok": final.get("state") == "done" and app.right,
        "state": final.get("state"),
        "error": final.get("error"),
        "first_action_ms": ms(acts[0] if acts else None),
        "last_action_ms": ms(acts[-1] if acts else None),
        "done_ms": ms(marks.get("done")),
        "actions": len(acts),
        "gaps_ms": [round((b - a) * 1000) for a, b in zip(acts, acts[1:])],
    }


def forget_plans(scratch: Path) -> None:
    try:
        from freefall.brain.recall import PlanMemory
    except ImportError:
        return  # a Freefall from before plans were remembered
    PlanMemory.in_data_dir(str(scratch / "data")).forget()


async def bench(args) -> list[dict]:
    from freefall.config import load_config
    from freefall.providers import chatgpt
    from freefall.server import Hub
    from websockets.asyncio.server import serve

    for k in [k for k in os.environ if k.endswith("_API_KEY")]:
        del os.environ[k]
    scratch = Path(args.scratch).resolve()
    (scratch / "home").mkdir(parents=True, exist_ok=True)
    os.environ["CODEX_HOME"] = str(scratch / "home")
    own = {
        "turns": TURNS,
        "squares": [['tap "Square"'] * 80],
        "squares-loop": [['tap "Square" x500']],
        "long": LONG,
    }
    replies = own.get(args.script, AHEAD)
    if args.route == "antigravity":
        return await bench_antigravity(args, scratch, replies)
    model = Model(replies, args.ttft_ms, args.tps)
    # Point Codex at the stand-in model and skip the sign-in it does not need.
    launch, begin = chatgpt.launch_argv, chatgpt.CodexClient.start
    settings = 'name="mock",wire_api="responses",requires_openai_auth=false'

    def launch_mock(codex, *a, **k):
        base = f'base_url="http://127.0.0.1:{model.port}/v1"'
        return [*launch(codex, *a, **k), "-c", 'model_provider="mock"', "-c", f"model_providers.mock={{{settings},{base}}}"]

    async def start_signed_in(self):
        await begin(self)
        self.account = self.account or {"type": "chatgpt"}

    chatgpt.launch_argv, chatgpt.CodexClient.start = launch_mock, start_signed_in
    over = {"provider": f"chatgpt:{args.model}", "decider": "local", "codex_bin": args.codex, "max_turns": 60, "max_seconds": 300}
    if args.effort:
        over["codex_effort"] = args.effort
    cfg = load_config(None, {**over, "data_dir": str(scratch / "data"), "runs_dir": str(scratch / "runs")})
    out = []
    try:
        async with serve(Hub(cfg).websocket, "127.0.0.1", args.port, max_size=8 << 20, origins=[None]):
            for i in range(1, args.runs + 1):
                if args.script != "remembered":
                    forget_plans(scratch)
                elif i == 1:
                    await one_run(args.port, args)  # the first time, with the model
                model.calls.clear()
                model.turn = 0
                r = await one_run(args.port, args)
                r["model_calls"] = len(model.calls)
                r["effort"] = model.calls[0]["effort"] if model.calls else None
                r["sent_kb"] = round(sum(c["bytes"] for c in model.calls) / 1024)
                out.append(r)
                print(f"run {i}: {json.dumps(r)}", flush=True)
                await asyncio.sleep(0.3)
    finally:
        chatgpt.launch_argv, chatgpt.CodexClient.start = launch, begin
        await chatgpt.close_all()
        model.close()
    return out


async def bench_antigravity(args, scratch: Path, replies) -> list[dict]:
    """The same with Antigravity in the lead: tests/agy_stub.py stands in for
    `agy acp` and its model, and starts the real `freefall mcp`."""
    from freefall.agents import antigravity
    from freefall.config import load_config
    from freefall.server import Hub, open_control
    from websockets.asyncio.server import serve

    os.environ["HOME"] = str(scratch / "home")
    script = scratch / "agy.json"
    # Its first step has no element numbers: it is told names.
    replies = [[line.replace("press #1", 'tap "New project"') for line in r] for r in replies]
    script.write_text(json.dumps({"turns": replies * 40, "ttft_ms": args.ttft_ms, "tps": args.tps}))
    log = Path(str(script) + ".log")
    log.unlink(missing_ok=True)
    calls = lambda: log.read_text().count('"model_call"') if log.exists() else 0  # noqa: E731
    antigravity.find_agy = lambda _cfg: sys.executable
    antigravity.ACP_ARGS = [str(Path(__file__).resolve().parents[1] / "tests" / "agy_stub.py"), str(script)]
    over = {"provider": "antigravity:", "decider": "local", "max_turns": 60, "max_seconds": 300}
    cfg = load_config(None, {**over, "data_dir": str(scratch / "data"), "runs_dir": str(scratch / "runs")})
    out, hub = [], Hub(cfg)
    try:
        async with open_control(hub, args.port + 1), serve(hub.websocket, "127.0.0.1", args.port, max_size=8 << 20, origins=[None]):
            for i in range(1, args.runs + 1):
                if args.script != "remembered":
                    forget_plans(scratch)
                elif i == 1:
                    await one_run(args.port, args)
                before = calls()
                r = await one_run(args.port, args)
                r["model_calls"], r["sent_kb"] = calls() - before, 0
                out.append(r)
                print(f"run {i}: {json.dumps(r)}", flush=True)
                await asyncio.sleep(0.5)
    finally:
        await antigravity.close_all()
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--route", choices=["codex", "antigravity"], default="codex")
    ap.add_argument("--profile", choices=sorted(PROFILES), help="a model's published speed (sets --ttft-ms and --tps)")
    ap.add_argument("--codex", help="absolute path of the Codex program itself (not a script around it)")
    ap.add_argument("--script", choices=["ahead", "turns", "remembered", "long", "squares", "squares-loop"], default="ahead")
    ap.add_argument("--model", default="gpt-6.1-terra")
    ap.add_argument("--effort", help="codex_effort for this run")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--port", type=int, default=8821)
    ap.add_argument("--ttft-ms", type=float, default=1200)
    ap.add_argument("--tps", type=float, default=100)
    ap.add_argument("--render-ms", type=float, default=150)
    ap.add_argument("--ax-ms", type=float, default=60)
    ap.add_argument("--exec-ms", type=float, default=15)
    ap.add_argument("--idle-ms", type=float, default=1500, help="time between the session opening and the request")
    ap.add_argument("--seconds", type=float, default=60, help="how long squares are pressed")
    ap.add_argument("--timeout", type=float, default=90)
    ap.add_argument("--scratch", default=os.path.join(tempfile.gettempdir(), "freefall-bench-steps"))
    args = ap.parse_args()
    if args.profile:
        args.ttft_ms, args.tps = PROFILES[args.profile]
    if args.route == "codex" and not args.codex:
        ap.error("--codex is needed for the codex route")
    results = asyncio.run(bench(args))
    if args.script.startswith("squares"):
        print(f"\nsquares: {statistics.median(r['per_minute'] for r in results):.0f} a minute")
        print("Stand-in model and app: this measures the path, not a real model.")
        return 0
    mid = lambda key: statistics.median([r[key] for r in results if r[key] is not None] or [float("nan")])  # noqa: E731
    print(
        f"\n{args.script}: {sum(r['ok'] for r in results)}/{len(results)} right | "
        f"first action {mid('first_action_ms'):.0f} ms | last action {mid('last_action_ms'):.0f} ms | "
        f"done {mid('done_ms'):.0f} ms | {mid('model_calls'):.0f} model calls | {mid('sent_kb'):.0f} KB sent"
    )
    print("Stand-in model and app: this measures the path, not a real model.")
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
