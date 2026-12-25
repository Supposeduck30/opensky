"""What is missing on this computer before the panel can do its work, and what
to do about it. Looks only: nothing is installed or started."""

from __future__ import annotations

from ..agents.antigravity import INSTALL_HINT, find_agy, is_antigravity
from ..audio import local_speech
from ..config import Config
from ..providers.chatgpt import find_codex


def missing(cfg: Config) -> list[dict]:
    """One item for the model's program and one for speech; `ok` says whether
    it is there."""
    items = []
    vendor = cfg.provider.partition(":")[0]
    if is_antigravity(cfg.provider):
        found = find_agy(cfg) is not None
        items.append({"name": "Antigravity", "ok": found, "text": "" if found else INSTALL_HINT})
    elif vendor in ("chatgpt", "codex"):
        found = find_codex(cfg) is not None
        text = "In a terminal: npm install -g @openai/codex. Then: codex login."
        items.append({"name": "Codex", "ok": found, "text": "" if found else text})
    if local_speech.is_local(cfg.stt):
        found = local_speech.installed(cfg.stt)
        text = f"Typing works without it. To talk: freefall speech-model install {cfg.stt}"
        items.append({"name": "Speech", "ok": found, "text": "" if found else text})
    return items
