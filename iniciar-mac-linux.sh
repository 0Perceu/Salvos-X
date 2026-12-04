#!/usr/bin/env bash
# Salvos do X (macOS/Linux): ./iniciar-mac-linux.sh
cd "$(dirname "$0")"
if [ ! -f .venv/pronto.txt ]; then
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt && echo ok > .venv/pronto.txt || exit 1
fi
exec .venv/bin/python salvos.py servir
