#!/usr/bin/env bash
set -euo pipefail

source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
install_dir="${XDG_DATA_HOME:-$HOME/.local/share}/gitron-app"
mkdir -p "$install_dir"
python3 -m venv "$install_dir/venv"
"$install_dir/venv/bin/python" -m pip install --upgrade pip
"$install_dir/venv/bin/python" -m pip install "$source_dir"
"$install_dir/venv/bin/python" "$source_dir/scripts/prefetch_parsers.py" || \
  printf 'Some grammar parsers could not be cached; Whole-file and checkpoint plans still work; slicing those languages requires their grammar.\n' >&2
"$install_dir/venv/bin/python" -I -m gitron install-desktop
if command -v kbuildsycoca6 >/dev/null 2>&1; then
  kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
elif command -v kbuildsycoca5 >/dev/null 2>&1; then
  kbuildsycoca5 --noincremental >/dev/null 2>&1 || true
fi
printf 'GITron is in your application menu.\n'
