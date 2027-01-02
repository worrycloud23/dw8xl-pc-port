# SPDX-License-Identifier: GPL-2.0-or-later
"""Draws the Xbox button icons that replace DW8XL's PlayStation ones (launcher/button_icons/xbox).

Each Xbox button gets its pieces here, drawn at the size and place of the PlayStation icons they
cover: icon_<LABEL>.dds (64x64, a lone button), half_<LABEL>.dds (60x48, one plate of the L1 R1 /
L2 R2 bars), labelled_<LABEL>.dds (128x64, the OPTIONS / PAD BUTTON prompt) and glyph_<LABEL>.dds
(a 64x64 BC3 cell of the outlined glyph atlas of the 3D prompts, GitHub #18). Which piece goes
over which game texture follows the player's button map, so run.py puts them together at every
start (scripts/button_icons.py). Nothing is taken from the game or from Microsoft. Needs Pillow:
run it again after changing a drawing and commit the .dds files (players need no Pillow).

    python tools/make_button_icons.py [--preview out/button_icons.png]
"""
import argparse
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(ROOT / 'scripts')
from button_icons import DXGI_BC3, GLYPH_CELL, ICON_DIR, LABELS, dds_bytes  # noqa: E402

FONT = ROOT / 'gpu' / 'third_party' / 'imgui' / 'misc' / 'fonts' / 'Roboto-Medium.ttf'  # Apache-2.0
SS = 4  # drawn at 4x, then reduced: smooth edges

# Xbox face colours.
FACE_COLOURS = {'A': (96, 196, 64), 'B': (226, 64, 50), 'X': (52, 120, 230), 'Y': (240, 192, 40)}


def font(size):
    return ImageFont.truetype(str(FONT), size * SS)


def box(*values):
    return [v * SS for v in values]


def text(draw, centre, label, size, fill, stroke=2, stroke_fill=(16, 16, 16)):
    draw.text((centre[0] * SS, centre[1] * SS), label, font=font(size), fill=fill, anchor='mm',
              stroke_width=stroke * SS, stroke_fill=stroke_fill)


def vertical_gradient(size, top, bottom):
    gradient = Image.new('RGBA', size)
    pixels = gradient.load()
    for y in range(size[1]):
        t = y / max(size[1] - 1, 1)
        colour = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,)
        for x in range(size[0]):
            pixels[x, y] = colour
    return gradient


def shaded(image, shape, top, bottom):
    """Fills shape (a function drawing a mask) with a top-to-bottom gradient."""
    mask = Image.new('L', image.size)
    shape(ImageDraw.Draw(mask))
    image.paste(vertical_gradient(image.size, top, bottom), (0, 0), mask)


def face(image, label, colour):
    draw = ImageDraw.Draw(image)
    draw.ellipse(box(2, 8, 46, 45), fill=(12, 12, 12, 255))                  # side of the button
    draw.ellipse(box(3, 9, 45, 44), fill=(40, 40, 40, 255))
    draw.ellipse(box(2, 3, 46, 39), fill=(12, 12, 12, 255))                  # rim
    shaded(image, lambda d: d.ellipse(box(4, 5, 44, 37), fill=255), (112, 112, 112), (58, 58, 58))
    text(draw, (24, 21.5), label, 22, colour)


def shoulder(image, label):
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(box(2, 9, 46, 41), radius=6 * SS, fill=(12, 12, 12, 255))
    draw.rounded_rectangle(box(3, 10, 45, 40), radius=5 * SS, fill=(36, 36, 36, 255))
    draw.rounded_rectangle(box(4, 3, 44, 33), radius=7 * SS, fill=(12, 12, 12, 255))
    shaded(image, lambda d: d.rounded_rectangle(box(6, 5, 42, 31), radius=5 * SS, fill=255),
           (104, 104, 104), (56, 56, 56))
    text(draw, (24, 18), label, 19, (250, 250, 250))


def stick(image, label):
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(box(15, 26, 33, 45), radius=6 * SS, fill=(12, 12, 12, 255))  # shaft
    draw.rounded_rectangle(box(17, 27, 31, 43), radius=5 * SS, fill=(40, 40, 40, 255))
    draw.ellipse(box(2, 3, 46, 35), fill=(12, 12, 12, 255))
    shaded(image, lambda d: d.ellipse(box(4, 5, 44, 33), fill=255), (112, 112, 112), (58, 58, 58))
    text(draw, (24, 19), label, 17, (250, 250, 250))


def half(image, label):
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(box(0, 0, 60, 48), radius=4 * SS, fill=(18, 22, 28, 255))
    shaded(image, lambda d: d.rounded_rectangle(box(2, 2, 58, 46), radius=3 * SS, fill=255),
           (78, 90, 104), (34, 40, 50))
    size = 30 if len(label) <= 2 else 17
    text(draw, (30, 24), label, size, (214, 222, 230), stroke=1, stroke_fill=(20, 24, 30))


def labelled(image, label):
    glyph = label.lower()
    draw = ImageDraw.Draw(image)
    text(draw, (36, 11), label, 17, (250, 250, 250), stroke=2)
    small_button(image, (36, 35), glyph)


def small_button(image, centre, glyph, scale=1.0):
    """The small round View / Menu key, its symbol on it."""
    draw = ImageDraw.Draw(image)
    cx, cy = centre

    def at(x0, y0, x1, y1):
        return box(cx + x0 * scale, cy + y0 * scale, cx + x1 * scale, cy + y1 * scale)

    draw.ellipse(at(-13, -12, 13, 12), fill=(12, 12, 12, 255))
    shaded(image, lambda d: d.ellipse(at(-11, -10, 11, 10), fill=255), (112, 112, 112), (58, 58, 58))
    white = (245, 245, 245, 255)
    width = max(1, round(2 * scale)) * SS
    if glyph == 'menu':  # three lines
        for y in (-5, 0, 5):
            draw.rounded_rectangle(at(-6, y - 1, 6, y + 1), radius=SS, fill=white)
    else:  # two overlapping windows
        draw.rounded_rectangle(at(-7, -6, 3, 2), radius=SS, outline=white, width=width)
        draw.rounded_rectangle(at(-3, -2, 7, 6), radius=SS, fill=(70, 70, 70, 255), outline=white,
                               width=width)


def lone(image, label):
    """A button by itself, in the 64x64 slot of a PlayStation face/shoulder/stick icon."""
    if label in FACE_COLOURS:
        face(image, label, FACE_COLOURS[label])
    elif label in ('LB', 'RB', 'LT', 'RT'):
        shoulder(image, label)
    elif label in ('LS', 'RS'):
        stick(image, label)
    else:
        small_button(image, (24, 22), label.lower(), scale=1.6)


PIECES = {'icon': ((64, 64), lone, LABELS),
          'half': ((60, 48), half, LABELS),
          'labelled': ((128, 64), labelled, ('MENU', 'VIEW'))}
# Pieces drawn by dnfwan12 (GitHub #18) and kept as they are: not written here. Also theirs:
# icon_LS_UP / icon_LS_LR (the left stick prompts) and pad_picture.dds (the controller on the
# button guide page).
CONTRIBUTED = {f'icon_{label}' for label in ('A', 'B', 'X', 'Y', 'LB', 'RB', 'LT', 'RT', 'RS')} | \
              {f'half_{label}' for label in ('LB', 'RB', 'LT', 'RT')} | {'labelled_MENU', 'labelled_VIEW'}

# GitHub #18: the outlined glyphs of the 3D prompts (the camp talk prompt): one colour per cell, an
# opaque rim around a see-through body, as in the game's atlas. Lighter than FACE_COLOURS, as the
# game's own glyphs are.
GLYPH_COLOURS = {'A': (128, 224, 96), 'B': (255, 104, 96), 'X': (96, 156, 255), 'Y': (255, 212, 72)}
GLYPH_BODY_ALPHA = 76  # the game's glyphs: 255 on the rim, 76 inside
GLYPH_RIM = 1.5        # rim width in pixels


def glyph_shape(mask, label):
    """The glyph's shape at SS times its 64x64 cell."""
    draw = ImageDraw.Draw(mask)
    if label in GLYPH_COLOURS:  # a ring with the letter in it, like the game's circle
        draw.ellipse(box(3, 3, 61, 61), outline=255, width=7 * SS)
        draw.text((32 * SS, 32.5 * SS), label, font=font(30), fill=255, anchor='mm',
                  stroke_width=2 * SS, stroke_fill=255)
    else:  # white letters, like the game's L1 / R2
        size = 33 if len(label) <= 2 else 17
        draw.text((32 * SS, 32 * SS), label, font=font(size), fill=255, anchor='mm',
                  stroke_width=SS, stroke_fill=255)


def glyph(image, label):
    mask = Image.new('L', image.size)
    glyph_shape(mask, label)
    rim = round(GLYPH_RIM * SS)
    body = mask.filter(ImageFilter.MinFilter(2 * rim + 1))
    alpha = ImageChops.add(ImageChops.subtract(mask, body),
                           body.point(lambda v: v * GLYPH_BODY_ALPHA // 255))
    colour = GLYPH_COLOURS.get(label, (255, 255, 255))
    image.paste(Image.new('RGBA', image.size, colour + (255,)), (0, 0))
    image.putalpha(alpha)


def bc3_blocks(image):
    """BC3 (DXT5) blocks of an RGBA image whose sides are multiples of 4: the runtime replaces a
    texture only with one of its own format. Endpoints are each block's extremes; enough for
    one colour per cell and smooth alpha."""
    width, height = image.size
    pixels = image.load()
    out = bytearray()
    for by in range(0, height, 4):
        for bx in range(0, width, 4):
            block = [pixels[bx + x, by + y] for y in range(4) for x in range(4)]
            out += bc3_alpha([p[3] for p in block]) + bc3_colour([p[:3] for p in block])
    return bytes(out)


def bc3_alpha(values):
    a0, a1 = max(values), min(values)
    if a0 == a1:
        return bytes((a0, a1)) + bytes(6)
    palette = [a0, a1] + [((7 - i) * a0 + i * a1) // 7 for i in range(1, 7)]
    bits = 0
    for i, v in enumerate(values):
        index = min(range(8), key=lambda k: abs(palette[k] - v))
        bits |= index << (3 * i)
    return bytes((a0, a1)) + bits.to_bytes(6, 'little')


def rgb565(c):
    return (round(c[0] * 31 / 255) << 11) | (round(c[1] * 63 / 255) << 5) | round(c[2] * 31 / 255)


def unpack565(v):
    return ((v >> 11) * 255 // 31, ((v >> 5) & 63) * 255 // 63, (v & 31) * 255 // 31)


def bc3_colour(colours):
    lo = tuple(min(c[i] for c in colours) for i in range(3))
    hi = tuple(max(c[i] for c in colours) for i in range(3))
    c0, c1 = rgb565(hi), rgb565(lo)
    if c0 == c1:
        return c0.to_bytes(2, 'little') * 2 + bytes(4)
    if c0 < c1:
        c0, c1 = c1, c0
    e0, e1 = unpack565(c0), unpack565(c1)
    palette = [e0, e1] + [tuple((2 * a + b) // 3 for a, b in zip(e0, e1)),
                          tuple((a + 2 * b) // 3 for a, b in zip(e0, e1))]
    bits = 0
    for i, c in enumerate(colours):
        index = min(range(4), key=lambda k: sum((palette[k][j] - c[j]) ** 2 for j in range(3)))
        bits |= index << (2 * i)
    return c0.to_bytes(2, 'little') + c1.to_bytes(2, 'little') + bits.to_bytes(4, 'little')


def render(size, draw, label):
    image = Image.new('RGBA', (size[0] * SS, size[1] * SS), (0, 0, 0, 0))
    draw(image, label)
    return image.resize(size, Image.LANCZOS)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--preview', type=Path, help='also write a PNG of every piece')
    args = parser.parse_args()
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    images = []
    for kind, (size, draw, labels) in PIECES.items():
        for label in labels:
            image = render(size, draw, label)
            images.append(image)
            if f'{kind}_{label}' in CONTRIBUTED:
                continue
            # The game's RGBA8 icons hold red and blue swapped (its sampler swaps them back):
            # the pieces are stored the same way (GitHub #18). BC3 glyphs are not swapped.
            r, g, b, a = image.split()
            stored = Image.merge('RGBA', (b, g, r, a))
            (ICON_DIR / f'{kind}_{label}.dds').write_bytes(dds_bytes(*image.size, stored.tobytes()))
    for label in LABELS:
        image = render((GLYPH_CELL, GLYPH_CELL), glyph, label)
        # One colour in every pixel, transparent ones too (the resize darkened those): clean BC3.
        alpha = image.getchannel('A')
        image = Image.new('RGBA', image.size, GLYPH_COLOURS.get(label, (255, 255, 255)) + (255,))
        image.putalpha(alpha)
        (ICON_DIR / f'glyph_{label}.dds').write_bytes(
            dds_bytes(*image.size, bc3_blocks(image), DXGI_BC3))
        images.append(image)
    if args.preview:
        columns = 12
        sheet = Image.new('RGBA', (columns * 136, ((len(images) + columns - 1) // columns) * 72),
                          (90, 90, 120, 255))
        for i, image in enumerate(images):
            sheet.alpha_composite(image, ((i % columns) * 136, (i // columns) * 72))
        args.preview.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(args.preview)
    print(f'{len(images)} pieces in {ICON_DIR}')


if __name__ == '__main__':
    main()
