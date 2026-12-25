"""provider "antigravity:": tasks are done by the user's own Antigravity.

Not a model Freefall asks for lines. Antigravity runs its own loop and acts
through Freefall's tool (agents/antigravity.py, brain/steps.py); this class only
holds the place of the planner in a Brain, so everything around a task (modes,
the safety gate, the panel, the Mac app) stays the same.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Any

from ..agents import antigravity
from .base import ProviderError


class AntigravityProvider:
    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, model: str, config: Any):
        self.model = "" if model == "default" else model
        self.name = f"antigravity:{self.model or 'default'}"
        self.config = config

    def agent(self, port: int, platform: str | None) -> antigravity.Agy:
        return antigravity.shared(self.config, self.name, port=port, platform=platform)

    async def stream(self, messages: Sequence[Any], **_: Any) -> AsyncIterator[str]:
        # Google's terms: its program is an agent, never a bare model for
        # another program's loop.
        raise ProviderError("Antigravity does whole tasks by itself; it cannot be used as a plain model here")
        yield ""


def create(model: str, config: Any) -> AntigravityProvider:
    return AntigravityProvider(model, config)
