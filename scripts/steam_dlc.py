"""Turn the add-on files of the Steam version (RES/<app id><E|J|T>.bin and RES/D<number><E|J|T>.bin)
into add-on folders the PS4 version reads: <label>/USRDIR/DLC/INFO and DATA/<number>.bin.

INFO files and most other data are the same in both versions. Character and weapon models
name shaders the PS4 version does not have (STD-*, EYE-P) and keep opacity and specular strength in
one alpha channel, so their materials are rewritten for the PS4 shaders (PBB-*). Their textures
have half the size of the PS4 ones, which the game does not accept: see SLOTS. Interface pictures
are redrawn at the PS4 sizes (the content sits 1.5 times as large at the top left) and new weapon
motions (_A2G) are turned into the quaternion curves (_A1G) the PS4 version plays.
"""
import argparse
import hashlib
import json
import math
import multiprocessing
import os
import re
import struct
import sys
import zipfile
import zlib
from array import array
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache, partial
from operator import itemgetter
from pathlib import Path

from game_profiles import game_language

LABEL = 'DW8XLDLC%08d'  # the runtime lists folders with a 16-character name only
FLOAT2, FLOAT3, FLOAT4 = 1, 2, 3
GRID = 256  # cells per side of the map (4x4 BC1 block resolution for 1024x1024 textures)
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
# Native PS4 shaders verified present in both DW8XL 1.00 and 1.04 eboots.
PS4_SHADERS = frozenset((
    'PBB-AN', 'PBAS-AN', 'PBB-ANbSss', 'PBB-ANSss',
    'PBB-ACN', 'PBAS-ACN', 'PBB-ACcrNbSss',
))
# Verified 1-to-1 mapping from Steam mount DATA numbers to DW8E PS4 e*.bin numbers.
DW8E_MOUNT_MAP = {
    3950: 17990, 3951: 17980, 3952: 17984, 3953: 17982,
    3954: 17988, 3955: 17994, 3956: 17986, 3957: 17992,
}
DW8E_BIN_RE = re.compile(r'^e(\d+)\.bin$', re.IGNORECASE)
DW8E_DIR_RE = re.compile(r'^e(\d+)$', re.IGNORECASE)
# Item numbers of the INFO files whose models go there; the other models may have any size.
ITEM_KINDS = ((0xfa, 0x5c9, 'officer'), (0xa65, 0x1214, 'officer'),
              (0x5ca, 0x5e7, 'mount'), (0x1215, 0x1228, 'mount'),
              (0x776, 0x935, 'weapon'), (0x1447, 0x17b3, 'weapon'))
WALLPAPERS = ((0x624, 0x775, 'wallpaper'), (0x125d, 0x1446, 'wallpaper'))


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
    cube, mips = header[0] & 15 == 1, header[0] >> 4
    if header[0] & 15 > 1 or cube and mips != 1:
        raise Unsupported('texture type %#x' % header[0])
    faces = 6 if cube else 1
    sizes = [[max(1, (1 << side >> level) // 4) for side in (header[2] & 15, header[2] >> 4)]
             for level in range(mips)]
    if len(pixels) != 8 * parts * faces * sum(columns * rows for columns, rows in sizes):
        raise Unsupported('texture data of another size')
    words, out, start = array('Q', pixels), [], 0
    for columns, rows in sizes:
        for _ in range(faces):
            planes = level_planes(words, start, columns, rows, parts)
            out.append(level_bytes([array('Q', tile_order(columns, rows)(p)) for p in planes]))
            start += parts * columns * rows
        if cube:  # the PS4 keeps room for eight faces
            out.append(bytes(2 * len(out[-1])))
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


def fill_empty_cells(cells):
    """Flood-fills None entries in a flat GRID*GRID owner list from the nearest occupied cell."""
    front = [i for i, owner in enumerate(cells) if owner is not None]
    if not front or len(front) == GRID * GRID:
        return cells
    size = GRID
    while front:
        following = []
        for at in front:
            owner = cells[at]
            x = at % size
            row = at - x
            for near in (row + (x + 1 if x + 1 < size else 0),
                         row + (x - 1 if x else size - 1),
                         (at + size) if at + size < size * size else x,
                         (at - size) if at >= size else (size * (size - 1) + x)):
                if cells[near] is None:
                    cells[near] = owner
                    following.append(near)
        front = following
    return cells


def owner_map(votes):
    """The owner of every cell of a texture: the one with most vertices there, elsewhere the
    nearest one. votes: {(column, row): {owner: vertices}}"""
    cells = [None] * (GRID * GRID)
    for (x, y), owners in votes.items():
        cells[y * GRID + x] = max(owners, key=owners.get)
    return fill_empty_cells(cells)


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
    # Submeshes whose vertex layout lacks bone weights/indices (semantics 1 and 2) must set the
    # rigid bit (0x02) on submesh[0] (53 -> 55, 61 -> 63), otherwise the PS4 skinned VS collapses them.
    blended, skinned, at, data = [], [], 0, part[0x10005][2]
    for _ in range(part[0x10005][1]):
        at += 4 + 4 * struct.unpack_from('<I', data, at)[0]
        number, = struct.unpack_from('<I', data, at)
        semantics = [struct.unpack_from('<H', data, at + 10 + 8 * k)[0] for k in range(number)]
        blended.append(FACE_BLEND in semantics)
        skinned.append(1 in semantics or 2 in semantics)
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
    owner_maps, pairs = {}, []
    for i, (colour, normal, _) in enumerate(used):
        pair = colour, normals.get(colour) if normal is None else normal
        if pair not in pairs:
            pairs.append(pair)
    owner_maps = rasterize_owner_maps(part, submeshes, used, uses, normals, pairs)
    new = []
    for pair in pairs:
        colour, normal = pair
        cells = owner_maps[pair]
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
        if not skinned[submesh[1]]:
            submesh[0] |= 2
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


def rasterize_owner_maps(part, submeshes, used, uses, normals, pairs):
    """Builds a flat GRID*GRID surface-owner map per texture pair by rasterizing submesh triangles
    in UV space (falling back to vertex voting when index buffers or Pillow are unavailable)."""
    ibs = index_buffers(part)
    try:
        from PIL import Image, ImageDraw
        has_pil = True
    except ImportError:
        has_pil = False
    if ibs is None or not has_pil:
        votes = {pair: {} for pair in pairs}
        corners = texture_coordinates(part, submeshes)
        for i, (colour, normal, _) in enumerate(used):
            pair = colour, normals.get(colour) if normal is None else normal
            owner, cells = (uses[i][1], normal is not None), votes[pair]
            for cell in corners[i] or [(0, 0)]:
                owners = cells.setdefault(cell, {})
                owners[owner] = owners.get(owner, 0) + 1
        return {pair: owner_map(votes[pair]) for pair in pairs}

    buffers, layouts = vertex_data(part)
    total = GRID * GRID
    # Group submeshes by (pair, owner) so each owner draws all its triangles once onto two masks.
    grouped = {pair: {} for pair in pairs}
    for i, (colour, normal, _) in enumerate(used):
        pair = colour, normals.get(colour) if normal is None else normal
        owner = (uses[i][1], normal is not None)
        grouped[pair].setdefault(owner, []).append(i)

    result = {}
    for pair in pairs:
        owner_submeshes = grouped[pair]
        if len(owner_submeshes) == 1:
            only_owner = next(iter(owner_submeshes))
            result[pair] = [only_owner] * total
            continue
        # Track best score per cell directly in flat arrays for speed (avoids 65k dict entries).
        best_score = [0] * total
        cells = [None] * total
        for owner, sm_ids in owner_submeshes.items():
            fill_img = Image.new('L', (GRID, GRID), 0)
            edge_img = Image.new('L', (GRID, GRID), 0)
            fill_draw = ImageDraw.Draw(fill_img)
            edge_draw = ImageDraw.Draw(edge_img)
            vert_votes = {}
            drew_any = False
            for i in sm_ids:
                sm = submeshes[i]
                buf_used, attrs = layouts[sm[1]]
                uv = next((a for a in attrs if a[3] == UV), None)
                if uv is None:
                    vert_votes[0] = vert_votes.get(0, 0) + 1
                    continue
                if uv[2] != FLOAT2:
                    raise Unsupported('texture coordinates of another type')
                hdr, verts = buffers[buf_used[uv[0]]]
                stride, off = hdr[1], uv[1]
                ib_idx, idx_start, idx_count, prim = sm[7], sm[12], sm[13], sm[9]
                if ib_idx < len(ibs) and idx_count >= 3 and prim in (3, 4):
                    ib = ibs[ib_idx][idx_start:idx_start + idx_count]
                    uv_cache = {}
                    def get_uv(vi):
                        val = uv_cache.get(vi)
                        if val is None:
                            val = struct.unpack_from('<2f', verts, stride * vi + off)
                            uv_cache[vi] = val
                        return val
                    if prim == 4:
                        tris = ((ib[k], ib[k + 1], ib[k + 2]) for k in range(len(ib) - 2)
                                if ib[k] != ib[k + 1] and ib[k + 1] != ib[k + 2] and ib[k] != ib[k + 2])
                    else:
                        tris = ((ib[k], ib[k + 1], ib[k + 2]) for k in range(0, len(ib) - 2, 3)
                                if ib[k] != ib[k + 1] and ib[k + 1] != ib[k + 2] and ib[k] != ib[k + 2])
                    for a, b, c in tris:
                        ua, va = get_uv(a)
                        ub, vb = get_uv(b)
                        uc, vc = get_uv(c)
                        du = math.floor(min(ua, ub, uc))
                        dv = math.floor(min(va, vb, vc))
                        poly = (((ua - du) * GRID, (va - dv) * GRID),
                                ((ub - du) * GRID, (vb - dv) * GRID),
                                ((uc - du) * GRID, (vc - dv) * GRID))
                        u_hi = max(ua - du, ub - du, uc - du)
                        v_hi = max(va - dv, vb - dv, vc - dv)
                        u_shifts = (0, -GRID) if u_hi > 1.0 else (0,)
                        v_shifts = (0, -GRID) if v_hi > 1.0 else (0,)
                        for su in u_shifts:
                            for sv in v_shifts:
                                shifted = ((poly[0][0] + su, poly[0][1] + sv),
                                           (poly[1][0] + su, poly[1][1] + sv),
                                           (poly[2][0] + su, poly[2][1] + sv))
                                fill_draw.polygon(shifted, fill=255)
                                edge_draw.polygon(shifted, outline=255)
                        drew_any = True
                for vi in range(sm[10], sm[10] + sm[11]):
                    u, v = struct.unpack_from('<2f', verts, stride * vi + off)
                    idx = (int(v * GRID // 1) % GRID) * GRID + (int(u * GRID // 1) % GRID)
                    vert_votes[idx] = vert_votes.get(idx, 0) + 1
            if drew_any:
                fb = fill_img.tobytes()
                eb = edge_img.tobytes()
                for idx in range(total):
                    score = (1000 if fb[idx] else 0) + (10 if eb[idx] else 0) + vert_votes.get(idx, 0)
                    if score > best_score[idx]:
                        best_score[idx] = score
                        cells[idx] = owner
            else:
                for idx, count in vert_votes.items():
                    if count > best_score[idx]:
                        best_score[idx] = count
                        cells[idx] = owner
        result[pair] = fill_empty_cells(cells)
    return result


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


def convert_building(parts, like=None):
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
                 write_textures([fit(t, LIGHT_MAP, 0) for t in maps], 11)], like)


# Objects of a map: as for the buildings, and these.
MAP_OBJECTS = {
    **SCENERY, 'STD': 'PBB', 'STD-N': 'PBB-N', 'STD-EfN': 'PBB-N', 'STD-CN': 'PBB-CN',
    'TRCP-LmN': 'PBBTRCP-LmN', 'SMTRCP': 'SMTRCP', 'SWATER': 'SWATER',
}


def object_vertices(part, no_coordinates):
    """Vertices as the PS4 shaders read them. Trees: the two numbers for the wind become four, the last
    one an angle that differs from tree to tree. no_coordinates: layouts that need texture coordinates."""
    buffers, layouts = vertex_data(part)
    owners = [b for used, _ in layouts for b in used]
    for k, (used, attributes) in enumerate(layouts):
        wind = next((a for a in attributes if a[3] == 1029), None)
        plain = k in no_coordinates and not any(a[3] == UV for a in attributes)
        if wind is None and not plain:
            continue
        last = len(used) - 1
        header, vertices = buffers[used[last]]
        stride, number = header[1], header[2]
        if owners.count(used[last]) != 1:
            raise Unsupported('a vertex buffer two layouts share')
        if wind is not None:
            if wind[0] != last or wind[2] != FLOAT2 or wind[1] + 8 != stride:
                raise Unsupported('a tree with other vertices')
            extra = struct.pack('<2f', 0.0, (number * 0.61803399 + k) % 1 * 2 * math.pi)
            for i, a in enumerate(attributes):
                if a[3] == 1285:
                    attributes[i] = (*a[:3], 1)
                elif a[3] == 1029:
                    attributes[i] = (*a[:2], FLOAT4, 11)
        else:
            extra = bytes(8)
            attributes.append((last, stride, FLOAT2, UV))
        buffers[used[last]] = [(header[0], stride + 8, number, header[3]), b''.join(
            vertices[at:at + stride] + extra for at in range(0, stride * number, stride))]
    part[0x10004][2] = b''.join(struct.pack('<4I', *h) + v for h, v in buffers)
    part[0x10005][2] = b''.join(
        struct.pack('<I%dII' % len(used), len(used), *used, len(attributes)) +
        b''.join(struct.pack('<4H', *a) for a in attributes) for used, attributes in layouts)


def convert_object(section, look, black, blank):
    """GM1G section of a map object. look and black as for convert_scenery; blank: the numbers of a
    colour, a specular and a normal texture for meshes that have none."""
    parts, tail = split_geometry(section)
    part = {p[0]: p for p in parts}
    submeshes = [struct.unpack_from('<14I', part[0x10008][2], 56 * k) for k in range(part[0x10008][1])]
    blocks, groups = texture_sets(part), bytearray(part[0x10009][2])
    dark, water, trees, bare = unlit_sets(part), set(), set(), set()
    for at, name, ids in drawn_meshes(part):
        if name not in MAP_OBJECTS:
            raise Unsupported('shader ' + name)
        shader = MAP_OBJECTS[name]
        if '-Em' in shader and not any(t[2] == 19 for i in ids for t in blocks[submeshes[i][6]]):
            shader = shader.replace('-Em', '-')
        groups[at:at + 16] = shader.encode().ljust(16, b'\0')
        for i in ids:
            if name == 'SWATER':
                water.add(submeshes[i][3])
            elif 'TRCP' in name:
                trees.add(submeshes[i][6])
            if not blocks[submeshes[i][6]]:
                bare.add(submeshes[i][1])
    order, new = {1: 0, 3: 1, 19: 2, 17: 3}, []
    for k, block in enumerate(blocks):
        entries = []
        if not block:
            entries = [(blank[0], 0, 1, 0, 4, 4), (blank[1], 0, 2, 25, 4, 4), (blank[2], 0, 3, 0, 4, 4)]
        if k in dark:
            block = block + [(black, 0, 19, 0, 4, 4)]
        for number, coordinates, use, layer, *rest in sorted(block, key=lambda t: order.get(t[2], 9)):
            if use == 1:
                specular, clear = look[number]
                entries += [(number, coordinates, 1, 1 if k in trees else clear, *rest),
                            (specular, coordinates, 2, 25, *rest)]
            else:
                entries.append((number, coordinates, use, layer, *rest))
        new.append(entries)
    part[0x10002][2] = pack_sets(new)
    materials = bytearray(part[0x10001][2])
    for k in range(part[0x10001][1]):
        if k not in water:
            struct.pack_into('<16f', materials, 4 + 64 * k, 1, 1, 1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1, 1, 1, 0)
    part[0x10001][2] = bytes(materials)
    if trees or bare:
        object_vertices(part, bare)
    part[0x10009][2] = bytes(groups)
    return join_geometry(section, parts, tail)


def convert_map_objects(data):
    """The objects of a map: lists of models with their sizes, and the textures of all of them."""
    models, g1t = split(data)
    count, = struct.unpack_from('<I', models)
    sizes = struct.unpack_from('<%dI' % count, models, 4)
    at = 4 + 4 * count + 15 & ~15
    if at + sum(sizes) != len(models):
        raise Unsupported('unknown map objects')
    lists = []  # [head of the list, [sections of each model], what follows]
    for size in sizes:
        pack, inside, end = models[at:at + size], [], 16
        at += size
        if pack[:4] != b'MDLK':
            raise Unsupported('unknown map objects')
        for _ in range(struct.unpack_from('<I', pack, 8)[0]):
            if pack[end:end + 4] != b'_M1G':
                raise Unsupported('unknown map objects')
            length, = struct.unpack_from('<I', pack, end + 8)
            inside.append(model_sections(pack[end:end + length]))
            end += length
        lists.append((pack[:16], inside, pack[end:]))
    textures = read_textures(g1t)
    new, look, cells = list(textures), {}, [('scenery', True)] * (GRID * GRID)
    black, blank = len(new), (len(new) + 1, len(new) + 2, len(new) + 3)
    new += [plain_texture(0), plain_texture(WHITE), plain_texture(DULL), plain_texture(FLAT, 3)]
    colours = {t[0] for _, inside, _ in lists for _, sections, _ in inside for section in sections
               if section[:4] == b'GM1G'
               for block in texture_sets({p[0]: p for p in split_geometry(section)[0]})
               for t in block if t[2] == 1}
    for k in sorted(colours):
        if textures[k][1][1] != 8:  # no alpha: neither transparent nor shiny
            look[k] = blank[1], 0
            continue
        flag, header, extra, pixels = colour_texture(textures[k])
        clear = any(min(pixels[q], pixels[q + 1]) < 250 for q in range(0, len(pixels), 16))
        look[k] = len(new), int(clear)
        new.append(specular_texture(textures[k], cells))
        new[k] = textures[k][0], header, extra, pixels
    out = []
    for head, inside, end in lists:
        for start, sections, tail in inside:
            for k, section in enumerate(sections):
                if section[:4] == b'GM1G':
                    sections[k] = convert_object(section, look, black, blank)
                    check_numbers(sections[k], len(new))
        out.append(head + b''.join(join_model(*m) for m in inside) + end)
    head = struct.pack('<%dI' % (count + 1), count, *map(len, out))
    return join([head + bytes(-len(head) % 16) + b''.join(out),
                 write_textures([arrange(t) for t in new], 11)], data)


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


# Motions (_A2G → _A1G). The PS4 version plays _A1G only: curves of quaternions, one cubic piece per
# segment and channel. The Steam DLC of the new weapon kinds has _A2G: curves of rotation vectors.

ANGLE_ERROR = 0.0004  # largest error of a quaternion in the middle of a piece, 0.05 degrees


def packed_vector(word):
    """The three numbers of a 64-bit coefficient: 20 bits each and a common exponent."""
    scale = 2.0 ** ((word >> 60) - 27)
    return [((v & 0xfffff000 ^ 0x80000000) - 0x80000000) * scale for v in (word >> 28, word >> 8, word << 12)]


def quaternion(vector):
    """The rotation around a vector by its length, as x, y, z, w."""
    x, y, z = vector
    angle = math.sqrt(x * x + y * y + z * z)
    k = math.sin(angle / 2) / angle if angle > 1e-6 else 0.5
    return x * k, y * k, z * k, math.cos(angle / 2)


def cubic_through(p0, p1, p2, p3):
    """The cubic a·t³ + b·t² + c·t + d with these values at t = 0, 1/3, 2/3 and 1."""
    c = -5.5 * p0 + 9 * p1 - 4.5 * p2 + p3
    b = 9 * p0 - 22.5 * p1 + 18 * p2 - 4.5 * p3
    return p3 - p0 - b - c, b, c, p0


def rotation_pieces(curve, start, end, sign, depth=0):
    """[(end time, four cubics)] following the quaternion of a rotation vector curve from t = start to end."""
    def at(t):
        return [sign * v for v in quaternion([((d * t + c) * t + b) * t + a for a, b, c, d in curve])]
    step = (end - start) / 6
    points = [at(start + k * step) for k in range(7)]
    cubics = [cubic_through(*channel) for channel in zip(points[0], points[2], points[4], points[6])]
    error = max(abs(((a * t + b) * t + c) * t + d - p[k])
                for t, p in ((1 / 6, points[1]), (1 / 2, points[3]), (5 / 6, points[5]))
                for k, (a, b, c, d) in enumerate(cubics))
    if error > ANGLE_ERROR and depth < 6:
        middle = (start + end) / 2
        return (rotation_pieces(curve, start, middle, sign, depth + 1) +
                rotation_pieces(curve, middle, end, sign, depth + 1))
    return [(end, cubics)]


def read_motion(data):
    """(seconds, {bone: {kind of track: [(start, end, x, y, z)]}}) of an _A2G motion. Times in frames;
    x, y, z are the coefficients of 1, t, t² and t³. Kinds: 0 rotation, 1 translation, 2 scale."""
    size, rate, frames, bones, track_bytes, records = struct.unpack_from('<IfHHII', data, 8)
    if data[4:8] != b'0300' or bones & 15 or rate <= 0:
        raise Unsupported('unknown kind of motion')
    tracks = 28 + 4 * (bones >> 4)
    coefficients = tracks + track_bytes
    result = {}
    for k in range(bones >> 4):
        entry, = struct.unpack_from('<I', data, 28 + 4 * k)
        at, kinds = tracks + 4 * (entry >> 16), {}
        for _ in range(entry & 15):
            kind, count, first = struct.unpack_from('<HHI', data, at)
            if kind > 2 or first + count > records:
                raise Unsupported('unknown kind of motion track')
            keys = struct.unpack_from('<%dH' % count, data, at + 8) + (frames,)
            at += 8 + 2 * (count + 1 & ~1)
            kinds[kind] = [
                (keys[i], keys[i + 1], *zip(*map(packed_vector, struct.unpack_from(
                    '<4Q', data, coefficients + 32 * (first + i)))))
                for i in range(count)]
        result[entry >> 4 & 0xfff] = kinds
    return frames / rate, frames, result


def rotation_channels(segments):
    """The four quaternion channels of a rotation track, each a list of (end frame, cubic)."""
    channels, last = ([], [], [], []), (0, 0, 0, 1)
    for start, end, *curve in segments:
        first = quaternion([c[0] for c in curve])
        sign = 1 if sum(a * b for a, b in zip(first, last)) >= 0 else -1
        for t, cubics in rotation_pieces(curve, 0.0, 1.0, sign):
            for channel, cubic in zip(channels, cubics):
                channel.append((start + t * (end - start), cubic))
        last = [sum(cubic) for cubic in cubics]
    return channels


def vector_channels(segments):
    return [[(end, curve[axis][::-1]) for _, end, *curve in segments] for axis in range(3)]


def still(pieces):
    """One piece for a channel that never moves."""
    values = [p[1][3] for p in pieces]
    moving = max(values) - min(values) + max(abs(v) for p in pieces for v in p[1][:3])
    return [(pieces[-1][0], (0.0, 0.0, 0.0, values[0]))] if moving < 1e-5 else pieces


def convert_motion(data):
    """An _A2G motion as _A1G."""
    seconds, frames, bones = read_motion(data)
    if bones:
        rest = [(0, frames, (0.0,) * 4, (0.0,) * 4, (0.0,) * 4)]
        bones.setdefault(0, {0: rest, 1: rest})  # the PS4's motions always have the root, at rest
    tracks = []
    for bone in sorted(bones):
        kinds = bones[bone]
        if 0 not in kinds or 2 in kinds and 1 not in kinds:
            raise Unsupported('a motion without rotations')
        channels = [*(vector_channels(kinds[2]) if 2 in kinds else ()), *rotation_channels(kinds[0]),
                    *(vector_channels(kinds[1]) if 1 in kinds else ())]
        tracks.append((bone, 2 * len(kinds), [still(c) for c in channels]))
    # The track heads come first, then the keys of all tracks; everything starts at a multiple of 16.
    base = 0x30
    head_at, heads = [], base + 4 + 8 * len(tracks) + 15 & ~15
    for _, _, channels in tracks:
        head_at.append(heads)
        heads += 4 + 8 * len(channels) + 15 & ~15
    table, head, keys = bytearray(), bytearray(), bytearray()
    for at, (bone, kind, channels) in zip(head_at, tracks):
        table += struct.pack('<II', bone, (at - base) // 16)
        head += struct.pack('<I', kind)
        for pieces in channels:
            head += struct.pack('<II', len(pieces), (heads + len(keys) - at) // 16)
            for _, cubic in pieces:
                keys += struct.pack('<4f', *cubic)
            keys += struct.pack('<%df' % len(pieces), *(end * seconds / frames for end, _ in pieces))
            keys += bytes(-len(keys) % 16)
        head += bytes(-len(head) % 16)
    start = struct.pack('<8sIIfI8xI12xHH', b'_A1G2400', (heads + len(keys)) // 16, 0x12100, seconds,
                        heads // 16, 1, len(tracks), max(bones, default=0)) + table
    return start + bytes(-len(start) % 16) + head + keys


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


def _has_aligned_magic(data, magic):
    """True when `magic` appears at any 4-byte-aligned offset inside `data`."""
    start = 0
    while True:
        pos = data.find(magic, start)
        if pos < 0:
            return False
        if pos % 4 == 0:
            return True
        start = pos + 1


def convert_motions(data):
    """The same file with its _A2G motions as _A1G, however deep they are in it."""
    if data[:4] == b'_A2G':
        return convert_motion(data)
    parts = split_tolerant(data)
    if not parts:
        raise Unsupported('unknown pack of motions')
    if not any(holds(p, (b'_A2G',)) for p in parts):
        return data
    converted = [convert_motions(p) if holds(p, (b'_A2G',)) else p for p in parts]
    # Re-check exact round-trip for strict containers; tolerant containers allow trimmed trailing pad.
    if split(data) is not None and join(parts) != data:
        raise Unsupported('unknown pack of motions')
    return join(converted, data)


# Interface pictures. Every bare GT1G of the add-ons is one of these; their PS4 counterparts are
# platform 11 with 1.5 times larger content at the top left of the canvas. The 32-bit textures of
# both versions keep blue in byte 0 and red in byte 2 (the sampler swaps them); BC1/BC3 are ordinary
# RGB. Uses Pillow only (bundled in the launcher); Pillow decodes BC1/BC3 through a DDS wrapper.

PIC_EXTRA = bytes.fromhex('0c0000000000000000000001')
PIC_HEADERS = {
    'weapon': bytes.fromhex('100a890011112110'),      # 512x256 format 0xa (PC: 256x128 format 1)
    'square': bytes.fromhex('100a990011112110'),      # 512x512 format 0xa (PC: 256x256 format 1, mounts/bases)
    'title': bytes.fromhex('10627a0000102110'),       # 1024x128 BC3 (PC: 512x64 BC3)
    'wall_tiles': bytes.fromhex('100a880000102110'),  # 40 x 256x256 format 0xa (PC: 15 x 256x256 BC1)
    'map_tiles': bytes.fromhex('1062880000102110'),   # 40 x 256x256 BC3 (PC: the same in BC1)
    'wall_pic': bytes.fromhex('10629a0000102110'),    # 1024x512 BC3 (PC: 512x256 BC3; PS4 slot 12343)
    'wall_preview': bytes.fromhex('100a9a0011112110'),  # 1024x512 format 0xa (PC: as wall_pic; PS4 slot 12649)
}


MORTON_POS = tuple(
    sum(((k >> 2 * bit & 1) << bit) for bit in range(3)) +
    8 * sum(((k >> 2 * bit + 1 & 1) << bit) for bit in range(3))
    for k in range(64)
)


def tile32(pixels, width, height):
    """Rows of 4-byte pixels -> PS4 8x8-pixel tiles in Morton order (format 0xa, platform 11)."""
    if width % 8 or height % 8 or len(pixels) != width * height * 4:
        raise Unsupported('32-bit picture of an unexpected size')
    out = bytearray(len(pixels))
    at = 0
    for top in range(0, height, 8):
        bases = [(top + y) * width * 4 for y in range(8)]
        for left in range(0, width, 8):
            col = left * 4
            rows = [pixels[b + col:b + col + 32] for b in bases]
            out[at:at + 256] = b''.join(rows[p >> 3][(p & 7) * 4:(p & 7) * 4 + 4] for p in MORTON_POS)
            at += 256
    return bytes(out)


def dds_image(pixels, width, height, bc3):
    """Decode row-major BC1/BC3 blocks with Pillow's DDS reader, as an RGBA image."""
    import io
    from PIL import Image
    fourcc = b'DXT5' if bc3 else b'DXT1'
    pitch = (width // 4) * (16 if bc3 else 8)
    header = struct.pack('<4s7I', b'DDS ', 124, 0x0002100F, height, width, pitch * (height // 4), 0, 0)
    header += bytes(44) + struct.pack('<8I', 32, 4, struct.unpack('<I', fourcc)[0], 0, 0, 0, 0, 0)
    header += struct.pack('<5I', 0x1000, 0, 0, 0, 0)
    try:
        image = Image.open(io.BytesIO(header + pixels))
        image.load()
        return image.convert('RGBA')
    except Exception as error:
        raise Unsupported('picture cannot be decoded: %s' % error) from error


@lru_cache(maxsize=16384)
def alpha_lut(a0, a1):
    """256 entries mapping a byte to its nearest 3-bit index in the 8-entry BC3 alpha palette."""
    if a0 > a1:
        pal = [a0, a1] + [((7 - k) * a0 + k * a1) // 7 for k in range(1, 7)]
    else:
        pal = [a0, a1] + [((5 - k) * a0 + k * a1) // 5 for k in range(1, 5)] + [0, 255]
    return bytes(min(range(8), key=lambda i: abs(pal[i] - v)) for v in range(256))


def bc3_alpha_block(vals):
    lo, hi = min(vals), max(vals)
    if lo == hi:
        return bytes((lo, lo)) + bytes(6)
    lut = alpha_lut(hi, lo)
    bits = 0
    for k, v in enumerate(vals):
        bits |= lut[v] << (3 * k)
    return bytes((hi, lo)) + bits.to_bytes(6, 'little')


def bc3_colour_block(rgbs):
    lo = min(rgbs, key=lambda c: (c[1], c[0], c[2]))
    hi = max(rgbs, key=lambda c: (c[1], c[0], c[2]))
    c0 = ((hi[0] * 31 + 127) // 255 << 11) | ((hi[1] * 63 + 127) // 255 << 5) | ((hi[2] * 31 + 127) // 255)
    c1 = ((lo[0] * 31 + 127) // 255 << 11) | ((lo[1] * 63 + 127) // 255 << 5) | ((lo[2] * 31 + 127) // 255)
    if c0 == c1:
        return struct.pack('<HHI', c0, c0, 0)
    if c0 < c1:
        c0, c1 = c1, c0
    r0, g0, b0 = (c0 >> 11) * 255 // 31, (c0 >> 5 & 63) * 255 // 63, (c0 & 31) * 255 // 31
    r1, g1, b1 = (c1 >> 11) * 255 // 31, (c1 >> 5 & 63) * 255 // 63, (c1 & 31) * 255 // 31
    pr = (r0, r1, (2 * r0 + r1) // 3, (r0 + 2 * r1) // 3)
    pg = (g0, g1, (2 * g0 + g1) // 3, (g0 + 2 * g1) // 3)
    pb = (b0, b1, (2 * b0 + b1) // 3, (b0 + 2 * b1) // 3)
    bits = 0
    for k, (r, g, b) in enumerate(rgbs):
        best_i, best_d = 0, 1 << 30
        for i in range(4):
            d = (r - pr[i]) ** 2 + (g - pg[i]) ** 2 + (b - pb[i]) ** 2
            if d < best_d:
                best_i, best_d = i, d
        bits |= best_i << (2 * k)
    return struct.pack('<HHI', c0, c1, bits)


def bc3_encode(image, width, height):
    """RGBA image (PIL) of width x height -> BC3 blocks in row-major block order."""
    pixels = image.tobytes()
    out = bytearray()
    for top in range(0, height, 4):
        for left in range(0, width, 4):
            vals, rgbs = [], []
            for y in range(4):
                row = (top + y) * width * 4 + left * 4
                for x in range(4):
                    r, g, b, a = pixels[row], pixels[row + 1], pixels[row + 2], pixels[row + 3]
                    vals.append(a)
                    rgbs.append((r, g, b))
                    row += 4
            out += bc3_alpha_block(vals)
            out += bc3_colour_block(rgbs)
    return bytes(out)


@lru_cache(None)
def block_order(columns, rows):
    """Flat indices of blocks in the PS4 block order (8x8 block squares, Morton inside)."""
    inside = [(sum((k >> 2 * bit & 1) << bit for bit in range(3)),
               sum((k >> 2 * bit + 1 & 1) << bit for bit in range(3))) for k in range(64)]
    return tuple((row + y) * columns + column + x
                 for row in range(0, rows, 8) for column in range(0, columns, 8)
                 for x, y in inside if row + y < rows and column + x < columns)


def swap_rb(image):
    r, g, b, a = image.split()
    from PIL import Image
    return Image.merge('RGBA', (b, g, r, a))


def paste_top_left(image, width, height, fill, scale):
    """The image resized by scale and pasted at (0, 0) on a canvas of the PS4 size."""
    from PIL import Image
    canvas = Image.new('RGBA', (width, height), fill)
    canvas.paste(image.resize((round(image.width * scale), round(image.height * scale)), Image.BICUBIC), (0, 0))
    return canvas


def picture_kind(textures):
    """Which of PIC_HEADERS a bare GT1G (read_textures) is, or None."""
    heads = [t[1] for t in textures]
    if len(heads) == 1 and len(heads[0]) == 8:
        h = heads[0]
        if h[:3] == bytes.fromhex('100178'):  # 256x128 format 1
            return 'weapon'
        if h[:3] == bytes.fromhex('100188'):  # 256x256 format 1
            return 'square'
        if h == bytes.fromhex('1008690011112110'):
            return 'title'
        if h == bytes.fromhex('1008890000102110'):
            return 'wall_pic'
    if heads == [bytes.fromhex('1008a90000102110')]:
        return 'map'
    if len(heads) == 40 and all(h == bytes.fromhex('1006880011112110') for h in heads):
        return 'map_tiles'
    if len(heads) == 15 and all(h == bytes.fromhex('1006880011112110') for h in heads):
        return 'wall_tiles'
    return None


def bc3_picture(image):
    """An RGBA canvas as a PS4 platform 11 BC3 GT1G (block order and headers of model textures)."""
    width, height = image.size
    header = bytes((0x10, 8, ((height.bit_length() - 1) << 4) | (width.bit_length() - 1), 0)) + bytes.fromhex('00102110')
    raw = write_textures([(0, header, PIC_EXTRA, bc3_encode(image, width, height))], 0)
    return write_textures([arrange(read_textures(raw)[0])], 11)


def convert_picture(g1t, item_kind=None):
    """A bare PC interface picture GT1G as a PS4 one. Unknown bare GT1Gs are left alone.
    item_kind: see file_kinds; the previews of wallpapers and stages differ on the PS4 only."""
    from PIL import Image
    textures = read_textures(g1t)
    kind = picture_kind(textures)
    if kind == 'wall_pic' and item_kind == 'wallpaper':
        kind = 'wall_preview'
    if kind == 'map':  # same size on the PS4
        return convert_gt1g_platform(g1t)
    if kind == 'map_tiles':
        return write_textures([(flag, PIC_HEADERS[kind], extra, pixels) for flag, _, extra, pixels in
                               (arrange(opaque(t)) for t in textures)], 11)
    if kind is None:
        return g1t
    header, extra = PIC_HEADERS[kind], PIC_EXTRA
    if kind in ('weapon', 'square'):
        canvas_size = (512, 256) if kind == 'weapon' else (512, 512)
        width, height = (256, 128) if kind == 'weapon' else (256, 256)
        image = Image.frombytes('RGBA', (width, height), textures[0][3])
        # 32-bit bytes keep their order: both sides store blue first.
        out = paste_top_left(image, canvas_size[0], canvas_size[1], (0, 0, 0, 0), 1.5)
        return write_textures([(0, header, extra, tile32(out.tobytes(), *canvas_size))], 11)
    if kind == 'title':
        # PS4's stage banners (e.g. slot 13029) are 1024x128 BC3 with the 512x64 picture at 1.5x from (0, 0).
        image = dds_image(textures[0][3], 512, 64, True)
        return bc3_picture(paste_top_left(image, 1024, 128, (0, 0, 0, 0), 1.5))
    if kind == 'wall_pic':
        # PS4 stage previews (e.g. slot 12343) are 1024x512 BC3 with the 512x256 picture at 1.5x from (0, 0).
        image = dds_image(textures[0][3], 512, 256, True)
        return bc3_picture(paste_top_left(image, 1024, 512, (0, 0, 0, 0), 1.5))
    if kind == 'wall_preview':
        # The game copies this one into an uncompressed texture: as BC3 it was coloured noise (GitHub #58).
        image = swap_rb(dds_image(textures[0][3], 512, 256, True))
        out = paste_top_left(image, 1024, 512, (0, 0, 0, 0), 1.5)
        return write_textures([(0, header, extra, tile32(out.tobytes(), 1024, 512))], 11)
    # wall_tiles: 15 BC1 tiles (5x3) -> 40 32-bit tiles (8x5) with black margins
    sheet = Image.new('RGBA', (1280, 768), (0, 0, 0, 255))
    for k, texture in enumerate(textures):
        sheet.paste(dds_image(texture[3], 256, 256, False), ((k % 5) * 256, (k // 5) * 256))
    out = swap_rb(paste_top_left(sheet, 2048, 1280, (0, 0, 0, 255), 1.5))
    raw = out.tobytes()
    result = []
    for top in range(0, 1280, 256):
        for left in range(0, 2048, 256):
            tile = b''.join(raw[((top + y) * 2048 + left) * 4:((top + y) * 2048 + left + 256) * 4] for y in range(256))
            result.append((0, header, extra, tile32(tile, 256, 256)))
    return write_textures(result, 11)


STAGE_UNSUPPORTED = 'stage with DirectX shaders'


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


@lru_cache(None)
def stage_shaders(gamedata):
    """Three PS4 terrain shader containers (_S2G1000) from a base-game LINKDATA stage pack,
    or None when the PS4 GameData folder or its stage packs cannot be found."""
    folder = Path(gamedata)
    idx_path = folder / 'LINKDATA.IDX'
    bin_path = folder / 'LINKDATA.BIN'
    if not idx_path.is_file() or not bin_path.is_file():
        return None
    raw = idx_path.read_bytes()
    slots = [struct.unpack_from('<4Q', raw, 32 * i) for i in range(len(raw) // 32)]

    def unpack_slot(index):
        offset, size, _, _ = slots[index]
        if size == 0 or size > 80_000_000:
            return None
        with open(bin_path, 'rb') as f:
            f.seek(offset)
            blob = f.read(slots[index][2])
        full = linkdata_unpack(blob, size, slots[index][3])
        if not full:
            return None
        parts = split(full)
        if parts and len(parts) == 9 and parts[1][:8] == b'KFTK0620' and \
                all(parts[j][:8] == b'_S2G1000' for j in (5, 6, 7)):
            return (parts[5], parts[6], parts[7])
        return None

    # Slot 359 of base LINKDATA is a standard stage pack: try it first for a fast load.
    if len(slots) > 359:
        found = unpack_slot(359)
        if found:
            return found
    for index, (offset, size, stored, flag) in enumerate(slots):
        if index == 359 or not (10_000_000 < size < 60_000_000):
            continue
        found = unpack_slot(index)
        if found:
            return found
    return None


def find_ps4_gamedata(explicit=None):
    """Locate the PS4 GameData folder (the one holding LINKDATA.IDX and LINKDATA.BIN)."""
    candidates = []
    for value in (explicit, os.environ.get('SANCTUARY_GAME_DIR')):
        if value:
            candidates.extend((Path(value), Path(value) / 'GameData'))
    cwd = Path.cwd()
    here = Path(__file__).resolve()
    candidates.extend((cwd / 'GameData', cwd, cwd.parent / 'GameData'))
    for parent in here.parents:
        candidates.extend((parent / 'GameData', parent))
    for candidate in candidates:
        if (candidate / 'LINKDATA.IDX').is_file() and (candidate / 'LINKDATA.BIN').is_file():
            return candidate
    return None


EFFECT_TABLE = 500  # bytes of the table before the effects of a stage: 1 for each number that follows


def stage_effects(data):
    """{number: XF1G effect} of the effect file of a stage, or None for any other file."""
    parts = split(data)
    if not parts or len(parts[0]) != EFFECT_TABLE or not set(parts[0]) <= {0, 1} or \
            any(p[:4] != b'XF1G' for p in parts[1:]):
        return None
    numbers = [k for k, used in enumerate(parts[0]) if used]
    return dict(zip(numbers, parts[1:])) if len(numbers) == len(parts) - 1 else None


def starts_like_effects(archive, offset, stored, flag):
    """Whether an entry of a PS4 archive starts with the table of a stage effect file. Reads its first
    block only: unpacking all entries of this size takes half a minute."""
    archive.seek(offset)
    start = archive.read(min(stored, 16))
    if flag:
        if len(start) < 16:
            return False
        count, first = struct.unpack_from('<I4xI', start, 4)
        archive.seek(offset + ((12 + 4 * count + 0x7f) & ~0x7f))
        block = archive.read(min(first, stored))
        try:
            start = zlib.decompressobj().decompress(block[4:], 16)
        except zlib.error:
            start = block[:16]
    return len(start) >= 12 and struct.unpack_from('<I', start, 8)[0] == EFFECT_TABLE


@lru_cache(None)
def game_effects(gamedata):
    """({number: effect}, numbers most stages have) from the stage effect files of the PS4 game;
    both empty when its archives cannot be found."""
    stages = []
    for idx_path in sorted(Path(gamedata).glob('LINKDATA*.IDX')) if gamedata else ():
        raw = idx_path.read_bytes()
        try:
            archive = open(idx_path.with_suffix('.BIN'), 'rb')
        except OSError:
            continue
        with archive:
            for offset, size, stored, flag in struct.iter_unpack('<4Q', raw[:len(raw) // 32 * 32]):
                if not 500_000 < size < 4_000_000 or not starts_like_effects(archive, offset, stored, flag):
                    continue
                archive.seek(offset)
                effects = stage_effects(linkdata_unpack(archive.read(stored), size, flag) or b'')
                if effects and 0 in effects:
                    stages.append(effects)
    variants = {}
    for effects in stages:
        for number, effect in effects.items():
            variants.setdefault(number, Counter())[effect] += 1
    return ({number: found.most_common(1)[0][0] for number, found in variants.items()},
            {number for number, found in variants.items() if 2 * sum(found.values()) > len(stages)})


def convert_stage_effects(data, gamedata):
    """Effects of a DLC stage. Every battle stage of the PS4 game has the same 45 or more common effects in
    this file; those of the Steam version lack most of them. The numbers mean the same in every
    stage, so all that the PS4 game has come from there: its versions are often larger, too."""
    effects = stage_effects(data)
    known, usual = game_effects(gamedata)
    if 0 not in effects or not known:
        return data
    result = {number: known.get(number, effects.get(number)) for number in usual | set(effects)}
    table = bytes(number in result for number in range(EFFECT_TABLE))
    return join([table, *(result[number] for number in sorted(result))], data)


def ground_textures(textures):
    """Colour and normal maps of the ground. The PS4 shader reads the strength of the highlights from
    the alpha of the normal map; the PC version has it in the alpha of the colour before it."""
    result = list(textures)
    for k in range(1, len(textures)):
        (flag, header, _, pixels), (_, before, _, colour) = textures[k], textures[k - 1]
        if flag == 3 and header[1] == 6 and before[1] == 8 and \
                (before[0], before[2]) == (header[0], header[2]) and len(colour) == 2 * len(pixels):
            words = array('Q', colour)
            words[1::2] = array('Q', four_colours(pixels))
            result[k] = flag, header[:1] + b'\x08' + header[2:], textures[k][2], words.tobytes()
    return result


def four_colours(pixels):
    """BC1 blocks as the colour half of BC3 blocks, which always have four colours."""
    out = array('Q', pixels)
    for k, word in enumerate(out):
        a, b = word & 0xffff, word >> 16 & 0xffff
        if a < b:  # three colours and black: exchange the ends; the one in the middle is close to 2
            bits = word >> 32
            low, high = bits & 0x55555555, bits >> 1 & 0x55555555
            out[k] = b | a << 16 | (high << 1 | ~(low | high) & 0x55555555 | high & low) << 32
    return out.tobytes()


def opaque(texture):
    """A BC1 texture as BC3."""
    flag, header, extra, pixels = texture
    words = array('Q', bytes(2 * len(pixels)))
    words[0::2] = array('Q', [0xffff]) * (len(pixels) // 8)
    words[1::2] = array('Q', four_colours(pixels))
    return flag, header[:1] + b'\x08' + header[2:], extra, words.tobytes()


def sky_cube(texture):
    """The surroundings that shine on things: BC1 on the PC, on the PS4 linear floating point numbers
    with smaller levels for rough surfaces."""
    flag, header, extra, pixels = texture
    bits = header[2] & 15
    if header[0] != 0x11 or header[1] != 6 or header[2] >> 4 != bits or \
            len(pixels) != 6 * (1 << 2 * bits) // 2:
        raise Unsupported('another kind of sky')
    linear = [(v / 255 / 12.92 if v <= 10 else ((v / 255 + 0.055) / 1.055) ** 2.4) for v in range(256)]
    side, faces = 1 << bits, []
    for face in range(6):
        rows = [[None] * side for _ in range(side)]
        for k in range(side * side // 16):
            a, b, indices = struct.unpack_from('<HHI', pixels, (face * side * side // 16 + k) * 8)
            ends = [((c >> 11) * 255 / 31, (c >> 5 & 63) * 255 / 63, (c & 31) * 255 / 31) for c in (a, b)]
            mix = ((2, 1, 3), (1, 2, 3)) if a > b else ((1, 1, 2), (0, 0, 1))
            colours = [tuple(linear[round(v)] for v in c) for c in ends + [
                tuple((m * x + n * y) / d for x, y in zip(*ends)) for m, n, d in mix]]
            row, left = k // (side // 4) * 4, k % (side // 4) * 4
            for t in range(16):
                rows[row + t // 4][left + t % 4] = colours[indices >> 2 * t & 3]
        faces.append(rows)
    out, top = [], max(0, bits - 8)  # the game's own ones have 256x256 at most
    for level in range(bits + 1):
        size = side >> level
        for rows in faces if level >= top else ():
            texels = [struct.pack('<4f', *c, 1.0) for row in rows for c in row] + [bytes(16)]
            out += tile_order(size, size)(texels)
        if level >= top:
            out.append(bytes(2 * 16 * max(8, size) ** 2))
        faces = [[[tuple(sum(v) / 4 for v in zip(rows[y][x], rows[y][x + 1], rows[y + 1][x], rows[y + 1][x + 1]))
                   for x in range(0, size, 2)] for y in range(0, size, 2)] for rows in faces] if size > 1 else []
    bits -= top
    return flag, bytes((bits + 1 << 4 | 1, 0xd, bits << 4 | bits)) + header[3:4] + bytes.fromhex('00102110'), extra, b''.join(out)


def grass_textures(textures):
    """The PS4 grass has four textures: colour, highlights, normals and highlights of the back; the PC
    version only has the colour. The others get one value each, the mean of the game's own ones."""
    if len(textures) != 1 or textures[0][1][1] != 8:
        raise Unsupported('another kind of grass')
    _, header, extra, pixels = textures[0]
    dark, flat = 1 << 11 | 2 << 5 | 1, FLAT
    return textures + [
        (flag, header, extra[:-1] + b'\0', struct.pack('<BB6xHHI', alpha, alpha, colour, colour, 0) * (len(pixels) // 16))
        for flag, alpha, colour in ((0, 4, dark), (3, 255, flat), (0, 4, dark))]


def convert_gt1g_platform(part):
    """A bare GT1G0600 texture pool (BC1/BC3) from PC row order to PS4 platform 11."""
    return write_textures([arrange(t) for t in read_textures(part)], 11)


def convert_kftk(kftk, ground_tex_count):
    """Patch KFTK0620 for PS4 _S2G terrain shaders (flag 0x93 = 1, fill missing material normal
    maps with ground_tex_count, and remap PC-only technique IDs into the 22-entry PS4 _S2G set).
    Returns (patched_kftk, needs_flat_normal)."""
    if len(kftk) < 0xb0 or kftk[:8] != b'KFTK0620':
        raise Unsupported('unknown KFTK table layout')
    buf = bytearray(kftk)
    buf[0x93] = 1  # read at 0x8f(%r15) in 0xc476f0; must be 1 to bind PS4 _S2G shaders
    gt1g1 = struct.unpack_from('<I', buf, 20)[0]  # h1[3] from '<7I' at offset 8
    c0, c1, _c2, _c3, c4, c5, v6, v7 = struct.unpack_from('<8I', buf, 0x24)
    needs_flat = False
    if 0xb0 + c0 * 0x20 <= len(buf):
        for i in range(c0):
            off = 0xb0 + i * 0x20
            tex0, tex1, flags = struct.unpack_from('<HHI', buf, off)
            if tex1 == 0xffff or (flags & 1) == 0:
                needs_flat = True
                struct.pack_into('<HHI', buf, off, tex0, ground_tex_count, flags | 1)
    if c5 > 0 and gt1g1 > 0:
        cnt5_off = gt1g1 - v6 - v7 - c4 * 8 - c5 * 0x18
        if cnt5_off < 0xb0 + c0 * 0x20 + c1 * 0x30 or cnt5_off + c5 * 0x18 > len(buf):
            raise Unsupported('unknown KFTK table layout')
        for i in range(c5):
            off = cnt5_off + i * 0x18
            tid, = struct.unpack_from('<H', buf, off)
            if (tid & 0xf000) in (0x2000, 0x3000):
                new_tid = tid | 0x0100
                if new_tid & 0x0003:
                    new_tid |= 0x0010
                if new_tid != tid:
                    struct.pack_into('<H', buf, off, new_tid)
    return bytes(buf), needs_flat


def convert_stage(data, gamedata=None):
    """Convert the 9-part terrain bundle of a DLC map (outer GT1G pools -> platform 11,
    KFTK0620 patched for PS4 _S2G binding, SARG unchanged, the three PC DirectX LHSK grass
    shaders replaced by the PS4 base game's _S2G1000 triple)."""
    parts = split(data)
    if not parts or len(parts) != 9 or parts[1][:8] != b'KFTK0620':
        raise Unsupported(STAGE_UNSUPPORTED)
    s2g = stage_shaders(gamedata) if gamedata else None
    if s2g is None:
        raise Unsupported(STAGE_UNSUPPORTED)
    out = list(parts)
    for i in (3, 4):
        out[i] = convert_gt1g_platform(parts[i])
    ground = ground_textures(read_textures(parts[0]))
    # part 1 (KFTK0620): PS4 keeps its embedded GT1Gs in platform-0 layout; patch 0x93 and any
    # normal-less material / PC-only technique IDs so 0xc476f0 accepts the PS4 _S2G triple.
    out[1], needs_flat = convert_kftk(parts[1], len(ground))
    if needs_flat:
        ground.append((
            3,
            bytes.fromhex('1008550000102110'),
            bytes.fromhex('0c0000000000000000000000'),
            struct.pack('<BB6xHHI', 16, 16, FLAT, FLAT, 0) * 64,
        ))
    out[5], out[6], out[7] = s2g
    out[0] = write_textures([arrange(t) for t in ground], 11)
    sky, *others = read_textures(parts[2])
    out[2] = write_textures([sky_cube(sky)] + [arrange(t) for t in others], 11)
    sub = split(parts[8])
    if not sub or len(sub) < 2 or sub[0][:4] != b'SARG' or sub[1][:4] != b'GT1G':
        raise Unsupported(STAGE_UNSUPPORTED)
    out[8] = join([sub[0], write_textures([arrange(t) for t in grass_textures(read_textures(sub[1]))], 11)], parts[8])
    return join(out, data)


STAGE_INFO_PBR_DEFAULTS = struct.pack(
    '<44f',
    0.2, 0.15, 0.15, 0.0,            # 0x230
    10000.0, 12.0, 0.0, 0.0,         # 0x240
    0.15, 0.15, 0.15, 1.0,           # 0x250
    0.1, 0.1, 0.1, 0.0,              # 0x260
    0.0, 3000.0, 1500.0, 0.0,        # 0x270
    10.0, 0.1, 60000.0, 84852.8125,  # 0x280
    80000.0, 0.85, 10.0, 0.0,        # 0x290
    1.0, 0.85, 0.95, 0.95,           # 0x2a0
    1.0, 0.0, 0.0, 0.0,              # 0x2b0
    0.75, 0.0, 0.0, 0.0,             # 0x2c0
    1.0, 0.0, 0.0, 0.0,              # 0x2d0
)


def light_presets(ofni):
    """(offset, size) of the 9 light presets in the OFNI part of a stage info file."""
    w, h, nlights = struct.unpack_from('<3I', ofni, 8)
    c1, c2 = struct.unpack_from('<2H', ofni, 0x74)
    pos = 0x80 + w * h * 32 + 0x800 + 0x200 + c1 * 4 + c2 * 8
    return pos, len(ofni) - pos - (nlights * 64 + 16)


def fit_lights(preset):
    """The first 0x90 bytes of a Steam light preset with the strength of the PS4 version's lights: ambient,
    three lamps (colour, direction), the factors for the lamps and for the light map on the scenery.
    The second and third lamp fill in from fixed directions. The PS4 version lets them shine on the
    scenery too and there has the second one at a tenth of the first, the ambient light in turn higher;
    with the values of the Steam version the scenery is several times too bright, most of all in a musou
    attack, which dims the first two lamps only. The factors bring the 13 stages of the DLC to the
    middle of the 60 stages of the PS4 game; the limits are what nine tenths of those stay below."""
    rows = [list(struct.unpack_from('<4f', preset, i)) for i in range(0, 0x90, 16)]
    ambient, sun, _, second, _, third, _, lamps, light_map = rows
    peak = max(sun[:3])

    def scale(row, factor):
        row[:3] = [v * factor for v in row[:3]]

    def limit(row, most):
        if peak > 0 and max(row[:3]) > most:
            scale(row, most / max(row[:3]))

    if max(ambient[:3]) > 0:
        scale(ambient, max(2.5, 0.15 * peak / max(ambient[:3])))
    scale(second, 0.2)
    limit(second, 0.35 * peak)
    limit(third, 0.75 * peak)
    scale(lamps, 0.45)
    scale(light_map, 0.4)
    return b''.join(struct.pack('<4f', *row) for row in rows)


def convert_stage_info(data):
    """Expand the 9 Steam environment/lighting presets (0x1f0 B each) in a 3-part OFNI stage-info
    container to the PS4 layout (0x2f0 B each) parsed by 0xa139a0 -> 0x9c17c0."""
    parts = split(data)
    if not parts or len(parts) != 3 or parts[0][:4] != b'OFNI' or parts[1][:4] != b'_COK':
        raise Unsupported('unknown stage info layout')
    ofni = parts[0]
    if len(ofni) < 0x80:
        raise Unsupported('unknown stage info layout')
    pos, presets_size = light_presets(ofni)
    if presets_size == 9 * 0x2f0:
        return data
    if pos < 0x80 or presets_size != 9 * 0x1f0:
        raise Unsupported('unknown stage info layout')
    out_presets = []
    for i in range(9):
        pr = ofni[pos + i * 0x1f0:pos + (i + 1) * 0x1f0]
        pr = fit_lights(pr) + pr[0x90:]
        fr, fg, fb, fmax = struct.unpack_from('<4f', pr, 0x090)
        fnear, ffar = struct.unpack_from('<2f', pr, 0x0a0)
        ps4_preset = b''.join((
            pr[0x000:0x00c] + b'\0\0\0\0',                       # 0x000..0x010 ambient RGB, w=0.0
            struct.pack('<4f', 1.0, 1.0, 1.0, 0.0),              # 0x010..0x020 neutral IBL/ambient scale
            pr[0x010:0x070],                                     # 0x020..0x080 3 directional lights
            bytes(32),                                           # 0x080..0x0a0 4th directional light (off)
            pr[0x070:0x090],                                     # 0x0a0..0x0c0 lamps, light map on the scenery
            struct.pack('<16f', fr, fg, fb, 0.0, fr, fg, fb, 0.0,
                        0.0, 4.0, fmax, fnear, ffar, 0.0, 0.0, 0.0),  # 0x0c0..0x100 linear fog
            pr[0x0b0:0x1e0],                                     # 0x100..0x230 height fog, scatter, tonemap
            STAGE_INFO_PBR_DEFAULTS,                             # 0x230..0x2e0 PS4 PBR defaults
            pr[0x1e0:0x1f0],                                     # 0x2e0..0x2f0 flags
        ))
        assert len(ps4_preset) == 0x2f0
        out_presets.append(ps4_preset)
    new_ofni = ofni[:pos] + b''.join(out_presets) + ofni[pos + 9 * 0x1f0:]
    return join([new_ofni, parts[1], parts[2]], data)


MUSIC_SAMPLES = 1024  # per block, as in the ATRAC9 streams of the PS4 version
MUSIC_HEADER = 12     # of a block: block number, number of the codec headers, delay in blocks
ATRAC9 = bytes.fromhex('d242e147ba368d4d88fc61654f8c836c')


def ogg_pages(ogg):
    """[(position in samples after the page, page)] of an Ogg file."""
    pages, start = [], 0
    while start < len(ogg):
        if ogg[start:start + 5] != b'OggS\0' or start + 27 > len(ogg):
            raise Unsupported('damaged Ogg stream')
        table = ogg[start + 27:start + 27 + ogg[start + 26]]
        end = start + 27 + len(table) + sum(table)
        if end > len(ogg):
            raise Unsupported('damaged Ogg stream')
        pages.append((struct.unpack_from('<q', ogg, start + 6)[0], ogg[start:end]))
        start = end
    return pages


def music_track(kovs):
    """(RIFF file, samples, first sample of the loop) for a KOVS track (Ogg Vorbis, its first 256 bytes
    XORed with their position). The PS4 game only plays ATRAC9, which it reads as blocks of equal size
    and length and hands to the system's decoder. The RIFF header says ATRAC9, but its decoder
    settings start with V: src/runtime_vorbis.c then decodes the Ogg pages in the blocks. The game
    starts reading at any block (for the loop: at the one with its first sample) and drops as many
    samples as the header gives for the decoder's delay. So a page comes no earlier than the last
    block that needs it, and the delay lasts until the slowest page has arrived."""
    size, loop = struct.unpack_from('<2I', kovs, 4)
    ogg = bytearray(kovs[0x20:0x20 + size])
    if len(ogg) != size or size < 256:
        raise Unsupported('damaged music file')
    ogg[:256] = bytes(b ^ k for k, b in enumerate(ogg[:256]))
    pages = ogg_pages(bytes(ogg))
    samples = pages[-1][0]
    if pages[0][1][28:35] != b'\x01vorbis' or struct.unpack_from('<BI', pages[0][1], 39) != (2, 48000):
        raise Unsupported('music that is not 48 kHz stereo Vorbis')
    if not 0 <= loop < samples:
        raise Unsupported('damaged music file')
    heads = next(k for k, (position, _) in enumerate(pages) if position > 0)
    head_number = zlib.crc32(b''.join(page for _, page in pages[:heads]))
    for block in (800, 1024, 1536, 2048):  # 800 bytes: the size in most streams of the game
        room = block - MUSIC_HEADER
        stream, delay = bytearray(), 0
        for k, (position, page) in enumerate(pages):
            following = pages[min(k + 1, len(pages) - 1)][0]
            if k >= heads:
                stream += bytes(max(0, (following - 1) // MUSIC_SAMPLES * room - len(stream)))
            stream += page
            first = pages[k - 1][0] // MUSIC_SAMPLES if k else 0
            delay = max(delay, (len(stream) - 1) // room - first)
        if delay <= 40:
            break
    else:
        raise Unsupported('music with too high a bit rate')
    blocks = (samples + MUSIC_SAMPLES - 1) // MUSIC_SAMPLES + delay
    stream += bytes(blocks * room - len(stream))
    data = b''.join(struct.pack('<IIHH', k, head_number, delay, 0) + stream[k * room:(k + 1) * room]
                    for k in range(blocks))
    skipped = delay * MUSIC_SAMPLES
    chunks = [(b'fmt ', struct.pack('<HHIIHHHHI', 0xfffe, 2, 48000, block * 48000 // MUSIC_SAMPLES, block, 0, 34,
                                    MUSIC_SAMPLES, 3) + ATRAC9 + struct.pack('<IcBHI', 1, b'V', 2, block, 0)),
              (b'fact', struct.pack('<3I', samples, skipped, skipped)),
              (b'smpl', struct.pack('<15I', 0, 0, 20833, 60, 0, 0, 0, 1, 24, 0, 0,
                                    loop + skipped, samples - 1 + skipped, 0, 0)),
              (b'data', data)]
    body = b'WAVE' + b''.join(name + struct.pack('<I', len(chunk)) + chunk for name, chunk in chunks)
    return b'RIFF' + struct.pack('<I', len(body)) + body, samples, loop


def convert_music(data):
    """A music file (_L1G) with one KOVS track, or with a table (ATSL) of tracks and the parts to play."""
    start, _, count, offset = struct.unpack_from('<4I', data, 12)
    if count != 1 or start != 0x1c or offset != 0x1c:
        raise Unsupported('unknown music layout')
    table = data[offset:]
    if table[:4] == b'KOVS':
        out = music_track(table)[0]
    elif table[:4] == b'ATSL':
        tracks, entries, _, head = struct.unpack_from('<4I', table, 20)
        out = bytearray(table[:head])
        out[13] = 6  # platform
        for k in range(tracks):
            entry = entries + 40 * k
            old, = struct.unpack_from('<I', table, entry + 4)
            if table[old:old + 4] != b'KOVS':
                raise Unsupported('unknown music layout')
            riff, samples, loop = music_track(table[old:])
            out += bytes(-len(out) % 16)
            struct.pack_into('<6I', out, entry + 4, len(out), len(riff), 48000, samples, loop, samples - 1 - loop)
            out += riff
    else:
        raise Unsupported('unknown music layout')
    return data[:8] + struct.pack('<5I', 0x1c + len(out), 0x1c, 11, 1, 0x1c) + bytes(out)


def convert(data, kind=None, gamedata=None):
    """The PS4 version of one DATA file; Unsupported when it cannot be converted yet.
    kind: see file_kinds; one of SLOTS for models whose textures must have the size of the game's."""
    parts = split(data)
    if parts and len(parts) == 2 and parts[0][:4] == b'_M1G' and parts[1][:4] == b'GT1G':
        return join(list(convert_model(*parts, kind)), data)
    mp = model_parts(data)
    if mp:
        return join(list(convert_model(mp[0], mp[1], kind)) + mp[2:], data)
    if parts and [p[:4] for p in parts[1:]] == [b'MDLK', b'GT1G', b'GT1G']:
        return convert_building(parts, data)
    if holds(data, (b'_A2G',)) or any(holds(p, (b'_A2G',)) for p in (split_tolerant(data) or ())):
        return convert_motions(data)
    if _has_aligned_magic(data, b'_A2G0300'):
        raise Unsupported('unconverted _A2G motion in unknown container ' + describe_unknown_model(data))
    if data[:4] == b'GT1G':
        return convert_picture(data, kind)
    if parts and len(parts) > 100 and all(p[:4] == b'GT1G' for p in parts):  # light of the map objects
        return join([convert_gt1g_platform(p) for p in parts], data)
    if data[:4] == b'_L1G':
        return convert_music(data)
    if holds(data, (b'_L1G', b'KOVS')):
        raise Unsupported('music in an unknown container')
    if stage_effects(data):
        return convert_stage_effects(data, gamedata)
    if holds(data, (b'LHSK',)):
        return convert_stage(data, gamedata)
    if parts and len(parts) == 2 and parts[1][:4] == b'GT1G' and b'MDLK' in parts[0][:0x100] and b'_M1G' in parts[0]:
        return convert_map_objects(data)
    if parts and len(parts) == 3 and parts[0][:4] == b'OFNI' and parts[1][:4] == b'_COK':
        return convert_stage_info(data)
    if parts and len(parts) == 3 and all(p[:4] == b'GT1G' for p in parts) and \
            all(picture_kind(read_textures(p)) == 'title' for p in parts):
        return join([convert_picture(p) for p in parts], data)  # in English, French and German (GitHub #58)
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


def item_number(item):
    files = (split(item) or [b''])[0]
    return struct.unpack_from('<I', files)[0] if len(files) >= 8 else -1


def file_kinds(info):
    """{DATA file: which of SLOTS its item uses, or 'wallpaper'}"""
    result = {}
    for item in split(info) or ():
        number = item_number(item)
        for low, high, kind in ITEM_KINDS + WALLPAPERS:
            if low <= number <= high:
                result.update(dict.fromkeys(item_files(item), kind))
    return result


def model_files(info):
    """The DATA files the game loads as the model of an officer, mount or weapon: the first of each item."""
    return {files[0] for files, number in ((item_files(item), item_number(item)) for item in split(info) or ())
            if files and any(low <= number <= high for low, high, _ in ITEM_KINDS)}


# The pack of promotional items has traditional Chinese names in the files of every language. The game
# has room for 10 letters in the name of a weapon and 24 in that of a costume.
PROMOTIONAL_NAMES = {
    0x1a3: '7UP Costume', 0x367: 'Dengeki PS Costume', 0x412: 'LAWSON Skirt Costume',
    0xbfc: 'Demon God Costume', 0xf07: 'LAWSON Qipao Costume',
    0x1447: 'Hong Pai', 0x1461: 'Bai Ying', 0x1462: 'Boxian Ji', 0x1463: 'Huang Zui',
}


def named(text, name):
    """A text block (XL, one row of strings) with this as its first string and no others."""
    columns, rows, width, head = struct.unpack_from('<HHHI', text, 6)
    if text[:4] != b'XL\x13\0' or rows != 1 or width != 4 * columns:
        return text
    body = name.encode('ascii') + bytes(4)
    offsets = [width] + [width + len(name) + 1] * (columns - 1)
    return b''.join([text[:4], struct.pack('<H', head + width + len(body)), text[6:head],
                     struct.pack('<%dI' % columns, *offsets), body])


def with_latin_names(info):
    """The INFO file with names that the games without Chinese letters can show (GitHub #58)."""
    items = split(info) or []
    for k, item in enumerate(items):
        name, parts = PROMOTIONAL_NAMES.get(item_number(item)), split(item)
        texts = split(parts[1]) if name and len(parts) > 1 else None
        if texts and texts[0][:4] == b'XL\x13\0':
            parts[1] = join([named(texts[0], name), *texts[1:]], parts[1])
            items[k] = join(parts, item)
    return join(items, info) if items else info


def data_numbers(info):
    """The DATA files an INFO file lists."""
    return {n for item in split(info) or () for n in item_files(item)}


def without_items(info, missing, keep=()):
    """The INFO file without the items that need a file that could not be converted: the game would
    offer them and then not find their data. Items whose only unconverted files are in keep stay:
    a stage entry also registers the stage's ownership flag, file ownership table entries and stage
    parameters that scenarios on that stage read even when their own files converted. None when no
    item is left."""
    items = split(info) or []
    blocking = set(missing) - set(keep)
    kept = [item for item in items if not blocking.intersection(item_files(item))]
    return info if len(kept) == len(items) else join(kept) if kept else None


def stage_probe_number(item_number):
    """Local DLC DATA file number for a stage item's PS4-only PL1G light-probe grid, or None."""
    if 0x5e8 <= item_number <= 0x60f:
        return item_number + 0x275f  # (stage_id = item - 0x5ac) + 0x6aa5 - 0x3d9a
    if 0x1229 <= item_number <= 0x124c:
        return item_number + 0x3b7e  # (stage_id = item - 0x11b7) + 0x8acf - 0x3d9a
    return None


def stage_light_probe():
    """Minimal uncompressed 1x1x1 neutral ambient PL1G (v0x50, 144 bytes) for Steam DLC stages."""
    header = (b'PL1G'
              + struct.pack('<III', 0x50, 144, 1)
              + struct.pack('<6f', 200000.0, 200000.0, 200000.0, -100000.0, -100000.0, -100000.0)
              + struct.pack('<HHHBBHH', 1, 1, 1, 1, 1, 1, 1)
              + bytes(12))
    # entry[4] == 0 takes the uncompressed direct-read path in 0xc56238; entry[1] >= 1 for lookup.
    chunk = struct.pack('<8I', 0, 1, 0, 48, 0, 0, 0, 0)
    # Place probe underground at y=-50000 so distance is strictly non-zero (no div-by-zero in 0xc512aa).
    # SH dequantization is (b / 255.0) * 3.0 - 1.5: 212 ~= +1.0 neutral ambient, 127 ~= 0.0.
    probe = struct.pack('<3fII', 0.0, -50000.0, 0.0, 0, 0) + bytes([212, 212, 212] + [127] * 24 + [0])
    return header + chunk + probe


def stage_effect_colours(stage_info):
    """The 144-byte file with the effect colour of each of the 9 light presets of a stage, from its Steam
    OFNI file. For the DLC stages the table of the PS4 game itself (LINKDATA entry 0x217e) mostly has
    the ambient light of these presets. Without a usable OFNI file: the value of its unused entries."""
    parts = split(stage_info or b'')
    if parts and len(parts) == 3 and parts[0][:4] == b'OFNI' and len(parts[0]) >= 0x80:
        pos, size = light_presets(parts[0])
        if size == 9 * 0x1f0:
            presets = [parts[0][pos + i * 0x1f0:pos + (i + 1) * 0x1f0] for i in range(9)]
            return b''.join(preset[:12] + struct.pack('<f', 1.0) for preset in presets)
    return struct.pack('<4f', 0.025, 0.025, 0.025, 1.0) * 9


def stage_extra_files(number, read):
    """[(DATA file, content)] that the PS4 game wants for a stage item and the Steam version does not have.
    read(DATA file) gives a file of the Steam version or None. Without the effect colours the game
    skips loading the textures of all effects on that stage (0x70e7c0: 0x70ef50 fails, 0x70f2a0 is
    not called), so that no hit, element or musou effect can be seen."""
    probe = stage_probe_number(number)
    if probe is None:
        return []
    if number <= 0x60f:
        colours, stage_info = number + 0x52ea, number + 0x13a2  # stage_id + 0x9630, + 0x56e8, - 0x3d9a
    else:
        colours, stage_info = number + 0x4685, number + 0x39c2  # stage_id + 0x95d6, + 0x8913, - 0x3d9a
    return [(probe, stage_light_probe()), (colours, stage_effect_colours(read(stage_info)))]


def with_stage_files(info, read=lambda number: None):
    """Append the missing PS4 files (stage_extra_files) to the stage entries in an INFO blob.
    Returns (updated_info, [(local_file_number, content), ...])."""
    items = split(info) or []
    new_items, extra_files = [], []
    for item in items:
        parts = split(item)
        if parts and len(parts[0]) >= 8:
            number, count = struct.unpack_from('<II', parts[0], 0)
            present = item_files(item)
            added = [(n, blob) for n, blob in stage_extra_files(number, read) if n not in present]
            if added and len(parts[0]) == 8 + 8 * count:
                files = (struct.pack('<II', number, count + len(added)) + parts[0][8:]
                         + b''.join(struct.pack('<II', n, len(blob)) for n, blob in added))
                item = join([files, *parts[1:]], item)
                extra_files += added
        new_items.append(item)
    return (join(new_items, info), extra_files) if extra_files else (info, [])


def model_parts(data):
    """[_M1G, GT1G, ...] for a single-model container (allowing extra non-model parts and up to 64 bytes
    of missing trailing padding on the last non-empty entry), or None."""
    parts = split_tolerant(data)
    if not parts or len(parts) < 2 or parts[0][:4] != b'_M1G' or parts[1][:4] != b'GT1G':
        return None
    if any(holds(p, (b'_M1G', b'GT1G')) for p in parts[2:]):
        return None
    return parts


def describe_unknown_model(data):
    text = '(%d bytes: %s)' % (len(data), data[:48].hex(' ', 4))
    if len(data) >= 12:
        count, = struct.unpack_from('<I', data)
        if 1 <= count <= 16 and 4 + 8 * count <= len(data):
            entries = []
            for k in range(min(count, 6)):
                offset, size = struct.unpack_from('<II', data, 4 + 8 * k)
                magic = data[offset:offset + 4].hex() if 0 <= offset < len(data) else 'EOF'
                entries.append('%d:@%d+%d(%s)' % (k, offset, size, magic))
            text = text[:-1] + '; table=[%s])' % ', '.join(entries)
    return text


def check_model(data):
    """Unsupported unless this is a pack of one model. The game crashes on anything else in its place, and
    convert() copies what it does not know (GitHub #54: the mount of 316870, D03946). The start of
    the file goes to the log, to tell what it is."""
    if model_parts(data) is None:
        raise Unsupported('unknown model format ' + describe_unknown_model(data))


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

    scan_dirs = [root]
    try:
        for entry in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
            if entry.is_dir():
                scan_dirs.append(entry)
    except OSError:
        return found

    for folder in scan_dirs:
        try:
            entries = sorted(folder.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if entry.is_file():
                low = entry.name.lower()
                if low.endswith('.zip'):
                    _index_dw8e_zip(entry, found, priorities)
                else:
                    match = DW8E_BIN_RE.match(entry.name)
                    if match:
                        dw8e_id = int(match.group(1))
                        if priorities.get(dw8e_id, 99) > 1:
                            found[dw8e_id] = ('file', str(entry))
                            priorities[dw8e_id] = 1
            elif entry.is_dir():
                match = DW8E_DIR_RE.match(entry.name)
                if not match:
                    continue
                dw8e_id = int(match.group(1))
                if priorities.get(dw8e_id, 99) <= 3:
                    continue
                try:
                    sub_files = [p for p in entry.iterdir() if p.is_file()]
                except OSError:
                    continue
                g1ms = [p for p in sub_files if p.suffix.lower() == '.g1m']
                g1ts = [p for p in sub_files if p.suffix.lower() == '.g1t']
                if len(g1ms) == 1 and len(g1ts) == 1:
                    found[dw8e_id] = ('pair', str(g1ms[0]), str(g1ts[0]))
                    priorities[dw8e_id] = 3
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
    if kind in SLOTS:
        expected = SLOTS[kind]
        if count != len(expected):
            raise Unsupported('G1T slot count %d != %d' % (count, len(expected)))
        for k, exp in enumerate(expected):
            rel, = struct.unpack_from('<I', g1t, table + 4 * k)
            off = table + rel
            if off + 8 > len(g1t):
                raise Unsupported('truncated G1T texture header')
            hdr = g1t[off:off + 8]
            got = (hdr[2] & 0x0f, hdr[2] >> 4, hdr[0] >> 4)
            if got != exp:
                raise Unsupported('G1T slot %d layout %s != %s' % (k, got, exp))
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


def load_dw8e_model(locator, kind=None, allow_any_shader=False):
    """Load, unpack (if needed), assemble, and validate a native PS4 DW8E model from a locator."""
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
    return validate_ps4_model(data, kind=kind, allow_any_shader=allow_any_shader)


def _convert_job(job):
    source, target, kind = job[:3]
    gamedata = job[3] if len(job) > 3 else None
    is_model = job[4] if len(job) > 4 else False
    dw8e_locator = job[5] if len(job) > 5 else None
    if dw8e_locator is not None and kind in ('officer', 'mount'):
        try:
            data = load_dw8e_model(dw8e_locator, kind=kind)
        except (Unsupported, OSError, struct.error, IndexError, ValueError,
                zlib.error, zipfile.BadZipFile, KeyError):
            pass
        else:
            if target:
                Path(target).write_bytes(data)
            return source, None, True
    try:
        data = Path(source).read_bytes()
        if is_model:
            check_model(data)
        data = convert(data, kind, gamedata)
    except (Unsupported, OSError, struct.error, IndexError, ValueError, zlib.error) as error:
        return source, '%s: %s' % (type(error).__name__, error), False
    if target:
        Path(target).write_bytes(data)
    return source, None, False


def convert_file(job):
    return _convert_job(job)[:2]


def steam_file(source, language, number):
    """One DATA file of a Steam RES folder, None when it is not there."""
    try:
        return (Path(source) / ('D%05d%s.bin' % (number, language))).read_bytes()
    except OSError:
        return None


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


CONVERTER_VERSION = 8
STAMP_NAME = '.steam-dlc-meta.json'
_FINGERPRINT_CACHE = {}


def converter_fingerprint():
    """Stable identifier for this converter version and script contents (cached by mtime and size)."""
    path = Path(__file__).resolve()
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
        cached = _FINGERPRINT_CACHE.get(key)
        if cached is not None:
            return cached
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        result = f'v{CONVERTER_VERSION}-{digest}'
        _FINGERPRINT_CACHE[key] = result
        return result
    except OSError:
        return f'v{CONVERTER_VERSION}'


def read_conversion_meta(folder):
    """Reads STAMP_NAME from a converted Steam DLC folder, or None if missing/invalid."""
    try:
        data = json.loads((Path(folder) / STAMP_NAME).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_conversion_meta(output, source, language, gamedata, summary=None, dw8e=None):
    """Atomically writes conversion metadata into the converted Steam DLC root."""
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    payload = {
        'converter_version': CONVERTER_VERSION,
        'converter_fingerprint': converter_fingerprint(),
        'source': str(Path(source)),
        'language': language,
        'gamedata': str(gamedata or ''),
        'has_gamedata': bool(gamedata),
        'dw8e': str(dw8e or ''),
        'has_dw8e': bool(dw8e),
    }
    if summary is not None:
        payload['summary'] = summary
    tmp = out / (STAMP_NAME + '.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n',
                   encoding='utf-8', newline='\n')
    os.replace(tmp, out / STAMP_NAME)


def looks_like_steam_dlc_dir(folder):
    """True when `folder` looks like output produced by this Steam DLC converter."""
    path = Path(folder)
    if not path.is_dir():
        return False
    if (path / STAMP_NAME).is_file():
        return True
    try:
        children = [p for p in path.iterdir() if p.is_dir()]
    except OSError:
        return False
    if any(len(p.name) == 16 and p.name.startswith('DW8XLDLC00316') for p in children):
        return True
    if any(len(p.name) == 16 and p.name.startswith('0000000000316') for p in children):
        return True
    if path.name.lower() == 'steam-dlc' and any(len(p.name) == 16 for p in children):
        return True
    return False


def conversion_status(folder, game_dir=None, dw8e_dir=None):
    """Returns 'not_steam', 'outdated', 'missing_gamedata', 'missing_dw8e', or 'current'."""
    if not folder or not looks_like_steam_dlc_dir(folder):
        return 'not_steam'
    meta = read_conversion_meta(folder)
    if not meta or meta.get('converter_fingerprint') != converter_fingerprint():
        return 'outdated'
    if not meta.get('has_gamedata') and game_dir and find_ps4_gamedata(game_dir):
        return 'missing_gamedata'
    if not meta.get('has_dw8e') and dw8e_dir and summarize_dw8e_source(dw8e_dir)['total'] > 0:
        return 'missing_dw8e'
    return 'current'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='RES folder of the Steam version')
    parser.add_argument('output', type=Path, nargs='?', help='folder for the add-on folders; none: only try')
    parser.add_argument('--language', choices='EJT', help='default: the language of the game in --gamedata')
    parser.add_argument('--packs', help='app ids, separated by commas (default: all)')
    parser.add_argument('--jobs', type=int, default=max(1, min(6, (os.cpu_count() or 2) // 2)))
    parser.add_argument('--progress-file', type=Path,
                        help='write conversion progress as one JSON object here (for the launcher)')
    parser.add_argument('--gamedata', type=Path, default=None,
                        help='PS4 GameData folder (source of the terrain shaders and stage effects)')
    parser.add_argument('--dw8e', type=Path, default=None,
                        help='DW8E PS4 DLC folder or .zip (native PS4 2K PBR costume/mount models)')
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
    gamedata = str(find_ps4_gamedata(args.gamedata) or '')
    args.language = args.language or game_language(gamedata)
    dw8e_index = index_dw8e_source(args.dw8e) if args.dw8e else {}
    if dw8e_index:
        print('DW8E source indexed: %d models' % len(dw8e_index), flush=True)
    for info in info_files(args.source, args.language):
        pack = info.stem[:-1]
        if wanted and pack not in wanted:
            continue
        target = args.output / (LABEL % int(pack)) / 'USRDIR' / 'DLC' if args.output else None
        data = info.read_bytes()
        if args.language != 'T':
            data = with_latin_names(data)
        numbers, kinds, models = sorted(data_numbers(data)), file_kinds(data), model_files(data)
        if target:
            (target / 'DATA').mkdir(parents=True, exist_ok=True)
            (target / 'INFO' / (pack + '.bin')).unlink(missing_ok=True)  # of an earlier conversion
        packs.append((pack, data, target))
        for n in numbers:
            kind = kinds.get(n)
            is_model = n in models
            dw8e_num = dw8e_number_for(n, kind) if (dw8e_index and is_model) else None
            dw8e_loc = dw8e_index.get(dw8e_num) if dw8e_num is not None else None
            jobs.append((str(args.source / ('D%05d%s.bin' % (n, args.language))),
                         str(target / 'DATA' / ('%05d.bin' % n)) if target else None,
                         kind, gamedata, is_model, dw8e_loc))
    missing, stage_missing, dw8e_used = set(), set(), 0
    write_progress(0, len(jobs))
    if args.jobs <= 1:
        results = map(_convert_job, jobs)
    else:
        pool = ProcessPoolExecutor(args.jobs)
        results = pool.map(_convert_job, jobs, chunksize=4)
    try:
        for k, (source, error, used_dw8e) in enumerate(results, 1):
            if used_dw8e:
                dw8e_used += 1
            if error:
                number = int(Path(source).stem[1:6])
                missing.add(number)
                if error.endswith(STAGE_UNSUPPORTED):
                    stage_missing.add(number)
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
        kept = without_items(data, missing, stage_missing)
        extra_files = []
        if kept:
            kept, extra_files = with_stage_files(kept, partial(steam_file, args.source, args.language))
        total, left = len(split(data) or ()), len(split(kept) or ()) if kept else 0
        all_items += total
        kept_items += left
        print('%s: %d of %d items' % (pack, left, total), flush=True)
        # Only failed files are removed (in case an earlier run wrote them); converted files of
        # left-out items stay on disk because direct file-number loads still need shared tables.
        if target:
            for number in missing.intersection(data_numbers(data)):
                (target / 'DATA' / ('%05d.bin' % number)).unlink(missing_ok=True)
        if target and kept:
            for number, blob in extra_files:
                (target / 'DATA' / ('%05d.bin' % number)).write_bytes(blob)
            (target / 'INFO').mkdir(exist_ok=True)
            (target / 'INFO' / (pack + '.bin')).write_bytes(kept)
        elif target and not any((target / 'DATA').iterdir()):
            for folder in (target / 'INFO', target / 'DATA', target, target.parent, target.parent.parent):
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()  # nothing of this pack could be converted
    if dw8e_used:
        print('DW8E native PS4 models used: %d' % dw8e_used, flush=True)
    print('%d of %d files done' % (len(jobs) - len(missing), len(jobs)))
    summary = {'packs': len(packs), 'files_total': len(jobs), 'files_failed': len(missing),
               'items_kept': kept_items, 'items_total': all_items, 'dw8e_used': dw8e_used}
    if args.output:
        write_conversion_meta(args.output, args.source, args.language, gamedata, summary=summary, dw8e=args.dw8e)
    write_progress(len(jobs), len(jobs), summary=summary, finished=True)
    print('SUMMARY ' + json.dumps(summary), flush=True)
    return 0


if __name__ == '__main__':
    multiprocessing.freeze_support()
    sys.exit(main())
