#!/usr/bin/env python3
"""How long after the user finishes asking does Freefall do something?

    .venv/bin/python scripts/bench_first.py --codex /path/to/codex --tasks tasks.json [--how typed] [--stt-s 0.15]

Real: the panel's engine and hold-to-talk (src/freefall/desk), the safety gate
and the Codex CLI. Stand-ins: the model (scripts/bench_steps.py's local server,
with a published first-word time), the desktop, and the user, who types or
speaks each request at an everyday speed. A spoken one goes through a pretend
microphone in real time and a pretend speech model that takes --stt-s seconds
for a recording, does one at a time and cannot be interrupted. `tasks.json` is
a list of requests written by other people.

Counted: from letting go of the keys (or Enter) to the first click, key or app
opened. Below zero: before that. Three groups: the request names an installed
app or a site; the model's first step was there in time; neither.

The stand-in model always knows a first step (the app, when one was named by
then), which a real one will not. The
speech model hears every word right. Not counted: the panel notices the keys
up to 25 ms late (POLL_MS), and the real desktop's own time to read the
controls of a window (--read-ms adds one).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "tests"), str(Path(__file__).resolve().parent)]

from bench_steps import PROFILES, Model  # noqa: E402

TYPED_WPM, SPOKEN_WPM = 45, 150
LET_GO_S = {"typed": 0.35, "spoken": 0.1}  # from the last word to Enter, or to letting go of the keys
RATE = 16000
INSTALLED = (
    "Google Chrome|Microsoft Edge|Visual Studio Code|GIMP|LibreOffice Calc|LibreOffice Impress|LibreOffice Writer|"
    "Thunderbird|VLC media player|Steam|File Explorer|Notepad|Paint|Spotify|Slack|Microsoft Word|Microsoft Excel"
).split("|")


class Voice:
    """The user holding the talk keys, and the speech model."""

    def __init__(self, text: str, takes: float):
        self.words, self.takes, self.pace = text.split(), takes, 60 / SPOKEN_WPM
        self.lock = asyncio.Lock()

    def mic(self):
        async def chunks():
            tone, t0, sent = b"\x00\x20\x00\xe0" * (RATE // 200), time.monotonic(), 0
            while True:
                while sent < (time.monotonic() - t0) * 100:
                    sent += 1
                    yield tone if sent <= len(self.words) * self.pace * 100 else bytes(len(tone)), 0
                await asyncio.sleep(0.01)

        return chunks()

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        async def run():
            async with self.lock:
                await asyncio.sleep(self.takes)

        await asyncio.shield(asyncio.ensure_future(run()))
        said = len(pcm) / 2 / rate / self.pace + 0.01
        out = self.words[: int(said)]
        if int(said) < len(self.words) and said % 1 > 0.3:  # cut in the middle of a word
            word = self.words[int(said)]
            out = [*out, word[: max(1, int(len(word) * (said % 1)))]]
        text = " ".join(out)
        return text[:1].upper() + text[1:] + ("" if text[-1:] in ".!?" else ".") if text else ""


OPENS = re.compile(r"(?:please\s+)?(?:open|launch|start|go to|switch to)\b", re.I)


class FirstModel(Model):
    """One first step for a question about it, a plan for a request."""

    def __init__(self, *a):
        super().__init__([["wait"]], *a)

    def answer(self, http, body, size):
        text = json.dumps(body.get("input", [])[-1:])
        rest = ['fill "Name" "Demo"', 'tap "Save"', 'await "Saved"', 'done "ok"']
        if "Which first step" in text:
            from freefall.instant import named_in

            app = named_in(re.search(r'So far: \\+"(.*?)\\+"\\n', text)[1], INSTALLED)
            self.replies = [[f'open "{app}"' if app else 'tap "New"']]
        else:
            begun = "already doing the start" in text or "done the start of the request" in text
            self.replies = [rest if begun else ['tap "New"', *rest]]
        self.turn = 0
        super().answer(http, body, size)


async def bench(args) -> list[dict]:
    from freefall.config import Config
    from freefall.desk import win
    from freefall.desk.engine import Engine, Parts
    from freefall.providers import chatgpt
    from freefall.desk.talk import Talk
    from freefall.instant import lead_in
    from test_desk import GO, SCREENS, Desktop

    ttft, tps = PROFILES[args.profile]
    model = FirstModel(ttft, tps)
    launch, begin = chatgpt.launch_argv, chatgpt.CodexClient.start
    settings = 'name="mock",wire_api="responses",requires_openai_auth=false'

    def launch_mock(codex, *a, **k):
        base = f'base_url="http://127.0.0.1:{model.port}/v1"'
        return [*launch(codex, *a, **k), "-c", 'model_provider="mock"', "-c", f"model_providers.mock={{{settings},{base}}}"]

    async def start_signed_in(self):
        await begin(self)
        self.account = self.account or {"type": "chatgpt"}

    chatgpt.launch_argv, chatgpt.CodexClient.start = launch_mock, start_signed_in
    scratch = tempfile.mkdtemp(prefix="ff-first-", dir="/tmp")
    os.environ["HOME"] = os.environ["CODEX_HOME"] = scratch
    out = []
    tasks = [" ".join(t.split()) for t in json.loads(Path(args.tasks).read_text())]
    if args.openers:
        tasks = [t for t in tasks if (got := lead_in(t, platform="windows", can_open=lambda n: True, apps=INSTALLED))
                 and OPENS.match(t) and got.lines[0].startswith("open ")]
    else:
        tasks = random.Random(args.seed).sample(tasks, args.n)

    class App(Desktop):
        acted: list[float]

        def controls(self, frame):
            time.sleep(args.read_ms / 1000)
            return super().controls(frame)

        def post(self, ev):
            if ev.kind in ("mouse_up", "key_down"):
                self.acted.append(time.monotonic())
            super().post(ev)

        def open(self, name):
            self.acted.append(time.monotonic())
            self.opened.append(name)
            threading.Timer(0.3, setattr, (self, "at", 1)).start()

    for i, text in enumerate(tasks):
        desk = App(SCREENS, GO)
        desk.acted = []
        cfg = Config(
            provider=f"chatgpt:{args.model}", decider="local", stt="fake:x", stt_early="on", codex_bin=args.codex,
            codex_effort="low", data_dir=f"{scratch}/d{i}", remember_plans=False, check_done=False,
            guess_first=not args.without,
        )
        parts = Parts(capturer=desk, input_backend=desk, controls=desk.controls, focus=desk.focused, holds=desk.holds, app=lambda: "wizard")
        parts.open, parts.apps = desk.open, lambda: INSTALLED
        parts.can_open = lambda name: "://" in name or win.best_name(name, INSTALLED) is not None
        engine = Engine(cfg, parts, lambda *a, **k: None)
        engine.port = 20000 + os.getpid() % 20000 + i
        held: list[list[str]] = [[]]
        await engine.start()
        await asyncio.sleep(1.0)
        try:
            words, pace = text.split(), 60 / (SPOKEN_WPM if args.how == "spoken" else TYPED_WPM)
            if args.how == "spoken":
                voice = Voice(text, args.stt_s)
                talk = Talk(engine, cfg, mic=voice.mic, stt=voice)
                await talk.warm()
                talk.press()
                await asyncio.sleep(len(words) * pace + LET_GO_S["spoken"])
                held = [list(engine._guess.lines) if engine._guess else []]
                asked = time.monotonic()
                await talk.release()
                state = engine.history[-1][1] if engine.history else "nothing"
            else:
                for n in range(1, len(words) + 1):
                    await asyncio.sleep(pace)
                    engine.hear(" ".join(words[:n]))
                await asyncio.sleep(LET_GO_S["typed"])
                held = [list(engine._guess.lines) if engine._guess else []]
                asked = time.monotonic()
                result = await engine.ask(text)
                state = result.status
            group = "app named" if desk.opened else "step in time" if held[0] else "nothing in time"
            first = round((desk.acted[0] - asked) * 1000) if desk.acted else None
            opened = desk.opened[0] if desk.opened else None
            r = {"words": len(words), "first_ms": first, "group": group, "opened": opened, "times": len(desk.opened), "state": state}
            out.append(r)
            print(f"{i + 1}: {json.dumps(r)}", flush=True)
        finally:
            await engine.close()
    chatgpt.launch_argv, chatgpt.CodexClient.start = launch, begin
    model.close()
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--codex", required=True)
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--n", type=int, default=15)
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--how", choices=["typed", "spoken"], default="spoken")
    ap.add_argument("--stt-s", type=float, default=0.15, help="what the pretend speech model takes for a recording")
    ap.add_argument("--read-ms", type=float, default=30, help="what reading the controls on screen takes")
    ap.add_argument("--openers", action="store_true", help="only the requests that begin with opening an app or a site")
    ap.add_argument("--without", action="store_true", help="do not ask for the first step early")
    ap.add_argument("--profile", choices=sorted(PROFILES), default="terra")
    ap.add_argument("--model", default="gpt-6.1-terra")
    args = ap.parse_args()
    rows = asyncio.run(bench(args))
    speech = f", speech {args.stt_s:g} s" if args.how == "spoken" else ""
    print(f"\n{args.how}, {args.profile}{speech}: milliseconds to the first action")
    for group in ("app named", "step in time", "nothing in time", ""):
        first = [r["first_ms"] for r in rows if r["group"].startswith(group) and r["first_ms"] is not None]
        if first:
            print(f"  {group or 'all':16} {len(first):2} requests, median {statistics.median(first):6.0f}, slowest {max(first):6.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
