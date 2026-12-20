#!/bin/bash
# Nova's Python environment in .venv, with the pinned packages. install.sh, CI and contributors all use this.
#
#   scripts/make_venv.sh           make it, or bring it up to date; does nothing when it already is
#   scripts/make_venv.sh --check   exit 0 when it is up to date
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$HERE/.venv"
PY="$VENV/bin/python"
# d1's code. Its own list of packages is left out: it asks for newer ones than the speech and voice models work with,
# and Nova loads only the small part it needs (novakit/brain/decide/d1.py).
ALONE="mlx-vlm==0.8.5"
WANT="$( { cat "$HERE/requirements.txt"; echo "$ALONE"; } | shasum -a 256 | cut -c1-64)"
if [ -x "$PY" ] && [ "$(cat "$VENV/nova-packages" 2>/dev/null)" = "$WANT" ]; then exit 0; fi
if [ "${1:-}" = "--check" ]; then exit 1; fi
UV="${UV:-uv}"
[ -x "$PY" ] || "$UV" venv --python 3.12 "$VENV"
"$UV" pip install --python "$PY" -r "$HERE/requirements.txt"
"$UV" pip install --python "$PY" --no-deps "$ALONE"
echo "$WANT" > "$VENV/nova-packages"
