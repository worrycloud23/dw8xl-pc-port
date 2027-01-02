#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""CLI helper for inspecting, extracting, packing, converting, scaffolding, and validating DW8XL mods.

Usable directly with Python (`python scripts/mod_tool.py ...`) or through the packaged launcher
(`DW8XL.exe --mod-tool ...`). Supports `--json` on inspection, validation, and conflict commands
for automation and AI coding agents.
"""
import argparse
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

_SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if (_SCRIPTS_ROOT / 'script_paths.py').is_file() and str(_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_ROOT))
import script_paths  # noqa: E402
script_paths.add_script_paths()
import mods  # noqa: E402
import slot_catalog  # noqa: E402
import steam_dlc as dlc  # noqa: E402

PACK_INDEX = {
    'LINKDATA': 0, '0': 0,
    'LINKDATA1': 1, '1': 1,
    'LINKDATA2': 2, '2': 2,
    'LINKDATA3': 3, '3': 3,
}
PACK_NAMES = ('LINKDATA', 'LINKDATA1', 'LINKDATA2', 'LINKDATA3')
HEX_HASH_RE = re.compile(r'^[0-9a-fA-F]{16}')


def parse_pack(name):
    key = name.strip().upper()
    if key not in PACK_INDEX:
        raise ValueError(f'Unknown pack {name!r}; expected LINKDATA, LINKDATA1, LINKDATA2, or LINKDATA3')
    return PACK_INDEX[key]


def read_slot_record(game_dir, pack_index, slot):
    game_dir = Path(game_dir)
    name = PACK_NAMES[pack_index]
    idx_path = game_dir / f'{name}.IDX'
    bin_path = game_dir / f'{name}.BIN'
    if not idx_path.is_file() or not bin_path.is_file():
        raise FileNotFoundError(f'Missing {idx_path.name} or {bin_path.name} in {game_dir}')
    idx_size = idx_path.stat().st_size
    total_slots = idx_size // 32
    if not (0 <= slot < total_slots):
        raise IndexError(f'{name} slot {slot} out of range (0..{total_slots - 1})')
    with open(idx_path, 'rb') as f:
        f.seek(slot * 32)
        offset, unpacked_size, stored_size, flags = struct.unpack('<4Q', f.read(32))
    return bin_path, total_slots, (offset, unpacked_size, stored_size, flags)


def read_slot_bytes(game_dir, pack_index, slot, raw=False):
    bin_path, total_slots, (offset, unpacked_size, stored_size, flags) = read_slot_record(game_dir, pack_index, slot)
    if stored_size == 0 and unpacked_size == 0:
        return b'', (offset, unpacked_size, stored_size, flags), total_slots
    with open(bin_path, 'rb') as f:
        f.seek(offset)
        blob = f.read(stored_size if flags else unpacked_size)
    if raw or not flags:
        return blob, (offset, unpacked_size, stored_size, flags), total_slots
    unpacked = dlc.linkdata_unpack(blob, unpacked_size, flags)
    if unpacked is None:
        raise ValueError(f'Failed to decompress {PACK_NAMES[pack_index]} slot {slot}')
    return unpacked, (offset, unpacked_size, stored_size, flags), total_slots


def describe_g1t(g1t):
    if len(g1t) < 28 or g1t[:4] != b'GT1G':
        return None
    size, table, count, platform = struct.unpack_from('<4I', g1t, 8)
    textures = []
    if count <= 256 and table + 4 * count <= len(g1t):
        offsets = struct.unpack_from(f'<{count}I', g1t, table)
        for rel in offsets:
            at = table + rel
            if at + 8 > len(g1t):
                break
            hdr = g1t[at:at + 8]
            mips = hdr[0] >> 4
            fmt = hdr[1]
            width = 1 << (hdr[2] & 0x0f)
            height = 1 << (hdr[2] >> 4)
            textures.append({'format': f'0x{fmt:02x}', 'width': width, 'height': height, 'mips': mips})
    return {'size': size, 'count': count, 'platform': platform, 'textures': textures}


def describe_m1g(m1g):
    try:
        parsed = dlc.model_sections(m1g)
        sections = parsed[1]
    except Exception:
        return {'magic': m1g[:8].decode('ascii', errors='replace'), 'error': 'unparseable'}
    gm_list = []
    for sec in sections:
        if sec[:4] != b'GM1G':
            continue
        try:
            parts, _ = dlc.split_geometry(sec)
            pmap = {p[0]: p for p in parts}
            sub_flags = []
            if 0x10008 in pmap:
                sub_flags = [struct.unpack_from('<14I', pmap[0x10008][2], 56 * k)[0]
                             for k in range(pmap[0x10008][1])]
            shaders = []
            if 0x10009 in pmap:
                shaders = list(dict.fromkeys(name for _, name, _ in dlc.drawn_meshes(pmap)))
            gm_list.append({'submeshes': len(sub_flags), 'submesh_flags': sub_flags, 'shaders': shaders})
        except Exception as err:
            gm_list.append({'error': str(err)})
    return {'sections': [s[:4].decode('ascii', errors='replace') for s in sections], 'geometry': gm_list}


def describe_blob(data):
    info = {'size': len(data), 'magic': data[:8].decode('ascii', errors='replace').rstrip('\x00')}
    parts = dlc.split(data)
    if parts:
        info['container_parts'] = []
        for idx, part in enumerate(parts[:16]):
            entry = {'index': idx, 'size': len(part),
                     'magic': part[:4].decode('ascii', errors='replace').rstrip('\x00')}
            if part[:4] == b'GT1G':
                entry['g1t'] = describe_g1t(part)
            elif part[:4] == b'_M1G':
                entry['m1g'] = describe_m1g(part)
            info['container_parts'].append(entry)
    elif data[:4] == b'GT1G':
        info['g1t'] = describe_g1t(data)
    elif data[:4] == b'_M1G':
        info['m1g'] = describe_m1g(data)
    return info


def pack_koei_bytes(data, chunk_size=0x40000):
    """Compress raw bytes into Koei chunked-zlib format (LINKDATA / PATCH/DATA/*.bin.gz)."""
    if chunk_size not in (0x10000, 0x40000):
        raise ValueError(f'chunk_size must be 0x10000 or 0x40000 (got {chunk_size:#x})')
    import zlib
    chunks = [data[i:i + chunk_size] for i in range(0, len(data), chunk_size)] or [b'']
    packed = []
    for raw in chunks:
        stream = zlib.compress(raw, zlib.Z_BEST_COMPRESSION)
        packed.append(struct.pack('<I', len(stream)) + stream)
    header = struct.pack('<3I', chunk_size, len(packed), len(data)) + struct.pack(f'<{len(packed)}I', *(len(p) for p in packed))
    header += bytes(-len(header) & 0x7f)
    body = []
    for p in packed:
        body.append(p)
        body.append(bytes(-len(p) & 0x7f))
    return header + b''.join(body)


def cmd_inspect(args):
    pack = parse_pack(args.pack)
    data, (offset, unpacked_size, stored_size, flags), total_slots = read_slot_bytes(
        args.game_dir, pack, args.slot, raw=False)
    report = {
        'pack': PACK_NAMES[pack],
        'slot': args.slot,
        'total_slots': total_slots,
        'offset': offset,
        'unpacked_size': unpacked_size,
        'stored_size': stored_size,
        'flags': flags,
        'content': describe_blob(data),
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f'{report["pack"]} slot {args.slot} / {total_slots}: '
              f'offset=0x{offset:x} unpacked={unpacked_size} stored={stored_size} flags={flags}')
        content = report['content']
        if 'container_parts' in content:
            print(f'Container ({len(content["container_parts"])} part(s)):')
            for p in content['container_parts']:
                print(f'  [{p["index"]}] {p["magic"]!r} {p["size"]} bytes')
                if 'g1t' in p and p['g1t']:
                    g = p['g1t']
                    print(f'      G1T platform={g["platform"]} count={g["count"]}: '
                          + ', '.join(f'{t["width"]}x{t["height"]} {t["format"]} m{t["mips"]}' for t in g['textures']))
                if 'm1g' in p and p['m1g']:
                    for gm in p['m1g'].get('geometry', []):
                        print(f'      GM1G submeshes={gm.get("submeshes")} flags={gm.get("submesh_flags")} shaders={gm.get("shaders")}')
        else:
            print(f'Blob magic={content["magic"]!r} size={content["size"]} bytes')
    return 0


def cmd_extract(args):
    pack = parse_pack(args.pack)
    data, (_off, unpacked_size, stored_size, flags), _ = read_slot_bytes(
        args.game_dir, pack, args.slot, raw=args.raw)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    kind = 'raw' if args.raw else ('unpacked' if flags else 'uncompressed')
    print(f'Extracted {PACK_NAMES[pack]} slot {args.slot} ({kind}, {len(data)} bytes) -> {out}')
    return 0


def cmd_pack_koei(args):
    src = Path(args.input)
    out = Path(args.output)
    chunk = int(args.chunk, 0)
    raw = src.read_bytes()
    packed = pack_koei_bytes(raw, chunk_size=chunk)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(packed)
    print(f'Packed {src} ({len(raw)} bytes) -> {out} ({len(packed)} bytes, chunk=0x{chunk:x})')
    return 0


def cmd_convert_steam(args):
    src = Path(args.input)
    out = Path(args.output)
    kind = None if args.kind == 'none' else args.kind
    raw = src.read_bytes()
    if kind is not None:
        dlc.check_model(raw)
    gamedata = str(dlc.find_ps4_gamedata(args.gamedata) or '') if args.gamedata else None
    converted = dlc.convert(raw, kind=kind, gamedata=gamedata)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(converted)
    print(f'Converted {src} ({len(raw)} bytes) -> {out} ({len(converted)} bytes, kind={kind})')
    return 0


def _resolve_dw8e_locator(src, entry=None):
    src = Path(src)
    if entry is not None:
        text = str(entry).strip()
        match = re.match(r'^e?(\d+)(?:\.bin)?$', text, re.IGNORECASE)
        if match:
            target_id = int(match.group(1))
            index = dlc.index_dw8e_source(src)
            if target_id in index:
                return index[target_id]
        if src.is_file() and src.suffix.lower() == '.zip':
            with zipfile.ZipFile(src) as zf:
                names = zf.namelist()
            norm = text.replace('\\', '/').lower()
            hit = next((n for n in names if n.replace('\\', '/').lower() == norm
                        or n.replace('\\', '/').rsplit('/', 1)[-1].lower() == norm), None)
            if hit:
                return ('zip', str(src), hit)
            raise ValueError(f'Entry {entry!r} not found in {src}')
        raise ValueError(f'DW8E entry {entry!r} not found in {src}')
    if src.is_file():
        if src.suffix.lower() == '.zip':
            index = dlc.index_dw8e_source(src)
            if len(index) == 1:
                return next(iter(index.values()))
            raise ValueError(f'{src} is a .zip with {len(index)} entries; specify --entry (e.g. --entry e39860.bin)')
        return ('file', str(src))
    if src.is_dir():
        sub_files = [p for p in src.iterdir() if p.is_file()]
        g1ms = [p for p in sub_files if p.suffix.lower() == '.g1m']
        g1ts = [p for p in sub_files if p.suffix.lower() == '.g1t']
        if len(g1ms) == 1 and len(g1ts) == 1:
            return ('pair', str(g1ms[0]), str(g1ts[0]))
        index = dlc.index_dw8e_source(src)
        if len(index) == 1:
            return next(iter(index.values()))
        raise ValueError(f'{src} contains {len(index)} DW8E models; specify --entry (e.g. --entry e39860.bin)')
    raise FileNotFoundError(f'DW8E input not found: {src}')


def cmd_import_dw8e(args):
    locator = _resolve_dw8e_locator(args.input, args.entry)
    kind = None if args.kind == 'none' else args.kind
    data = dlc.load_dw8e_model(locator, kind=kind, allow_any_shader=args.allow_any_shader)
    out_data = pack_koei_bytes(data) if args.pack_koei else data
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(out_data)
    info = describe_blob(data)
    tex_summary = ''
    shaders = []
    for p in info.get('container_parts', ()):
        if 'g1t' in p and p['g1t']:
            g = p['g1t']
            tex_summary = ', '.join(f'{t["width"]}x{t["height"]}' for t in g['textures'])
        if 'm1g' in p and p['m1g']:
            for gm in p['m1g'].get('geometry', ()):
                shaders.extend(gm.get('shaders', ()))
    shaders = list(dict.fromkeys(shaders))
    packed_note = ', Koei-packed' if args.pack_koei else ''
    print(f'Imported DW8E native PS4 model ({len(data)} bytes -> {len(out_data)} bytes{packed_note}, '
          f'kind={kind}) -> {out}')
    if tex_summary:
        print(f'  Textures: {tex_summary}')
    if shaders:
        print(f'  Shaders: {", ".join(shaders)}')
    return 0


def init_mod(mod_dir, name, author='', version='1.0', desc=''):
    """Creates a clean mod directory scaffold and returns its Path."""
    target = Path(mod_dir)
    if target.exists() and any(target.iterdir()):
        raise ValueError(f'{target} already exists and is not empty')
    for sub in ('linkdata/LINKDATA1', 'textures', 'patches'):
        (target / sub).mkdir(parents=True, exist_ok=True)
    meta = {
        'name': name,
        'author': author,
        'version': version,
        'description': desc,
    }
    (target / 'mod.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n',
                                      encoding='utf-8', newline='\n')
    (target / 'README.md').write_text(
        f'# {name}\n\n{desc or "A DW8XL PC Port mod."}\n',
        encoding='utf-8', newline='\n')
    return target


def cmd_init(args):
    target = init_mod(args.mod_dir, args.name, args.author, args.version, args.desc)
    print(f'Created mod scaffold at {target}')
    return 0


_PACK_SKIP_DIRS = {'.git', '__pycache__'}
_PACK_SKIP_FILES = {'.ds_store', 'thumbs.db'}
_PACK_SKIP_SUFFIXES = {'.pyc', '.pyo'}


def pack_mod(mod_dir, output_zip, validate=True, game_dir=None):
    """Validates (by default) and packs `mod_dir` into a distributable `<mod_name>/...` .zip.
    Returns `(file_count, total_uncompressed_bytes)`."""
    src = Path(mod_dir).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f'Not a directory: {src}')
    if validate:
        report = _validate_folder(src, game_dir)
        if not report['ok']:
            raise ValueError('Mod validation failed:\n  - ' + '\n  - '.join(report['errors']))
    out = Path(output_zip)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f'{out.name}.tmp.{os.getpid()}')
    count = 0
    total_bytes = 0
    prefix = src.name
    try:
        with zipfile.ZipFile(tmp, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
            for directory, dirs, files in os.walk(src, followlinks=False):
                dirs[:] = sorted(d for d in dirs if d.lower() not in _PACK_SKIP_DIRS)
                dp = Path(directory)
                for fname in sorted(files):
                    low = fname.lower()
                    if low in _PACK_SKIP_FILES or Path(fname).suffix.lower() in _PACK_SKIP_SUFFIXES:
                        continue
                    fp = dp / fname
                    rel = fp.relative_to(src).as_posix()
                    zf.write(fp, arcname=f'{prefix}/{rel}')
                    count += 1
                    total_bytes += fp.stat().st_size
        os.replace(tmp, out)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return count, total_bytes


def cmd_pack(args):
    count, total = pack_mod(args.mod_dir, args.output, validate=not args.no_validate, game_dir=args.game)
    print(f'Packed {args.mod_dir} ({count} file(s), {total} bytes) -> {args.output}')
    return 0


def _max_m1g_palette_bones(m1g):
    """Returns the largest bone count found in any GM1G 0x10006 bone palette inside `m1g`."""
    try:
        _start, sections, _end = dlc.model_sections(m1g)
    except Exception:
        return 0
    max_bones = 0
    for sec in sections:
        if sec[:4] != b'GM1G':
            continue
        try:
            parts, _tail = dlc.split_geometry(sec)
            pmap = {p[0]: p for p in parts}
            if 0x10006 not in pmap:
                continue
            bp_data = pmap[0x10006][2]
            at = 0
            for _ in range(pmap[0x10006][1]):
                if at + 4 > len(bp_data):
                    break
                cnt, = struct.unpack_from('<I', bp_data, at)
                at += 4 + 12 * cnt
                if cnt > max_bones:
                    max_bones = cnt
        except Exception:
            continue
    return max_bones


def _validate_mod_json(folder, meta, errors, warnings):
    """Validates mod.json metadata fields and returns declared `settings` keys."""
    settings_keys = set()
    if 'url' in meta and meta['url'] and not str(meta['url']).lower().startswith(('http://', 'https://')):
        warnings.append('mod.json "url" should start with http:// or https://')
    for list_field in ('requires', 'conflicts'):
        if list_field in meta and meta[list_field] is not None:
            val = meta[list_field]
            if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
                errors.append(f'mod.json "{list_field}" must be a list of non-empty strings')
    for img_field in ('image', 'preview'):
        if img_field in meta and meta[img_field]:
            rel = str(meta[img_field]).strip()
            candidate = (folder / rel).resolve()
            try:
                candidate.relative_to(folder.resolve())
                if not candidate.is_file():
                    warnings.append(f'mod.json "{img_field}" file not found: {rel}')
            except ValueError:
                errors.append(f'mod.json "{img_field}" escapes mod directory: {rel}')
    raw_settings = meta.get('settings')
    if raw_settings is not None:
        if not isinstance(raw_settings, list):
            errors.append('mod.json "settings" must be a list')
        else:
            for idx, item in enumerate(raw_settings):
                label = f'mod.json settings[{idx}]'
                if not isinstance(item, dict):
                    errors.append(f'{label}: must be an object')
                    continue
                key = item.get('key')
                if not isinstance(key, str) or not key.strip():
                    errors.append(f'{label}: missing non-empty "key"')
                    continue
                key = key.strip()
                if key in settings_keys:
                    errors.append(f'{label}: duplicate key {key!r}')
                    continue
                settings_keys.add(key)
                kind = item.get('type')
                if kind not in ('int', 'float', 'bool', 'choice'):
                    errors.append(f'{label} ({key}): invalid type {kind!r} (expected int, float, bool, or choice)')
                    continue
                if kind in ('int', 'float'):
                    lo = item.get('min')
                    hi = item.get('max')
                    step = item.get('step')
                    if lo is not None and (isinstance(lo, bool) or not isinstance(lo, (int, float))):
                        errors.append(f'{label} ({key}): "min" must be a number')
                        lo = None
                    if hi is not None and (isinstance(hi, bool) or not isinstance(hi, (int, float))):
                        errors.append(f'{label} ({key}): "max" must be a number')
                        hi = None
                    if lo is not None and hi is not None and lo > hi:
                        errors.append(f'{label} ({key}): min ({lo}) > max ({hi})')
                    if step is not None and (isinstance(step, bool) or not isinstance(step, (int, float)) or step <= 0):
                        errors.append(f'{label} ({key}): "step" must be > 0')
                    if 'default' in item:
                        default = item['default']
                        if isinstance(default, bool) or not isinstance(default, (int, float)):
                            errors.append(f'{label} ({key}): "default" must be a number')
                        else:
                            if lo is not None and default < lo:
                                errors.append(f'{label} ({key}): default ({default}) < min ({lo})')
                            if hi is not None and default > hi:
                                errors.append(f'{label} ({key}): default ({default}) > max ({hi})')
                elif kind == 'choice':
                    choices = item.get('choices')
                    if not isinstance(choices, list) or not choices:
                        errors.append(f'{label} ({key}): "choices" must be a non-empty list')
                    elif 'default' in item and str(item['default']) not in [str(c) for c in choices]:
                        errors.append(f'{label} ({key}): default {item["default"]!r} not in choices')
                elif kind == 'bool':
                    if 'default' in item and not isinstance(item['default'], bool):
                        errors.append(f'{label} ({key}): "default" must be a boolean')
    raw_presets = meta.get('presets')
    if raw_presets is not None:
        if not isinstance(raw_presets, list):
            errors.append('mod.json "presets" must be a list')
        else:
            if not settings_keys:
                warnings.append('mod.json "presets" declared without "settings"')
            for idx, preset in enumerate(raw_presets):
                plabel = f'mod.json presets[{idx}]'
                if not isinstance(preset, dict):
                    errors.append(f'{plabel}: must be an object')
                    continue
                if not isinstance(preset.get('label'), str) or not preset['label'].strip():
                    errors.append(f'{plabel}: missing non-empty "label"')
                values = preset.get('values')
                if not isinstance(values, dict) or not values:
                    errors.append(f'{plabel}: "values" must be a non-empty object')
                    continue
                for vkey in values:
                    if vkey not in settings_keys:
                        errors.append(f'{plabel}: unknown setting key {vkey!r}')
    return settings_keys


def _validate_folder(folder, game_dir=None):
    errors, warnings = [], []
    folder = Path(folder)
    if not folder.is_dir():
        return {'ok': False, 'errors': [f'Not a directory: {folder}'], 'warnings': [], 'summary': {}}
    roots = mods.data_roots(game_dir)
    # Check mod.json
    settings_keys = set()
    meta_path = mods.child(folder, 'mod.json')
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
            if not isinstance(meta, dict):
                errors.append('mod.json must be a JSON object')
            else:
                settings_keys = _validate_mod_json(folder, meta, errors, warnings)
        except (OSError, ValueError) as err:
            errors.append(f'Invalid mod.json: {err}')
    # Reject symlinks/junctions anywhere inside the mod
    for directory, dirs, files in os.walk(folder, followlinks=False):
        dp = Path(directory)
        for name in [*dirs, *files]:
            entry = dp / name
            if mods._is_unsafe_link(entry):
                errors.append(f'Symlink/junction not allowed: {entry.relative_to(folder)}')
    # Check protected loose-file replacements
    try:
        for rel, _src in mods.mod_files(folder, game_dir):
            if rel.parts[0].casefold() in mods.PROTECTED:
                errors.append(f'Protected path not allowed: {rel}')
    except (OSError, ValueError) as err:
        errors.append(str(err))
    # Check textures/*.dds and textures/*.png
    tex_files = []
    try:
        tex_files = mods.texture_files(folder)
    except (OSError, ValueError) as err:
        errors.append(str(err))
    for tex in tex_files:
        if not HEX_HASH_RE.match(tex.name):
            warnings.append(f'textures/{tex.name}: name does not start with 16 hex digits')
        if tex.suffix.casefold() == '.png':
            try:
                from PIL import Image
                with Image.open(tex) as img:
                    w, h = img.size
                if w < 4 or h < 4 or w % 4 != 0 or h % 4 != 0:
                    errors.append(f'textures/{tex.name}: PNG dimensions {w}x{h} must be multiples of 4 and >= 4x4')
            except Exception as err:
                errors.append(f'textures/{tex.name}: invalid PNG ({err})')
        else:
            try:
                with open(tex, 'rb') as f:
                    if f.read(4) != b'DDS ':
                        errors.append(f'textures/{tex.name}: missing DDS header magic')
            except OSError as err:
                errors.append(f'textures/{tex.name}: {err}')
    # Check patches/*.xml and collect parameterised patch params
    xml_files = mods.patch_files(folder)
    patch_params = set()
    preset_params = set()
    for xml in xml_files:
        try:
            root = ET.parse(xml).getroot()
            for meta_el in root.iter('Metadata'):
                declared = (meta_el.get('Params') or '').split()
                if declared:
                    patch_params.update(declared)
                    if list(meta_el.iter('Preset')):
                        preset_params.update(declared)
        except (OSError, ET.ParseError) as err:
            errors.append(f'patches/{xml.name}: invalid XML: {err}')
    for skey in sorted(settings_keys - patch_params):
        warnings.append(f'mod.json setting {skey!r} is not referenced by any patches/*.xml Params=')
    for pkey in sorted(patch_params - preset_params - settings_keys):
        warnings.append(f'patches/*.xml param {pkey!r} has neither a <Preset> nor a mod.json settings entry')
    # Check linkdata slots
    ld_slots = []
    try:
        ld_slots = mods.linkdata_slots(folder)
    except (OSError, ValueError) as err:
        errors.append(str(err))
    seen_slots = set()
    idx_counts = {}
    if game_dir:
        gd = Path(game_dir)
        for i, name in enumerate(PACK_NAMES):
            idx_path = gd / f'{name}.IDX'
            if idx_path.is_file():
                idx_counts[i] = idx_path.stat().st_size // 32
    for pack_index, slot, path in ld_slots:
        pname = PACK_NAMES[pack_index]
        if (pack_index, slot) in seen_slots:
            warnings.append(f'linkdata/{pname}/{slot}: duplicated slot within mod ({path.name})')
        seen_slots.add((pack_index, slot))
        if pack_index in idx_counts and not (0 <= slot < idx_counts[pack_index]):
            errors.append(f'linkdata/{pname}/{slot}: slot out of range (0..{idx_counts[pack_index] - 1})')
        try:
            unpacked, flags = mods.detect_koei_compressed(path)
            if flags:
                blob = path.read_bytes()
                raw = dlc.linkdata_unpack(blob, unpacked, flags)
                if raw is None:
                    errors.append(f'linkdata/{pname}/{path.name}: failed to decompress Koei chunked-zlib stream')
                    continue
            else:
                raw = path.read_bytes()
            parts = dlc.split(raw)
            m1g_blob = None
            if parts and len(parts) >= 2 and parts[0][:4] == b'_M1G' and parts[1][:4] == b'GT1G':
                m1g_blob = parts[0]
                g1t = describe_g1t(parts[1])
                if g1t and g1t['platform'] not in (0, 11):
                    warnings.append(f'linkdata/{pname}/{path.name}: unusual G1T platform={g1t["platform"]}')
            elif raw[:4] == b'_M1G':
                m1g_blob = raw
            if m1g_blob is not None:
                max_bones = _max_m1g_palette_bones(m1g_blob)
                if max_bones > dlc.MAX_PS4_BONES:
                    errors.append(
                        f'linkdata/{pname}/{path.name}: bone palette has {max_bones} bones '
                        f'(exceeds PS4 {dlc.MAX_PS4_BONES}-bone palette limit; re-import via mod_tool.py import-dw8e)')
        except (OSError, ValueError, struct.error) as err:
            errors.append(f'linkdata/{pname}/{path.name}: {err}')
    # Check addcont/<16-char-label>/ independent DLC packs
    ac_dir = mods.child(folder, 'addcont')
    if ac_dir.is_dir():
        if mods._is_unsafe_link(ac_dir):
            errors.append('addcont: symlink/junction not allowed')
        else:
            for entry in sorted(ac_dir.iterdir(), key=lambda p: p.name.casefold()):
                if mods._is_unsafe_link(entry):
                    errors.append(f'addcont/{entry.name}: symlink/junction not allowed')
                    continue
                if not entry.is_dir():
                    continue
                if len(entry.name) != 16:
                    warnings.append(f'addcont/{entry.name}: folder name must be exactly 16 characters to be mounted')
                elif not (entry / 'USRDIR' / 'DLC' / 'INFO').is_dir():
                    warnings.append(f'addcont/{entry.name}: missing USRDIR/DLC/INFO directory')
    # Check tables/*.json declarative binary table patches
    try:
        tfiles = mods.table_patch_files(folder)
    except (OSError, ValueError) as err:
        errors.append(str(err))
        tfiles = []
    for tfile in tfiles:
        try:
            patch = mods.parse_table_patch(tfile)
        except (OSError, ValueError, struct.error) as err:
            errors.append(f'tables/{tfile.name}: {err}')
            continue
        pi, sl, pname = patch['pack_index'], patch['slot'], patch['pack_name']
        if pi in idx_counts and not (0 <= sl < idx_counts[pi]):
            errors.append(f'tables/{tfile.name}: {pname} slot {sl} out of range (0..{idx_counts[pi] - 1})')
        elif game_dir:
            base = mods._read_game_slot_unpacked(game_dir, pi, sl)
            if base is not None:
                for offset, payload, expect in patch['writes']:
                    end = offset + len(payload)
                    if end > len(base):
                        errors.append(f'tables/{tfile.name}: offset 0x{offset:x}+{len(payload)} exceeds slot size {len(base)}')
                    elif expect is not None and bytes(base[offset:end]) != expect:
                        warnings.append(f'tables/{tfile.name}: offset 0x{offset:x} expect bytes mismatch base slot')
    summary = mods.mod_summary(folder, game_dir)
    if not any(summary.values()):
        errors.append('No mod content found (expected linkdata/, textures/, patches/, or game folders)')
    return {'ok': not errors, 'errors': errors, 'warnings': warnings, 'summary': summary}


def cmd_validate(args):
    target = Path(args.mod)
    if target.is_file() and target.suffix.casefold() == '.zip':
        with tempfile.TemporaryDirectory(prefix='dw8xl-validate-') as tmp:
            try:
                with zipfile.ZipFile(target) as archive:
                    members = mods.zip_members(archive)
                    root = Path(tmp) / 'mod'
                    root.mkdir()
                    for info, rel in members:
                        dest = root / rel
                        if info.is_dir():
                            dest.mkdir(parents=True, exist_ok=True)
                        else:
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            with archive.open(info) as src, open(dest, 'wb') as out:
                                shutil.copyfileobj(src, out)
                result = _validate_folder(root, args.game)
            except (OSError, ValueError, zipfile.BadZipFile) as err:
                result = {'ok': False, 'errors': [str(err)], 'warnings': [], 'summary': {}}
    else:
        result = _validate_folder(target, args.game)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = 'OK' if result['ok'] else 'FAILED'
        print(f'Validate {target}: {status} {result["summary"]}')
        for e in result['errors']:
            print(f'  ERROR: {e}')
        for w in result['warnings']:
            print(f'  WARN:  {w}')
    return 0 if result['ok'] else 1


def dds_to_pc_g1t_entry(path):
    """Read a BC1 (DXT1) or BC3 (DXT5) .dds file into a steam_dlc PC GT1G texture tuple."""
    raw = Path(path).read_bytes()
    if len(raw) < 128 or raw[:4] != b'DDS ':
        raise ValueError(f'{path}: not a DDS file')
    height, width = struct.unpack_from('<II', raw, 12)
    mips = struct.unpack_from('<I', raw, 28)[0] or 1
    fourcc = raw[84:88]
    offset = 128
    if fourcc == b'DXT1':
        fmt = 0x06
    elif fourcc == b'DXT5':
        fmt = 0x08
    elif fourcc == b'DX10':
        if len(raw) < 148:
            raise ValueError(f'{path}: truncated DX10 DDS header')
        dxgi = struct.unpack_from('<I', raw, 128)[0]
        offset = 148
        if dxgi in (70, 71, 72):
            fmt = 0x06
        elif dxgi in (76, 77, 78):
            fmt = 0x08
        else:
            raise ValueError(f'{path}: unsupported DX10 format {dxgi} (expected BC1/BC3)')
    else:
        raise ValueError(f'{path}: unsupported DDS FourCC {fourcc!r} (expected DXT1/DXT5/DX10)')
    if width < 4 or height < 4 or (width & (width - 1)) or (height & (height - 1)):
        raise ValueError(f'{path}: dimensions {width}x{height} must be powers of two >= 4')
    w_log = int(math.log2(width))
    h_log = int(math.log2(height))
    if w_log > 15 or h_log > 15 or mips > 15:
        raise ValueError(f'{path}: dimensions or mip count out of G1T range')
    block_bytes = 8 if fmt == 0x06 else 16
    expected = 0
    for level in range(mips):
        lw = max(1, width >> level)
        lh = max(1, height >> level)
        expected += max(1, (lw + 3) // 4) * max(1, (lh + 3) // 4) * block_bytes
    pixels = raw[offset:offset + expected]
    if len(pixels) < expected:
        raise ValueError(f'{path}: expected {expected} texel bytes for {width}x{height} m{mips}, got {len(pixels)}')
    header = bytes((mips << 4, fmt, (h_log << 4) | w_log, 0)) + bytes.fromhex('00102110')
    return (0, header, b'', pixels)


def cmd_import_pc_model(args):
    """Wrap loose PC .g1m/_M1G + .dds files into a PS4-ready [_M1G, GT1G] container."""
    g1m = Path(args.g1m).read_bytes()
    if g1m[:4] != b'_M1G':
        raise ValueError(f'{args.g1m}: expected _M1G header (got {g1m[:4]!r})')
    textures = [dds_to_pc_g1t_entry(p) for p in args.dds]
    pc_g1t = dlc.write_textures(textures, platform=0)
    kind = None if args.kind == 'none' else args.kind
    out_m1g, out_g1t = dlc.convert_model(g1m, pc_g1t, kind)
    blob = dlc.join([out_m1g, out_g1t])
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    print(f'Imported PC model ({len(textures)} DDS, kind={kind}) -> {out} ({len(blob)} bytes)')
    return 0


def cmd_scan_update(args):
    """List files in <update_dir>/PATCH/DATA/ that shadow LINKDATA archive entries on 1.04."""
    patch_data = Path(args.update_dir) / 'PATCH' / 'DATA'
    if not patch_data.is_dir():
        raise FileNotFoundError(f'Missing {patch_data}')
    needle = (args.filter or '').casefold()
    entries = []
    for p in sorted(patch_data.iterdir(), key=lambda e: e.name.casefold()):
        if not p.is_file():
            continue
        if needle and needle not in p.name.casefold():
            continue
        entries.append({'name': p.name, 'size': p.stat().st_size, 'compressed': p.name.lower().endswith('.gz')})
    payload = {'path': str(patch_data), 'count': len(entries), 'files': entries}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f'{patch_data}: {len(entries)} file(s)')
        for item in entries:
            tag = ' [koei-gz]' if item['compressed'] else ''
            print(f'  {item["name"]} ({item["size"]} bytes){tag}')
    return 0


def _peek_slot_head(bin_f, offset, unpacked_size, stored_size, flags):
    if stored_size == 0 and unpacked_size == 0:
        return b''
    bin_f.seek(offset)
    if not flags:
        return bin_f.read(min(128, unpacked_size))
    head = bin_f.read(min(16, stored_size))
    if len(head) < 16:
        return b''
    chunk_size, count, _ = struct.unpack_from('<3I', head, 0)
    if chunk_size not in (0x10000, 0x40000) or not (0 < count < 200000):
        return b''
    data_off = (12 + 4 * count + 0x7f) & ~0x7f
    bin_f.seek(offset + data_off)
    chunk_head = bin_f.read(min(128, stored_size))
    if len(chunk_head) < 8:
        return b''
    try:
        return zlib.decompressobj().decompress(chunk_head[4:], 128)
    except zlib.error:
        return b''


def cmd_scan_slots(args):
    """Fast header scan over a range of LINKDATA*.IDX/BIN slots."""
    pack = parse_pack(args.pack)
    name = PACK_NAMES[pack]
    game_dir = Path(args.game_dir)
    idx_path = game_dir / f'{name}.IDX'
    bin_path = game_dir / f'{name}.BIN'
    if not idx_path.is_file() or not bin_path.is_file():
        raise FileNotFoundError(f'Missing {idx_path.name} or {bin_path.name} in {game_dir}')
    total_slots = idx_path.stat().st_size // 32
    start = max(0, args.start)
    end = total_slots if args.limit <= 0 else min(total_slots, start + args.limit)
    want_magic = args.magic.encode('ascii') if args.magic else None
    results = []
    with open(idx_path, 'rb') as idxf, open(bin_path, 'rb') as binf:
        for slot in range(start, end):
            idxf.seek(slot * 32)
            offset, unpacked, stored, flags = struct.unpack('<4Q', idxf.read(32))
            if unpacked == 0 and stored == 0:
                continue
            head = _peek_slot_head(binf, offset, unpacked, stored, flags)
            magic = head[:4]
            parts = []
            if len(head) >= 12:
                cnt, = struct.unpack_from('<I', head, 0)
                if 1 <= cnt <= 16 and 4 + 8 * cnt <= len(head):
                    for k in range(min(cnt, 4)):
                        poff, _psz = struct.unpack_from('<II', head, 4 + 8 * k)
                        if 0 <= poff < len(head) - 3:
                            parts.append(head[poff:poff + 4].decode('ascii', errors='replace').rstrip('\x00'))
            if want_magic and want_magic not in head[:64]:
                continue
            results.append({
                'slot': slot,
                'unpacked_size': unpacked,
                'stored_size': stored,
                'flags': flags,
                'magic': magic.decode('ascii', errors='replace').rstrip('\x00'),
                'parts': parts,
            })
    payload = {'pack': name, 'start': start, 'end': end, 'total_slots': total_slots, 'matches': results}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f'{name} slots {start}..{end - 1} / {total_slots}: {len(results)} match(es)')
        for r in results:
            extra = f' parts={r["parts"]}' if r['parts'] else ''
            print(f'  [{r["slot"]}] magic={r["magic"]!r} size={r["unpacked_size"]} flags={r["flags"]}{extra}')
    return 0


def cmd_conflicts(args):
    mods_dir = Path(args.mods_dir)
    config = Path(args.config) if args.config else None
    _, _, winners = mods.read_config(config) if config else ([], [], {})
    enabled = mods.selected(mods_dir, config, args.game)
    deps = mods.dependency_issues(mods_dir, enabled, args.game)
    found = [{'path': p, 'mods': owners, 'winner': mods.resolved_winner(p, owners, winners)}
             for p, owners in mods.conflicts(mods_dir, enabled, args.game)]
    payload = {'enabled': enabled, 'conflicts': found, 'dependency_issues': deps}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f'Enabled mods ({len(enabled)}): {", ".join(enabled) or "(none)"}')
        if deps['missing_requires']:
            print('Missing requires: ' + ', '.join(f'{m}->{d}' for m, d in deps['missing_requires']))
        if deps['cycles']:
            print('Dependency cycles: ' + ', '.join(deps['cycles']))
        if deps.get('declared_conflicts'):
            print('Declared conflicts: ' + ', '.join(f'{a}<->{b}' for a, b in deps['declared_conflicts']))
        if not found:
            print('No conflicts.')
        else:
            for item in found:
                print(f'  {item["path"]}: {" / ".join(item["mods"])} (winner: {item["winner"]})')
    return 0


def cmd_lookup(args):
    """Search the verified DW8XL officer & weapon LINKDATA slot catalog."""
    hits = slot_catalog.search(args.query, kind=args.kind)
    if args.json:
        print(json.dumps({'query': args.query, 'kind': args.kind, 'count': len(hits), 'matches': hits},
                         ensure_ascii=False, indent=2))
    else:
        if not hits:
            print(f'No matches for {args.query!r}.')
            return 0
        for e in hits:
            shadow = f'  [1.04 PATCH/DATA: {e["patch_104"]}]' if e['patch_104'] else ''
            extra = ''
            if len(e['all_slots']) > 1:
                others = ', '.join(f'{s}({p})' for s, p in e['all_slots'][1:])
                extra = f'  extra=[{others}]'
            print(f'{e["code"]} {e["zh"]} ({e["en"]}) -> {e["pack"]} slot {e["slot"]}{extra}{shadow}')
    return 0


def cmd_encode_dds(args):
    """Convert a .png/.jpg/.bmp/.tga/.webp image to a DX9 DXT5 (BC3) .dds texture."""
    out = Path(args.output)
    dds = dlc.encode_dds_bytes(args.input)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(dds)
    print(f'Encoded DDS (BC3/DXT5) -> {out} ({len(dds)} bytes)')
    return 0


def cmd_convert_audio(args):
    """Convert an .ogg (48 kHz stereo Vorbis), KOVS/_L1G, or ffmpeg-decodable audio file to a PS4 _L1G BGM slot."""
    import subprocess
    src = Path(args.input)
    if not src.is_file():
        raise FileNotFoundError(f'Audio file not found: {src}')
    ext = src.suffix.casefold()
    raw = src.read_bytes()
    if raw[:4] in (b'KOVS', b'_L1G'):
        slot_bytes = dlc.kovs_to_bgm_slot(raw)
    elif ext == '.ogg':
        slot_bytes = dlc.ogg_to_bgm_slot(raw, loop_sample=args.loop_sample)
    elif ext in ('.wav', '.mp3', '.flac', '.m4a', '.aac', '.opus'):
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            raise ValueError(
                f'Converting {ext} requires ffmpeg on PATH (or pass a 48 kHz stereo Vorbis .ogg file directly).'
            )
        with tempfile.TemporaryDirectory(prefix='dw8xl-audio-') as tmp:
            ogg_path = Path(tmp) / 'track.ogg'
            proc = subprocess.run(
                [ffmpeg, '-y', '-loglevel', 'error', '-i', str(src),
                 '-ar', '48000', '-ac', '2', '-c:a', 'libvorbis', '-q:a', '5', str(ogg_path)],
                capture_output=True, text=True,
            )
            if proc.returncode != 0 or not ogg_path.is_file():
                raise ValueError(f'ffmpeg conversion failed: {proc.stderr.strip() or proc.returncode}')
            slot_bytes = dlc.ogg_to_bgm_slot(ogg_path.read_bytes(), loop_sample=args.loop_sample)
    else:
        raise ValueError(f'Unsupported audio format {ext!r} (expected .ogg, .wav, .mp3, .flac, .m4a, KOVS, or _L1G)')
    final = slot_bytes if args.raw else pack_koei_bytes(slot_bytes)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(final)
    print(f'Converted audio ({len(slot_bytes)} raw -> {len(final)} bytes) -> {out}')
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)

    p = sub.add_parser('inspect', help='Inspect a LINKDATA slot (IDX record, container parts, G1M/G1T summary)')
    p.add_argument('game_dir')
    p.add_argument('pack', help='LINKDATA, LINKDATA1, LINKDATA2, or LINKDATA3')
    p.add_argument('slot', type=int)
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser('extract', help='Extract a LINKDATA slot to a file')
    p.add_argument('game_dir')
    p.add_argument('pack')
    p.add_argument('slot', type=int)
    p.add_argument('-o', '--output', required=True)
    p.add_argument('--raw', action='store_true', help='Keep compressed blob without unpacking')
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser('pack-koei', help='Compress a file into Koei chunked-zlib format')
    p.add_argument('input')
    p.add_argument('-o', '--output', required=True)
    p.add_argument('--chunk', default='0x40000', help='0x10000 or 0x40000 (default: 0x40000)')
    p.set_defaults(func=cmd_pack_koei)

    p = sub.add_parser('convert-steam', help='Convert a single Steam/PC DW8XL asset to PS4 format')
    p.add_argument('input')
    p.add_argument('-o', '--output', required=True)
    p.add_argument('--kind', choices=('none', 'officer', 'mount', 'weapon'), default='none')
    p.add_argument('--gamedata', help='PS4 GameData folder (for stage shaders/effects)')
    p.set_defaults(func=cmd_convert_steam)

    p = sub.add_parser('import-dw8e', help='Import a native PS4 DW8E model (e*.bin, .zip, or .g1m+.g1t folder)')
    p.add_argument('input', help='DW8E e*.bin, .g1m+.g1t directory, extraction root, or .zip archive')
    p.add_argument('-o', '--output', required=True)
    p.add_argument('--entry', help='Entry name or numeric ID inside a .zip or folder (e.g. e39860.bin or 39860)')
    p.add_argument('--kind', choices=('officer', 'mount', 'none'), default='officer')
    p.add_argument('--pack-koei', action='store_true', help='Compress output into Koei chunked-zlib format')
    p.add_argument('--allow-any-shader', action='store_true', help='Skip DW8XL PS4 shader whitelist check')
    p.set_defaults(func=cmd_import_dw8e)

    p = sub.add_parser('init', help='Scaffold a new DW8XL mod folder')
    p.add_argument('mod_dir')
    p.add_argument('--name', required=True)
    p.add_argument('--author', default='')
    p.add_argument('--version', default='1.0')
    p.add_argument('--desc', default='')
    p.set_defaults(func=cmd_init)

    p = sub.add_parser('pack', help='Validate and pack a mod folder into a distributable .zip archive')
    p.add_argument('mod_dir')
    p.add_argument('-o', '--output', required=True)
    p.add_argument('--no-validate', action='store_true', help='Skip validation before packing')
    p.add_argument('--game', help='PS4 GameData folder (enables slot range checks during validation)')
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser('validate', help='Validate a mod folder or .zip archive')
    p.add_argument('mod')
    p.add_argument('--game', help='PS4 GameData folder (enables slot range checks)')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser('conflicts', help='List enabled mods, dependency issues, and asset/slot conflicts')
    p.add_argument('mods_dir')
    p.add_argument('--config', help='Path to mods.json')
    p.add_argument('--game', help='PS4 GameData folder')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_conflicts)

    p = sub.add_parser('import-pc-model', help='Convert loose PC _M1G/.g1m + BC1/BC3 .dds into a PS4 model pack')
    p.add_argument('g1m', help='Path to loose PC _M1G / .g1m file')
    p.add_argument('dds', nargs='+', help='One or more BC1 (DXT1) / BC3 (DXT5) .dds files in texture order')
    p.add_argument('-o', '--output', required=True)
    p.add_argument('--kind', choices=('none', 'officer', 'mount', 'weapon'), default='none')
    p.set_defaults(func=cmd_import_pc_model)

    p = sub.add_parser('scan-update', help='List 1.04 UpdateData/PATCH/DATA files that shadow LINKDATA entries')
    p.add_argument('update_dir', help='Path to UpdateData folder')
    p.add_argument('--filter', help='Case-insensitive substring filter')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_scan_update)

    p = sub.add_parser('scan-slots', help='Scan LINKDATA*.IDX/BIN slot headers quickly')
    p.add_argument('game_dir')
    p.add_argument('pack')
    p.add_argument('--start', type=int, default=0)
    p.add_argument('--limit', type=int, default=64, help='Max slots to scan (0 = all)')
    p.add_argument('--magic', help='Filter by 4-byte magic inside the first 64 unpacked bytes')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_scan_slots)

    p = sub.add_parser('lookup', help='Look up officer/weapon LINKDATA slots by name, code, or slot number')
    p.add_argument('query', nargs='?', default='', help='Name (zh/en), code (U081/W081), faction, or slot number')
    p.add_argument('--kind', choices=('all', 'officer', 'weapon'), default='all')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_lookup)

    p = sub.add_parser('encode-dds', help='Convert a .png/.jpg/.bmp/.tga/.webp image into a DX9 BC3 (DXT5) .dds file')
    p.add_argument('input', help='Source image path (dimensions must be multiples of 4 and >= 4x4)')
    p.add_argument('-o', '--output', required=True)
    p.set_defaults(func=cmd_encode_dds)

    p = sub.add_parser('convert-audio', help='Convert .ogg / KOVS / _L1G (or .wav/.mp3/.flac via ffmpeg) to a PS4 _L1G BGM slot')
    p.add_argument('input', help='Source audio file path')
    p.add_argument('-o', '--output', required=True)
    p.add_argument('--loop-sample', type=int, default=0, help='Loop start position in samples (default: 0)')
    p.add_argument('--raw', action='store_true', help='Write uncompressed _L1G blob instead of Koei chunked-zlib')
    p.set_defaults(func=cmd_convert_audio)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError, IndexError, KeyError, struct.error, dlc.Unsupported) as err:
        print(f'mod_tool: {err}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
