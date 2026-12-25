"""The first step, thought of while the user is still asking.

A cloud model needs two seconds or more for its first word. A spoken request
takes about four, a typed one more. So after a few words Freefall asks the
model which first step will be right however the sentence goes on (switching to
the app it is about, a new tab, a menu), and keeps the answer. When the user is
done, that step runs at once, while the model plans the rest.

The step is only ever one that opens, switches or selects; it goes through the
safety gate like any line; and it is dropped when the words it was based on
changed or were taken back. It waits until the user lets go of the talk keys or
presses Enter. Only opening an app or a site they named by its whole name comes
earlier, while they talk (desk/engine.py).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from ..commands import Command, parse_line, quote
from ..instant import ways_to_open
from ..providers.base import Message
from ..types import Frame
from .ahead import parse_late

MIN_WORDS = 3
MORE_WORDS = 4  # this many words more, and an empty answer is worth asking again
MAX_ASKS = 2  # model calls for one request, at most
MAX_LINES = 3
PROMPT = """The user is still {how} this request. So far: {text}
{names}
Which first step will be right however the request goes on? Write one to three command lines, only these:
open "App or link"   when the request is about an app or a site that is not in front
tap "Name"           for a tab, menu or view it surely needs, by a name on the screen now
press KEY+KEY        for a new tab, window or document, a search box or the address bar
Nothing that types, sends, saves, submits, buys, closes or deletes. If the app it needs is in front and no step is certain yet, answer with the single word: wait"""

# Keys that open or focus something and change nothing.
_KEYS = {"n", "t", "f", "l", "k", "o", "p", "tab"}
_MODS = {"ctrl", "control", "cmd", "command", "shift", "alt", "option"}
_TAKEN_BACK = re.compile(
    r"\b(?:actually|no wait|wait no|never ?mind|instead|scratch that|forget (?:it|that)|i mean|cancel|stop|rather|not that)\b",
    re.I,
)
_RISKY = re.compile(
    r"\b(?:send|submit|post|publish|share|delete|remove|erase|clear|reset|discard|buy|pay|order|purchase|checkout|"
    r"sign|log ?(?:in|out)|install|uninstall|close|quit|exit|save|confirm|accept|agree|allow|yes|ok|reply|apply|"
    r"restart|shut ?down|empty|unsubscribe|block|report|call|book|reserve|transfer)\b",
    re.I,
)


def words(text: str) -> list[str]:
    found = (w.strip(".'-") for w in re.findall(r"[\w'@.+-]+", text.casefold()))
    return [w for w in found if w]


def taken_back(text: str) -> bool:
    return bool(_TAKEN_BACK.search(text))


def still_begins(said: str, text: str) -> bool:
    """The finished request begins with these words, and takes nothing back."""
    first = words(said)
    return words(text)[: len(first)] == first and not taken_back(text)


def same_step(a: str, b: str) -> bool:
    x, y = (parse_late(line) or parse_line(line) for line in (a, b))
    if not isinstance(x, Command) or not isinstance(y, Command) or x.verb != y.verb:
        return False
    if x.verb == "open":
        return bool(ways_to_open(x.args["text"]) & ways_to_open(y.args["text"]))
    return x.args == y.args


def safe_line(line: str) -> str | None:
    """The line when it only opens, switches or selects, else None."""
    cmd = parse_late(line.strip()) or parse_line(line.strip())
    if not isinstance(cmd, Command):
        return None
    if cmd.verb == "open":
        return cmd.raw
    if cmd.verb == "tap" and "times" not in cmd.args and "maybe" not in cmd.args and "|" not in cmd.args["name"]:
        return None if _RISKY.search(cmd.args["name"]) else f"tap {quote(cmd.args['name'])}"
    if cmd.verb == "press":
        keys = [str(k).lower() for k in cmd.args["keys"]]
        if len(keys) >= 2 and keys[-1] in _KEYS and set(keys[:-1]) <= _MODS:
            return cmd.raw
    return None


class Guess:
    """At most `MAX_ASKS` questions about one request as it grows."""

    def __init__(self, ask: Callable[[str], AsyncIterator[str]], known: Callable[[], None] = lambda: None):
        self._ask = ask
        self._known = known  # called when there is an answer
        self.text = ""  # the words the kept answer is based on
        self.lines: list[str] = []
        self.asks = 0
        self._task: asyncio.Task | None = None

    def hear(self, text: str) -> bool:
        """The request so far. True when it made Freefall ask."""
        now = words(text)
        if len(now) < MIN_WORDS:
            return False
        if self.asks and now[: len(words(self.text))] == words(self.text):
            enough = self.lines or (self._task is not None and not self._task.done())
            if enough or len(now) < len(words(self.text)) + MORE_WORDS:
                return False
        if self.asks >= MAX_ASKS:
            return False
        self.cancel()
        self.text, self.lines = text, []
        self.asks += 1
        self._task = asyncio.get_running_loop().create_task(self._run(text))
        return True

    async def _run(self, text: str) -> None:
        got, reply = [], ""
        try:
            async for piece in self._ask(text):
                reply += piece
                *whole, reply = reply.split("\n")
                got += whole
                if len(got) >= MAX_LINES:
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            return  # the request itself will say what is wrong
        for line in [*got, reply][:MAX_LINES]:
            if not line.strip():
                continue
            if (safe := safe_line(line)) is None:
                break
            self.lines.append(safe)
        if self.lines:
            self._known()

    def for_request(self, text: str) -> list[str]:
        """The steps to start with, when the finished request still begins with
        the words they were based on and nothing was taken back."""
        return list(self.lines) if self.lines and still_begins(self.text, text) else []

    def cancel(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None


def message(text: str, names: str, front: str, spoken: bool) -> str:
    about = "\n".join(x for x in (f"App in front: {front}" if front else "", names) if x)
    return PROMPT.format(how="saying" if spoken else "typing", text=quote(text), names=about)


async def ask(provider: Any, system: str, content: str, frames: Sequence[Frame]) -> AsyncIterator[str]:
    messages = [Message("system", system), Message("user", content)]
    stream = provider.stream(messages, images=list(frames), max_tokens=60)
    try:
        async for piece in stream:
            yield str(piece)
    finally:
        await stream.aclose()


__all__ = ["Guess", "ask", "message", "safe_line", "same_step", "still_begins", "taken_back", "words"]
