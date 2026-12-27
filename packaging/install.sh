#!/usr/bin/env bash
# Installs the downloaded SuperFlow for this user. Unpack the download, then run in its folder:
#
#   ./install.sh
#
# It copies SuperFlow into your home folder, adds the command "superflow", and then
# checks your computer. Every command that needs administrator rights is shown first.
set -euo pipefail

here="$(dirname "$(readlink -f "$0")")"
target="${XDG_DATA_HOME:-$HOME/.local/share}/superflow-app"

stop() {
  printf '\n%s\n' "$@" >&2
  exit 1
}

[ "$(id -u)" -ne 0 ] || stop "Please run this without sudo. SuperFlow belongs to one user."
[ -x "$here/python/bin/python3" ] || stop "This folder is not a complete SuperFlow download."

if [ "$here" != "$target" ]; then
  if [ -e "$target" ] && [ ! -x "$target/bin/superflow" ]; then
    stop "The folder $target exists, but it is not SuperFlow." "Please move it away, and start this again."
  fi
  [ -x "$target/bin/superflow" ] && "$target/bin/superflow" quit >/dev/null 2>&1 || true # An older version.
  echo "Copying SuperFlow to $target ..."
  rm -rf "$target.new"
  cp -a "$here" "$target.new"
  rm -rf "$target"
  mv "$target.new" "$target"
fi

mkdir -p "$HOME/.local/bin"
ln -sf "$target/bin/superflow" "$HOME/.local/bin/superflow"

echo
"$target/bin/superflow" setup "$@" || true # It has already said what is still missing.

case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) printf '\nThe command "superflow" works after you log in the next time. Until then, use: %s\n' "$target/bin/superflow" ;;
esac

if [ -t 0 ]; then
  read -r -p $'\nStart SuperFlow now? [Y/n] ' answer || answer=n
  case "${answer,,}" in
    "" | y | yes) nohup "$target/bin/superflow" run >/dev/null 2>&1 & ;;
  esac
fi
