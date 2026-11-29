#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python="${MIGRADOR_PYTHON:-.venv/bin/python}"
npm --prefix frontend run build

if command -v rsvg-convert >/dev/null && command -v iconutil >/dev/null; then
  temporary="$(mktemp -d)"
  trap 'rm -rf "$temporary"' EXIT
  iconset="$temporary/migrador.iconset"
  mkdir "$iconset"
  for size in 16 32 128 256 512; do
    rsvg-convert -w "$size" -h "$size" static/pf-icon.svg -o "$iconset/icon_${size}x${size}.png"
    double=$((size * 2))
    rsvg-convert -w "$double" -h "$double" static/pf-icon.svg -o "$iconset/icon_${size}x${size}@2x.png"
  done
  iconutil -c icns "$iconset" -o packaging/migrador.icns
fi

"$python" -m PyInstaller --noconfirm --clean packaging/migrador.spec
