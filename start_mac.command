#!/bin/bash
set -e
cd "$(dirname "$0")"

echo "=============================================="
echo "  JobAgent Pro v6 — Local Control Center"
echo "=============================================="

if [ ! -d ".venv" ]; then
  echo "[1/3] Creating Python virtual environment (.venv)..."
  python3 -m venv .venv
fi

source .venv/bin/activate

if ! python -c "import fastapi, uvicorn, openai, yaml, pdfminer, bs4" >/dev/null 2>&1; then
  echo "[2/3] Installing Phase-1 dependencies (first launch only)..."
  pip install --upgrade pip >/dev/null
  pip install -r requirements.txt
else
  echo "[2/3] Dependencies already installed."
fi

echo "[3/3] Launching JobAgent Pro UI in your browser..."
echo "      Keep this window open while using the app. Press Ctrl+C to stop."
python agent.py ui --open
