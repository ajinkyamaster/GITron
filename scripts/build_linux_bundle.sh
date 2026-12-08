#!/usr/bin/env bash
set -euo pipefail

source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$source_dir"
build_env="${GITRON_BUILD_VENV:-$source_dir/.build-venv}"
python3 -m venv "$build_env"
"$build_env/bin/python" -m pip install --upgrade pip
"$build_env/bin/python" -m pip install . 'pyinstaller>=6,<7'
parser_cache="$source_dir/.build-parser-cache"
mkdir -p "$parser_cache"
XDG_CACHE_HOME="$parser_cache" "$build_env/bin/python" scripts/prefetch_parsers.py --strict
"$build_env/bin/pyinstaller" --noconfirm --clean --onedir --windowed \
  --name GITron \
  --add-data 'gitron/assets/gitron.svg:gitron/assets' \
  --collect-all tree_sitter \
  --collect-all tree_sitter_javascript --collect-all tree_sitter_typescript \
  --collect-all tree_sitter_language_pack \
  --collect-all keyring \
  --add-data "$parser_cache:parser-cache" \
  scripts/gitron_entry.py
tar -C dist -czf dist/GITron-linux.tar.gz GITron
printf 'Built dist/GITron-linux.tar.gz\n'
