#!/bin/bash
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null; then
  echo "Python is not installed. Download it from https://www.python.org/downloads/"
  read -p "Press Enter to close."; exit 1
fi
echo "Getting things ready (only slow the first time)..."
python3 -m pip install --quiet --user -r requirements.txt 2>/dev/null \
  || python3 -m pip install --quiet --user --break-system-packages -r requirements.txt
python3 -m kindlefix app
