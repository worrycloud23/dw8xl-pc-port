# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared directory registry for scripts/ subdirectories.

Centralizes module search paths and script resolution so callers (run.py, the launcher,
packaging tools, tests, and standalone CLIs) work identically across source checkouts
and PyInstaller-frozen releases.
"""
from pathlib import Path
import sys

SCRIPTS_ROOT = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_ROOT.parent
SCRIPT_SUBDIRS = ('binary', 'dlc', 'modding', 'build', 'runtime')


def script_dirs(scripts_root=None):
    """Returns [scripts_root, scripts_root/<subdir>...] in deterministic priority order."""
    root = Path(scripts_root) if scripts_root is not None else SCRIPTS_ROOT
    return [root, *(root / sub for sub in SCRIPT_SUBDIRS)]


def add_script_paths(scripts_root=None):
    """Inserts every existing scripts/ directory at the front of sys.path (idempotent)."""
    for folder in reversed(script_dirs(scripts_root)):
        if folder.is_dir():
            text = str(folder)
            if text not in sys.path:
                sys.path.insert(0, text)


def resolve_script(name, scripts_root=None):
    """Resolves a script filename (e.g. 'prepare.py') under scripts/ or its subdirectories."""
    root = Path(scripts_root) if scripts_root is not None else SCRIPTS_ROOT
    direct = root / name
    if direct.is_file():
        return direct
    for sub in SCRIPT_SUBDIRS:
        candidate = root / sub / name
        if candidate.is_file():
            return candidate
    return direct
