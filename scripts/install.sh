#!/usr/bin/env sh
# MultiAI Account Manager installer for Linux and macOS.
#
# One line, from anywhere:
#   curl -fsSL https://raw.githubusercontent.com/chsrajavarma8/multiai/main/scripts/install.sh | sh
#
# From a downloaded copy of the repository:
#   ./scripts/install.sh
#
# Optional:  MULTIAI_SOURCE="<pip requirement or path>"  to install something else.
set -eu

REPO="chsrajavarma8/multiai"

# What to install: this checkout if run from one, otherwise the latest code on GitHub
# (a zip download, so git is not required).
TARGET="https://github.com/$REPO/archive/refs/heads/main.zip"
case "$0" in
  */install.sh)
    SRC="$(cd "$(dirname "$0")/.." 2>/dev/null && pwd || true)"
    [ -n "$SRC" ] && [ -f "$SRC/pyproject.toml" ] && TARGET="$SRC"
    ;;
esac
[ -n "${MULTIAI_SOURCE:-}" ] && TARGET="$MULTIAI_SOURCE"

PY=""
for cand in python3.14 python3.13 python3.12 python3 python; do
  if command -v "$cand" >/dev/null 2>&1 &&
     "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
    PY="$(command -v "$cand")"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.12 or newer is required." >&2
  echo "  macOS:          brew install python@3.13" >&2
  echo "  Ubuntu/Debian:  sudo apt install python3.12 python3.12-venv" >&2
  echo "Then run this installer again." >&2
  exit 1
fi

echo "Installing MultiAI Account Manager from: $TARGET"
if command -v pipx >/dev/null 2>&1; then
  pipx install --force "$TARGET"
else
  VENV="${MULTIAI_VENV:-$HOME/.local/share/multiai-manager/venv}"
  BIN="$HOME/.local/bin"
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV" || {
    echo "Creating a virtual environment failed. On Debian/Ubuntu: sudo apt install python3-venv" >&2
    exit 1
  }
  "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip
  "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade "$TARGET"
  mkdir -p "$BIN"
  ln -sf "$VENV/bin/multiai" "$BIN/multiai"
  case ":$PATH:" in
    *":$BIN:"*) ;;
    *) echo
       echo "Add $BIN to your PATH:"
       echo "  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.profile   (then open a new terminal)" ;;
  esac
fi

echo
echo "MultiAI installed. Next steps (in a new terminal):"
echo "  multiai init                 # set up secure key storage"
echo "  multiai add claude           # add an account"
echo "  multiai shell install        # optional: a different account per terminal"
echo
echo "Update later by running the same install command again."
