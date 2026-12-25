"""Setup runs this when it kept an older settings file:
python setup/new_settings.py THEIR_FILE SETUP_FILE. It changes nothing. It
says which settings Setup's file has and theirs does not, and what Freefall
does without them."""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

from freefall.config import ConfigError, decode_settings, load_config

SETTING = re.compile(r'^(\w+)\s*=\s*("[^"]*"|\S+)\s*(?:#\s*(.*))?$')


def described(text: str) -> dict[str, str]:
    """Each setting in Setup's file and its comment: beside it, or the lines above it."""
    out: dict[str, str] = {}
    above: list[str] = []
    for line in text.splitlines():
        if m := SETTING.match(line):
            out[m[1]] = m[3] or " ".join(above)
            above = []
        elif line.startswith("#"):
            above.append(line.strip("# "))
        else:
            above = []
    return out


def report(theirs: Path, ours: Path) -> list[str]:
    try:
        now = load_config(theirs)
        have = tomllib.loads(decode_settings(theirs.read_bytes()))
    except (ConfigError, OSError, ValueError) as exc:
        return [f"Freefall cannot read it: {exc}", "Correct that line, or rename the file and run Setup again."]
    text = ours.read_text("utf-8")
    new, about = tomllib.loads(text), described(text)
    lines = []
    if have.get("provider", new["provider"]) != new["provider"]:
        lines.append(f"It plans with {have['provider']}. A new install uses {new['provider']}.")
    missing = [name for name in new if name not in have]
    if missing:
        lines.append("These settings are new. Add a line to your file to change one; where nothing else")
        lines.append("is said, Freefall already works that way.")
    for name in missing:
        value = getattr(now, name, new[name])
        without = "" if value == new[name] else f"    # without this line: {json.dumps(value)}"
        lines.append(f"  {name} = {json.dumps(new[name])}{without}")
        if about.get(name):
            lines.append(f"      {about[name]}")
    return lines or ["It has every setting that Setup's file has."]


if __name__ == "__main__":
    for line in report(Path(sys.argv[1]), Path(sys.argv[2])):
        # A console with an old code page must not stop Setup over one letter.
        print("     " + line.encode(sys.stdout.encoding or "ascii", "replace").decode(sys.stdout.encoding or "ascii"))
