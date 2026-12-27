#!/usr/bin/env bash
# Installs SuperFlow for this user, and nothing else. Run it in the folder of SuperFlow:
#
#   ./install.sh
#
# It can be repeated at any time, for example after an update. Everything that needs
# administrator rights is shown first, and only happens if you agree.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

stop() {
  printf '\n%s\n' "$@" >&2
  exit 1
}

[ "$(id -u)" -ne 0 ] || stop "Please run this without sudo. SuperFlow belongs to one user."
command -v git >/dev/null || stop "Git is missing. Please run: sudo apt install git" "Then start this again."

python=""
for candidate in python3 python3.14 python3.13 python3.12 python3.11; do
  if command -v "$candidate" >/dev/null && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    python="$candidate"
    break
  fi
done
[ -n "$python" ] || stop "SuperFlow needs Python 3.11 or newer. Ubuntu 24.04 and later have it."

if [ ! -x .venv/bin/pip ]; then
  [ ! -e .venv ] || stop "The folder $PWD/.venv is damaged, or was made by another program." "Please move it away, and start this again."
  echo "Creating a private place for SuperFlow's Python parts ..."
  "$python" -m venv .venv || {
    rm -rf .venv # It is ours and half finished.
    stop "Python's venv part is missing. Please run: sudo apt install python3-venv" "Then start this again."
  }
fi

echo "Downloading SuperFlow's Python parts. This is about 50 MB ..."
.venv/bin/pip install --quiet --disable-pip-version-check --editable .

mkdir -p "$HOME/.local/bin"
ln -sf "$PWD/bin/superflow" "$HOME/.local/bin/superflow"

echo
bin/superflow setup "$@" || true # It has already said what is still missing.

case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) printf '\nThe command "superflow" works after you log in the next time. Until then, use: %s\n' "$PWD/bin/superflow" ;;
esac
