#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native PS4 DW8E model indexing, validation, and 32-bone palette splitting for DW8XL."""
import os
import re
import struct
import zipfile
from collections import Counter, deque
from pathlib import Path

from koei_format import (
    ALLOWED_SLOTS, FLOAT2, FLOAT3, FLOAT4, MAX_PS4_BONES, PS4_SHADERS, SLOTS,
    Unsupported, check_numbers, drawn_meshes, join, join_geometry, join_model,
    model_parts, model_sections, split_geometry, unpack_koei, vertex_data,
)

# Verified 1-to-1 mapping from Steam mount DATA numbers to DW8E PS4 e*.bin numbers.
DW8E_MOUNT_MAP = {
    3950: 17990, 3951: 17980, 3952: 17984, 3953: 17982,
    3954: 17988, 3955: 17994, 3956: 17986, 3957: 17992,
}
DW8E_BIN_RE = re.compile(r'^e(\d+)\.bin$', re.IGNORECASE)
DW8E_DIR_RE = re.compile(r'^e(\d+)$', re.IGNORECASE)
DW8E_SHADER_REMAP = {'STD': 'PBB'}
MAX_SCAN_DEPTH = 4
MAX_SCAN_DIRS = 500
SKIP_DIR_NAMES = frozenset({
    '.git', '__pycache__', 'userdata', 'gamedata', 'updatedata',
    'node_modules', '.venv', 'venv',
})


def dw8e_number_for(steam_num, kind):
    """Return the DW8E PS4 e<num>.bin ID matching a Steam DW8XL DATA file number, or None."""
    if kind == 'mount':
        return DW8E_MOUNT_MAP.get(steam_num)
    if kind == 'officer':
        if 250 <= steam_num <= 4096:
            return steam_num * 2 + 35078
        if steam_num >= 11000:
            return steam_num * 2 + 14780
    return None


def _dw8e_id_from_member(name):
    norm = name.replace('\\', '/').rstrip('/')
    base = norm.rsplit('/', 1)[-1]
    match = DW8E_BIN_RE.match(base)
    if match:
        return int(match.group(1))
    return None


def _dw8e_pair_id(rel_path):
    parts = [p for p in rel_path.replace('\\', '/').split('/') if p]
    if len(parts) < 2:
        return None
    for parent in reversed(parts[:-1]):
        match = DW8E_DIR_RE.match(parent)
        if match:
            return int(match.group(1))
    return None


def _index_dw8e_zip(zip_path, found, priorities):
    try:
        with zipfile.ZipFile(zip_path) as zf:
            pair_map = {}
            for info in zf.infolist():
                if info.is_dir():
                    continue
                member = info.filename
                low = member.lower()
                dw8e_id = _dw8e_id_from_member(member)
                if dw8e_id is not None:
                    if priorities.get(dw8e_id, 99) > 2:
                        found[dw8e_id] = ('zip', str(zip_path), member)
                        priorities[dw8e_id] = 2
                    continue
                if low.endswith('.g1m') or low.endswith('.g1t'):
                    pid = _dw8e_pair_id(member)
                    if pid is not None:
                        ext = '.g1m' if low.endswith('.g1m') else '.g1t'
                        pair_map.setdefault(pid, {}).setdefault(ext, []).append(member)
            for pid, items in pair_map.items():
                if len(items.get('.g1m', ())) == 1 and len(items.get('.g1t', ())) == 1:
                    if priorities.get(pid, 99) > 4:
                        found[pid] = ('zip_pair', str(zip_path), items['.g1m'][0], items['.g1t'][0])
                        priorities[pid] = 4
    except (OSError, zipfile.BadZipFile):
        return


def index_dw8e_source(path):
    """Index a DW8E PS4 DLC extraction folder or .zip into {dw8e_num: picklable_locator}.

    Locator priority (highest first):
      1. ('file', bin_path)
      2. ('zip', zip_path, bin_member)
      3. ('pair', g1m_path, g1t_path)
      4. ('zip_pair', zip_path, g1m_member, g1t_member)
    """
    if not path:
        return {}
    root = Path(path)
    if not root.exists():
        return {}
    found = {}
    priorities = {}
    if root.is_file():
        if root.suffix.lower() == '.zip':
            _index_dw8e_zip(root, found, priorities)
        else:
            match = DW8E_BIN_RE.match(root.name)
            if match:
                dw8e_id = int(match.group(1))
                found[dw8e_id] = ('file', str(root))
        return found

    queue = deque([(root, 0)])
    visited = set()
    dirs_visited = 0
    while queue and dirs_visited < MAX_SCAN_DIRS:
        folder, depth = queue.popleft()
        try:
            st = os.stat(folder)
            dir_key = (st.st_dev, st.st_ino) if st.st_ino else os.path.normcase(os.path.realpath(folder))
        except OSError:
            continue
        if dir_key in visited:
            continue
        visited.add(dir_key)
        dirs_visited += 1

        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name.casefold())
        except OSError:
            continue

        for entry in entries:
            try:
                is_link = entry.is_symlink()
                if is_link:
                    continue
                is_file = entry.is_file(follow_symlinks=False)
                is_dir = False if is_file else entry.is_dir(follow_symlinks=False)
            except OSError:
                continue

            if is_file:
                low = entry.name.lower()
                if low.endswith('.zip'):
                    _index_dw8e_zip(Path(entry.path), found, priorities)
                else:
                    match = DW8E_BIN_RE.match(entry.name)
                    if match:
                        dw8e_id = int(match.group(1))
                        if priorities.get(dw8e_id, 99) > 1:
                            found[dw8e_id] = ('file', entry.path)
                            priorities[dw8e_id] = 1
            elif is_dir:
                match = DW8E_DIR_RE.match(entry.name)
                if match:
                    dw8e_id = int(match.group(1))
                    if priorities.get(dw8e_id, 99) > 3:
                        try:
                            with os.scandir(entry.path) as sub_it:
                                sub_files = [
                                    s.path for s in sub_it
                                    if not s.is_symlink() and s.is_file(follow_symlinks=False)
                                ]
                        except OSError:
                            continue
                        g1ms = [p for p in sub_files if p.lower().endswith('.g1m')]
                        g1ts = [p for p in sub_files if p.lower().endswith('.g1t')]
                        if len(g1ms) == 1 and len(g1ts) == 1:
                            found[dw8e_id] = ('pair', g1ms[0], g1ts[0])
                            priorities[dw8e_id] = 3
                    continue
                if entry.name.casefold() in SKIP_DIR_NAMES:
                    continue
                if depth < MAX_SCAN_DEPTH:
                    queue.append((Path(entry.path), depth + 1))
    return found


def summarize_dw8e_source(path):
    """Fast count summary of a DW8E PS4 DLC source folder or .zip."""
    idx = index_dw8e_source(path)
    costumes = sum(1 for k in idx if k >= 30000)
    mounts = sum(1 for k in idx if k < 30000)
    return {'total': len(idx), 'costumes': costumes, 'mounts': mounts}


def validate_ps4_model(data, kind=None, allow_any_shader=False):
    """Validate that a [_M1G, GT1G] container is native PS4 format compatible with DW8XL."""
    parts = model_parts(data)
    if parts is None:
        raise Unsupported('not a single-model container')
    m1g, g1t = parts[0], parts[1]
    if len(g1t) < 28 or g1t[:4] != b'GT1G':
        raise Unsupported('missing GT1G texture pack')
    _size, table, count, platform = struct.unpack_from('<4I', g1t, 8)
    if platform != 11:
        raise Unsupported('G1T platform %d != 11' % platform)
    if count > 256 or table + 4 * count > len(g1t):
        raise Unsupported('invalid G1T texture table')
    if kind in ALLOWED_SLOTS:
        allowed_layouts = ALLOWED_SLOTS[kind]
        matching = [exp for exp in allowed_layouts if len(exp) == count]
        if not matching:
            sizes = '/'.join(str(len(exp)) for exp in allowed_layouts)
            raise Unsupported('G1T slot count %d not in (%s)' % (count, sizes))
        got_layouts = []
        for k in range(count):
            rel, = struct.unpack_from('<I', g1t, table + 4 * k)
            off = table + rel
            if off + 8 > len(g1t):
                raise Unsupported('truncated G1T texture header')
            hdr = g1t[off:off + 8]
            got_layouts.append((hdr[2] & 0x0f, hdr[2] >> 4, hdr[0] >> 4))
        got_tuple = tuple(got_layouts)
        if got_tuple not in matching:
            expected = matching[0]
            for k, (got, exp) in enumerate(zip(got_layouts, expected)):
                if got != exp:
                    raise Unsupported('G1T slot %d layout %s != %s' % (k, got, exp))
            raise Unsupported('G1T layout does not match allowed PS4 layouts')
    _, sections, _ = model_sections(m1g)
    gm_count = 0
    for sec in sections:
        if sec[:4] != b'GM1G':
            continue
        gm_count += 1
        if len(sec) < 48 or sec[12:16] != b'PS4\x00':
            raise Unsupported('GM1G is not PS4 platform')
        check_numbers(sec, count)
        gparts, _ = split_geometry(sec)
        pmap = {p[0]: p for p in gparts}
        if not allow_any_shader and 0x10009 in pmap:
            for _, shader, _ in drawn_meshes(pmap):
                if shader not in PS4_SHADERS:
                    raise Unsupported('unsupported PS4 shader ' + shader)
    if gm_count == 0:
        raise Unsupported('missing GM1G section')
    return data


def split_bone_palettes(m1g, max_bones=MAX_PS4_BONES):
    """Split any GM1G skinned submesh whose 0x10006 bone palette exceeds max_bones into
    <= max_bones submeshes, preserving all vertex attributes, shaders, and shadow passes.
    DW8E allows >32 bones per submesh while DW8XL PS4's skinning CB holds at most 32."""
    start, sections, end = model_sections(m1g)
    changed = False
    gm_fm1g_counts = None
    new_sections = []
    for sec in sections:
        if sec[:4] != b'GM1G':
            new_sections.append(sec)
            continue
        parts, tail = split_geometry(sec)
        pmap = {p[0]: p for p in parts}
        if 0x10006 not in pmap:
            new_sections.append(sec)
            continue
        bp_data = pmap[0x10006][2]
        at = 0
        palettes = []
        for _ in range(pmap[0x10006][1]):
            cnt, = struct.unpack_from('<I', bp_data, at)
            at += 4
            palettes.append([bp_data[at + 12 * k:at + 12 * (k + 1)] for k in range(cnt)])
            at += 12 * cnt
        if all(len(p) <= max_bones for p in palettes):
            new_sections.append(sec)
            continue

        buffers, layouts = vertex_data(pmap)
        ib_data = pmap[0x10007][2]
        at = 0
        ib_entries = []
        for _ in range(pmap[0x10007][1]):
            cnt, bitwidth, u2 = struct.unpack_from('<3I', ib_data, at)
            if bitwidth == 16:
                fmt = '<%dH' % cnt
            elif bitwidth == 32:
                fmt = '<%dI' % cnt
            else:
                raise Unsupported('index buffer bit width %d' % bitwidth)
            ib_entries.append((bitwidth, u2, struct.unpack_from(fmt, ib_data, at + 12)))
            at += 12 + cnt * (bitwidth // 8)
            if at % 4:
                at += 4 - (at % 4)
        submeshes = [list(struct.unpack_from('<14I', pmap[0x10008][2], 56 * k))
                     for k in range(pmap[0x10008][1])]

        vb_use = Counter(b for s in submeshes for b in layouts[s[1]][0])
        layout_use = Counter(s[1] for s in submeshes)
        pal_use = Counter(s[2] for s in submeshes)
        ib_use = Counter(s[7] for s in submeshes)

        new_submeshes = list(submeshes)
        id_remap = {i: [i] for i in range(len(submeshes))}
        for sm_idx, sm in enumerate(submeshes):
            old_pal = palettes[sm[2]]
            if len(old_pal) <= max_bones:
                continue
            if sm[9] != 3:
                raise Unsupported('unsupported primitive type %d for bone palette split' % sm[9])
            used, attrs = layouts[sm[1]]
            if len(used) != 1:
                raise Unsupported('unsupported multi-buffer layout for bone palette split')
            bi_attrs = [a for a in attrs if a[3] == 2]
            bw_attrs = [a for a in attrs if a[3] == 1]
            if len(bi_attrs) != 1 or bi_attrs[0][2] != 5:
                raise Unsupported('unsupported BLENDINDICES attribute for bone palette split')
            if len(bw_attrs) != 1 or bw_attrs[0][2] not in (FLOAT2, FLOAT3, FLOAT4):
                raise Unsupported('unsupported BLENDWEIGHTS attribute for bone palette split')
            bi_off = bi_attrs[0][1]
            bw_off, bw_type = bw_attrs[0][1], bw_attrs[0][2]
            vb_hdr, vb_bytes = buffers[used[0]]
            stride = vb_hdr[1]
            _ib_bw, ib_u2, ib_all = ib_entries[sm[7]]
            sm_ib = ib_all[sm[12]:sm[12] + sm[13]]
            if len(sm_ib) % 3 != 0:
                raise Unsupported('triangle list index count not divisible by 3')

            v_bones, v_slots, v_inds = {}, {}, {}
            for vi in set(sm_ib):
                base = stride * vi
                if bw_type == FLOAT2:
                    w0, w1 = struct.unpack_from('<2f', vb_bytes, base + bw_off)
                    ws = (w0, w1, max(0.0, 1.0 - w0 - w1), 0.0)
                    n_slots = 3
                elif bw_type == FLOAT3:
                    w0, w1, w2 = struct.unpack_from('<3f', vb_bytes, base + bw_off)
                    ws = (w0, w1, w2, max(0.0, 1.0 - w0 - w1 - w2))
                    n_slots = 4
                else:
                    ws = struct.unpack_from('<4f', vb_bytes, base + bw_off)
                    n_slots = 4
                inds = struct.unpack_from('<4B', vb_bytes, base + bi_off)
                slots = tuple(k for k in range(n_slots) if ws[k] > 1e-5) or (0,)
                for k in slots:
                    if inds[k] % 3 != 0 or inds[k] // 3 >= len(old_pal):
                        raise Unsupported('invalid bone index %d for palette size %d' % (inds[k], len(old_pal)))
                v_bones[vi] = frozenset(inds[k] // 3 for k in slots)
                v_slots[vi] = slots
                v_inds[vi] = inds

            chunks = []
            for t in range(0, len(sm_ib), 3):
                a, b, c = sm_ib[t], sm_ib[t + 1], sm_ib[t + 2]
                tb = v_bones[a] | v_bones[b] | v_bones[c]
                if len(tb) > max_bones:
                    raise Unsupported('single triangle exceeds %d-bone limit' % max_bones)
                best_idx = -1
                best_cost = max_bones + 1
                for ci, (cb, _ctris) in enumerate(chunks):
                    if tb <= cb:
                        best_idx = ci
                        best_cost = 0
                        break
                    union_len = len(cb | tb)
                    if union_len <= max_bones:
                        cost = union_len - len(cb)
                        if cost < best_cost:
                            best_cost = cost
                            best_idx = ci
                if best_idx >= 0:
                    chunks[best_idx][0].update(tb)
                    chunks[best_idx][1].append((a, b, c))
                else:
                    chunks.append([set(tb), [(a, b, c)]])

            # Replace chunk 0 in-place (when unshared) and append chunks 1..K so untouched
            # entries — including NUNO cloth partner palettes at pal_idx + 1 — never shift.
            new_ids_for_sm = []
            for ci, (chunk_bones, chunk_tris) in enumerate(chunks):
                bone_list = sorted(chunk_bones)
                bone_map = {old_b: new_i * 3 for new_i, old_b in enumerate(bone_list)}
                old_to_new = {}
                new_vb_rows = []
                new_ib_vals = []
                for tri in chunk_tris:
                    for vi in tri:
                        ni = old_to_new.get(vi)
                        if ni is None:
                            ni = len(old_to_new)
                            old_to_new[vi] = ni
                            base = stride * vi
                            row = bytearray(vb_bytes[base:base + stride])
                            inds = v_inds[vi]
                            slots = v_slots[vi]
                            row[bi_off:bi_off + 4] = bytes(
                                bone_map[inds[k] // 3] if k in slots else 0 for k in range(4))
                            new_vb_rows.append(bytes(row))
                        new_ib_vals.append(ni)
                if len(old_to_new) > 65535:
                    raise Unsupported('split chunk exceeds 16-bit vertex index limit')
                new_vb_entry = [(vb_hdr[0], stride, len(old_to_new), vb_hdr[3]), b''.join(new_vb_rows)]
                new_ib_entry = (16, ib_u2, tuple(new_ib_vals))
                new_pal_entry = [old_pal[b] for b in bone_list]
                if ci == 0:
                    if vb_use[used[0]] == 1:
                        new_vb_idx = used[0]
                        buffers[new_vb_idx] = new_vb_entry
                    else:
                        new_vb_idx = len(buffers)
                        buffers.append(new_vb_entry)
                    if layout_use[sm[1]] == 1 and new_vb_idx == used[0]:
                        new_layout_idx = sm[1]
                    else:
                        new_layout_idx = len(layouts)
                        layouts.append(((new_vb_idx,), list(attrs)))
                    if ib_use[sm[7]] == 1:
                        new_ib_idx = sm[7]
                        ib_entries[new_ib_idx] = new_ib_entry
                    else:
                        new_ib_idx = len(ib_entries)
                        ib_entries.append(new_ib_entry)
                    if pal_use[sm[2]] == 1:
                        new_pal_idx = sm[2]
                        palettes[new_pal_idx] = new_pal_entry
                    else:
                        new_pal_idx = len(palettes)
                        palettes.append(new_pal_entry)
                    nsm = list(sm)
                    nsm[1] = new_layout_idx
                    nsm[2] = new_pal_idx
                    nsm[7] = new_ib_idx
                    nsm[10] = 0
                    nsm[11] = len(old_to_new)
                    nsm[12] = 0
                    nsm[13] = len(new_ib_vals)
                    new_submeshes[sm_idx] = nsm
                    new_ids_for_sm.append(sm_idx)
                else:
                    new_vb_idx = len(buffers)
                    buffers.append(new_vb_entry)
                    new_layout_idx = len(layouts)
                    layouts.append(((new_vb_idx,), list(attrs)))
                    new_ib_idx = len(ib_entries)
                    ib_entries.append(new_ib_entry)
                    new_pal_idx = len(palettes)
                    palettes.append(new_pal_entry)
                    nsm = list(sm)
                    nsm[1] = new_layout_idx
                    nsm[2] = new_pal_idx
                    nsm[7] = new_ib_idx
                    nsm[10] = 0
                    nsm[11] = len(old_to_new)
                    nsm[12] = 0
                    nsm[13] = len(new_ib_vals)
                    new_ids_for_sm.append(len(new_submeshes))
                    new_submeshes.append(nsm)
            id_remap[sm_idx] = new_ids_for_sm

        pmap[0x10004][1:] = [len(buffers), b''.join(struct.pack('<4I', *h) + v for h, v in buffers)]
        pmap[0x10005][1:] = [len(layouts), b''.join(
            struct.pack('<I%dII' % len(used), len(used), *used, len(attrs)) +
            b''.join(struct.pack('<4H', *a) for a in attrs) for used, attrs in layouts)]
        pmap[0x10006][1:] = [len(palettes), b''.join(
            struct.pack('<I', len(pal)) + b''.join(pal) for pal in palettes)]
        ib_chunks = []
        for bitwidth, u2, vals in ib_entries:
            fmt = '<%dH' if bitwidth == 16 else '<%dI'
            raw_vals = struct.pack(fmt % len(vals), *vals)
            pad = bytes(-len(raw_vals) & 3)
            ib_chunks.append(struct.pack('<3I', len(vals), bitwidth, u2) + raw_vals + pad)
        pmap[0x10007][1:] = [len(ib_entries), b''.join(ib_chunks)]
        pmap[0x10008][1:] = [len(new_submeshes), b''.join(struct.pack('<14I', *s) for s in new_submeshes)]

        groups = pmap[0x10009][2]
        gat = 0
        rebuilt_groups = []
        mesh_count = 0
        id_sum = 0
        for _ in range(pmap[0x10009][1]):
            hdr_bytes = groups[gat:gat + 36]
            hdr = struct.unpack_from('<9I', groups, gat)
            gat += 36
            rebuilt_groups.append(hdr_bytes)
            for _ in range(hdr[3] + hdr[4]):
                mesh_count += 1
                prefix = groups[gat:gat + 24]
                old_num, = struct.unpack_from('<I', groups, gat + 24)
                old_ids = struct.unpack_from('<%dI' % max(old_num, 1), groups, gat + 28)
                gat += 28 + 4 * max(old_num, 1)
                if old_num == 0:
                    id_sum += 1
                    rebuilt_groups.append(prefix + struct.pack('<II', 0, old_ids[0]))
                else:
                    expanded = [nid for oid in old_ids for nid in id_remap[oid]]
                    id_sum += len(expanded)
                    rebuilt_groups.append(prefix + struct.pack('<I', len(expanded)) +
                                          struct.pack('<%dI' % len(expanded), *expanded))
        pmap[0x10009][2] = b''.join(rebuilt_groups)

        gm_fm1g_counts = (
            len(buffers), len(layouts), sum(len(u) for u, _ in layouts),
            len(palettes), sum(len(p) for p in palettes),
            len(ib_entries), len(new_submeshes), len(new_submeshes),
            pmap[0x10009][1], mesh_count, id_sum,
        )
        new_sections.append(join_geometry(sec, parts, tail))
        changed = True
    if changed and gm_fm1g_counts is not None:
        for idx_s, sec in enumerate(new_sections):
            if sec[:4] == b'FM1G' and len(sec) >= 96:
                fm_buf = bytearray(sec)
                struct.pack_into('<11I', fm_buf, 52, *gm_fm1g_counts)
                new_sections[idx_s] = bytes(fm_buf)
                break
    return join_model(start, new_sections, end) if changed else m1g


def remap_dw8e_shaders(m1g):
    """Rewrite DW8E-only shader names (e.g. 'STD') to equivalent PS4 DW8XL names ('PBB')."""
    start, sections, end = model_sections(m1g)
    changed = False
    new_sections = []
    for sec in sections:
        if sec[:4] != b'GM1G':
            new_sections.append(sec)
            continue
        parts, tail = split_geometry(sec)
        pmap = {p[0]: p for p in parts}
        if 0x10009 not in pmap:
            new_sections.append(sec)
            continue
        groups = bytearray(pmap[0x10009][2])
        sec_changed = False
        for at, shader, _ in drawn_meshes(pmap):
            mapped = DW8E_SHADER_REMAP.get(shader)
            if mapped:
                groups[at:at + 16] = mapped.encode('ascii').ljust(16, b'\0')
                sec_changed = True
        if sec_changed:
            pmap[0x10009][2] = bytes(groups)
            new_sections.append(join_geometry(sec, parts, tail))
            changed = True
        else:
            new_sections.append(sec)
    return join_model(start, new_sections, end) if changed else m1g


def load_dw8e_model(locator, kind=None, allow_any_shader=False):
    """Load, unpack (if needed), assemble, remap shaders, validate, and bone-split a native PS4 DW8E model."""
    tag = locator[0]
    if tag == 'file':
        data = unpack_koei(Path(locator[1]).read_bytes())
    elif tag == 'zip':
        with zipfile.ZipFile(locator[1]) as zf:
            data = unpack_koei(zf.read(locator[2]))
    elif tag == 'pair':
        data = join([Path(locator[1]).read_bytes(), Path(locator[2]).read_bytes()], align=16)
    elif tag == 'zip_pair':
        with zipfile.ZipFile(locator[1]) as zf:
            data = join([zf.read(locator[2]), zf.read(locator[3])], align=16)
    else:
        raise Unsupported('unknown DW8E locator type %r' % (tag,))
    parts = model_parts(data)
    if parts is not None:
        remapped_m1g = remap_dw8e_shaders(parts[0])
        if remapped_m1g is not parts[0]:
            data = join([remapped_m1g, *parts[1:]], align=16)
    data = validate_ps4_model(data, kind=kind, allow_any_shader=allow_any_shader)
    parts = model_parts(data)
    fixed_m1g = split_bone_palettes(parts[0], max_bones=MAX_PS4_BONES)
    if fixed_m1g is not parts[0]:
        data = join([fixed_m1g, *parts[1:]], align=16)
    return data
