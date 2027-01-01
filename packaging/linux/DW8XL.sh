#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "$0")"

if [[ -x ./DW8XL ]]; then
    exec ./DW8XL "$@"
fi

PYTHON=$(command -v python3 || true)
if [[ -z $PYTHON ]]; then
    echo "Error: python3 not found. Please install Python 3.10+." >&2
    exit 1
fi

LAUNCHER=""
if [[ -f Runtime/launcher/dw8xl_launcher.pyw ]]; then
    LAUNCHER=Runtime/launcher/dw8xl_launcher.pyw
elif [[ -f launcher/dw8xl_launcher.pyw ]]; then
    LAUNCHER=launcher/dw8xl_launcher.pyw
else
    echo "Error: dw8xl_launcher.pyw not found next to DW8XL.sh." >&2
    exit 1
fi

is_play=0
for arg in "$@"; do
    if [[ $arg == --play ]]; then
        is_play=1
        break
    fi
done

if [[ $is_play == 0 ]]; then
    if ! "$PYTHON" -c "import tkinter" >/dev/null 2>&1; then
        echo "Error: Python tkinter is not installed, so the GUI launcher cannot open." >&2
        echo "  Ubuntu/Debian: sudo apt install python3-tk" >&2
        echo "  Fedora:        sudo dnf install python3-tkinter" >&2
        echo "  Arch/SteamOS:  sudo pacman -S tk" >&2
        echo "Or configure UserData/launcher.json and launch directly with:" >&2
        echo "  ./DW8XL.sh --play" >&2
        exit 1
    fi
fi

exec "$PYTHON" "$LAUNCHER" "$@"
