"""Turn the add-on files of the Steam version (RES/<app id><E|J|T>.bin and RES/D<number><E|J|T>.bin)
into add-on folders the PS4 version reads: <label>/USRDIR/DLC/INFO and DATA/<number>.bin.

INFO files, pictures and most other data are the same in both versions. Character and weapon models
name shaders the PS4 version does not have (STD-*, EYE-P) and keep opacity and specular strength in
one alpha channel, so their materials are rewritten for the PS4 shaders (PBB-*). Their textures
have half the size of the PS4 ones, which the game does not accept: see SLOTS.
"""
import argparse
import json
import multiprocessing
import os
import struct
import sys
from array import array
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from operator import itemgetter
from pathlib import Path

LABEL = 'DW8XLDLC%08d'  # the runtime lists folders with a 16-character name only
FLOAT2, FLOAT3, FLOAT4 = 1, 2, 3
GRID = 128  # cells per side of the map that tells which surface a part of a texture belongs to
NORMAL, UV, TANGENT, FACE_BLEND = 3, 5, 6, 0x10a
OPAQUE = b'\xff\xff' + bytes(6)
WHITE, DULL, FLAT = 0xffff, 2 << 11 | 1 << 5, 16 << 11 | 32 << 5 | 31  # RGB565
# Specular map per kind of surface: (red, green, blue) at specular strength 0 and at full strength.
# Red is the highlight's sharpness, green its strength, blue marks metal (its colour is the
# reflection); the ranges are those of the PS4 version's own models.
SURFACES = {
    'cloth': ((14, 4, 0), (130, 17, 0)),
    'skin': ((24, 4, 0), (114, 13, 0)),
    'metal': ((48, 20, 255), (125, 20, 255)),
    'eye': ((150, 12, 0), (150, 24, 0)),
    'scenery': ((0, 4, 8), (255, 8, 8)),
}


def specular_colours(start, end):
    """The RGB565 colour of the specular map for each strength from 0 to 128."""
    result = []
    for strength in range(129):
        r, g, b = (s + (e - s) * strength / 128 for s, e in zip(start, end))
        result.append(round(r * 31 / 255) << 11 | round(g * 63 / 255) << 5 | round(b * 31 / 255))
    return result


SPECULAR = {name: specular_colours(*ends) for name, ends in SURFACES.items()}


# The game loads these packs into textures it made beforehand and checks nothing: another size,
# number of levels or number of textures breaks its memory (a crash or a freeze, often later).
# (log2 of the width, log2 of the height, levels) of each texture, as in all of its own packs.
SLOTS = {
    'officer': ((11, 11, 10), (11, 11, 10), (10, 10, 9), (11, 11, 10), (10, 9, 1), (10, 10, 9)),
    'mount': ((11, 11, 10),) * 4,
    'weapon': ((9, 9, 8),) * 4,
}
# Item numbers of the INFO files whose models go there; the other models may have any size.
ITEM_KINDS = ((0xfa, 0x5c9, 'officer'), (0xa65, 0x1214, 'officer'),
              (0x5ca, 0x5e7, 'mount'), (0x1215, 0x1228, 'mount'),
              (0x776, 0x935, 'weapon'), (0x1447, 0x17b3, 'weapon'))


# Buildings of a base: the game has room for this many textures of all models of a file together,
# and for one light map of this size for each model.
BUILDING_TEXTURES = 31
LIGHT_MAP = (8, 8, 1)
# Shaders of buildings; both versions use the same vertices and parameters with them.
SCENERY = {
    'STD-Lm': 'PBB-Lm', 'STD-LmN': 'PBB-LmN', 'STD-EfLmN': 'PBB-LmN',
    'STD-EmLm': 'PBB-EmLm', 'STD-EmLmN': 'PBB-EmLmN',
}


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


def join(parts):
    offset, table = 4 + 8 * len(parts), [struct.pack('<I', len(parts))]
    for part in parts:
        table.append(struct.pack('<II', offset, len(part)))
        offset += len(part)
    return b''.join(table + parts)


# Textures (G1T)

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
    """platform 0: rows of blocks, which the game rearranges; 11: already arranged (see fit)."""
    count = len(textures)
    # One record for each texture whose header asks for it (the normal maps).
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


@lru_cache(None)
def tile_order(columns, rows, side=8):
    """Picks the blocks of one level in the order of the PS4: squares of side x side blocks, row by
    row, and inside each one the column and row bits take turns. Small levels fill one square: the
    blocks they lack are -1, the last one."""
    inside = [(sum((k >> 2 * bit & 1) << bit for bit in range(3)),
               sum((k >> 2 * bit + 1 & 1) << bit for bit in range(3))) for k in range(side * side)]
    return itemgetter(*((row + y) * columns + column + x if row + y < rows and column + x < columns else -1
                        for row in range(0, rows, side) for column in range(0, columns, side)
                        for x, y in inside))


@lru_cache(None)
def doubled_rows(bits):
    """For a row of four texel indices: its left and its right half twice as wide and high."""
    mask, halves = (1 << bits) - 1, []
    for half in (0, 2):
        row = [sum((k >> bits * (half + x // 2) & mask) << bits * x for x in range(4))
               for k in range(1 << 4 * bits)]
        halves.append([v | v << 4 * bits for v in row])
    return halves


def doubled(words, columns, rows, alpha):
    """One level at twice the size, in the order of the PS4. Each block becomes four with the same
    two end values, so no texel changes; these four also follow each other in that order."""
    bits, start = (3, 16) if alpha else (2, 32)
    left, right = doubled_rows(bits)
    ends, row, mask, half = (1 << start) - 1, 4 * bits, (1 << 4 * bits) - 1, 8 * bits
    out = array('Q')
    for word in tile_order(columns, rows, 4)(words):
        end, a = word & ends, word >> start
        a, b, c, d = a & mask, a >> row & mask, a >> 2 * row & mask, a >> 3 * row
        out.extend((end | (left[a] | left[b] << half) << start, end | (right[a] | right[b] << half) << start,
                    end | (left[c] | left[d] << half) << start, end | (right[c] | right[d] << half) << start))
    return out


def level_planes(words, start, columns, rows, parts):
    """One level of a texture: a list of all blocks for each of the 8-byte words of a block."""
    planes = []
    for k in range(parts):
        plane = words[start + k:start + parts * columns * rows:parts]
        plane.append(0)  # number -1 of tile_order
        planes.append(plane)
    return planes


def level_bytes(planes):
    block = array('Q', bytes(8 * len(planes) * len(planes[0])))
    for k, plane in enumerate(planes):
        block[k::len(planes)] = plane
    return block.tobytes()


def arrange(texture):
    """The same texture in the block order of the PS4 (platform 11)."""
    flag, header, extra, pixels = texture
    if header[1] not in (6, 8):
        raise Unsupported('texture format %#x' % header[1])
    parts = 2 if header[1] == 8 else 1
    words, out, start = array('Q', pixels), [], 0
    for level in range(header[0] >> 4):
        columns, rows = (max(1, (1 << side >> level) // 4) for side in (header[2] & 15, header[2] >> 4))
        planes = level_planes(words, start, columns, rows, parts)
        out.append(level_bytes([array('Q', tile_order(columns, rows)(p)) for p in planes]))
        start += parts * columns * rows
    return {2: 1}.get(flag, flag), header[:1] + bytes((0x5a + header[1],)) + header[2:], extra, b''.join(out)


def fit(texture, slot, number):
    """The texture with the size, levels and block order of one of the game's own (platform 11);
    number: its place in the pack (0 colour, 1 normal, 4 second normal map of a face)."""
    _, header, _, pixels = texture
    width, height, levels = slot
    if header[1] not in (6, 8):
        raise Unsupported('texture format %#x' % header[1])
    parts = 2 if header[1] == 8 else 1  # 8-byte words per block: BC3 has one for alpha
    size = 8 * parts
    if pixels == pixels[:size] * (len(pixels) // size):  # one colour
        blocks = sum(max(8, (1 << width >> k) // 4) * max(8, (1 << height >> k) // 4) for k in range(levels))
        pixels = pixels[:size] * blocks
    else:
        if (header[2] & 15, header[2] >> 4) != (width - 1, height - 1) or levels > 1 + (header[0] >> 4):
            raise Unsupported('a texture of another size')
        words, out, start = array('Q', pixels), [], 0
        for level in range(max(1, levels - 1)):
            columns, rows = (max(1, (1 << side - 1 >> level) // 4) for side in (width, height))
            planes = level_planes(words, start, columns, rows, parts)
            start += parts * columns * rows
            pictures = [[doubled(p, columns, rows, parts == 2 and k == 0) for k, p in enumerate(planes)]] \
                if level == 0 else []
            if levels > 1:
                pictures.append([array('Q', tile_order(columns, rows)(p)) for p in planes])
            out += map(level_bytes, pictures)
        pixels = b''.join(out)
    return (3 if number == 1 else 0,
            bytes((levels << 4, 0x5a + header[1], height << 4 | width, 0x10 if number in (1, 4) else 0)) +
            bytes.fromhex('00102110'), struct.pack('<II4B', 12, 0, 0, 0, 0, number == 0), pixels)


def owner_map(votes):
    """The owner of every cell of a texture: the one with most vertices there, elsewhere the
    nearest one. votes: {(column, row): {owner: vertices}}"""
    cells = [None] * (GRID * GRID)
    front = []
    for (x, y), owners in votes.items():
        cells[y * GRID + x] = max(owners, key=owners.get)
        front.append(y * GRID + x)
    while front:
        following = []
        for at in front:
            x, y = at % GRID, at // GRID
            for near in ((y * GRID + (x + 1) % GRID), (y * GRID + (x - 1) % GRID),
                         ((y + 1) % GRID * GRID + x), ((y - 1) % GRID * GRID + x)):
                if cells[near] is None:
                    cells[near] = cells[at]
                    following.append(near)
        front = following
    return cells


def block_owners(cells, mips, width, height):
    """The owner of each 4x4 block of all levels of a texture; sizes are powers of two."""
    for level in range(mips):
        columns, rows = (max(1, (1 << size >> level) // 4) for size in (width, height))
        for row in range(rows):
            line = (2 * row + 1) * GRID // (2 * rows) * GRID
            for column in range(columns):
                yield cells[line + (2 * column + 1) * GRID // (2 * columns)]


def plain_texture(colour, flag=0):
    """A 32x32 BC1 texture of one RGB565 colour."""
    return (flag, bytes.fromhex('1006550000102110'), bytes.fromhex('0c0000000000000000000000'),
            (struct.pack('<HH', colour, colour) + bytes(4)) * 64)


def alpha_palette(block):
    a, b = block[0], block[1]
    if a > b:
        return [a, b] + [((7 - k) * a + k * b) // 7 for k in range(1, 7)]
    return [a, b] + [((5 - k) * a + k * b) // 5 for k in range(1, 5)] + [0, 255]


def opacity_block(block):
    """PC alpha 0-127 is the opacity; the PS4 colour texture has it over the full range."""
    a, b = block[0], block[1]
    if a > b >= 127:
        return OPAQUE
    if b < a <= 126:  # doubling keeps the steps between the two
        return bytes((2 * a, 2 * b)) + block[2:]
    values = [min(255, 2 * v + (v >= 127)) for v in alpha_palette(block)]
    bits = int.from_bytes(block[2:], 'little')
    texels = [values[bits >> 3 * k & 7] for k in range(16)]
    high, low = max(texels), min(texels)
    if high == low:
        return bytes((high, high)) + bytes(6)
    palette = alpha_palette((high, low))
    nearest = {v: min(range(8), key=lambda i: abs(palette[i] - v)) for v in set(texels)}
    out = 0
    for k, v in enumerate(texels):
        out |= nearest[v] << 3 * k
    return bytes((high, low)) + out.to_bytes(6, 'little')


# Four 3-bit BC3 alpha indices -> four 2-bit BC1 colour indices of the nearest step.
STEPS = [(0, 2, 3, 1)[round(3 * k / 7)] for k in (0, 7, 1, 2, 3, 4, 5, 6)]
FOUR_STEPS = [sum(STEPS[bits >> 3 * k & 7] << 2 * k for k in range(4)) for bits in range(4096)]


def specular_block(block, surface):
    """PC alpha 127-255 is the specular strength: one BC1 block of the PS4 specular map."""
    if block[0] > block[1]:
        c0, c1 = (SPECULAR[surface][max(0, a - 127)] for a in block[:2])
        if c0 <= c1:
            return struct.pack('<HHI', c0, c0, 0)
        if block[1] >= 127:
            bits = int.from_bytes(block[2:], 'little')
            return struct.pack('<HH4B', c0, c1, FOUR_STEPS[bits & 4095], FOUR_STEPS[bits >> 12 & 4095],
                               FOUR_STEPS[bits >> 24 & 4095], FOUR_STEPS[bits >> 36])
    values = [max(0, v - 127) for v in alpha_palette(block)]
    bits = int.from_bytes(block[2:], 'little')
    texels = [values[bits >> 3 * k & 7] for k in range(16)]
    high, low = max(texels), min(texels)
    c0, c1 = SPECULAR[surface][high], SPECULAR[surface][low]
    if c0 <= c1:  # the ranges only grow with the strength, so these are equal
        return struct.pack('<HHI', c0, c0, 0)
    out = 0
    for k, v in enumerate(texels):
        out |= (1, 3, 2, 0)[round(3 * (v - low) / (high - low))] << 2 * k
    return struct.pack('<HHI', c0, c1, out)


def colour_texture(texture):
    _, header, extra, pixels = texture
    if header[1] != 8:
        raise Unsupported('colour texture format %#x' % header[1])
    known, out = {}, bytearray(pixels)
    for at in range(0, len(pixels) - 15, 16):
        block = pixels[at:at + 8]
        new = known.get(block)
        if new is None:
            new = known[block] = opacity_block(block)
        out[at:at + 8] = new
    return 0, header, extra, bytes(out)


def specular_texture(texture, cells):
    _, header, _, pixels = texture
    mips, width, height = header[0] >> 4, header[2] & 15, header[2] >> 4
    known, out = {}, []
    for at, (surface, _) in zip(range(0, len(pixels) - 15, 16),
                                block_owners(cells, mips, width, height)):
        key = surface, pixels[at:at + 8]
        new = known.get(key)
        if new is None:
            new = known[key] = specular_block(key[1], surface)
        out.append(new)
    return (0, bytes((mips << 4, 6, height << 4 | width, 0)) + bytes.fromhex('00102110'),
            bytes.fromhex('0c0000000000000000000000'), b''.join(out))


def normal_texture(texture, cells):
    """Flat where the owner has no normal map in the PC version (the eyes; it is black there)."""
    flag, header, extra, pixels = texture
    if all(has_normal for _, has_normal in cells):
        return texture
    if header[1] != 6:
        raise Unsupported('normal map format %#x' % header[1])
    flat, out = struct.pack('<HHI', FLAT, FLAT, 0), bytearray(pixels)
    owners = block_owners(cells, header[0] >> 4, header[2] & 15, header[2] >> 4)
    for at, (_, has_normal) in zip(range(0, len(pixels) - 7, 8), owners):
        if not has_normal:
            out[at:at + 8] = flat
    return flag, header, extra, bytes(out)


# Models (G1M)

def parameter(name, kind, count, values):
    text = name.encode() + b'\0' * (4 - len(name) % 4)
    return struct.pack('<IIIHH', 16 + len(text) + 4 * len(values), len(text), 0, kind, count) + \
        text + struct.pack('<%df' % len(values), *values)


SKIN = [parameter('fTranslucency', 1, 1, [0.83]), parameter('fSssWidth', 1, 1, [0.012])]
PARAMETERS = {
    'PBB-AN': [],
    'PBB-ACN': [],
    'PBB-ANSss': SKIN,
    'PBB-ANbSss': [parameter('fBlendRatio', 1, 1, [0.0])] + SKIN + [parameter('fBW', 4, 16, [0.0] * 64)],
}


def surface_of(shader, material):
    red, green, blue, power = material[8:12]
    if shader == 'EYE-P':
        return 'eye'
    if shader == 'STD-EfN' or red > blue * 1.5 or 80 <= power <= 128:
        return 'metal'
    return 'skin' if power == 45 else 'cloth'


def shader_for(shader, surface):
    if shader == 'STD-CN':
        return 'PBB-ACN'
    if shader == 'STD-Nb':
        return 'PBB-ANbSss'
    if shader in ('STD-N', 'STD-EfN', 'EYE-P', 'STD'):
        return 'PBB-ANSss' if surface == 'skin' else 'PBB-AN'
    raise Unsupported('shader ' + shader)


def tangent(x, y, z):
    """Any unit vector at right angles to the normal: only used with a flat normal map."""
    a, b, c = (0.0, z, -y) if abs(x) < 0.7 else (-z, 0.0, x)
    length = (a * a + b * b + c * c) ** 0.5 or 1.0
    return struct.pack('<4f', a / length, b / length, c / length, 1.0)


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


def convert_geometry(section, textures, kind=None):
    """GM1G section and G1T textures -> the same for the PS4 shaders; kind: one of SLOTS or None."""
    parts, tail = split_geometry(section)
    part = {p[0]: p for p in parts}

    materials = [struct.unpack_from('<16f', part[0x10001][2], 4 + 64 * k)
                 for k in range(part[0x10001][1])]
    blocks = texture_sets(part)
    submeshes = [list(struct.unpack_from('<14I', part[0x10008][2], 56 * k))
                 for k in range(part[0x10008][1])]

    # Faces whose vertices lack the colour that blends the second normal map use the skin shader.
    blended, at, data = [], 0, part[0x10005][2]
    for _ in range(part[0x10005][1]):
        at += 4 + 4 * struct.unpack_from('<I', data, at)[0]
        number, = struct.unpack_from('<I', data, at)
        blended.append(any(struct.unpack_from('<H', data, at + 10 + 8 * k)[0] == FACE_BLEND
                           for k in range(number)))
        at += 4 + 8 * number

    # The shader names are in the mesh groups; shadow passes keep theirs.
    groups, uses = bytearray(part[0x10009][2]), {}
    for at, name, ids in drawn_meshes(part):
        surfaces = {i: surface_of(name, materials[submeshes[i][3]]) for i in ids}
        # One name for the whole group: skin only when all of it is.
        surface = 'skin' if set(surfaces.values()) == {'skin'} else 'cloth'
        shader = shader_for(name, surface)
        if shader == 'PBB-ANbSss' and not all(blended[submeshes[i][1]] for i in ids):
            shader = 'PBB-ANSss'
        groups[at:at + 16] = shader.encode().ljust(16, b'\0')
        for i in ids:
            uses[i] = shader, surfaces[i], name

    # Textures in the order of the PS4 models: colour, normal, occlusion and specular of each pair,
    # then the second normal map of the face and the dirt mask. The game takes the mask of an
    # officer by its number (5), so these numbers matter.
    used, normals = [], {}
    for i, submesh in enumerate(submeshes):
        if i not in uses:
            raise Unsupported('a submesh no group draws')
        block = {t[2]: t for t in reversed(blocks[submesh[6]])}
        if any(t[1] for t in block.values()):
            raise Unsupported('a second set of texture coordinates')
        colour, normal, face = (block[k][0] if k in block else None for k in (1, 3, 21))
        used.append((colour, normal, face))
        if normal is not None:
            normals.setdefault(colour, normal)
    if kind:  # room for one colour texture: the few triangles without any get that one too
        plain = next((u[0] for u in used if u[0] is not None), None)
        used = [(plain if colour is None else colour, normal, face) for colour, normal, face in used]
    votes, pairs = {}, []
    corners = texture_coordinates(part, submeshes)
    for i, (colour, normal, _) in enumerate(used):
        pair = colour, normals.get(colour) if normal is None else normal
        if pair not in pairs:
            pairs.append(pair)
        owner, cells = (uses[i][1], normal is not None), votes.setdefault(pair, {})
        for cell in corners[i] or [(0, 0)]:
            owners = cells.setdefault(cell, {})
            owners[owner] = owners.get(owner, 0) + 1
    new = []
    for pair in pairs:
        colour, normal = pair
        cells = owner_map(votes[pair])
        new += [plain_texture(WHITE) if colour is None else colour_texture(textures[colour]),
                plain_texture(FLAT, 3) if normal is None else normal_texture(textures[normal], cells),
                plain_texture(WHITE),
                plain_texture(DULL) if colour is None else specular_texture(textures[colour], cells)]
    first = {pair: 4 * k for k, pair in enumerate(pairs)}
    faces = list(dict.fromkeys(t[0] for block in blocks for t in block if t[2] == 21))
    dirt = list(dict.fromkeys(t[0] for block in blocks for t in block if t[2] == 128))
    face_at = {f: len(new) + k for k, f in enumerate(faces)}
    new += [textures[f] for f in faces]
    if dirt and not faces:
        new.append(plain_texture(FLAT, 3))
    new += [textures[d] for d in dirt]
    if kind:
        if len(new) != len(SLOTS[kind]):
            raise Unsupported('%d textures, not the %d of the game' % (len(new), len(SLOTS[kind])))
        new = [fit(texture, slot, k) for k, (texture, slot) in enumerate(zip(new, SLOTS[kind]))]

    sets, shaders, layouts_without = {}, [], {}
    for i, submesh in enumerate(submeshes):
        shader, _, old = uses[i]
        colour, normal, face = used[i]
        at = first[colour, normals.get(colour) if normal is None else normal]
        entries = [(at, 0, 1, 1, 4, 4), (at + 3, 0, 2, 25, 4, 4),
                   (at + 2, 0, 5, 5, 4, 4), (at + 1, 0, 3, 0, 4, 4)]
        if shader == 'PBB-ANbSss':
            if face is None:
                raise Unsupported('a face without its second normal map')
            entries.append((face_at[face], 0, 21, 0, 4, 4))
        key = tuple(entries)
        sets.setdefault(key, len(sets))
        if shader not in shaders:
            shaders.append(shader)
        submesh[3], submesh[5], submesh[6] = 0, shaders.index(shader), sets[key]
        if old in ('EYE-P', 'STD'):
            layouts_without[submesh[1]] = True

    if layouts_without:
        add_vertex_data(part, layouts_without, submeshes)
    part[0x10001][1:] = [1, part[0x10001][2][:4] + struct.pack(
        '<16f', 1, 1, 1, 1, 1, 1, 1, 0, 1, 1, 1, 10, 0, 0, 0, 0)]
    part[0x10002][1:] = [len(sets), pack_sets(sets)]
    part[0x10003][1:] = [len(shaders), b''.join(
        struct.pack('<I', len(PARAMETERS[s])) + b''.join(PARAMETERS[s]) for s in shaders)]
    part[0x10008][2] = b''.join(struct.pack('<14I', *s) for s in submeshes) + \
        part[0x10008][2][56 * len(submeshes):]
    part[0x10009][2] = bytes(groups)
    return join_geometry(section, parts, tail), new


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


def texture_coordinates(part, submeshes):
    """For each submesh the texture cell of every vertex; None without texture coordinates."""
    buffers, layouts = vertex_data(part)
    result = []
    for submesh in submeshes:
        used, attributes = layouts[submesh[1]]
        uv = next((a for a in attributes if a[3] == UV), None)
        if uv is None:
            result.append(None)
            continue
        if uv[2] != FLOAT2:
            raise Unsupported('texture coordinates of another type')
        header, vertices = buffers[used[uv[0]]]
        result.append([(int(u * GRID // 1) % GRID, int(v * GRID // 1) % GRID) for u, v in (
            struct.unpack_from('<2f', vertices, header[1] * k + uv[1])
            for k in range(submesh[10], submesh[10] + submesh[11]))])
    return result


def add_vertex_data(part, wanted, submeshes):
    """The PS4 shader reads texture coordinates and a tangent; eyes have no tangent."""
    buffers, layouts = vertex_data(part)
    owners = [b for used, _ in layouts for b in used]
    for k in wanted:
        used, attributes = layouts[k]
        semantics = {a[3]: a for a in attributes}
        if NORMAL not in semantics or semantics[NORMAL][2] != FLOAT3:
            raise Unsupported('a vertex layout without a plain normal')
        if TANGENT in semantics:
            continue
        last = len(used) - 1
        if owners.count(used[last]) != 1:
            raise Unsupported('a vertex buffer two layouts share')
        source = buffers[used[semantics[NORMAL][0]]]
        header, vertices = buffers[used[last]]
        stride, number = header[1], header[2]
        lacks_uv = UV not in semantics
        rows = []
        for v in range(number):
            normal = struct.unpack_from('<3f', source[1], source[0][1] * v + semantics[NORMAL][1])
            rows += [vertices[stride * v:stride * (v + 1)], bytes(8) if lacks_uv else b'', tangent(*normal)]
        if lacks_uv:
            attributes.append((last, stride, FLOAT2, UV))
        attributes.append((last, stride + (8 if lacks_uv else 0), FLOAT4, TANGENT))
        header = (header[0], stride + (24 if lacks_uv else 16), number, header[3])
        buffers[used[last]] = [header, b''.join(rows)]
    part[0x10004][2] = b''.join(struct.pack('<4I', *h) + v for h, v in buffers)
    part[0x10005][2] = b''.join(
        struct.pack('<I%dII' % len(used), len(used), *used, len(attributes)) +
        b''.join(struct.pack('<4H', *a) for a in attributes) for used, attributes in layouts)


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


def alpha_strength(texture):
    """The mean specular strength (0 to 1) of a PC colour texture, from its first level."""
    _, header, _, pixels = texture
    size = max(1, (1 << (header[2] & 15)) // 4) * max(1, (1 << (header[2] >> 4)) // 4) * 16
    ends = pixels[0:size:16] + pixels[1:size:16]
    return sum(max(0, a - 127) for a in ends) / len(ends) / 128


def unlit_sets(part):
    """Texture sets without a glow texture that a glowing shader draws together with others that
    have one. The PC version reads black there."""
    submeshes = [struct.unpack_from('<14I', part[0x10008][2], 56 * k) for k in range(part[0x10008][1])]
    lit = [any(t[2] == 19 for t in block) for block in texture_sets(part)]
    result = set()
    for _, name, ids in drawn_meshes(part):
        sets = {submeshes[i][6] for i in ids}
        if '-Em' in name and any(lit[k] for k in sets):
            result.update(k for k in sets if not lit[k])
    return result


def convert_scenery(section, look, black=None):
    """GM1G section of a building for the PS4 shaders. look: {colour texture: (specular texture,
    1 with transparent parts, else 0)}; the numbers of all other textures stay. black: the number
    of a black texture for unlit_sets."""
    parts, tail = split_geometry(section)
    part = {p[0]: p for p in parts}
    submeshes = [struct.unpack_from('<14I', part[0x10008][2], 56 * k) for k in range(part[0x10008][1])]
    blocks, groups = texture_sets(part), bytearray(part[0x10009][2])
    for k in unlit_sets(part):
        blocks[k].append((black, 0, 19, 0, 4, 4))
    for at, name, ids in drawn_meshes(part):
        if name not in SCENERY:
            raise Unsupported('shader ' + name)
        shader = SCENERY[name]
        if '-Em' in shader and not any(t[2] == 19 for i in ids for t in blocks[submeshes[i][6]]):
            shader = shader.replace('-Em', '-')
        groups[at:at + 16] = shader.encode().ljust(16, b'\0')
    new = []
    for block in blocks:
        entries = []
        for number, coordinates, use, layer, *rest in sorted(block, key=lambda t: (1, 3, 19, 17).index(t[2])):
            if use == 1:
                specular, clear = look[number]
                entries += [(number, coordinates, 1, clear, *rest), (specular, coordinates, 2, 25, *rest)]
            else:
                entries.append((number, coordinates, use, layer, *rest))
        new.append(entries)
    part[0x10002][2] = pack_sets(new)
    part[0x10001][2] = part[0x10001][2][:4] + struct.pack(
        '<16f', 1, 1, 1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1, 1, 1, 0) * part[0x10001][1]
    part[0x10009][2] = bytes(groups)
    return join_geometry(section, parts, tail)


def convert_building(parts):
    """The 4 parts of a building of a base: table, models, textures of all models, light maps."""
    table, models, g1t, light_maps = parts
    count, at, split_models = struct.unpack_from('<I', models, 8)[0], 16, []
    for _ in range(count):
        size, = struct.unpack_from('<I', models, at + 8)
        if models[at:at + 4] != b'_M1G':
            raise Unsupported('a building with other parts than models')
        split_models.append(model_sections(models[at:at + size]))
        at += size
    textures, maps = read_textures(g1t), read_textures(light_maps)
    geometry = [{p[0]: p for p in split_geometry(section)[0]}
                for _, sections, _ in split_models for section in sections if section[:4] == b'GM1G']
    colours = {t[0] for part in geometry for block in texture_sets(part) for t in block if t[2] == 1}
    # A specular map for each colour texture, as far as there is room; the dullest ones share one.
    strengths = {k: alpha_strength(textures[k]) for k in colours}
    new, black = list(textures), None
    if any(map(unlit_sets, geometry)):
        black = len(new)
        new.append(plain_texture(0))
    room = BUILDING_TEXTURES - len(new)
    if room < len(colours):
        room -= 1
    if room < 0 or len(maps) > 4 or count != len(maps):
        raise Unsupported('a building with too many textures')
    order = sorted(colours, key=lambda k: (-strengths[k], k))
    cells, look = [('scenery', True)] * (GRID * GRID), {}
    for k in order[:room]:
        look[k] = len(new)
        new.append(specular_texture(textures[k], cells))
    if order[room:]:
        dull = sum(strengths[k] for k in order[room:]) / len(order[room:])
        new.append(plain_texture(SPECULAR['scenery'][round(dull * 128)]))
        look.update(dict.fromkeys(order[room:], len(new) - 1))
    for k in colours:
        new[k] = colour_texture(textures[k])
        flag, header, extra, pixels = new[k]
        clear = any(min(pixels[at], pixels[at + 1]) < 250 for at in range(0, len(pixels), 16))
        new[k], look[k] = (textures[k][0], header, extra, pixels), (look[k], int(clear))
    out = [models[:16]]
    for start, sections, end in split_models:
        for k, section in enumerate(sections):
            if section[:4] == b'GM1G':
                sections[k] = convert_scenery(section, look, black)
                check_numbers(sections[k], len(new))
        out.append(join_model(start, sections, end))
    return join([table, b''.join(out) + models[at:], write_textures([arrange(t) for t in new], 11),
                 write_textures([fit(t, LIGHT_MAP, 0) for t in maps], 11)])


def convert_model(model, g1t, kind=None):
    start, sections, end = model_sections(model)
    textures = read_textures(g1t)
    for k, section in enumerate(sections):
        if section[:4] == b'GM1G':
            sections[k], textures = convert_geometry(section, textures, kind)
            check_numbers(sections[k], len(textures))
    return join_model(start, sections, end), write_textures(textures, 11 if kind else 0)


def holds(data, magics, depth=0):
    """Whether the file, or a part of it, starts with one of these."""
    return data[:4] in magics or depth < 3 and any(
        holds(p, magics, depth + 1) for p in split(data) or ())


def convert(data, kind=None):
    """The PS4 version of one DATA file; Unsupported when it cannot be converted yet.
    kind: which of SLOTS the game loads its textures into, None for any size."""
    parts = split(data)
    if parts and len(parts) == 2 and parts[0][:4] == b'_M1G' and parts[1][:4] == b'GT1G':
        return join(list(convert_model(*parts, kind)))
    if parts and [p[:4] for p in parts[1:]] == [b'MDLK', b'GT1G', b'GT1G']:
        return convert_building(parts)
    if holds(data, (b'_L1G', b'KOVS')):
        raise Unsupported('music (Ogg Vorbis)')
    if holds(data, (b'LHSK',)):
        raise Unsupported('stage with DirectX shaders')
    # MDLK is a list of anything; only lists of models have DirectX shader names in them.
    if holds(data, (b'_M1G',)) or holds(data, (b'MDLK',)) and b'_M1G' in data:
        raise Unsupported('a pack of several models')
    return data


def item_files(item):
    """The DATA files one item of an INFO file lists."""
    files = (split(item) or [b''])[0]
    if len(files) < 8:
        return []
    count, = struct.unpack_from('<I', files, 4)
    return [struct.unpack_from('<I', files, 8 + 8 * k)[0] for k in range(count)]


def file_kinds(info):
    """{DATA file: which of SLOTS its item uses}"""
    result = {}
    for item in split(info) or ():
        files = (split(item) or [b''])[0]
        number = struct.unpack_from('<I', files)[0] if len(files) >= 8 else -1
        for low, high, kind in ITEM_KINDS:
            if low <= number <= high:
                result.update(dict.fromkeys(item_files(item), kind))
    return result


def data_numbers(info):
    """The DATA files an INFO file lists."""
    return {n for item in split(info) or () for n in item_files(item)}


def without_items(info, missing):
    """The INFO file without the items that need a file that could not be converted: the game would
    offer them and then not find their data. None when no item is left."""
    items = split(info) or []
    kept = [item for item in items if not missing.intersection(item_files(item))]
    return info if len(kept) == len(items) else join(kept) if kept else None


def convert_file(job):
    source, target, kind = job
    try:
        data = convert(Path(source).read_bytes(), kind)
    except (Unsupported, OSError, struct.error, IndexError, ValueError) as error:
        return source, '%s: %s' % (type(error).__name__, error)
    if target:
        Path(target).write_bytes(data)
    return source, None


def info_files(source, language):
    """The INFO files of one language (<app id><language>.bin) in a Steam RES folder, by app id."""
    found = {}
    for path in Path(source).glob('*%s.bin' % language):
        stem = path.stem
        if len(stem) > 1 and stem[:-1].isdigit():
            found[int(stem[:-1])] = path
    return [found[k] for k in sorted(found)]


def find_steam_res(folder, preferred='T'):
    """(RES folder, language, number of packs) when folder is a Steam RES folder or the game folder
    holding RES; (None, None, 0) otherwise. Uses preferred language when present, else the most packs."""
    try:
        folder = Path(folder)
        candidates = [folder] + [p for p in folder.iterdir() if p.is_dir() and p.name.lower() == 'res']
    except OSError:
        return None, None, 0
    for res in candidates:
        if not res.is_dir():
            continue
        counts = {lang: len(info_files(res, lang)) for lang in 'TJE'}
        if counts.get(preferred):
            return res, preferred, counts[preferred]
        best = max('TJE', key=lambda lang: counts[lang])
        if counts[best]:
            return res, best, counts[best]
    return None, None, 0


def check_output_dir(source, output):
    """The output folder must not be the Steam RES folder itself or inside it (Steam would verify-fail)."""
    s, o = Path(source).resolve(), Path(output).resolve()
    if o == s or s in o.parents:
        raise ValueError('output folder must not be inside the source folder')
    return o


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='RES folder of the Steam version')
    parser.add_argument('output', type=Path, nargs='?', help='folder for the add-on folders; none: only try')
    parser.add_argument('--language', choices='EJT', default='T')
    parser.add_argument('--packs', help='app ids, separated by commas (default: all)')
    parser.add_argument('--jobs', type=int, default=max(1, min(6, (os.cpu_count() or 2) // 2)))
    parser.add_argument('--progress-file', type=Path,
                        help='write conversion progress as one JSON object here (for the launcher)')
    args = parser.parse_args()

    def write_progress(done, total, summary=None, finished=False):
        if not args.progress_file:
            return
        tmp = args.progress_file.with_suffix(args.progress_file.suffix + '.tmp')
        try:
            args.progress_file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({'done': done, 'total': total, 'summary': summary,
                                       'finished': finished}), encoding='utf-8')
            os.replace(tmp, args.progress_file)
        except OSError:
            pass  # the launcher reads it at the same moment; the next update overwrites it
    args.source = Path(args.source)
    if args.output:
        args.output = check_output_dir(args.source, args.output)
    wanted = args.packs.split(',') if args.packs else None
    packs, jobs = [], []
    for info in info_files(args.source, args.language):
        pack = info.stem[:-1]
        if wanted and pack not in wanted:
            continue
        target = args.output / (LABEL % int(pack)) / 'USRDIR' / 'DLC' if args.output else None
        data = info.read_bytes()
        numbers, kinds = sorted(data_numbers(data)), file_kinds(data)
        if target:
            (target / 'DATA').mkdir(parents=True, exist_ok=True)
            (target / 'INFO' / (pack + '.bin')).unlink(missing_ok=True)  # of an earlier conversion
        packs.append((pack, data, target))
        jobs += [(str(args.source / ('D%05d%s.bin' % (n, args.language))),
                  str(target / 'DATA' / ('%05d.bin' % n)) if target else None, kinds.get(n)) for n in numbers]
    missing = set()
    write_progress(0, len(jobs))
    if args.jobs <= 1:
        results = map(convert_file, jobs)
    else:
        pool = ProcessPoolExecutor(args.jobs)
        results = pool.map(convert_file, jobs, chunksize=4)
    try:
        for k, (source, error) in enumerate(results, 1):
            if error:
                missing.add(int(Path(source).stem[1:6]))
                print('not converted: %s: %s' % (Path(source).name, error), flush=True)
            if k % 20 == 0 or k == len(jobs):
                write_progress(k, len(jobs))
                print('PROGRESS %d/%d' % (k, len(jobs)), flush=True)
                print('%d of %d files' % (k, len(jobs)), flush=True)
    finally:
        if args.jobs > 1:
            pool.shutdown()
    # The INFO file goes last: without it the game finds nothing in an unfinished folder.
    all_items = kept_items = 0
    for pack, data, target in packs:
        kept = without_items(data, missing)
        total, left = len(split(data) or ()), len(split(kept) or ()) if kept else 0
        all_items += total
        kept_items += left
        print('%s: %d of %d items' % (pack, left, total), flush=True)
        if target:  # files that only the left-out items use
            for number in data_numbers(data) - (data_numbers(kept) if kept else set()):
                (target / 'DATA' / ('%05d.bin' % number)).unlink(missing_ok=True)
        if target and kept:
            (target / 'INFO').mkdir(exist_ok=True)
            (target / 'INFO' / (pack + '.bin')).write_bytes(kept)
        elif target and not any((target / 'DATA').iterdir()):
            for folder in (target / 'INFO', target / 'DATA', target, target.parent, target.parent.parent):
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()  # nothing of this pack could be converted
    print('%d of %d files done' % (len(jobs) - len(missing), len(jobs)))
    summary = {'packs': len(packs), 'files_total': len(jobs), 'files_failed': len(missing),
               'items_kept': kept_items, 'items_total': all_items}
    write_progress(len(jobs), len(jobs), summary=summary, finished=True)
    print('SUMMARY ' + json.dumps(summary), flush=True)
    return 0


if __name__ == '__main__':
    multiprocessing.freeze_support()
    sys.exit(main())
