#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Backups of the game's saves: <user>/savedata copied to <user>/savedata_backups/<time>.

run.py makes one before every start; the launcher lists them and restores one. A restore
first backs up the current saves, so it can always be undone.
"""
import datetime
from pathlib import Path
import re
import shutil
import sys

_SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if (_SCRIPTS_ROOT / "script_paths.py").is_file() and str(_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_ROOT))
import script_paths  # noqa: E402
script_paths.add_script_paths()

KEEP = 10
STAMP = '%Y%m%d-%H%M%S'
BACKUP_NAME = re.compile(r'([0-9]{8}-[0-9]{6})(?:-([0-9]+))?')


def backups_dir(user_dir):
    return Path(user_dir) / 'savedata_backups'


def _backup_order(name):
    match = BACKUP_NAME.fullmatch(name)
    return (match[1], int(match[2] or 1)) if match else (name, 0)


def list_backups(user_dir):
    """Backup names, newest first."""
    root = backups_dir(user_dir)
    return sorted((p.name for p in root.iterdir() if p.is_dir()),
                  key=_backup_order, reverse=True) if root.is_dir() else []


def _has_saves(savedata):
    return savedata.is_dir() and any(p.is_file() for p in savedata.rglob('*'))


def _prune(user_dir, keep=KEEP):
    for name in list_backups(user_dir)[keep:]:
        shutil.rmtree(backups_dir(user_dir) / name, ignore_errors=True)


def _copy(user_dir, now):
    savedata = Path(user_dir) / 'savedata'
    if not _has_saves(savedata):
        return None
    root = backups_dir(user_dir)
    root.mkdir(parents=True, exist_ok=True)
    base = (now or datetime.datetime.now()).strftime(STAMP)
    # Pruning may have removed the unsuffixed folder or left gaps. Keep the
    # sequence increasing so a fresh backup cannot sort behind older ones.
    n = 1
    for entry in root.iterdir():
        stamp, sequence = _backup_order(entry.name)
        if stamp == base:
            n = max(n, sequence + 1)
    target = root / (base if n == 1 else f'{base}-{n}')
    shutil.copytree(savedata, target)
    return target


def backup(user_dir, now=None, keep=KEEP):
    """Copies savedata; returns the new folder, or None when there is nothing to save."""
    made = _copy(user_dir, now)
    if made:
        _prune(user_dir, keep)
    return made


def restore(user_dir, name, now=None):
    """Replaces savedata with backup `name`; returns the backup of the saves it replaced."""
    if not name or name not in list_backups(user_dir):
        raise ValueError(f'No save backup named {name!r}')
    source = backups_dir(user_dir) / name
    savedata = Path(user_dir) / 'savedata'
    # Pruning waits until the copy is done: the restored backup may be the oldest one.
    safety = _copy(user_dir, now)
    staging = Path(user_dir) / 'savedata.restoring'
    shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(source, staging)
    shutil.rmtree(savedata, ignore_errors=True)
    staging.rename(savedata)
    _prune(user_dir)
    return safety



# Saves from shadPS4 (<shadPS4 user>/savedata/<user id>/<title id>/<dir name>/): the game's
# files plus shadPS4's own sce_sys/ (param.sfo, icon0.png). Copied whole, the game could load
# them but not save again (reported on GitHub, issue #3); only the game's files are copied
# here, and the runtime's metadata (<dir name>.sce_sys/param.bin, icon0.png) is made from
# shadPS4's.
PARAM_SIZE = 1328  # OrbisSaveDataParam (src/runtime_savedata.c)
SHADPS4_SKIP = {'sce_sys', 'save.dat'}


def shadps4_saves(source):
    """Save folders under `source`: itself when it holds files, else its subfolders."""
    source = Path(source)

    def is_save(folder):
        return any(p.is_file() and p.name.lower() not in SHADPS4_SKIP for p in folder.iterdir())
    if not source.is_dir():
        return []
    if is_save(source):
        return [source]
    return sorted(p for p in source.iterdir() if p.is_dir() and not p.name.endswith('.sce_sys') and is_save(p))


def _param_from_sfo(sfo_path):
    import struct
    param = bytearray(PARAM_SIZE)
    try:
        script_paths.add_script_paths()
        from prepare import sfo
        values = sfo(sfo_path.read_bytes())
    except Exception:  # noqa: BLE001  (missing or damaged: an empty param, as a new save)
        return bytes(param)

    def put(offset, size, key):
        text = str(values.get(key, '')).encode('utf-8')[:size - 1]
        param[offset:offset + len(text)] = text
    put(0, 128, 'MAINTITLE')
    put(128, 128, 'SUBTITLE')
    put(256, 1024, 'DETAIL')
    user_param = values.get('SAVEDATA_LIST_PARAM', 0)
    struct.pack_into('<I', param, 1280, user_param if isinstance(user_param, int) else 0)
    return bytes(param)


def import_shadps4(user_dir, source, title_id, profile='1', now=None):
    """Copies shadPS4 saves into <user_dir>/savedata/<profile>/<title_id>; backs up first.

    Returns (imported folder names, backup folder or None)."""
    saves = shadps4_saves(source)
    if not saves:
        raise ValueError('该文件夹里没有找到存档')
    safety = backup(user_dir, now)
    target_root = Path(user_dir) / 'savedata' / profile / title_id
    names = []
    for save in saves:
        target = target_root / save.name
        meta = target_root / f'{save.name}.sce_sys'
        target.mkdir(parents=True, exist_ok=True)
        for item in save.iterdir():
            if item.is_file() and item.name.lower() not in SHADPS4_SKIP:
                shutil.copy2(item, target / item.name)
        meta.mkdir(parents=True, exist_ok=True)
        (meta / 'param.bin').write_bytes(_param_from_sfo(save / 'sce_sys' / 'param.sfo'))
        icon = save / 'sce_sys' / 'icon0.png'
        if icon.is_file():
            shutil.copy2(icon, meta / 'icon0.png')
        names.append(save.name)
    return names, safety
