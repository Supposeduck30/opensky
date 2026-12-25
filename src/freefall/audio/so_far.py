"""The words of a recording while it is still going on, for the first step
(brain/guess.py).

The speech model makes out what was said so far a few times at most: each run
keeps it busy, and the last words matter most. Only for speech-to-text on this
computer: a cloud service would be sent the same voice several times.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from .stt import STT
from .utterance import clean_transcript, heard_speech

FIRST_LISTEN_S, LISTEN_AGAIN_S = 1.3, 1.6
MAX_LISTENS = 3


class WordsSoFar:
    """feed(audio) with the whole recording so far; `tell` gets the words
    without the last one, which may be cut in half."""

    def __init__(self, stt: STT, rate: int, tell: Callable[[str], None]):
        self.stt, self.rate, self.tell = stt, rate, tell
        self._left = MAX_LISTENS
        self._at = FIRST_LISTEN_S
        self._task: asyncio.Task | None = None

    def feed(self, audio: bytes | bytearray) -> None:
        if not self._left or len(audio) < self._at * self.rate * 2 or self._task and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no event loop: the request starts when it is finished, as before
        pcm = bytes(audio)
        self._left -= 1
        self._at = len(pcm) / (self.rate * 2) + LISTEN_AGAIN_S
        if heard_speech(pcm, self.rate):
            self._task = loop.create_task(self._listen(pcm))

    async def _listen(self, pcm: bytes) -> None:
        try:
            text = clean_transcript(await self.stt.transcribe(pcm, self.rate))
        except Exception:
            self._left = 0  # the whole recording will say what is wrong
            return
        if sure := " ".join(text.split()[:-1]):
            self.tell(sure)

    def cancel(self) -> None:
        """The recording ended, or was dropped."""
        self._left = 0
        if self._task is not None:
            self._task.cancel()


__all__ = ["WordsSoFar"]
