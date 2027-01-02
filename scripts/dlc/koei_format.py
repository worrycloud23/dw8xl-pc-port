#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Low-level Koei container, G1T, G1M, and chunked-zlib primitives for DW8XL PS4 / Steam assets."""
import struct
import zlib

FLOAT2, FLOAT3, FLOAT4 = 1, 2, 3

# The game loads these packs into textures it made beforehand and checks nothing: another size,
# number of levels or number of textures breaks its memory (a crash or a freeze, often later).
# (log2 of the width, log2 of the height, levels) of each texture, as in all of its own packs.
SLOTS = {
    'officer': ((11, 11, 10), (11, 11, 10), (10, 10, 9), (11, 11, 10), (10, 9, 1), (10, 10, 9)),
    'mount': ((11, 11, 10),) * 4,
    'weapon': ((9, 9, 8),) * 4,
}
# Verified native PS4 layouts allowed when importing/passing through DW8E models.
# Dian Wei (U001), Zhang Fei (U012), Lu Bu (U016), and Han Dang (U070) have a 7th 2048x2048 BC1 slot.
ALLOWED_SLOTS = {
    'officer': (SLOTS['officer'], SLOTS['officer'] + ((11, 11, 10),)),
    'mount': (SLOTS['mount'],),
    'weapon': (SLOTS['weapon'],),
}
# Native PS4 shaders verified present in both DW8XL 1.00 and 1.04 eboots.
PS4_SHADERS = frozenset((
    'PBB', 'PBB-AN', 'PBAS-AN', 'PBB-ANbSss', 'PBB-ANSss',
    'PBB-ACN', 'PBAS-ACN', 'PBB-ACcrNbSss', 'THAIR', 'SMTHAIR',
))
# DW8XL PS4's skinning constant buffer holds at most 32 bone matrices per draw call.
MAX_PS4_BONES = 32
# Item numbers of the INFO files whose models go there; the other models may have any size.
ITEM_KINDS = ((0xfa, 0x5c9, 'officer'), (0xa65, 0x1214, 'officer'),
              (0x5ca, 0x5e7, 'mount'), (0x1215, 0x1228, 'mount'),
              (0x776, 0x935, 'weapon'), (0x1447, 0x17b3, 'weapon'))


class Unsupported(Exception):
    pass


def split(data):
    """The parts of a container (count, then offset and size of each), or None."""
    if len(data) < 12:
        return None
    count, = struct.unpack_from('<I', data)
    if not 0 < count < 5000 or 4 + 8 * count > len(data):
        return None
    parts, end = [], 4 + 8 * count
    for k in range(count):
        offset, size = struct.unpack_from('<II', data, 4 + 8 * k)
        if size and (offset < end or offset + size > len(data)):
            return None
        parts.append(data[offset:offset + size])
        end = offset if size else end
    return parts


def split_tolerant(data, max_overshoot=64):
    """Splits a container like split(), allowing up to `max_overshoot` bytes of missing trailing
    alignment padding on the last non-empty entry (seen in some Steam DLC packs, e.g. D03946T)."""
    parts = split(data)
    if parts is not None:
        return parts
    if len(data) < 20:
        return None
    count, = struct.unpack_from('<I', data)
    if not (2 <= count <= 16 and 4 + 8 * count <= len(data)):
        return None
    table = [struct.unpack_from('<II', data, 4 + 8 * k) for k in range(count)]
    end = 4 + 8 * count
    last = max((k for k, (_, size) in enumerate(table) if size), default=-1)
    if last < 1:
        return None
    for k, (offset, size) in enumerate(table):
        if not size:
            continue
        if offset < end or offset >= len(data):
            return None
        overshoot = offset + size - len(data)
        if overshoot > 0 and (k != last or overshoot > max_overshoot):
            return None
        end = offset
    raw = []
    for offset, size in table:
        if not size:
            raw.append(b'')
        else:
            chunk = data[offset:min(offset + size, len(data))]
            raw.append(chunk + bytes(size - len(chunk)))
    return raw


def join(parts, like=None, align=None):
    """A container of these parts. like: the container they come from; when all its parts start at
    multiples of 16, so do the new ones (the game reads some of them with aligned instructions).
    align: explicit alignment step (e.g. 16)."""
    step = align if align is not None else 1
    if align is None and like is not None:
        count, = struct.unpack_from('<I', like)
        table = [struct.unpack_from('<II', like, 4 + 8 * k) for k in range(count)]
        if all(offset % 16 == 0 for offset, size in table if size):
            step = 16
    at = 4 + 8 * len(parts)
    table, body = [struct.pack('<I', len(parts))], []
    for part in parts:
        gap = -at % step if part else 0
        body += [bytes(gap), part]
        table.append(struct.pack('<II', at + gap, len(part)))
        at += gap + len(part)
    return b''.join(table + body)


def holds(data, magics, depth=0):
    """Whether the file, or a part of it, starts with one of these."""
    return data[:4] in magics or depth < 3 and any(
        holds(p, magics, depth + 1) for p in split(data) or ())


def model_parts(data):
    """[_M1G, GT1G, ...] for a single-model container (allowing extra non-model parts and up to 64 bytes
    of missing trailing padding on the last non-empty entry), or None."""
    parts = split_tolerant(data)
    if not parts or len(parts) < 2 or parts[0][:4] != b'_M1G' or parts[1][:4] != b'GT1G':
        return None
    if any(holds(p, (b'_M1G', b'GT1G')) for p in parts[2:]):
        return None
    return parts


def read_textures(g1t):
    """[(flag word, 8-byte header, extra header, pixels)]"""
    size, table, count, platform = struct.unpack_from('<4I', g1t, 8)
    if platform:
        raise Unsupported('textures are not in the PC layout')
    offsets = [table + o for o in struct.unpack_from('<%dI' % count, g1t, table)] + [size]
    result = []
    for k in range(count):
        start = offsets[k]
        extra = struct.unpack_from('<I', g1t, start + 8)[0] if g1t[start + 7] & 0x10 else 0
        result.append((struct.unpack_from('<I', g1t, 28 + 4 * k)[0], g1t[start:start + 8],
                       g1t[start + 8:start + 8 + extra], g1t[start + 8 + extra:offsets[k + 1]]))
    return result


def write_textures(textures, platform=0):
    """platform 0: rows of blocks, which the game rearranges; 11: already arranged."""
    count = len(textures)
    records = bytes.fromhex('030002000100000001000000') * sum(t[1][3] >> 4 for t in textures)
    table = 28 + 4 * count
    offset, offsets, body = 4 * count + len(records), [], [records]
    for _, header, extra, pixels in textures:
        offsets.append(offset)
        body += [header, extra, pixels]
        offset += len(header) + len(extra) + len(pixels)
    return b''.join([b'GT1G0600', struct.pack('<5I', table + offset, table, count, platform, len(records)),
                     struct.pack('<%dI' % count, *(t[0] for t in textures)),
                     struct.pack('<%dI' % count, *offsets)] + body)


def split_geometry(section):
    """[[number, entries, data]] of a GM1G section, and what follows them."""
    parts, at = [], 48
    for _ in range(struct.unpack_from('<I', section, 44)[0]):
        number, size, entries = struct.unpack_from('<III', section, at)
        parts.append([number, entries, section[at + 12:at + size]])
        at += size
    return parts, section[at:]


def join_geometry(section, parts, tail):
    """The PS4 section with these parts; section: the original one, for its start."""
    out = bytearray(section[:44] + struct.pack('<I', len(parts)) + b''.join(
        struct.pack('<III', number, 12 + len(data), entries) + data for number, entries, data in parts) + tail)
    struct.pack_into('<I', out, 8, len(out))
    out[12:16] = b'PS4\0'
    return bytes(out)


def texture_sets(part):
    """The textures of each set: [(number, coordinates, use, layer, 4, 4)]"""
    blocks, at, data = [], 0, part[0x10002][2]
    for _ in range(part[0x10002][1]):
        number, = struct.unpack_from('<I', data, at + 4)
        blocks.append([struct.unpack_from('<6H', data, at + 16 + 12 * k) for k in range(number)])
        at += 16 + 12 * number
    return blocks


def pack_sets(sets):
    return b''.join(struct.pack('<4I', 0, len(entries), 1, 1) +
                    b''.join(struct.pack('<6H', *e) for e in entries) for entries in sets)


def drawn_meshes(part):
    """[(offset of the shader name, name, submeshes)] of the mesh groups; not the shadow passes."""
    groups, at, result = part[0x10009][2], 0, []
    for _ in range(part[0x10009][1]):
        header = struct.unpack_from('<9I', groups, at)
        at += 36
        for _ in range(header[3] + header[4]):
            name = bytes(groups[at:at + 16]).split(b'\0')[0].decode('latin1')
            number, = struct.unpack_from('<I', groups, at + 24)
            if name not in ('SHADOW', 'SDCTH'):
                result.append((at, name, struct.unpack_from('<%dI' % number, groups, at + 28)))
            at += 28 + 4 * max(number, 1)
    return result


def vertex_data(part):
    """[(header, vertices)] and [(buffers used, [(buffer, offset, type, semantic)])]"""
    buffers, at, data = [], 0, part[0x10004][2]
    for _ in range(part[0x10004][1]):
        header = struct.unpack_from('<4I', data, at)
        size = header[1] * header[2]
        buffers.append([header, data[at + 16:at + 16 + size]])
        at += 16 + size
    layouts, at, data = [], 0, part[0x10005][2]
    for _ in range(part[0x10005][1]):
        number, = struct.unpack_from('<I', data, at)
        used = struct.unpack_from('<%dI' % number, data, at + 4)
        at += 4 + 4 * number
        number, = struct.unpack_from('<I', data, at)
        layouts.append((used, [struct.unpack_from('<4H', data, at + 4 + 8 * k) for k in range(number)]))
        at += 4 + 8 * number
    return buffers, layouts


def index_buffers(part):
    """Parsed index buffers of part[0x10007], or None when the section has no index buffer part."""
    if 0x10007 not in part:
        return None
    buffers, at, data = [], 0, part[0x10007][2]
    for _ in range(part[0x10007][1]):
        count, bitwidth, _ = struct.unpack_from('<3I', data, at)
        if bitwidth == 16:
            fmt = '<%dH' % count
        elif bitwidth == 32:
            fmt = '<%dI' % count
        else:
            raise Unsupported('index buffer bit width %d' % bitwidth)
        buffers.append(struct.unpack_from(fmt, data, at + 12))
        at += 12 + count * (bitwidth // 8)
        if at % 4:
            at += 4 - (at % 4)
    return buffers


def check_numbers(section, count):
    """The game does not check texture numbers: one past the end of the pack is a crash."""
    at = 48
    for _ in range(struct.unpack_from('<I', section, 44)[0]):
        kind, size, entries = struct.unpack_from('<III', section, at)
        if kind == 0x10002:
            block = at + 12
            for _ in range(entries):
                number, = struct.unpack_from('<I', section, block + 4)
                for k in range(number):
                    if struct.unpack_from('<H', section, block + 16 + 12 * k)[0] >= count:
                        raise ValueError('a texture number past the end of the pack')
                block += 16 + 12 * number
        at += size


def model_sections(model):
    """The sections of a _M1G model, and what is around them."""
    start, count = struct.unpack_from('<I', model, 12)[0], struct.unpack_from('<I', model, 20)[0]
    sections, at = [], start
    for _ in range(count):
        size, = struct.unpack_from('<I', model, at + 8)
        sections.append(model[at:at + size])
        at += size
    return model[:start], sections, model[at:]


def join_model(start, sections, end):
    out = bytearray(start + b''.join(sections) + end)
    struct.pack_into('<I', out, 8, len(out))
    return bytes(out)


def linkdata_unpack(blob, size, flag):
    if not flag:
        return blob[:size]
    if len(blob) < 12:
        return None
    _, count, total = struct.unpack_from('<3I', blob, 0)
    if not (0 < count < 200000 and total == size):
        return None
    sizes = struct.unpack_from('<%dI' % count, blob, 12)
    at = (12 + 4 * count + 0x7f) & ~0x7f
    out = []
    for stored in sizes:
        chunk = blob[at:at + stored]
        try:
            out.append(zlib.decompress(chunk[4:]))
        except zlib.error:
            out.append(chunk)
        at = (at + stored + 0x7f) & ~0x7f
    data = b''.join(out)
    return data if len(data) == size else None


def unpack_koei(blob):
    """Decompress a Koei chunked-zlib model blob, or return an already-uncompressed model container."""
    if model_parts(blob) is not None:
        return blob
    if len(blob) < 12:
        raise Unsupported('invalid Koei compressed model')
    chunk_size, count, total = struct.unpack_from('<3I', blob, 0)
    if chunk_size not in (0x10000, 0x40000) or not (0 < count < 200000) or not (0 < total < 200_000_000):
        raise Unsupported('invalid Koei compressed model')
    unpacked = linkdata_unpack(blob, total, 1)
    if unpacked is None:
        raise Unsupported('invalid Koei compressed model')
    return unpacked
