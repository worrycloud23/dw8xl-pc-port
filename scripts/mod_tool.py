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
import re
import shutil
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mods  # noqa: E402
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


def cmd_init(args):
    target = Path(args.mod_dir)
    if target.exists() and any(target.iterdir()):
        raise ValueError(f'{target} already exists and is not empty')
    for sub in ('linkdata/LINKDATA1', 'textures', 'patches'):
        (target / sub).mkdir(parents=True, exist_ok=True)
    meta = {
        'name': args.name,
        'author': args.author,
        'version': args.version,
        'description': args.desc,
    }
    (target / 'mod.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n',
                                      encoding='utf-8', newline='\n')
    (target / 'README.md').write_text(
        f'# {args.name}\n\n{args.desc or "A DW8XL PC Port mod."}\n',
        encoding='utf-8', newline='\n')
    print(f'Created mod scaffold at {target}')
    return 0


def _validate_folder(folder, game_dir=None):
    errors, warnings = [], []
    folder = Path(folder)
    if not folder.is_dir():
        return {'ok': False, 'errors': [f'Not a directory: {folder}'], 'warnings': [], 'summary': {}}
    roots = mods.data_roots(game_dir)
    # Check mod.json
    meta_path = mods.child(folder, 'mod.json')
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
            if not isinstance(meta, dict):
                errors.append('mod.json must be a JSON object')
            elif 'url' in meta and meta['url'] and not str(meta['url']).lower().startswith(('http://', 'https://')):
                warnings.append('mod.json "url" should start with http:// or https://')
        except (OSError, ValueError) as err:
            errors.append(f'Invalid mod.json: {err}')
    # Reject symlinks/junctions anywhere inside the mod
    for directory, dirs, files in __import__('os').walk(folder, followlinks=False):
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
    # Check textures/*.dds
    tex_files = []
    try:
        tex_files = mods.texture_files(folder)
    except (OSError, ValueError) as err:
        errors.append(str(err))
    for tex in tex_files:
        if not HEX_HASH_RE.match(tex.name):
            warnings.append(f'textures/{tex.name}: name does not start with 16 hex digits')
        try:
            with open(tex, 'rb') as f:
                if f.read(4) != b'DDS ':
                    errors.append(f'textures/{tex.name}: missing DDS header magic')
        except OSError as err:
            errors.append(f'textures/{tex.name}: {err}')
    # Check patches/*.xml
    xml_files = mods.patch_files(folder)
    for xml in xml_files:
        try:
            ET.parse(xml)
        except (OSError, ET.ParseError) as err:
            errors.append(f'patches/{xml.name}: invalid XML: {err}')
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
            if parts and len(parts) >= 2 and parts[0][:4] == b'_M1G' and parts[1][:4] == b'GT1G':
                g1t = describe_g1t(parts[1])
                if g1t and g1t['platform'] not in (0, 11):
                    warnings.append(f'linkdata/{pname}/{path.name}: unusual G1T platform={g1t["platform"]}')
        except (OSError, ValueError, struct.error) as err:
            errors.append(f'linkdata/{pname}/{path.name}: {err}')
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
        if not found:
            print('No conflicts.')
        else:
            for item in found:
                print(f'  {item["path"]}: {" / ".join(item["mods"])} (winner: {item["winner"]})')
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
