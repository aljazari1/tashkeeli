#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "========================================================"
echo "  BookToText — Turn Every Book Into Editable Text."
echo "  100% Offline Local OCR & Digital Book Conversion"
echo "========================================================"

if ! command -v python3 >/dev/null 2>&1; then
    echo "[ERROR] python3 (3.11+) is required."
    exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
    echo "Creating virtual environment (.venv)..."
    python3 -m venv .venv
fi

VENV_PY="$SCRIPT_DIR/.venv/bin/python"

if ! "$VENV_PY" -c "import streamlit, pymupdf, pytesseract, ocrmypdf, cv2, docx, pypdf" >/dev/null 2>&1; then
    echo "Installing dependencies from requirements.txt..."
    "$VENV_PY" -m pip install -r requirements.txt
fi

if [ -f "$SCRIPT_DIR/tessdata/ara.traineddata" ]; then
    export TESSDATA_PREFIX="$SCRIPT_DIR/tessdata"
fi

exec "$VENV_PY" -m streamlit run app.py --browser.gatherUsageStats false "$@"
