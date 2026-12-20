#!/bin/bash
# Make a clean public copy of Nova: the tracked tree at HEAD, checked, as a new git repository with one commit.
#
#   scripts/export_public.sh TARGET "Author Name" author@example.com
#
# - Refuses when this checkout has uncommitted changes (the copy is HEAD, so they would be left out silently).
# - Refuses when TARGET exists and is not empty.
# - Writes HEAD with `git archive` (tracked files only: no .venv, keys, private-notes or local files).
# - Runs tests/test_public_tree.py and scripts/public_check.py on the copy: no personal names or home paths,
#   no real secrets (the deliberate test fakes are allowed).
# - Makes a fresh git repository in TARGET with ONE commit, authored and committed by the name and email given.
#
# It never pushes and never changes this repository.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"

if [ "$#" -ne 3 ] || [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  sed -n '2,13p' "$0"
  exit 2
fi
TARGET="$1"
NAME="$2"
EMAIL="$3"
fail() { printf 'error: %s\n' "$*" >&2; exit 1; }

[ -n "$NAME" ] || fail "the author name is empty."
case "$EMAIL" in *@*.*) ;; *) fail "the author email does not look like an email address: $EMAIL" ;; esac

cd "$HERE"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || fail "$HERE is not a git checkout."
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  fail "this checkout has uncommitted changes. Commit or drop them first; the copy is made from HEAD."
fi

if [ -e "$TARGET" ] && [ -n "$(ls -A "$TARGET" 2>/dev/null)" ]; then
  fail "$TARGET already has files. Give an empty or new folder."
fi
mkdir -p "$TARGET"
TARGET="$(cd "$TARGET" && pwd)"
case "$TARGET/" in "$HERE"/*) fail "the target must be outside this repository." ;; esac

PY="${NOVA_PYTHON:-$HERE/.venv/bin/python}"      # NOVA_PYTHON: a Python with pytest, when this copy has no .venv
[ -x "$PY" ] || PY="$(command -v python3 || true)"
[ -n "$PY" ] || fail "no Python found to run the checks."

HEAD_SHA="$(git rev-parse --short HEAD)"
echo "Exporting HEAD ($HEAD_SHA) to $TARGET..."
git archive --format=tar HEAD | tar -x -C "$TARGET"

echo "Checking the copy for personal data and secrets..."
"$PY" "$TARGET/scripts/public_check.py" "$TARGET" || fail "the copy is not clean (see above). Nothing was committed."
(cd "$TARGET" && "$PY" -m pytest -q -p no:cacheprovider -p no:randomly tests/test_public_tree.py) \
  || fail "tests/test_public_tree.py failed on the copy. Nothing was committed."
find "$TARGET" -name __pycache__ -type d -prune -exec rm -rf {} +

echo "Making the new repository..."
git -C "$TARGET" init -q -b main
git -C "$TARGET" add -A
GIT_AUTHOR_NAME="$NAME" GIT_AUTHOR_EMAIL="$EMAIL" GIT_COMMITTER_NAME="$NAME" GIT_COMMITTER_EMAIL="$EMAIL" \
  git -C "$TARGET" -c commit.gpgsign=false commit -q -m "Nova $(tr -d ' \n' < "$TARGET/VERSION" 2>/dev/null || echo "")"
echo "Done: $TARGET has one commit ($(git -C "$TARGET" rev-parse --short HEAD)) by $NAME <$EMAIL>. Nothing was pushed."
