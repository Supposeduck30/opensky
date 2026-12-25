#!/bin/sh
# Builds Freefall.app and its brain in this folder. Run it again after an update.
set -eu
cd "$(dirname "$0")"
[ -f scripts/install.sh ] || cd ../..  # started from setup/mac
if [ ! -f scripts/install.sh ]; then
  echo "Setup.command works only inside the Freefall folder, with the other files around it."
  exit 1
fi
# Homebrew's folder is not on PATH until you follow its last hint.
PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
export PATH
if [ ! -x .venv/bin/python ] && ! command -v uv >/dev/null && ! command -v python3.13 >/dev/null && ! command -v python3.12 >/dev/null; then
  echo "Python 3.13 is missing, and speech on this Mac needs it (3.12 works too)."
  echo "Get it from python.org, or run: brew install python@3.13"
  exit 1
fi
sh scripts/install.sh
.venv/bin/python -c 'import sys; sys.exit(not (3, 12) <= sys.version_info[:2] < (3, 14))' || {
  echo "Note: .venv has a Python that speech on this Mac cannot use."
  echo "Install Python 3.13, delete the folder .venv here, and run Setup again. Until then only typing works."
}
CONFIG="$HOME/.config/freefall/config.toml"
if [ -e "$CONFIG" ]; then
  echo "kept your $CONFIG"
  .venv/bin/python setup/new_settings.py "$CONFIG" setup/mac/config.toml
else
  mkdir -p "$(dirname "$CONFIG")"
  cp setup/mac/config.toml "$CONFIG"
  echo "wrote $CONFIG"
fi
.venv/bin/python -m freefall.cli speech-model install parakeet:v3 || echo "speech model not installed: voice will not work yet, typing will"
echo
command -v codex >/dev/null || echo "Codex is missing. Install it with: npm install -g @openai/codex"
echo "If you have not yet, sign in with: codex login"
echo "Then:  open \"$(pwd)/app/build/Freefall.app\""
