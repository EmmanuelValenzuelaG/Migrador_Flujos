#!/bin/zsh
set -e
cd "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  print 'Primero ejecuta: python3.14 -m venv .venv && .venv/bin/python -m pip install -r requirements.lock'
  exit 1
fi
.venv/bin/python scripts/preflight.py --config
exec .venv/bin/python flow_app.py
