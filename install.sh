#!/usr/bin/env bash
# Robust installer for fava: finds a suitable Python, creates a venv, installs with prebuilt wheels.
#
#   ./install.sh            # creates ./.venv
#   ./install.sh /path/venv # custom venv location
set -euo pipefail

cd "$(dirname "$0")"
VENV="${1:-.venv}"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }

# 1. a Python >= 3.10
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    PY="$c"; break
  fi
done
[ -n "$PY" ] || die "Python 3.10+ not found. Install it (e.g. 'brew install python@3.12') and re-run."
say "using $($PY --version) ($(command -v "$PY"))"

# 2. venv + fresh pip (old pip picks worse wheels)
if [ ! -x "$VENV/bin/python" ]; then
  say "creating venv at $VENV"
  "$PY" -m venv "$VENV" || die "could not create a venv (on Debian/Ubuntu: apt install python3-venv)"
fi
PIP=("$VENV/bin/python" -m pip)
"${PIP[@]}" install --quiet --upgrade pip

# 3. install; prefer prebuilt wheels so nothing needs a Rust/C toolchain
export PIP_PREFER_BINARY=1
export PIP_DISABLE_PIP_VERSION_CHECK=1
say "installing fava and its dependencies"
if ! "${PIP[@]}" install -e . ; then
  say "install failed; retrying with prebuilt wheels only for cryptography (the usual culprit)"
  "${PIP[@]}" install --only-binary=cryptography 'cryptography<49' \
    || die "could not get a prebuilt cryptography wheel. Fix your Rust toolchain ('rustup update') or use another Python."
  "${PIP[@]}" install -e . || die "install still failing; see the error above."
fi

# 4. verify
"$VENV/bin/fava" --version >/dev/null || die "installed, but 'fava' does not run"
say "done: $("$VENV/bin/fava" --version)"
cat <<MSG

Activate it with:   source $VENV/bin/activate
Then connect a model:   fava endpoint add lmstudio --preset lmstudio     (see README)
MSG
