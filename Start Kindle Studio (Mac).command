#!/bin/bash
cd "$(dirname "$0")"

# Prefer the Python from python.org, then Homebrew. Avoid /usr/bin/python3:
# on a fresh Mac it is only a stub that asks to install Apple's developer tools.
PY=""
for p in /Library/Frameworks/Python.framework/Versions/3.*/bin/python3 \
         /usr/local/bin/python3 /opt/homebrew/bin/python3; do
  [ -x "$p" ] && PY="$p"
done
if [ -z "$PY" ] && xcode-select -p >/dev/null 2>&1; then
  PY=/usr/bin/python3
fi
if [ -z "$PY" ]; then
  echo ""
  echo "  Python is not installed yet."
  echo "  1. Download it from https://www.python.org/downloads/"
  echo "  2. Open the downloaded .pkg file and click Continue / Install."
  echo "  3. Then open this file again."
  echo ""
  read -p "Press Enter to close."
  exit 1
fi

echo "Using $PY"
echo "Getting things ready (only slow the first time)..."
"$PY" -m pip install --quiet --disable-pip-version-check --user -r requirements.txt 2>/dev/null \
  || "$PY" -m pip install --quiet --disable-pip-version-check --user --break-system-packages -r requirements.txt \
  || { echo "Setup failed. Please send a photo of this window."; read -p "Press Enter to close."; exit 1; }
"$PY" -m kindlefix app
