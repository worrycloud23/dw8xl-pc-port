# SPDX-License-Identifier: GPL-2.0-or-later
"""Image/BC3/UI-picture and Vorbis/KOVS/BGM helpers extracted from steam_dlc.py.

Also provides standalone modding helpers:
  - encode_dds_bytes(image_source): PNG/PIL RGBA image -> DX9 DXT5 (BC3) .dds bytes
  - ogg_to_bgm_slot(ogg_bytes, loop_sample=0): 48 kHz stereo Ogg Vorbis -> PS4 _L1G BGM slot
  - kovs_to_bgm_slot(kovs_bytes): KOVS / _L1G -> PS4 _L1G BGM slot
"""
import struct
import zlib
from functools import lru_cache
from pathlib import Path

from koei_format import Unsupported, read_textures, write_textures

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


def encode_dds_bytes(image_source):
    """Encodes a PIL Image or image file path (.png/.jpg/.bmp/.tga/.webp) to DX9 DXT5 (BC3) .dds bytes."""
    from PIL import Image
    if isinstance(image_source, (str, Path)):
        with Image.open(image_source) as opened:
            image = opened.convert('RGBA')
    else:
        image = image_source.convert('RGBA')
    width, height = image.size
    if width < 4 or height < 4 or width % 4 != 0 or height % 4 != 0:
        raise ValueError(f'Texture dimensions must be multiples of 4 and >= 4x4 (got {width}x{height})')
    payload = bc3_encode(image, width, height)
    pitch = (width // 4) * 16
    # DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PIXELFORMAT | DDSD_LINEARSIZE
    flags = 0x00081007
    header = struct.pack('<4s7I', b'DDS ', 124, flags, height, width, pitch * (height // 4), 0, 0)
    header += bytes(44) + struct.pack('<8I', 32, 4, struct.unpack('<I', b'DXT5')[0], 0, 0, 0, 0, 0)
    header += struct.pack('<5I', 0x1000, 0, 0, 0, 0)
    return header + payload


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


def bc3_picture(image, arrange_fn=None):
    """An RGBA canvas as a PS4 platform 11 BC3 GT1G (block order and headers of model textures)."""
    if arrange_fn is None:
        from steam_dlc import arrange as arrange_fn
    width, height = image.size
    header = bytes((0x10, 8, ((height.bit_length() - 1) << 4) | (width.bit_length() - 1), 0)) + bytes.fromhex('00102110')
    raw = write_textures([(0, header, PIC_EXTRA, bc3_encode(image, width, height))], 0)
    return write_textures([arrange_fn(read_textures(raw)[0])], 11)


def convert_picture(g1t, item_kind=None):
    """A bare PC interface picture GT1G as a PS4 one. Unknown bare GT1Gs are left alone.
    item_kind: see file_kinds; the previews of wallpapers and stages differ on the PS4 only."""
    from PIL import Image
    from steam_dlc import arrange, convert_gt1g_platform, opaque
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
        return bc3_picture(paste_top_left(image, 1024, 128, (0, 0, 0, 0), 1.5), arrange)
    if kind == 'wall_pic':
        # PS4 stage previews (e.g. slot 12343) are 1024x512 BC3 with the 512x256 picture at 1.5x from (0, 0).
        image = dds_image(textures[0][3], 512, 256, True)
        return bc3_picture(paste_top_left(image, 1024, 512, (0, 0, 0, 0), 1.5), arrange)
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


def _pack_vorbis_riff(ogg_bytes, loop=0):
    """Packs a 48 kHz stereo Ogg Vorbis stream into the runtime's ATRAC9-V RIFF container."""
    pages = ogg_pages(ogg_bytes)
    if not pages:
        raise Unsupported('empty Ogg stream')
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


def music_track(kovs):
    """(RIFF file, samples, first sample of the loop) for a KOVS track (Ogg Vorbis, its first 256 bytes
    XORed with their position). The PS4 game only plays ATRAC9, which it reads as blocks of equal size
    and length and hands to the system's decoder. The RIFF header says ATRAC9, but its decoder
    settings start with V: src/runtime_vorbis.c then decodes the Ogg pages in the blocks."""
    size, loop = struct.unpack_from('<2I', kovs, 4)
    ogg = bytearray(kovs[0x20:0x20 + size])
    if len(ogg) != size or size < 256:
        raise Unsupported('damaged music file')
    ogg[:256] = bytes(b ^ k for k, b in enumerate(ogg[:256]))
    return _pack_vorbis_riff(bytes(ogg), loop)


def _wrap_l1g(payload, header_prefix=b'_L1G0000'):
    return header_prefix[:8] + struct.pack('<5I', 0x1c + len(payload), 0x1c, 11, 1, 0x1c) + bytes(payload)


def ogg_to_bgm_slot(ogg_bytes, loop_sample=0):
    """Wraps a 48 kHz stereo Ogg Vorbis stream into a single-track PS4 _L1G BGM slot blob."""
    riff, _samples, _loop = _pack_vorbis_riff(bytes(ogg_bytes), int(loop_sample))
    return _wrap_l1g(riff)


def kovs_to_bgm_slot(kovs_bytes):
    """Converts a standalone KOVS track (or _L1G music file) into a PS4 _L1G BGM slot blob."""
    if kovs_bytes[:4] == b'_L1G':
        return convert_music(kovs_bytes)
    if kovs_bytes[:4] == b'KOVS':
        riff = music_track(kovs_bytes)[0]
        return _wrap_l1g(riff)
    raise Unsupported('expected KOVS or _L1G music data')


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
    return _wrap_l1g(out, data[:8])
