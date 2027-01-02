# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared pytest bootstrap adding scripts/ and its subdirectories to sys.path."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / 'scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import script_paths  # noqa: E402

script_paths.add_script_paths(SCRIPTS)
