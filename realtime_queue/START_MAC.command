#!/bin/bash
# macOS counterpart of START_WINDOWS.cmd: setup_team.py makes .venv, installs requirements-team.txt and starts the page.
cd "$(dirname "$0")" || exit 1
export PYTHONUTF8=1
# Pinned wheels: opencv-python 5.1.0.95 ships macOS 15+ only, torch 2.14.1 ships Apple Silicon only.
if [ "$(uname -m)" != "arm64" ] || [ "$(sw_vers -productVersion | cut -d. -f1)" -lt 15 ]; then
  echo "This package needs an Apple Silicon Mac (M1 or newer) with macOS 15 or newer."
  echo "Found: $(uname -m), macOS $(sw_vers -productVersion)"
  read -r -p "Press Enter to close..."
  exit 1
fi
python=""
if [ -x ".venv/bin/python" ]; then
  python=".venv/bin/python"
else
  for candidate in python3.13 python3.12 python3.14 python3; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c "import sys;sys.exit(not(sys.version_info>=(3,12) and sys.version_info[:3]!=(3,14,1)))" 2>/dev/null; then
      python="$candidate"; break
    fi
  done
fi
if [ -z "$python" ]; then
  echo "Python 3.12 or newer is required. Python 3.13 is recommended."
  echo "https://www.python.org/downloads/macos/"
  read -r -p "Press Enter to close..."
  exit 1
fi
"$python" -B setup_team.py "$@"
status=$?
[ "$status" -ne 0 ] && read -r -p "Press Enter to close..."
exit "$status"
