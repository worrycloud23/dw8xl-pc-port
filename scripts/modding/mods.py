#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Merge loose-file mods through links, preserving the original game and mod files.

A mod folder can also carry game patches: XML files in its patches/ folder, in the format of the built-in
patches (signatures, see patches.py). They are applied while the mod is enabled."""
import argparse
import heapq
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

_SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if (_SCRIPTS_ROOT / 'script_paths.py').is_file() and str(_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_ROOT))
import script_paths  # noqa: E402
script_paths.add_script_paths()

# A module flag, not os.name at call time: tests simulate Windows by patching this alone (patching
# os.name itself makes pathlib build Windows paths on Python 3.13+).
WINDOWS = os.name == 'nt'
TEXTURE_EXTS = ('.dds', '.png')
TABLE_VALUE_FMTS = {
    'u8': 'B', 'u16': 'H', 'u32': 'I', 'u64': 'Q',
    'i8': 'b', 'i16': 'h', 'i32': 'i', 'i64': 'q',
    'f32': 'f', 'f64': 'd',
}
_TABLE_NAME_RE = re.compile(r'^(LINKDATA[123]?)_(\d+)(?:[_\-].*)?$', re.IGNORECASE)


def child(folder, name):
    """`name` inside `folder`, matching an existing entry case-insensitively (mods made on
    Windows often differ from the game's lower-case names)."""
    folder = Path(folder)
    for entry in (folder.iterdir() if folder.is_dir() else ()):
        if entry.name.casefold() == name.casefold():
            return entry
    return folder / name


# Top-level folders a mod may shadow (casefolded). A game may keep its data in CPKs (the packs,
# one set per language) and Data at the game root; dvdroot_ps4 is the shadPS4 layout some mods use.
# data_roots also learns the other folders of the game at hand.
GAME_ROOTS = frozenset({'dvdroot_ps4', 'cpks', 'data'})
# Never replaced through the overlay: executable patches go through the patch compiler.
PROTECTED = frozenset({'eboot.bin', 'sce_module', 'sce_sys'})


def data_roots(game=None):
    """Allowed data folders for this game only; never learn executable/system folders (#234)."""
    game = Path(game) if game else None
    if not game or not game.is_dir():
        return GAME_ROOTS
    return GAME_ROOTS | {e.name.casefold() for e in game.iterdir()
                         if e.is_dir() and e.name.casefold() not in PROTECTED}


def has_game_root(folder, roots=GAME_ROOTS):
    folder = Path(folder)
    return folder.is_dir() and any(e.is_dir() and e.name.casefold() in roots for e in folder.iterdir())


def game_path(relative, flat):
    """Where a mod file lands: in a game without dvdroot_ps4 (`flat`), a mod's dvdroot_ps4/
    prefix is dropped so dvdroot_ps4/CPKs/... replaces CPKs/... (#473)."""
    if flat and len(relative.parts) > 1 and relative.parts[0].casefold() == 'dvdroot_ps4':
        relative = Path(*relative.parts[1:])
    if relative.parts[0].casefold() in PROTECTED:
        raise ValueError(f'Executable/system replacement is unsupported: {relative}')
    return relative


def content_root(folder, roots=GAME_ROOTS):
    """(root, prefix): where a mod's files are and the game path they go to, or None.

    Accepted layouts: <mod>/<game folder>, <mod>/app0/<game folder> and one wrapper folder
    around either (an archive extracted into a folder of its name), where <game folder> is CPKs,
    Data, dvdroot_ps4 (GAME_ROOTS) or another folder of the game."""
    folder = Path(folder)
    if not folder.is_dir():
        return None
    for wrapper in ('', 'app0'):
        base = child(folder, wrapper) if wrapper else folder
        if has_game_root(base, roots):
            return base, ''
    entries = [e for e in folder.iterdir() if not e.name.startswith('.')]
    folders = [e for e in entries if e.is_dir()]
    if len(folders) == 1 and not [e for e in entries if e.is_file() and
                                  e.suffix.casefold() not in METADATA]:
        return content_root(folders[0], roots)
    return None


# Files beside a mod's game folders that only describe it (a wrapper folder may hold them too).
METADATA = ('.txt', '.md', '.jpg', '.jpeg', '.png', '.ini', '.json')
IMAGES = ('.png', '.jpg', '.jpeg')
FIRST_IMAGES = ('preview', 'cover', 'screenshot')


def mod_info(folder, game=None):
    """What the launcher shows for a mod: name, author, version, description and url from an
    optional mod.json, else the folder name and the start of a readme; image is the mod's preview
    (preview, cover or screenshot first, else any picture) or None. Only reads inside the mod."""
    folder = Path(folder)
    layout = content_root(folder, data_roots(game))
    places = list(dict.fromkeys([folder, layout[0] if layout else folder]))
    info = {'name': folder.name, 'author': '', 'version': '', 'description': '', 'url': '', 'image': None}
    files = [e for place in places for e in sorted(place.iterdir(), key=lambda e: e.name.casefold())
             if e.is_file() and not e.is_symlink()]
    meta = next((e for e in files if e.name.casefold() == 'mod.json'), None)
    try:
        fields = json.loads(meta.read_text(encoding='utf-8')) if meta else {}
    except (OSError, ValueError):
        fields = {}
    for key in info.keys() - {'image'}:
        value = fields.get(key) if isinstance(fields, dict) else None
        if isinstance(value, str) and value.strip():
            info[key] = value.strip()
    if not info['url'].casefold().startswith(('http://', 'https://')):
        info['url'] = ''
    readme = next((e for e in files if e.stem.casefold() == 'readme' and e.suffix.casefold() in ('.txt', '.md')), None)
    if not info['description'] and readme:
        try:
            info['description'] = readme.read_text(encoding='utf-8', errors='replace').strip()[:400]
        except OSError:
            pass
    images = [e for e in files if e.suffix.casefold() in IMAGES]
    images.sort(key=lambda e: FIRST_IMAGES.index(e.stem.casefold()) if e.stem.casefold() in FIRST_IMAGES
                else len(FIRST_IMAGES))
    info['image'] = images[0] if images else None
    return info


ZIP_STAMP = '.from-zip'
ZIP_LIMIT = 16 << 30  # bytes a mod zip may unpack to (a zip bomb is refused)


def zip_members(archive):
    """(info, relative path) of the files in a mod zip. Anything that could write outside the mod's folder
    (absolute paths, "..", drive letters) or is a link is refused with a ValueError."""
    total, members = 0, []
    for info in archive.infolist():
        parts = Path(info.filename.replace('\\', '/')).parts
        if info.is_dir() and not parts:
            continue
        if not parts or Path(info.filename).is_absolute() or info.filename.startswith(('/', '\\')) \
                or '..' in parts or any(':' in part or '\0' in part or part.rstrip(' .') != part for part in parts):
            raise ValueError(f'unsafe path in the zip: {info.filename}')
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError(f'links are not allowed in a mod zip: {info.filename}')
        total += info.file_size
        if total > ZIP_LIMIT:
            raise ValueError('the zip unpacks to more than 16 GiB')
        members.append((info, Path(*parts)))
    return members


def unpack_zips(root, game=None):
    """Unpacks every <root>/<name>.zip into <root>/<name>/ (a mod dropped into the mods folder as a zip).
    Done again when the zip changes; a folder with that name that did not come from the zip is left alone.
    Returns the names unpacked now; a zip that cannot be unpacked is reported and skipped."""
    root = Path(root)
    done = []
    if not root.is_dir():
        return done
    for archive_path in sorted(root.glob('*.zip'), key=lambda p: p.name.casefold()):
        target = root / archive_path.stem
        try:
            resolved_target = target.resolve()
            if resolved_target.parent != root.resolve():
                print(f'Mods: {archive_path.name}: unsafe extraction folder', file=sys.stderr)
                continue
        except (OSError, RuntimeError) as error:
            print(f'Mods: {archive_path.name}: {error}', file=sys.stderr)
            continue
        stat = archive_path.stat()
        stamp = f'{stat.st_size} {stat.st_mtime_ns}'
        marker = target / ZIP_STAMP
        if target.exists() and not (marker.is_file() and marker.read_text() != stamp):
            if not marker.is_file():
                print(f'Mods: {archive_path.name}: a folder called {target.name} is already there; the zip is not unpacked',
                      file=sys.stderr)
            continue
        try:
            with zipfile.ZipFile(archive_path) as archive:
                members = zip_members(archive)
                destinations = [(info, target / relative) for info, relative in members]
                if any(not destination.resolve().is_relative_to(resolved_target)
                       for _, destination in destinations):
                    raise ValueError('unsafe path in the zip: destination outside the mod folder')
                if target.exists():
                    shutil.rmtree(target)
                for info, destination in destinations:
                    if info.is_dir():
                        destination.mkdir(parents=True, exist_ok=True)
                        continue
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as source, open(destination, 'wb') as out:
                        shutil.copyfileobj(source, out)
            target.mkdir(exist_ok=True)
            marker.write_text(stamp)
            done.append(archive_path.stem)
            kind = 'a mod' if (content_root(target, data_roots(game)) or patch_files(target)
                               or texture_files(target) or linkdata_slots(target)) \
                else 'not a mod (no CPKs, Data, dvdroot_ps4, linkdata, textures or patches)'
            print(f'Mods: {archive_path.name} unpacked: {kind}', file=sys.stderr)
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
            shutil.rmtree(target, ignore_errors=True)
            print(f'Mods: {archive_path.name}: {error}', file=sys.stderr)
    return done


LINKDATA_PACKS = {'linkdata': 0, 'linkdata1': 1, 'linkdata2': 2, 'linkdata3': 3}
LINKDATA_NAMES = ('LINKDATA', 'LINKDATA1', 'LINKDATA2', 'LINKDATA3')
_SLOT_RE = re.compile(r'^(\d+)(?:[_\-].*)?$')


def _is_unsafe_link(entry):
    return entry.is_symlink() or (hasattr(entry, 'is_junction') and entry.is_junction())


def _single_wrapper(folder):
    folder = Path(folder)
    if not folder.is_dir():
        return None
    entries = [e for e in folder.iterdir() if not e.name.startswith('.')]
    folders = [e for e in entries if e.is_dir()]
    if len(folders) == 1 and not [e for e in entries if e.is_file() and
                                  e.suffix.casefold() not in METADATA]:
        return folders[0]
    return None


def patch_files(folder):
    """The game patch files (XML) of a mod: <mod>/patches/*.xml, with the same one wrapper folder
    around it that content_root accepts. A mod with only these has no files to replace."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = child(folder, 'patches')
    if found.is_dir():
        files = sorted((f for f in found.iterdir() if f.is_file() and f.suffix.casefold() == '.xml'),
                       key=lambda f: f.name.casefold())
        if files:
            return files
    inner = _single_wrapper(folder)
    return patch_files(inner) if inner else []


def texture_dir(folder):
    """<mod>/textures folder (with single wrapper support) if it contains at least one .dds or .png file."""
    folder = Path(folder)
    if not folder.is_dir():
        return None
    found = child(folder, 'textures')
    if found.is_dir():
        if _is_unsafe_link(found):
            raise ValueError(f'Mod links are unsupported: {found}')
        for entry in found.iterdir():
            if _is_unsafe_link(entry):
                raise ValueError(f'Mod links are unsupported: {entry}')
            if entry.is_file() and entry.suffix.casefold() in TEXTURE_EXTS:
                return found
    inner = _single_wrapper(folder)
    return texture_dir(inner) if inner else None


def texture_files(folder):
    """Sorted list of .dds / .png replacement files inside <mod>/textures/."""
    found = texture_dir(folder)
    if not found:
        return []
    return sorted((f for f in found.iterdir() if f.is_file() and f.suffix.casefold() in TEXTURE_EXTS),
                  key=lambda f: f.name.casefold())


def enabled_texture_dirs(root, config, enabled=True, game=None):
    """The textures/ folders of enabled mods, in load order (a later folder wins per hash)."""
    if not enabled:
        return []
    root = Path(root)
    result = []
    for name in selected(root, config, game):
        try:
            found = texture_dir(root / name)
        except (OSError, ValueError):
            continue
        if found:
            result.append(found)
    return result


def linkdata_slots(folder):
    """[(pack_index, slot_number, path)] for <mod>/linkdata/LINKDATA[1..3]/<slot>[_<label>].bin."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = child(folder, 'linkdata')
    if found.is_dir():
        if _is_unsafe_link(found):
            raise ValueError(f'Mod links are unsupported: {found}')
        slots = []
        for pack_dir in sorted(found.iterdir(), key=lambda p: p.name.casefold()):
            if _is_unsafe_link(pack_dir):
                raise ValueError(f'Mod links are unsupported: {pack_dir}')
            if not pack_dir.is_dir():
                continue
            pack_index = LINKDATA_PACKS.get(pack_dir.name.casefold())
            if pack_index is None:
                continue
            for entry in sorted(pack_dir.iterdir(), key=lambda p: p.name.casefold()):
                if _is_unsafe_link(entry):
                    raise ValueError(f'Mod links are unsupported: {entry}')
                if not entry.is_file() or entry.suffix.casefold() != '.bin':
                    continue
                match = _SLOT_RE.match(entry.stem)
                if match:
                    slots.append((pack_index, int(match.group(1)), entry))
        if slots:
            return sorted(slots, key=lambda item: (item[0], item[1], item[2].name.casefold()))
    inner = _single_wrapper(folder)
    return linkdata_slots(inner) if inner else []


def detect_koei_compressed(path):
    """(unpacked_size, flags) for a LINKDATA slot file: flags=1 when Koei chunked-zlib."""
    path = Path(path)
    file_size = path.stat().st_size
    if file_size >= 16:
        try:
            with open(path, 'rb') as f:
                head = f.read(16)
                chunk_size, count, unpacked_size = struct.unpack_from('<3I', head, 0)
                if chunk_size in (0x10000, 0x40000) and 0 < count < 200000 and unpacked_size > 0:
                    first_stored, = struct.unpack_from('<I', head, 12)
                    data_off = (12 + 4 * count + 0x7f) & ~0x7f
                    if 4 < first_stored <= chunk_size and data_off + first_stored <= file_size:
                        f.seek(data_off)
                        chunk_head = f.read(6)
                        if len(chunk_head) >= 6:
                            stream_len, = struct.unpack_from('<I', chunk_head, 0)
                            if stream_len + 4 == first_stored and chunk_head[4] == 0x78:
                                return unpacked_size, 1
        except (OSError, struct.error):
            pass
    return file_size, 0


def _convert_png_cached(src, cache_dir):
    """Converts a PNG texture to BC3 .dds bytes cached by (path, mtime_ns, size)."""
    import hashlib
    st = src.stat()
    digest = hashlib.sha256(f'{src.resolve()}|{st.st_mtime_ns}|{st.st_size}'.encode('utf-8')).hexdigest()[:24]
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f'{digest}.dds'
    if cached.is_file():
        return cached
    script_paths.add_script_paths()
    import steam_media
    dds_bytes = steam_media.encode_dds_bytes(src)
    tmp = cached.with_name(f'{cached.name}.tmp.{os.getpid()}')
    tmp.write_bytes(dds_bytes)
    os.replace(tmp, cached)
    return cached


def prepare_texture_packs(root, names, out_dir, winners=None, game=None):
    """Return texture folders for SANCTUARY_TEXTURE_PACKS in load order.
    - Converts winning .png textures to DX9 DXT5 .dds into `out_dir` (cached across launches).
    - When `winners` selects a specific mod for any colliding texture hash (`.dds` or `.png`),
      materializes that winner into `out_dir` and appends it last so per-texture choices win."""
    root = Path(root)
    dirs = []
    owners = {}
    for name in names:
        try:
            found = texture_dir(root / name)
        except (OSError, ValueError):
            continue
        if not found:
            continue
        if any(f.suffix.casefold() == '.dds' for f in texture_files(root / name)):
            dirs.append(found)
        # Within one mod, prefer .dds over .png if both exist for the same stem.
        per_mod = {}
        for tex in texture_files(root / name):
            stem_key = tex.stem.casefold()
            prev = per_mod.get(stem_key)
            if prev is None or tex.suffix.casefold() == '.dds':
                per_mod[stem_key] = tex
        for stem_key, tex in per_mod.items():
            owners.setdefault(stem_key, []).append((name, tex))
    out_dir = Path(out_dir)
    shutil.rmtree(out_dir, ignore_errors=True)
    cache_dir = out_dir.parent / 'png-dds-cache'
    materialized = []
    for stem_key, entries in sorted(owners.items()):
        mod_names = [m for m, _ in entries]
        label = f'textures/{entries[-1][1].stem.lower()}.dds'
        if len(entries) >= 2:
            win = resolved_winner(label, mod_names, winners)
            src = next(p for m, p in reversed(entries) if m == win)
            is_explicit_override = (win != mod_names[-1])
        else:
            src = entries[0][1]
            is_explicit_override = False
        if src.suffix.casefold() == '.png':
            try:
                cached = _convert_png_cached(src, cache_dir)
                materialized.append((f'{src.stem}.dds', cached))
            except (OSError, ValueError) as err:
                print(f'Mods: skipping invalid PNG texture {src}: {err}', file=sys.stderr)
        elif is_explicit_override:
            materialized.append((src.name, src))
    if materialized:
        out_dir.mkdir(parents=True, exist_ok=True)
        for fname, src in materialized:
            make_link(out_dir / fname, src)
        dirs.append(out_dir)
    return dirs


def addcont_entries(folder):
    """[(label, path)] for <mod>/addcont/<16-char-label>/ directories (single wrapper supported)."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = child(folder, 'addcont')
    if found.is_dir():
        if _is_unsafe_link(found):
            raise ValueError(f'Mod links are unsupported: {found}')
        entries = []
        for entry in sorted(found.iterdir(), key=lambda p: p.name.casefold()):
            if _is_unsafe_link(entry):
                raise ValueError(f'Mod links are unsupported: {entry}')
            if entry.is_dir() and len(entry.name) == 16:
                entries.append((entry.name, entry))
        if entries:
            return entries
    inner = _single_wrapper(folder)
    return addcont_entries(inner) if inner else []


def prepare_addcont_dir(root, names, out_dir, winners=None):
    """Materializes winning <mod>/addcont/<16-char-label>/ folders into `out_dir`.
    Returns (count, out_dir) when at least one add-on folder exists, else (0, None)."""
    root = Path(root)
    by_label = {}
    for name in names:
        try:
            entries = addcont_entries(root / name)
        except (OSError, ValueError):
            continue
        for label, src in entries:
            by_label.setdefault(label, []).append((name, src))
    out_dir = Path(out_dir)
    shutil.rmtree(out_dir, ignore_errors=True)
    if not by_label:
        return 0, None
    out_dir.mkdir(parents=True, exist_ok=True)
    for label, entries in sorted(by_label.items()):
        mod_names = [m for m, _ in entries]
        win = resolved_winner(f'addcont/{label}', mod_names, winners)
        src = next(p for m, p in reversed(entries) if m == win)
        dst = out_dir / label
        try:
            make_link(dst, src)
        except (OSError, ValueError):
            shutil.copytree(src, dst)
    return len(by_label), out_dir


def table_patch_files(folder):
    """Sorted list of declarative table patch files (<mod>/tables/*.json)."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = child(folder, 'tables')
    if found.is_dir():
        if _is_unsafe_link(found):
            raise ValueError(f'Mod links are unsupported: {found}')
        files = []
        for entry in sorted(found.iterdir(), key=lambda p: p.name.casefold()):
            if _is_unsafe_link(entry):
                raise ValueError(f'Mod links are unsupported: {entry}')
            if entry.is_file() and entry.suffix.casefold() == '.json':
                files.append(entry)
        if files:
            return files
    inner = _single_wrapper(folder)
    return table_patch_files(inner) if inner else []


def _parse_int_field(raw, field_name):
    if isinstance(raw, bool):
        raise ValueError(f'{field_name} must be an integer')
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        return int(text, 0)
    raise ValueError(f'{field_name} must be an integer or hex string')


def _encode_table_value(kind, raw, endian='<'):
    kind = str(kind or '').strip().lower()
    if kind == 'bytes':
        if isinstance(raw, str):
            hex_text = raw.replace(' ', '').replace('_', '').replace('-', '')
            if hex_text.lower().startswith('0x'):
                hex_text = hex_text[2:]
            return bytes.fromhex(hex_text)
        if isinstance(raw, list):
            return bytes(int(x) & 0xFF for x in raw)
        raise ValueError('bytes value must be a hex string or list of ints')
    if kind not in TABLE_VALUE_FMTS:
        raise ValueError(f'Unsupported table value type {kind!r}')
    fmt = endian + TABLE_VALUE_FMTS[kind]
    if kind in ('f32', 'f64'):
        if isinstance(raw, bool):
            raise ValueError(f'{kind} value must be numeric')
        return struct.pack(fmt, float(raw))
    return struct.pack(fmt, _parse_int_field(raw, f'{kind} value'))


def parse_table_patch(path):
    """Parses a declarative <mod>/tables/*.json binary patch file."""
    path = Path(path)
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError(f'{path.name}: table patch must be a JSON object')
    pack_raw = data.get('pack')
    slot_raw = data.get('slot')
    if pack_raw is None or slot_raw is None:
        m = _TABLE_NAME_RE.match(path.stem)
        if m:
            if pack_raw is None:
                pack_raw = m.group(1)
            if slot_raw is None:
                slot_raw = int(m.group(2))
    if not isinstance(pack_raw, str) or pack_raw.strip().casefold() not in LINKDATA_PACKS:
        raise ValueError(f'{path.name}: missing or invalid "pack" (expected LINKDATA..LINKDATA3)')
    pack_index = LINKDATA_PACKS[pack_raw.strip().casefold()]
    if slot_raw is None:
        raise ValueError(f'{path.name}: missing "slot"')
    slot = _parse_int_field(slot_raw, 'slot')
    if slot < 0:
        raise ValueError(f'{path.name}: slot must be >= 0 (got {slot})')
    raw_writes = data.get('writes')
    if not isinstance(raw_writes, list) or not raw_writes:
        raise ValueError(f'{path.name}: "writes" must be a non-empty list')
    writes = []
    for idx, item in enumerate(raw_writes):
        if not isinstance(item, dict):
            raise ValueError(f'{path.name}: writes[{idx}] must be an object')
        if 'offset' not in item or 'type' not in item or 'value' not in item:
            raise ValueError(f'{path.name}: writes[{idx}] requires offset, type, and value')
        endian_raw = str(item.get('endian') or 'little').strip().lower()
        if endian_raw in ('little', 'le', '<'):
            endian = '<'
        elif endian_raw in ('big', 'be', '>'):
            endian = '>'
        else:
            raise ValueError(f'{path.name}: writes[{idx}] invalid endian {endian_raw!r}')
        offset = _parse_int_field(item['offset'], f'writes[{idx}].offset')
        if offset < 0:
            raise ValueError(f'{path.name}: writes[{idx}].offset must be >= 0')
        payload = _encode_table_value(item['type'], item['value'], endian)
        if not payload:
            raise ValueError(f'{path.name}: writes[{idx}] produced empty payload')
        expect = None
        if 'expect' in item and item['expect'] is not None:
            expect = _encode_table_value(item['type'], item['expect'], endian)
            if len(expect) != len(payload):
                raise ValueError(f'{path.name}: writes[{idx}] expect length differs from value length')
        writes.append((offset, payload, expect))
    return {
        'pack_index': pack_index,
        'pack_name': LINKDATA_NAMES[pack_index],
        'slot': slot,
        'writes': writes,
        'path': path,
    }


def _read_game_slot_unpacked(game_dir, pack_index, slot):
    if not game_dir:
        return None
    gd = Path(game_dir)
    pname = LINKDATA_NAMES[pack_index]
    idx_path = gd / f'{pname}.IDX'
    bin_path = gd / f'{pname}.BIN'
    if not idx_path.is_file() or not bin_path.is_file():
        return None
    idx_data = idx_path.read_bytes()
    rec_off = slot * 32
    if rec_off + 32 > len(idx_data):
        return None
    offset, unpacked, stored, flags = struct.unpack_from('<QQQQ', idx_data, rec_off)
    if stored == 0 and unpacked == 0:
        return None
    with open(bin_path, 'rb') as f:
        f.seek(offset)
        blob = f.read(stored if flags else unpacked)
    if not flags:
        return bytearray(blob)
    script_paths.add_script_paths()
    import koei_format
    raw = koei_format.linkdata_unpack(blob, unpacked, flags)
    return bytearray(raw) if raw is not None else None


def _table_overlap_conflicts(root, names):
    """Detects overlapping byte-range writes from distinct mods on the same (pack, slot)."""
    per_slot = {}
    for name in names:
        try:
            files = table_patch_files(Path(root) / name)
        except (OSError, ValueError):
            continue
        for tfile in files:
            try:
                patch = parse_table_patch(tfile)
            except (OSError, ValueError, struct.error):
                continue
            key = (patch['pack_index'], patch['slot'])
            for offset, payload, _expect in patch['writes']:
                per_slot.setdefault(key, []).append((name, offset, offset + len(payload)))
    found = {}
    for (pack_index, slot), items in per_slot.items():
        pname = LINKDATA_NAMES[pack_index]
        for i in range(len(items)):
            m1, s1, e1 = items[i]
            for j in range(i + 1, len(items)):
                m2, s2, e2 = items[j]
                if m1 == m2:
                    continue
                if s1 < e2 and s2 < e1:
                    ov = max(s1, s2)
                    label = f'table/{pname}/{slot}@0x{ov:x}'
                    owners = found.setdefault(label.casefold(), (label, []))[1]
                    if m1 not in owners:
                        owners.append(m1)
                    if m2 not in owners:
                        owners.append(m2)
    return found


def apply_table_patches(root, names, game_dir, out_dir, overrides, winners=None):
    """Merges declarative <mod>/tables/*.json patches on top of existing slot overrides or
    base-game LINKDATA slots. Non-overlapping writes merge cleanly with zero conflicts;
    overlapping writes honor `winners` for `table/<PACK>/<slot>@0x<off>`."""
    root = Path(root)
    grouped = {}
    for name in names:
        try:
            files = table_patch_files(root / name)
        except (OSError, ValueError):
            continue
        for tfile in files:
            try:
                patch = parse_table_patch(tfile)
            except (OSError, ValueError, struct.error) as err:
                print(f'Mods: skipping invalid table patch {tfile}: {err}', file=sys.stderr)
                continue
            key = (patch['pack_index'], patch['slot'])
            grouped.setdefault(key, []).append((name, patch))
    if not grouped:
        return 0
    out_dir = Path(out_dir)
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    script_paths.add_script_paths()
    import koei_format
    patched_count = 0
    for (pack_index, slot), entries in sorted(grouped.items()):
        pname = LINKDATA_NAMES[pack_index]
        buf = None
        if (pack_index, slot) in overrides:
            _owner, unpacked, flags, resolved = overrides[(pack_index, slot)]
            blob = Path(resolved).read_bytes()
            if flags:
                raw = koei_format.linkdata_unpack(blob, unpacked, flags)
                buf = bytearray(raw) if raw is not None else None
            else:
                buf = bytearray(blob)
        else:
            buf = _read_game_slot_unpacked(game_dir, pack_index, slot)
        if buf is None:
            print(f'Mods: table patch target {pname} slot {slot} unavailable; skipped', file=sys.stderr)
            continue
        # Flatten all writes in load order, then apply winning writes per overlapping range.
        all_writes = []
        for mod_name, patch in entries:
            for offset, payload, expect in patch['writes']:
                all_writes.append((mod_name, offset, payload, expect))
        # Determine winning mod for any overlapping pair.
        suppressed = set()
        for i in range(len(all_writes)):
            m1, s1, p1, _ = all_writes[i]
            e1 = s1 + len(p1)
            for j in range(i + 1, len(all_writes)):
                m2, s2, p2, _ = all_writes[j]
                if m1 == m2:
                    continue
                e2 = s2 + len(p2)
                if s1 < e2 and s2 < e1:
                    label = f'table/{pname}/{slot}@0x{max(s1, s2):x}'
                    win = resolved_winner(label, [m1, m2], winners)
                    suppressed.add(j if win == m1 else i)
        applied_any = False
        for idx, (mod_name, offset, payload, expect) in enumerate(all_writes):
            if idx in suppressed:
                continue
            end = offset + len(payload)
            if end > len(buf):
                print(f'Mods: table patch {mod_name} {pname}/{slot}+0x{offset:x} out of bounds ({end} > {len(buf)}); skipped',
                      file=sys.stderr)
                continue
            if expect is not None and bytes(buf[offset:end]) != expect:
                print(f'Mods: table patch {mod_name} {pname}/{slot}+0x{offset:x} expect mismatch; skipped',
                      file=sys.stderr)
                continue
            buf[offset:end] = payload
            applied_any = True
        if applied_any:
            out_file = out_dir / f'{pname}_{slot}.bin'
            out_file.write_bytes(buf)
            overrides[(pack_index, slot)] = ('tables-merged', len(buf), 0, out_file.resolve())
            patched_count += 1
    return patched_count


def write_linkdata_manifest(root, names, manifest_path, winners=None, game_dir=None, table_out_dir=None):
    """Write SANCTUARY_LINKDATA_MODS manifest for `names` in load order.
    When `winners` specifies an enabled mod for `linkdata/LINKDATA*/<slot>`, that mod wins.
    When `game_dir` and `table_out_dir` are provided, merges <mod>/tables/*.json patches on top.
    Returns (count, {(pack, slot): (mod_name, unpacked_size, flags, resolved_path)})."""
    root = Path(root)
    by_slot = {}
    for name in names:
        try:
            entries = linkdata_slots(root / name)
        except (OSError, ValueError):
            continue
        for pack_index, slot, source in entries:
            by_slot.setdefault((pack_index, slot), []).append((name, source))
    overrides = {}
    for (pack_index, slot), entries in sorted(by_slot.items()):
        label = f'linkdata/{LINKDATA_NAMES[pack_index]}/{slot}'
        mod_names = [m for m, _ in entries]
        win = resolved_winner(label, mod_names, winners)
        source = next(p for m, p in reversed(entries) if m == win)
        unpacked, flags = detect_koei_compressed(source)
        overrides[(pack_index, slot)] = (win, unpacked, flags, source.resolve())
    if game_dir and table_out_dir:
        apply_table_patches(root, names, game_dir, table_out_dir, overrides, winners)
    manifest_path = Path(manifest_path)
    if not overrides:
        manifest_path.unlink(missing_ok=True)
        return 0, {}
    lines = ['# DW8XL LINKDATA slot overrides (pack, slot, unpacked_size, flags, path)\n']
    for (pack_index, slot) in sorted(overrides):
        _name, unpacked, flags, resolved = overrides[(pack_index, slot)]
        lines.append(f'{pack_index}\t{slot}\t{unpacked}\t{flags}\t{resolved}\n')
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(''.join(lines), encoding='utf-8', newline='\n')
    return len(overrides), overrides


def _is_mod_dir(folder, roots):
    if not folder.is_dir():
        return False
    try:
        return bool(content_root(folder, roots) or patch_files(folder)
                    or texture_files(folder) or linkdata_slots(folder)
                    or addcont_entries(folder) or table_patch_files(folder))
    except (OSError, ValueError):
        return False


def discover(root, game=None):
    """Named mods: folders of `root` with an accepted layout (content_root, patches, textures or
    linkdata). A mod dropped in as <name>.zip is unpacked first (unpack_zips)."""
    root = Path(root)
    if not root.is_dir():
        return []
    unpack_zips(root, game)
    roots = data_roots(game)
    return sorted((p.name for p in root.iterdir() if _is_mod_dir(p, roots)),
                  key=lambda name: (name.casefold(), name))


def read_config(config_path):
    """Return (order, disabled, winners) from mods.json."""
    if not config_path or not Path(config_path).is_file():
        return [], [], {}
    settings = json.loads(Path(config_path).read_text(encoding='utf-8'))
    order = settings.get('order', [])
    if not isinstance(order, list) or not all(isinstance(n, str) for n in order):
        raise ValueError('Mod order must be a list of folder names')
    disabled = settings.get('disabled', [])
    if not isinstance(disabled, list) or not all(isinstance(n, str) for n in disabled):
        raise ValueError('Disabled mods must be a list of folder names')
    raw_winners = settings.get('winners', {})
    if not isinstance(raw_winners, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in raw_winners.items()):
        raise ValueError('Mod conflict winners must be a mapping of asset path to mod name')
    winners = {k.replace('\\', '/').casefold(): v for k, v in raw_winners.items()}
    return list(order), list(disabled), winners


def mod_relations(folder, game=None):
    """Optional id, requires, after, before from mod.json."""
    folder = Path(folder)
    roots = data_roots(game)
    layout = content_root(folder, roots)
    places = list(dict.fromkeys([folder, layout[0] if layout else folder]))
    meta = None
    for place in places:
        cand = child(place, 'mod.json')
        if cand.is_file() and not cand.is_symlink():
            meta = cand
            break
    try:
        fields = json.loads(meta.read_text(encoding='utf-8')) if meta else {}
    except (OSError, ValueError):
        fields = {}
    if not isinstance(fields, dict):
        fields = {}

    def str_list(key):
        val = fields.get(key)
        return [s.strip() for s in val if isinstance(s, str) and s.strip()] if isinstance(val, list) else []

    raw_id = fields.get('id')
    mod_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else folder.name
    return {
        'id': mod_id,
        'requires': str_list('requires'),
        'after': str_list('after'),
        'before': str_list('before'),
        'conflicts': str_list('conflicts'),
    }


def _dependency_graph(root, names, game=None):
    root = Path(root)
    alias = {}
    rels = {}
    for name in names:
        rel = mod_relations(root / name, game)
        rels[name] = rel
        alias.setdefault(name.casefold(), name)
        alias.setdefault(rel['id'].casefold(), name)
    adj = {name: set() for name in names}
    missing = []
    for name in names:
        rel = rels[name]
        for dep in rel['requires']:
            target = alias.get(dep.casefold())
            if target is None:
                missing.append((name, dep))
            elif target != name:
                adj[target].add(name)
        for dep in rel['after']:
            target = alias.get(dep.casefold())
            if target is not None and target != name:
                adj[target].add(name)
        for target_ref in rel['before']:
            target = alias.get(target_ref.casefold())
            if target is not None and target != name:
                adj[name].add(target)
    return adj, missing


def resolve_order(root, names, game=None):
    """Topological sort honoring mod.json requires/after/before; tie-broken by input order."""
    names = list(dict.fromkeys(names))
    if len(names) <= 1:
        return names
    adj, _ = _dependency_graph(root, names, game)
    rank = {name: i for i, name in enumerate(names)}
    indeg = {name: 0 for name in names}
    for src, targets in adj.items():
        for dst in targets:
            indeg[dst] += 1
    heap = [(rank[name], name) for name in names if indeg[name] == 0]
    heapq.heapify(heap)
    result = []
    while heap:
        _, cur = heapq.heappop(heap)
        result.append(cur)
        for dst in adj[cur]:
            indeg[dst] -= 1
            if indeg[dst] == 0:
                heapq.heappush(heap, (rank[dst], dst))
    if len(result) < len(names):
        seen = set(result)
        result.extend(name for name in names if name not in seen)
    return result


def dependency_issues(root, names, game=None):
    """Return {'missing_requires': [(mod, dep), ...], 'cycles': [mod, ...],
               'declared_conflicts': [(mod_a, mod_b), ...]}."""
    names = list(dict.fromkeys(names))
    if not names:
        return {'missing_requires': [], 'cycles': [], 'declared_conflicts': []}
    adj, missing = _dependency_graph(root, names, game)
    indeg = {name: 0 for name in names}
    for src, targets in adj.items():
        for dst in targets:
            indeg[dst] += 1
    queue = [name for name in names if indeg[name] == 0]
    done = set()
    while queue:
        cur = queue.pop()
        done.add(cur)
        for dst in adj[cur]:
            indeg[dst] -= 1
            if indeg[dst] == 0:
                queue.append(dst)
    cycles = [name for name in names if name not in done]
    alias = {}
    rels = {}
    root = Path(root)
    for name in names:
        rel = mod_relations(root / name, game)
        rels[name] = rel
        alias.setdefault(name.casefold(), name)
        alias.setdefault(rel['id'].casefold(), name)
    seen_pairs = set()
    declared = []
    for name in names:
        for ref in rels[name].get('conflicts', ()):
            other = alias.get(ref.casefold())
            if other is None or other == name:
                continue
            pair_key = tuple(sorted((name.casefold(), other.casefold())))
            if pair_key not in seen_pairs:
                seen_pairs.add(pair_key)
                declared.append((name, other))
    return {'missing_requires': missing, 'cycles': cycles, 'declared_conflicts': declared}


def resolved_winner(path, owners, winners=None):
    """Return winning mod for `path`: explicit per-asset winner if enabled, else last owner."""
    if not owners:
        return None
    if winners:
        chosen = winners.get(path.replace('\\', '/').casefold())
        if chosen and chosen in owners:
            return chosen
    return owners[-1]


def selected(root, config, game=None):
    available = discover(root, game)
    if not config or not Path(config).is_file():
        return resolve_order(root, available, game)
    order, disabled_names, _winners = read_config(config)
    disabled = set(disabled_names)
    # New folders are enabled automatically and appended in alphabetical order.
    chosen = list(dict.fromkeys(n for n in [*order, *available]
                                if n in available and n not in disabled))
    return resolve_order(root, chosen, game)


def enabled_patch_files(root, config, enabled=True, game=None):
    """The patch files of the enabled mods, in load order (a later file wins where patches share a name)."""
    if not enabled:
        return []
    root = Path(root)
    return [f for name in selected(root, config, game) for f in patch_files(root / name)]


def mod_files(folder, game=None):
    """(mod path, source) of every file a mod replaces or adds under a GAME_ROOTS folder; the
    game path is game_path(mod path)."""
    roots = data_roots(game)
    layout = content_root(folder, roots)
    if not layout:
        if (patch_files(folder) or texture_files(folder) or linkdata_slots(folder)
                or addcont_entries(folder) or table_patch_files(folder)):
            return  # patches, textures, LINKDATA slots, addcont, or table patches only
        raise ValueError(f'{folder}: expected CPKs, Data or dvdroot_ps4 inside the mod folder')
    root, prefix = layout
    root = root.resolve()
    for directory, folders, files in os.walk(root, followlinks=False):
        directory = Path(directory)
        for name in [*folders, *files]:
            entry = directory / name
            # os.walk(followlinks=False) still descends into Windows junctions (they are not
            # symlinks), which would let a mod reach outside its folder; reject them too.
            if entry.is_symlink() or (hasattr(entry, 'is_junction') and entry.is_junction()):
                raise ValueError(f'Mod links are unsupported: {entry}')
        for name in sorted(files):
            source = directory / name
            relative = Path(prefix) / source.relative_to(root) if prefix else source.relative_to(root)
            # Readme/metadata stay outside the mounted game. This loader handles assets;
            # executable patches use the existing patch compiler, with address validation.
            if relative.parts[0].casefold() not in roots:
                if relative.parts[0].casefold() in PROTECTED:
                    raise ValueError(f'Executable/system replacement is unsupported: {source}')
                continue
            if not source.is_file():
                raise ValueError(f'Not a regular mod file: {source}')
            yield relative, source


def conflicts(root, names, game=None):
    """Assets more than one of `names` (in load order) replaces: [(path, [mods])], the last mod
    of each list wins. Checks loose files, textures/*.dds and linkdata/LINKDATA*/<slot>."""
    owners = {}
    for name in names:
        folder = Path(root) / name
        try:
            for relative, _source in mod_files(folder, game):
                relative = game_path(relative, flat=True)  # the SANCTUARYPC game has no dvdroot_ps4
                key = relative.as_posix().casefold()
                owners.setdefault(key, (relative.as_posix(), []))[1].append(name)
        except (OSError, ValueError):
            pass
        try:
            seen_tex = set()
            for tex in texture_files(folder):
                stem_key = tex.stem.casefold()
                if stem_key in seen_tex:
                    continue
                seen_tex.add(stem_key)
                label = f'textures/{tex.stem.lower()}.dds'
                owners.setdefault(label.casefold(), (label, []))[1].append(name)
        except (OSError, ValueError):
            pass
        try:
            seen_slots = set()
            for pack_index, slot, _path in linkdata_slots(folder):
                if (pack_index, slot) in seen_slots:
                    continue
                seen_slots.add((pack_index, slot))
                label = f'linkdata/{LINKDATA_NAMES[pack_index]}/{slot}'
                owners.setdefault(label.casefold(), (label, []))[1].append(name)
        except (OSError, ValueError):
            pass
        try:
            for ac_label, _path in addcont_entries(folder):
                label = f'addcont/{ac_label}'
                owners.setdefault(label.casefold(), (label, []))[1].append(name)
        except (OSError, ValueError):
            pass
    for key, entry in _table_overlap_conflicts(root, names).items():
        owners[key] = entry
    return sorted((path, mods) for path, mods in owners.values() if len(mods) > 1)


def mod_summary(folder, game=None):
    """Counts of each asset kind inside a mod folder."""
    folder = Path(folder)
    counts = {'files': 0, 'patches': 0, 'textures': 0, 'linkdata': 0, 'addcont': 0, 'tables': 0, 'settings': 0}
    try:
        counts['files'] = sum(1 for _ in mod_files(folder, game))
    except (OSError, ValueError):
        pass
    try:
        counts['patches'] = len(patch_files(folder))
    except (OSError, ValueError):
        pass
    try:
        counts['textures'] = len(texture_files(folder))
    except (OSError, ValueError):
        pass
    try:
        counts['linkdata'] = len(linkdata_slots(folder))
    except (OSError, ValueError):
        pass
    try:
        counts['addcont'] = len(addcont_entries(folder))
    except (OSError, ValueError):
        pass
    try:
        counts['tables'] = len(table_patch_files(folder))
    except (OSError, ValueError):
        pass
    try:
        counts['settings'] = len(mod_settings_schema(folder, game))
    except (OSError, ValueError):
        pass
    return counts


def _read_config_raw(config_path):
    if not config_path or not Path(config_path).is_file():
        return {}
    try:
        data = json.loads(Path(config_path).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_config_raw(config_path, payload):
    config_path = Path(config_path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = config_path.with_suffix(config_path.suffix + '.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
    os.replace(tmp, config_path)


def _read_mod_json(folder, game=None):
    folder = Path(folder)
    layout = content_root(folder, data_roots(game))
    places = list(dict.fromkeys([folder, layout[0] if layout else folder]))
    for place in places:
        if not place.is_dir():
            continue
        meta = child(place, 'mod.json')
        if meta.is_file() and not meta.is_symlink():
            try:
                fields = json.loads(meta.read_text(encoding='utf-8'))
                return fields if isinstance(fields, dict) else {}
            except (OSError, ValueError):
                return {}
    return {}


def mod_settings_schema(folder, game=None):
    """Normalized list of configurable settings declared in mod.json's 'settings' array."""
    fields = _read_mod_json(folder, game)
    raw_list = fields.get('settings')
    if not isinstance(raw_list, list):
        return []
    schema = []
    seen = set()
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        key = item.get('key')
        kind = item.get('type')
        if not isinstance(key, str) or not key.strip() or key.strip() in seen:
            continue
        key = key.strip()
        if kind not in ('int', 'float', 'bool', 'choice'):
            continue
        spec = {
            'key': key,
            'type': kind,
            'label': str(item.get('label') or key).strip(),
            'label_en': str(item.get('label_en') or item.get('label') or key).strip(),
            'description': str(item.get('description') or '').strip(),
            'description_en': str(item.get('description_en') or item.get('description') or '').strip(),
        }
        if kind == 'int':
            lo = item.get('min')
            hi = item.get('max')
            step = item.get('step')
            spec['min'] = int(lo) if isinstance(lo, (int, float)) and not isinstance(lo, bool) else None
            spec['max'] = int(hi) if isinstance(hi, (int, float)) and not isinstance(hi, bool) else None
            spec['step'] = int(step) if isinstance(step, (int, float)) and not isinstance(step, bool) and int(step) > 0 else 1
            raw_def = item.get('default', spec['min'] if spec['min'] is not None else 0)
            spec['default'] = coerce_setting_value(spec, raw_def, fallback=0)
        elif kind == 'float':
            lo = item.get('min')
            hi = item.get('max')
            step = item.get('step')
            spec['min'] = float(lo) if isinstance(lo, (int, float)) and not isinstance(lo, bool) else None
            spec['max'] = float(hi) if isinstance(hi, (int, float)) and not isinstance(hi, bool) else None
            spec['step'] = float(step) if isinstance(step, (int, float)) and not isinstance(step, bool) and float(step) > 0 else 0.1
            raw_def = item.get('default', spec['min'] if spec['min'] is not None else 0.0)
            spec['default'] = coerce_setting_value(spec, raw_def, fallback=0.0)
        elif kind == 'bool':
            spec['default'] = bool(item.get('default', False))
        elif kind == 'choice':
            raw_choices = item.get('choices')
            if not isinstance(raw_choices, list) or not raw_choices:
                continue
            choices = [str(c) for c in raw_choices]
            spec['choices'] = choices
            raw_def = str(item.get('default', choices[0]))
            spec['default'] = raw_def if raw_def in choices else choices[0]
        seen.add(key)
        schema.append(spec)
    return schema


def mod_settings_presets(folder, game=None):
    """Normalized list of quick parameter presets declared in mod.json's 'presets' array."""
    schema = mod_settings_schema(folder, game)
    if not schema:
        return []
    spec_by_key = {spec['key']: spec for spec in schema}
    fields = _read_mod_json(folder, game)
    raw_list = fields.get('presets')
    if not isinstance(raw_list, list):
        return []
    presets = []
    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            continue
        label = str(item.get('label') or '').strip()
        raw_values = item.get('values')
        if not label or not isinstance(raw_values, dict):
            continue
        values = {}
        for key, raw_val in raw_values.items():
            if key in spec_by_key:
                values[key] = coerce_setting_value(spec_by_key[key], raw_val)
        if not values:
            continue
        preset_id = str(item.get('id') or f'preset-{idx + 1}').strip() or f'preset-{idx + 1}'
        presets.append({
            'id': preset_id,
            'label': label,
            'label_en': str(item.get('label_en') or label).strip(),
            'description': str(item.get('description') or '').strip(),
            'description_en': str(item.get('description_en') or item.get('description') or '').strip(),
            'values': values,
        })
    return presets


def coerce_setting_value(spec, raw, fallback=None):
    """Validates and clamps a single setting value according to its schema spec."""
    default = spec.get('default', fallback)
    kind = spec.get('type')
    if kind == 'bool':
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, (int, float)):
            return bool(raw)
        if isinstance(raw, str):
            low = raw.strip().lower()
            if low in ('1', 'true', 'yes', 'on'):
                return True
            if low in ('0', 'false', 'no', 'off'):
                return False
        return bool(default)
    if kind == 'int':
        try:
            val = int(round(float(raw)))
        except (TypeError, ValueError):
            val = int(default) if default is not None else 0
        if spec.get('min') is not None:
            val = max(spec['min'], val)
        if spec.get('max') is not None:
            val = min(spec['max'], val)
        return val
    if kind == 'float':
        try:
            val = float(raw)
        except (TypeError, ValueError):
            val = float(default) if default is not None else 0.0
        if spec.get('min') is not None:
            val = max(spec['min'], val)
        if spec.get('max') is not None:
            val = min(spec['max'], val)
        return val
    if kind == 'choice':
        text = str(raw) if raw is not None else ''
        choices = spec.get('choices', [])
        if text in choices:
            return text
        return default if default in choices else (choices[0] if choices else '')
    return default


def effective_mod_settings(folder, saved=None, game=None):
    """Returns {key: validated_value} combining mod.json defaults with saved overrides."""
    schema = mod_settings_schema(folder, game)
    saved = saved if isinstance(saved, dict) else {}
    result = {}
    for spec in schema:
        key = spec['key']
        result[key] = coerce_setting_value(spec, saved[key]) if key in saved else spec['default']
    return result


def read_mod_settings(config_path):
    """Reads the optional 'settings' mapping ({mod_name: {key: value}}) from mods.json."""
    raw = _read_config_raw(config_path).get('settings', {})
    if not isinstance(raw, dict):
        return {}
    return {k: dict(v) for k, v in raw.items() if isinstance(k, str) and isinstance(v, dict)}


def save_mod_settings(config_path, mod_name, values):
    """Atomically updates one mod's settings in mods.json while preserving all other fields."""
    payload = _read_config_raw(config_path)
    payload.setdefault('order', [])
    payload.setdefault('disabled', [])
    settings = payload.get('settings')
    settings = dict(settings) if isinstance(settings, dict) else {}
    if values:
        settings[mod_name] = dict(values)
    else:
        settings.pop(mod_name, None)
    if settings:
        payload['settings'] = dict(sorted(settings.items()))
    else:
        payload.pop('settings', None)
    _write_config_raw(config_path, payload)


def _declared_xml_params(xml_files):
    declared = set()
    for xml_path in xml_files:
        try:
            root = ET.parse(xml_path).getroot()
        except (OSError, ET.ParseError):
            continue
        for meta in root.iter('Metadata'):
            raw = meta.get('Params', '')
            declared.update(p for p in raw.split() if p)
    return declared


def enabled_patch_params(root, config, enabled=True, game=None):
    """Collects {param_key: str_value} from enabled mods' mod.json settings, emitting only
    keys declared in each mod's own patches/*.xml Params attribute."""
    if not enabled:
        return {}
    root = Path(root)
    saved_all = read_mod_settings(config)
    params = {}
    for name in selected(root, config, game):
        folder = root / name
        xmls = patch_files(folder)
        if not xmls:
            continue
        schema = mod_settings_schema(folder, game)
        if not schema:
            continue
        declared = _declared_xml_params(xmls)
        if not declared:
            continue
        effective = effective_mod_settings(folder, saved_all.get(name), game)
        for spec in schema:
            key = spec['key']
            if key not in declared:
                continue
            val = effective[key]
            if spec['type'] == 'bool':
                params[key] = '1' if val else '0'
            else:
                params[key] = str(val)
    return params


def seed_bundled_mods(bundled_dir, mods_dir, config_path, game=None):
    """Copies bundled mods into `mods_dir` once (starting disabled so vanilla is untouched).
    Records seeded names in mods.json so deleted bundled mods are never re-created."""
    bundled_dir = Path(bundled_dir)
    if not bundled_dir.is_dir():
        return []
    mods_dir = Path(mods_dir)
    roots = data_roots(game)
    candidates = sorted((p.name for p in bundled_dir.iterdir() if _is_mod_dir(p, roots)),
                        key=lambda n: (n.casefold(), n))
    if not candidates:
        return []
    payload = _read_config_raw(config_path)
    seeded = payload.get('seeded') if isinstance(payload.get('seeded'), list) else []
    seeded_set = {s for s in seeded if isinstance(s, str)}
    disabled = payload.get('disabled') if isinstance(payload.get('disabled'), list) else []
    disabled = [d for d in disabled if isinstance(d, str)]
    added = []
    for name in candidates:
        if name in seeded_set:
            continue
        seeded_set.add(name)
        seeded.append(name)
        target = mods_dir / name
        if not target.exists():
            mods_dir.mkdir(parents=True, exist_ok=True)
            shutil.copytree(bundled_dir / name, target, symlinks=False)
            if name not in disabled:
                disabled.append(name)
            added.append(name)
    if added or len(seeded) != len(payload.get('seeded', []) if isinstance(payload.get('seeded'), list) else []):
        payload.setdefault('order', [])
        payload['disabled'] = disabled
        payload['seeded'] = seeded
        _write_config_raw(config_path, payload)
    return added


def save_config(config_path, order, disabled, winners=None):
    """Atomically write mods.json with load order, disabled mods, and per-asset winners,
    preserving optional keys such as 'settings' and 'seeded'."""
    payload = _read_config_raw(config_path)
    payload['order'] = list(order)
    payload['disabled'] = list(disabled)
    if winners:
        payload['winners'] = dict(sorted(winners.items()))
    else:
        payload.pop('winners', None)
    _write_config_raw(config_path, payload)


def install_mod(source, mods_dir, game=None):
    """Import a mod .zip or folder into `mods_dir` safely. Returns the installed folder name."""
    source = Path(source)
    mods_dir = Path(mods_dir)
    mods_dir.mkdir(parents=True, exist_ok=True)
    if source.is_file() and source.suffix.casefold() == '.zip':
        base_name = source.stem.strip() or 'mod'
        target = mods_dir / base_name
        suffix = 2
        while target.exists():
            target = mods_dir / f'{base_name}-{suffix}'
            suffix += 1
        resolved_target = target.resolve()
        try:
            with zipfile.ZipFile(source) as archive:
                members = zip_members(archive)
                destinations = [(info, target / relative) for info, relative in members]
                if any(not dest.resolve().is_relative_to(resolved_target) for _, dest in destinations):
                    raise ValueError('unsafe path in the zip: destination outside the mod folder')
                target.mkdir(parents=True, exist_ok=False)
                for info, dest in destinations:
                    if info.is_dir():
                        dest.mkdir(parents=True, exist_ok=True)
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as src, open(dest, 'wb') as out:
                        shutil.copyfileobj(src, out)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
        if not _is_mod_dir(target, data_roots(game)):
            shutil.rmtree(target, ignore_errors=True)
            raise ValueError('This archive does not look like a DW8XL mod (no linkdata, textures, patches or game files).')
        return target.name
    if source.is_dir():
        if not _is_mod_dir(source, data_roots(game)):
            raise ValueError('This folder does not look like a DW8XL mod (no linkdata, textures, patches or game files).')
        base_name = source.name.strip() or 'mod'
        target = mods_dir / base_name
        suffix = 2
        while target.exists():
            target = mods_dir / f'{base_name}-{suffix}'
            suffix += 1
        # Copy without following symlinks/junctions; reject unsafe links inside the source tree.
        for directory, folders, files in os.walk(source, followlinks=False):
            directory = Path(directory)
            for name in [*folders, *files]:
                entry = directory / name
                if _is_unsafe_link(entry):
                    raise ValueError(f'Mod links are unsupported: {entry}')
        shutil.copytree(source, target, symlinks=False)
        return target.name
    raise ValueError(f'Not a mod folder or zip archive: {source}')


def apply_preset(preset, available):
    """(order, disabled) of a saved preset for the mods present now: missing ones are dropped,
    new ones go last and enabled."""
    order = preset.get('order') if isinstance(preset.get('order'), list) else []
    disabled = preset.get('disabled') if isinstance(preset.get('disabled'), list) else []
    order = list(dict.fromkeys(n for n in [*order, *available] if n in available))
    return order, [n for n in disabled if n in available]


# Windows without the symlink privilege (Developer Mode off): directories become junctions,
# files hard links (copies across volumes). Those are not symlinks, so the overlay remembers
# what it linked and where to. A network share (SMB) refuses junctions too: a folder is then
# mirrored instead (real directories, files hard-linked), which is not a link and so is not
# recorded here - expand()/remove() treat it as the ordinary directory it has become.
LINKED = {}
# Files make_link had to copy (count, bytes): the drive supports no links.
COPIED = [0, 0]


def make_link(link, target):
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
        return
    except OSError:
        if not WINDOWS:
            raise
    if target.is_dir():
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        except OSError:
            # A network share supports neither symlinks nor junctions. Mirror the folder:
            # real directories whose files are hard-linked (or copied across volumes) by
            # make_link, so the game reads real files through the view without copying the
            # data. CreateJunction leaves the empty directory behind when it refuses the
            # reparse point, so mkdir must tolerate it. Unlike a junction this is a plain
            # directory, so it is not recorded in LINKED and needs no special handling when
            # the view is expanded or removed.
            link.mkdir(exist_ok=True)
            for entry in target.iterdir():
                make_link(link / entry.name, entry)
            return
    else:
        try:
            os.link(target, link)
        except OSError:
            shutil.copy2(target, link)
            # Neither a symlink nor a hard link here (exFAT or FAT32, e.g. a microSD card, or
            # another drive): counted so the caller can say the game was copied (GitHub #22).
            COPIED[0] += 1
            COPIED[1] += target.stat().st_size
    LINKED[str(link)] = target


def symlinks_work(directory):
    probe = Path(tempfile.mkdtemp(prefix='link-test-', dir=directory))
    try:
        (probe / 'link').symlink_to(probe, target_is_directory=True)
        return True
    except OSError:
        return False
    finally:
        shutil.rmtree(probe, ignore_errors=True)


def is_link(path):
    return path.is_symlink() or str(path) in LINKED or (hasattr(path, 'is_junction') and path.is_junction())


def link_target(path):
    return LINKED.get(str(path)) or path.resolve(strict=True)


def remove_link(path):
    if hasattr(path, 'is_junction') and path.is_junction():
        os.rmdir(path)
    else:
        path.unlink()
    LINKED.pop(str(path), None)


def expand(directory):
    """Materialize one directory level; never write through a directory link."""
    if is_link(directory):
        target = link_target(directory)
        if not target.is_dir():
            raise ValueError(f'File/directory conflict at {directory.name}')
        remove_link(directory)
        directory.mkdir()
        for entry in target.iterdir():
            make_link(directory / entry.name, entry)
    elif directory.exists() and not directory.is_dir():
        raise ValueError(f'File/directory conflict at {directory.name}')
    else:
        directory.mkdir(exist_ok=True)


def build_overlay(game, out, mods, winners=None):
    game = Path(game).resolve(strict=True)
    flat = not child(game, 'dvdroot_ps4').is_dir()
    by_path = {}
    for name, root in mods:
        count = 0
        for relative, source in mod_files(root, game):
            relative = game_path(relative, flat)
            key = relative.as_posix().casefold()
            by_path.setdefault(key, []).append((name, relative, source))
            count += 1
        print(f'Mods: {name}: {count} files', file=sys.stderr)
    replacements = []
    for key, entries in by_path.items():
        mod_names = [m for m, _, _ in entries]
        win = resolved_winner(key, mod_names, winners)
        chosen_name, relative, source = next((m, r, s) for m, r, s in reversed(entries) if m == win)
        if len(entries) > 1:
            print(f'Mods: {relative}: {" / ".join(mod_names)} -> {chosen_name}', file=sys.stderr)
        replacements.append((relative, source))
    if not replacements:
        return game
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if WINDOWS and not symlinks_work(out) and out.drive.casefold() != game.drive.casefold():
        # Hard links only reach files on the same volume: the overlay goes beside the game.
        out = game.parent
    overlay = Path(tempfile.mkdtemp(prefix='mod-game-', dir=out))
    try:
        for entry in game.iterdir():
            make_link(overlay / entry.name, entry)
        replaced = added = 0
        for relative, source in replacements:
            # Each component takes the game's spelling when it exists in another case.
            parent = overlay
            for part in relative.parts[:-1]:
                parent = child(parent, part)
                expand(parent)
            destination = child(parent, relative.parts[-1])
            if is_link(destination):
                replaced += link_target(destination).is_relative_to(game)
                remove_link(destination)
            elif destination.exists():
                raise ValueError(f'File/directory conflict: {relative}')
            else:
                added += 1
            make_link(destination, source)
        print(f'Mods: {replaced} game files replaced, {added} added', file=sys.stderr)
        return overlay
    except BaseException:
        shutil.rmtree(overlay)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('game', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--mods-dir', required=True, type=Path)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--enabled', choices=('0', '1'), default='1')
    args = parser.parse_args()
    layers = []
    winners = {}
    if args.enabled == '1':
        if args.config and Path(args.config).is_file():
            _, _, winners = read_config(args.config)
        # shadPS4's loose overlay convention, beside the original game.
        legacy = Path(str(args.game.resolve()) + '-mods')
        if legacy.is_dir():
            layers.append((legacy.name, legacy))
        # A directly selected loose overlay is also accepted.
        if has_game_root(args.mods_dir, data_roots(args.game)):
            layers.append((args.mods_dir.name, args.mods_dir))
        else:
            for name in selected(args.mods_dir, args.config, args.game):
                layers.append((name, args.mods_dir / name))
    print(build_overlay(args.game, args.out, layers, winners=winners))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, TypeError) as error:
        print(f'Mods: {error}', file=sys.stderr)
        sys.exit(1)
