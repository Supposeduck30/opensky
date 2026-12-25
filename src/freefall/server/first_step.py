"""The first step of a push to talk, thought of while the user still speaks
(brain/guess.py), for a session with an app.

One `FirstStep` per recording. It listens to the words so far, asks the model
which step comes first, and keeps the answer. Nothing runs before the user let
go of the talk keys and the finished request still begins with those words.

The words so far and the newest screen go to the user's own planner. In
Private mode that screen is the shared app's windows, and no other app is
named. Off in dry runs and Guide (nothing is done there), with Antigravity
(it runs its own loop), while a task or Live has the turn, and while the app
holds the screen back.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from .. import instant
from ..agents.antigravity import is_antigravity
from ..audio.so_far import WordsSoFar
from ..audio.stt import STT, voice_stays_local
from ..brain import guess
from ..brain.steps import see
from .dispatch import scripted

if TYPE_CHECKING:
    from .session import Session

MAX_APP_CHARS = 80


def wanted(s: Session) -> bool:
    cfg = s.cfg
    return (
        cfg.guess_first
        and cfg.plan_ahead
        and voice_stays_local(cfg)
        and not is_antigravity(cfg.provider)
        and s.mode in ("background", "drive")
        and (not scripted(cfg.provider) or s.scripted_ok(s.mode))
        and s.live is None
        and not s.guard_tripped()
        and s.frame_hold() is None
        and (not s.turn_busy() or s.looking_back())
    )


class FirstStep:
    def __init__(self, session: Session, stt: STT, rate: int):
        self.s = session
        self._guess = guess.Guess(self._ask)
        self._words = WordsSoFar(stt, rate, self._heard)

    def feed(self, audio: bytes | bytearray) -> None:
        if wanted(self.s):
            self._words.feed(audio)

    def _heard(self, text: str) -> None:
        if wanted(self.s):
            self._guess.hear(text)

    async def _ask(self, text: str) -> AsyncIterator[str]:
        s = self.s
        app = s.front_app()
        if instant.match(text, platform=s.platform, app=app) is not None:
            return  # it needs no model
        await s.fresh()
        b = s.brain()
        if not b.plans_ahead():
            return
        seen = await see(b)
        if seen["frame"] is None or not wanted(s):
            return
        front = " ".join((app or "").split())[:MAX_APP_CHARS]
        content = guess.message(text, seen["names"], front, spoken=True)
        ready = False
        async for piece in guess.ask(b.provider, b.instructions(False), content, [seen["frame"]]):
            if not ready:
                # This used the conversation that was open: another for the request.
                ready = True
                s.get_ready()
            yield piece

    def recorded(self) -> None:
        """The user let go of the keys. An answer may still come while the
        last words are made out."""
        self._words.cancel()

    def for_request(self, text: str) -> list[str]:
        return self._guess.for_request(text)

    def cancel(self) -> None:
        self._words.cancel()
        self._guess.cancel()


__all__ = ["FirstStep", "wanted"]
