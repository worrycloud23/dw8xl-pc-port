# SPDX-License-Identifier: GPL-2.0-or-later
"""Xbox button icons over DW8XL's PlayStation ones (GitHub #13), following the button map.

The runtime replaces a game texture with <folder>/<hash>_*.dds when the XXH3-64 of the game's bytes
for it is <hash> (gpu/.../texture_replace.h, folders in SANCTUARY_TEXTURE_PACKS). The hashes below
are the HK release's (CUSA00159) icons, found with SANCTUARY_DUMP_TEXTURES=1. Each one shows the
Xbox button that now presses its PlayStation button (SANCTUARY_PAD_MAP, the launcher's 手柄 page),
built from the pieces tools/make_button_icons.py draws (several, and the controller picture, drawn by
dnfwan12, GitHub #18). The RGBA8 pieces hold red and blue swapped, as the game's icons do. Pure
Python: run.py calls build() at every start.

Variant 'pc' (dw8xl.ini glyph_variant): the pieces in launcher/button_icons/xbox_pc replace those of
the same name, the PC release mod's own drawings at their native size (dnfwan12, GitHub #18).
Variant 'custom': the player's own pieces in <UserData>/button_icons/xbox_custom (GitHub #44), same
names and formats as launcher/button_icons/xbox; a missing piece falls back to the bundled one.
"""
import struct
from pathlib import Path

ICON_DIR = Path(__file__).resolve().parents[1] / 'launcher' / 'button_icons' / 'xbox'
VARIANT_DIRS = {'pc': ICON_DIR.parent / 'xbox_pc'}
_variant_dir = None  # set by build()
LABELS = ('A', 'B', 'X', 'Y', 'LB', 'RB', 'LT', 'RT', 'LS', 'RS', 'MENU', 'VIEW')
SDL_LABELS = {'a': 'A', 'b': 'B', 'x': 'X', 'y': 'Y', 'leftshoulder': 'LB', 'rightshoulder': 'RB',
              'leftstick': 'LS', 'rightstick': 'RS', 'start': 'MENU', 'back': 'VIEW'}
# The runtime's defaults (src/runtime_pad.c); SANCTUARY_PAD_MAP changes them per PS4 button.
DEFAULT_MAP = {'cross': 'a', 'circle': 'b', 'square': 'x', 'triangle': 'y', 'l1': 'leftshoulder',
               'r1': 'rightshoulder', 'l3': 'leftstick', 'r3': 'rightstick', 'options': 'start',
               'touchpad_right': 'back'}
# Not remapped: the triggers, the stick itself and the D-pad.
FIXED = {'l2': 'LT', 'r2': 'RT', 'right_stick': 'RS',
         'left_stick_ud': 'LS_UP', 'left_stick_lr': 'LS_LR', 'dpad': 'DPAD'}

# game texture -> (piece, width, height, PS4 buttons shown)
GAME_ICONS = {
    '3a3fa846bc431e69': ('icon', 64, 64, ('cross',)),
    '8735cec61945409e': ('icon', 64, 64, ('circle',)),
    '892b7a23693639f3': ('icon', 64, 64, ('square',)),
    '78729d7afc424946': ('icon', 64, 64, ('triangle',)),
    'e64b953ede486cf0': ('icon', 64, 64, ('l1',)),
    '811cf087cb9fcb11': ('icon', 64, 64, ('r1',)),
    '7b4eef7bae011d53': ('icon', 64, 64, ('l2',)),
    '77e75717d672df01': ('icon', 64, 64, ('r2',)),
    'f457f6b2c6ed0736': ('icon', 64, 64, ('right_stick',)),
    '5f0396d832fd9508': ('pair', 128, 64, ('l1', 'r1')),
    'e2d662d5eaf39c74': ('pair', 128, 64, ('l2', 'r2')),
    'c164163ec0a81254': ('labelled', 128, 64, ('options',)),
    '6308c1ff2d97a354': ('labelled', 128, 64, ('touchpad_right',)),  # "PAD BUTTON"
    # The left stick prompts of the controller settings and button guide pages (up/down, left/right).
    '516eca981763d794': ('icon', 64, 64, ('left_stick_ud',)),
    'becf623a5148d8d2': ('icon', 64, 64, ('left_stick_lr',)),
    # The D-pad prompt of the menu bar ("十字鍵 選擇" and others; dnfwan12, GitHub #18).
    'bf96f3a56bb6778c': ('icon', 64, 64, ('dpad',)),
}
# Whole pictures, the same for every button map: the controller on the button guide page.
GAME_PICTURES = {
    '10bc89d3176c4e42': ('pad_picture', 1024, 512),
}
# GitHub #18: the outlined BC3 glyph atlas (256x128, 64x64 cells) of the camp talk prompt above an
# officer and of other 3D prompts: its cells, left to right and top to bottom.
GLYPH_ATLASES = {
    '08dc0e73e2d74d15': ('circle', 'cross', 'triangle', 'square', 'l1', 'l2', 'r1', 'r2'),
}
GLYPH_CELL = 64
HEADER = 148  # DDS header + DX10 header
DXGI_RGBA8, DXGI_BC3 = 28, 77


def dds_bytes(width, height, data, dxgi=DXGI_RGBA8):
    """DDS with the DX10 header, one mip: RGBA8 unorm (or BC3 unorm blocks), what the runtime checks
    against the texture it replaces."""
    flags = 0x1 | 0x2 | 0x4 | 0x1000  # caps, height, width, pixel format
    if dxgi == DXGI_RGBA8:
        flags, pitch = flags | 0x8, width * 4
    else:
        flags, pitch = flags | 0x80000, len(data)  # linear size
    header = struct.pack('<4sIIIIIII44x', b'DDS ', 124, flags, height, width, pitch, 0, 1)
    header += struct.pack('<II4sIIIII', 32, 0x4, b'DX10', 0, 0, 0, 0, 0)  # pixel format: FourCC
    header += struct.pack('<IIIII', 0x1000, 0, 0, 0, 0)
    header += struct.pack('<IIIII', dxgi, 3, 0, 1, 0)  # 2D, one layer
    return header + data


def parse_map(spec):
    """SANCTUARY_PAD_MAP ("cross=b,circle=a") over the defaults: PS4 button -> SDL button."""
    mapping = dict(DEFAULT_MAP)
    for entry in (spec or '').split(','):
        button, _, source = entry.partition('=')
        if button.strip() and source.strip():
            mapping[button.strip().lower()] = source.split('|')[0].strip().lower()
    return mapping


def label_for(button, mapping):
    return FIXED.get(button) or SDL_LABELS.get(mapping.get(button, ''))


def piece(kind, label):
    for folder in (_variant_dir, ICON_DIR):
        path = folder / f'{kind}_{label}.dds' if folder else None
        if path and path.is_file():
            return path.read_bytes()[HEADER:]
    return None


def build(out_dir, pad_map='', variant='', custom_dir=None):
    """Writes the icons for this button map (and icon variant) to out_dir; returns how many.
    custom_dir: the folder of variant 'custom'."""
    global _variant_dir
    _variant_dir = Path(custom_dir) if variant == 'custom' and custom_dir else VARIANT_DIRS.get(variant)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob('*.dds'):
        old.unlink()
    mapping = parse_map(pad_map)
    count = 0
    for hash_, (kind, width, height, buttons) in GAME_ICONS.items():
        labels = [label_for(b, mapping) for b in buttons]
        if None in labels:  # mapped to nothing or to the touchpad: the game's icon stays
            continue
        if kind == 'pair':
            halves = [piece('half', label) for label in labels]
            if None in halves:
                continue
            rows = bytearray()
            for y in range(height):  # the two 60x48 plates side by side, the rest transparent
                if y < 48:
                    rows += halves[0][y * 240:(y + 1) * 240] + halves[1][y * 240:(y + 1) * 240]
                    rows += bytes((width - 120) * 4)
                else:
                    rows += bytes(width * 4)
            rgba = bytes(rows)
        else:
            rgba = piece(kind, labels[0])
            if rgba is None:
                continue
        if len(rgba) != width * height * 4:
            continue
        (out_dir / f'{hash_}_{width}x{height}_RGBA8.dds').write_bytes(dds_bytes(width, height, rgba))
        count += 1
    for hash_, (name, width, height) in GAME_PICTURES.items():
        path = ICON_DIR / f'{name}.dds'
        if path.is_file() and path.stat().st_size == HEADER + width * height * 4:
            (out_dir / f'{hash_}_{width}x{height}_RGBA8.dds').write_bytes(path.read_bytes())
            count += 1
    for hash_, buttons in GLYPH_ATLASES.items():
        atlas = glyph_atlas(buttons, mapping)
        if atlas is not None:
            width, height, blocks = atlas
            (out_dir / f'{hash_}_{width}x{height}_BC3.dds').write_bytes(
                dds_bytes(width, height, blocks, DXGI_BC3))
            count += 1
    return count


def glyph_atlas(buttons, mapping):
    """The atlas from the BC3 glyph_<LABEL>.dds cells (64x64, 16x16 blocks of 16 bytes), or None
    when a button has no Xbox glyph (the game's atlas stays then)."""
    columns = 4
    cells = [piece('glyph', label_for(b, mapping) or '') for b in buttons]
    cell_bytes = (GLYPH_CELL // 4) ** 2 * 16
    if any(cell is None or len(cell) != cell_bytes for cell in cells):
        return None
    rows = (len(cells) + columns - 1) // columns
    row_bytes = GLYPH_CELL // 4 * 16  # one block row of one cell
    out = bytearray()
    for row in range(rows):
        for block_row in range(GLYPH_CELL // 4):
            for column in range(columns):
                cell = cells[row * columns + column]
                out += cell[block_row * row_bytes:(block_row + 1) * row_bytes]
    return GLYPH_CELL * columns, GLYPH_CELL * rows, bytes(out)
