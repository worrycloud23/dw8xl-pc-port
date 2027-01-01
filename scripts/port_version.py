#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared port version lookup for run.py, the launcher, and diagnostics."""
import subprocess
import sys
from pathlib import Path

_CACHE = {}


def _no_console():
    if sys.platform != 'win32':
        return 0
    try:
        import ctypes
        return 0 if ctypes.windll.kernel32.GetConsoleWindow() else subprocess.CREATE_NO_WINDOW
    except Exception:
        return getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def get_version(root, include_source_tag=False):
    """Returns the port version from <root>/VERSION or `git describe --tags --always --dirty`."""
    root = Path(root).resolve()
    key = (root, bool(include_source_tag))
    if key in _CACHE:
        return _CACHE[key]
    version = ''
    try:
        version = (root / 'VERSION').read_text(encoding='utf-8').strip()
    except OSError:
        version = ''
    if version:
        result = version
    else:
        described = ''
        try:
            described = subprocess.run(
                ['git', 'describe', '--tags', '--always', '--dirty'],
                cwd=root, capture_output=True, text=True, timeout=5,
                creationflags=_no_console(),
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            described = ''
        if described:
            result = f'{described} (source)' if include_source_tag else described
        else:
            result = 'unknown (source)' if include_source_tag else 'dev'
    _CACHE[key] = result
    return result


def short_version(root):
    """Compact display label for UI badges and window titles (e.g. 'v0.3.1' or 'v0.3.1-dev')."""
    raw = get_version(root, include_source_tag=False)
    if raw in ('unknown', 'dev'):
        return 'dev'
    dirty = raw.endswith('-dirty')
    base = raw[:-6] if dirty else raw
    # git describe format when ahead of a tag: v0.3.1-3-gabcdef
    parts = base.split('-')
    if len(parts) >= 3 and parts[-1].startswith('g') and parts[-2].isdigit():
        return f'{"-".join(parts[:-2])}-dev'
    return f'{base}-dev' if dirty else base
