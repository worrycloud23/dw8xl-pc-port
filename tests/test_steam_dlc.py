import math
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(Path(__file__).resolve().parents[1] / 'scripts')
import steam_dlc as dlc  # noqa: E402


def alpha(block):
    bits = int.from_bytes(block[2:], 'little')
    return [dlc.alpha_palette(block)[bits >> 3 * k & 7] for k in range(16)]


def alpha_block(a, b, indices):
    return bytes((a, b)) + sum(v << 3 * k for k, v in enumerate(indices)).to_bytes(6, 'little')


INDICES = [0, 1, 2, 3, 4, 5, 6, 7] * 2


def test_containers():
    parts = [b'one!', b'', b'three...']
    assert dlc.split(dlc.join(parts)) == parts
    assert dlc.split(b'GT1G0600' + bytes(40)) is None


@pytest.mark.parametrize('ends', [(127, 0), (126, 20), (255, 127), (200, 40), (0, 127), (127, 127)])
def test_opacity(ends):
    block = alpha_block(*ends, INDICES)
    for before, after in zip(alpha(block), alpha(dlc.opacity_block(block))):
        assert abs(min(255, before * 2) - after) <= 20


@pytest.mark.parametrize('ends', [(255, 127), (180, 130), (140, 90), (127, 0), (60, 200)])
def test_specular(ends):
    block = alpha_block(*ends, INDICES)
    c0, c1, bits = struct.unpack('<HHI', dlc.specular_block(block, 'cloth'))
    red = [c0 >> 11, c1 >> 11]
    red += [(2 * red[0] + red[1]) / 3, (red[0] + 2 * red[1]) / 3]
    for k, value in enumerate(alpha(block)):
        strength = max(0, value - 127) / 128
        assert abs(red[bits >> 2 * k & 3] * 255 / 31 - (14 + 116 * strength)) <= 24


def test_unchanged_and_unsupported():
    picture = dlc.join([b'BGIR' + bytes(12), bytes(16)])
    assert dlc.convert(picture) is picture
    with pytest.raises(dlc.Unsupported):
        dlc.convert(dlc.join([b'_L1G' + bytes(12)]))


def section(kind, count, data):
    return struct.pack('<III', kind, 12 + len(data), count) + data


def eye_model():
    """One submesh with the PC eye shader: position, normal and texture coordinates."""
    vertices = b''.join(struct.pack('<8f', v, 0, 0, 0, 0, 1, 0.5, 0.5) for v in range(3))
    group = [struct.pack('<9I', 0, shadow, 0, 1, 0, 0, 1, 0xffffffff, 0) + name.ljust(16, b'\0') +
             struct.pack('<4I', 0, 0xffffffff, 1, 0) for shadow, name in enumerate((b'EYE-P', b'SHADOW'))]
    parts = [
        section(0x10001, 1, bytes(4) + struct.pack('<16f', *[1] * 7, 0, 1.5, 1.5, 1.5, 600, 0, 0, 0, 0)),
        section(0x10002, 1, struct.pack('<4I6H6H', 0, 2, 1, 0, 0, 0, 1, 4, 4, 4, 1, 0, 128, 128, 4, 4)),
        section(0x10003, 1, struct.pack('<I', 0)),
        section(0x10004, 1, struct.pack('<4I', 0, 32, 3, 0) + vertices),
        section(0x10005, 1, struct.pack('<III12H', 1, 0, 3, 0, 0, 2, 0, 0, 12, 2, 3, 0, 24, 1, 5)),
        section(0x10008, 1, struct.pack('<14I', 53, 0, 0, 0, 0, 0, 0, 0, 1, 4, 0, 3, 0, 3)),
        section(0x10009, 2, b''.join(group))]
    body = b'DX9\0' + bytes(28) + struct.pack('<I', len(parts)) + b''.join(parts)
    geometry = b'GM1G4400' + struct.pack('<I', 12 + len(body)) + body
    return b'_M1G6300' + struct.pack('<4I', 24 + len(geometry), 24, 0, 1) + geometry


def test_model():
    colour = (2, bytes.fromhex('1008220000102110'), bytes.fromhex('0c0000000000000001000000'),
              (alpha_block(255, 127, INDICES) + bytes(8)))
    dirt = dlc.plain_texture(0x1234)
    model, g1t = dlc.split(dlc.convert(dlc.join([eye_model(), dlc.write_textures([colour, dirt])])))
    assert struct.unpack_from('<I', model, 8)[0] == len(model)
    assert b'PBB-AN\0' in model and b'SHADOW\0' in model and b'EYE-P' not in model
    textures = dlc.read_textures(g1t)
    # colour, normal, occlusion, specular, (second normal map), dirt mask: the game reads number 5
    assert len(textures) == 6 and textures[5] == dirt
    assert textures[3][1][1] == 6 and len(textures[3][3]) == 8
    at, parts = 24 + 48, {}
    for _ in range(7):
        kind, size, count = struct.unpack_from('<III', model, at)
        parts[kind] = model[at + 12:at + size]
        at += size
    assert [struct.unpack_from('<4H', parts[0x10002], 16 + 12 * k) for k in range(4)] == \
        [(0, 0, 1, 1), (3, 0, 2, 25), (2, 0, 5, 5), (1, 0, 3, 0)]
    _, stride, count, _ = struct.unpack_from('<4I', parts[0x10004])
    assert (stride, count) == (48, 3)
    tangent = struct.unpack_from('<4f', parts[0x10004], 16 + 32)
    assert abs(sum(v * v for v in tangent[:3]) - 1) < 1e-6 and abs(tangent[2]) < 1e-6


def test_rigid_submesh_gets_rigid_flag():
    """Submeshes without BLENDWEIGHT (1) or BLENDINDICES (2) must have bit 1 set (53 -> 55)."""
    v_rigid = b''.join(struct.pack('<8f', v, 0, 0, 0, 0, 1, 0.5, 0.5) for v in range(3))
    v_skin = b''.join(struct.pack('<3f4B5f', v, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0.5, 0.5) for v in range(3))
    buffers = (struct.pack('<4I', 0, 32, 3, 0) + v_rigid +
               struct.pack('<4I', 0, 36, 3, 0) + v_skin)
    layouts = (
        struct.pack('<III16H', 1, 0, 4,
                    0, 0, 2, 0, 0, 12, 2, 3, 0, 24, 1, 5, 0, 24, 1, 6) +
        struct.pack('<III20H', 1, 1, 5,
                    0, 0, 2, 0, 0, 12, 5, 2, 0, 16, 2, 3, 0, 28, 1, 5, 0, 28, 1, 6))
    submeshes = (
        struct.pack('<14I', 53, 0, 0, 0, 0, 0, 0, 0, 1, 4, 0, 3, 0, 3) +
        struct.pack('<14I', 53, 1, 0, 0, 0, 0, 0, 0, 1, 4, 0, 3, 0, 3))
    group = [struct.pack('<9I', 0, shadow, 0, 1, 0, 0, 1, 0xffffffff, 0) + name.ljust(16, b'\0') +
             struct.pack('<5I', 0, 0xffffffff, 2, 0, 1) for shadow, name in enumerate((b'STD', b'SHADOW'))]
    parts = [
        section(0x10001, 1, bytes(4) + struct.pack('<16f', *[1] * 7, 0, 1, 1, 1, 10, 0, 0, 0, 0)),
        section(0x10002, 1, struct.pack('<4I6H', 0, 1, 1, 0, 0, 0, 1, 4, 4, 4)),
        section(0x10003, 1, struct.pack('<I', 0)),
        section(0x10004, 2, buffers),
        section(0x10005, 2, layouts),
        section(0x10008, 2, submeshes),
        section(0x10009, 2, b''.join(group))]
    body = b'DX9\0' + bytes(28) + struct.pack('<I', len(parts)) + b''.join(parts)
    geometry = b'GM1G4400' + struct.pack('<I', 12 + len(body)) + body
    model_sec = b'_M1G6300' + struct.pack('<4I', 24 + len(geometry), 24, 0, 1) + geometry
    colour = (2, bytes.fromhex('1008220000102110'), bytes.fromhex('0c0000000000000001000000'),
              alpha_block(255, 127, INDICES) + bytes(8))
    model, _ = dlc.split(dlc.convert(dlc.join([model_sec, dlc.write_textures([colour])])))
    out_parts = {p[0]: p for p in dlc.split_geometry(model[24:])[0]}
    out_sub = [struct.unpack_from('<14I', out_parts[0x10008][2], 56 * k)[0] for k in range(2)]
    assert out_sub == [55, 53]


def test_normal_maps_have_a_record():
    normal = (3, bytes.fromhex('1006000000102110')[:3] + b'\x10' + bytes.fromhex('00102110'),
              bytes.fromhex('0c0000000000000000000000'), bytes(8))
    data = dlc.write_textures([dlc.plain_texture(1), normal, normal])
    size, table, count, _, records = struct.unpack_from('<5I', data, 8)
    assert (size, records) == (len(data), 24)
    assert struct.unpack_from('<I', data, table)[0] == 4 * count + records
    assert dlc.read_textures(data)[1] == normal


def test_surfaces_share_one_texture():
    s = dlc.GRID // 128
    cells = dlc.owner_map({(10 * s, 10 * s): {('eye', False): 3, ('skin', True): 1}, (100 * s, 100 * s): {('skin', True): 1}})
    assert cells[12 * s * dlc.GRID + 12 * s] == ('eye', False) and cells[99 * s * dlc.GRID + 90 * s] == ('skin', True)
    owners = list(dlc.block_owners(cells, 3, 5, 5))  # 32x32: 64, 16 and 4 blocks
    assert len(owners) == 84 and owners[0] == ('eye', False) and owners[54] == ('skin', True)
    normal = (3, bytes.fromhex('3006551000102110'), bytes(12), b'\x11' * 8 * 84)
    pixels = dlc.normal_texture(normal, cells)[3]
    assert struct.unpack_from('<HHI', pixels) == (dlc.FLAT, dlc.FLAT, 0) and pixels[8 * 54:8 * 55] == b'\x11' * 8


def test_texture_numbers_stay_inside_the_pack():
    block = struct.pack('<4I', 0, 2, 1, 1) + struct.pack('<12H', 0, 0, 1, 1, 4, 4, 5, 0, 3, 0, 4, 4)
    data = b'GM1G' + bytes(40) + struct.pack('<I', 2) + section(0x10001, 0, b'') + section(0x10002, 1, block)
    dlc.check_numbers(data, 6)
    with pytest.raises(ValueError):  # the game reads the memory behind the pack and crashes
        dlc.check_numbers(data, 5)


def texels(block, bits):
    """The 16 texel indices of an 8-byte block: 3 bits (BC3 alpha) or 2 bits (BC1 colour) each."""
    value = int.from_bytes(block, 'little') >> (16 if bits == 3 else 32)
    return [value >> bits * k & (1 << bits) - 1 for k in range(16)]


def place(column, row, columns):
    """Where the PS4 keeps a block: squares of 8x8, inside each one the bits take turns."""
    inside = sum((column >> k & 1) << 2 * k | (row >> k & 1) << 2 * k + 1 for k in range(3))
    return (row // 8 * max(1, columns // 8) + column // 8) * 64 + inside


@pytest.mark.parametrize('code', [6, 8])
def test_textures_get_the_size_and_order_of_the_game(code):
    words = 2 if code == 8 else 1
    # 128x64 with 3 levels; every block differs
    counts = [(32, 16), (16, 8), (8, 4)]
    blocks = [[bytes((level, 7 * k & 255, k & 255, k >> 8, 11 * k & 255, 29 * k & 255, 3 * k & 255, level + k & 255)) * words
               for k in range(c * r)] for level, (c, r) in enumerate(counts)]
    texture = (2, bytes((0x30, code, 0x67, 0)) + bytes.fromhex('00102110'), bytes(12), b''.join(sum(blocks, [])))
    flag, header, extra, pixels = dlc.fit(texture, (8, 7, 4), 0)
    assert (flag, header[:4]) == (0, bytes((0x40, 0x5a + code, 0x78, 0))) and extra[-1] == 1
    size = 8 * words
    assert len(pixels) == size * (64 * 32 + 32 * 16 + 16 * 8 + 8 * 8)
    # the new first level: each texel of the old one four times
    for column, row in ((0, 0), (5, 3), (31, 15), (17, 8)):
        old = blocks[0][row * 32 + column]
        for x in range(8):
            for y in range(8):
                at = size * place(2 * column + x // 4, 2 * row + y // 4, 64)
                new = pixels[at:at + size]
                for word in range(words):
                    bits = 3 if words == 2 and word == 0 else 2
                    a, b = old[8 * word:8 * word + 8], new[8 * word:8 * word + 8]
                    ends = 2 if bits == 3 else 4
                    assert a[:ends] == b[:ends]
                    assert texels(a, bits)[y // 2 * 4 + x // 2] == texels(b, bits)[y % 4 * 4 + x % 4]
    # the others are the old ones in another order
    start = size * 64 * 32
    for level, (columns, rows) in enumerate(counts):
        for k, block in enumerate(blocks[level]):
            at = start + size * place(k % columns, k // columns, columns)
            assert pixels[at:at + size] == block
        start += size * max(8, columns) * max(8, rows)


def test_fit_refuses_other_sizes():
    texture = (2, bytes.fromhex('3008670000102110'), bytes(12), bytes(range(256)) * 42)
    for slot in ((9, 8, 4), (8, 7, 6)):
        with pytest.raises(dlc.Unsupported):
            dlc.fit(texture, slot, 0)
    flat = dlc.fit(dlc.plain_texture(dlc.FLAT, 3), (10, 9, 1), 4)  # one colour fits everywhere
    assert flat[1] == bytes.fromhex('10609a1000102110') and len(flat[3]) == 256 * 128 * 8


def test_packs_match_what_the_game_made_room_for():
    """The game writes into textures it made beforehand and checks nothing."""
    colour = (2, bytes.fromhex('1008220000102110'), bytes.fromhex('0c0000000000000001000000'),
              alpha_block(255, 127, [0] * 16) + bytes(8))
    data = dlc.join([eye_model(), dlc.write_textures([colour, dlc.plain_texture(0x1234)])])
    g1t = dlc.split(dlc.convert(data, 'officer'))[1]
    _, table, count, platform, _ = struct.unpack_from('<5I', g1t, 8)
    headers = [g1t[table + o:table + o + 4] for o in struct.unpack_from('<%dI' % count, g1t, table)]
    assert platform == 11
    # the headers of the game's own officer packs
    assert headers == [bytes.fromhex(h) for h in ('a062bb00', 'a060bb10', '9060aa00', 'a060bb00', '10609a10', '9060aa00')]
    with pytest.raises(dlc.Unsupported):  # six textures, room for four
        dlc.convert(data, 'weapon')


def scenery_model(name, sets):
    """One submesh for each texture set [(texture, coordinates, use, layer)], all drawn with one shader."""
    ids = struct.pack('<%dI' % len(sets), *range(len(sets)))
    group = struct.pack('<9I', 0, 0, 0, 1, 0, 0, 1, 0xffffffff, 0) + name.ljust(16, b'\0') + \
        struct.pack('<3I', 0, 0xffffffff, len(sets)) + ids
    parts = [
        section(0x10001, 1, bytes(4) + struct.pack('<16f', *[1] * 7, 0, 1, 1, 1, 20, 5, 5, 5, 0)),
        section(0x10002, len(sets), b''.join(
            struct.pack('<4I', 0, len(e), 1, 0) + b''.join(struct.pack('<6H', *t, 4, 4) for t in e) for e in sets)),
        section(0x10008, len(sets), b''.join(
            struct.pack('<14I', 55, 0, 0, 0, 0, 0, k, 0, 1, 4, 0, 3, 0, 3) for k in range(len(sets)))),
        section(0x10009, 1, group)]
    body = b'DX9\0' + bytes(28) + struct.pack('<I', len(parts)) + b''.join(parts)
    geometry = b'GM1G4400' + struct.pack('<I', 12 + len(body)) + body
    return b'_M1G6300' + struct.pack('<4I', 24 + len(geometry), 24, 0, 1) + geometry


def building(models, textures):
    light_map = (0, bytes.fromhex('6008770000102111'), bytes.fromhex('0c0000000000000000000001'),
                 (alpha_block(255, 255, [0] * 16) + struct.pack('<HHI', 7, 7, 0)) * 1365)
    models = b'MDLK0001' + struct.pack('<I', len(models)) + b'PADD' + b''.join(models)
    return dlc.join([b'table...' * 4, models, dlc.write_textures(textures),
                     dlc.write_textures([light_map] * struct.unpack_from('<I', models, 8)[0])])


def colour_of(alpha):
    return (2, bytes.fromhex('1008550000102111'), bytes.fromhex('0c0000000000000000000001'),
            b''.join(alpha_block(alpha, alpha, [0] * 16) + struct.pack('<HHI', k, k, 0) for k in range(64)))


def test_building():
    glow = dlc.plain_texture(0x1234)
    lit, unlit = [(0, 0, 1, 4), (2, 0, 19, 0), (0, 1, 17, 0)], [(1, 0, 1, 4), (0, 1, 17, 0)]
    data = building([scenery_model(b'STD-EmLm', [lit, unlit])], [colour_of(255), colour_of(60), glow])
    table, models, shared, own = dlc.split(dlc.convert(data))
    assert table == b'table...' * 4 and b'PBB-EmLm\0' in models and b'STD-' not in models
    parts = {p[0]: p for p in dlc.split_geometry(dlc.model_sections(models[16:])[1][0])[0]}
    # 3 textures, a black one for the part that does not glow, and a specular map for each colour
    assert dlc.texture_sets(parts) == [
        [(0, 0, 1, 0, 4, 4), (4, 0, 2, 25, 4, 4), (2, 0, 19, 0, 4, 4), (0, 1, 17, 0, 4, 4)],
        [(1, 0, 1, 1, 4, 4), (5, 0, 2, 25, 4, 4), (3, 0, 19, 0, 4, 4), (0, 1, 17, 0, 4, 4)]]
    assert struct.unpack_from('<2I', shared, 16) == (6, 11) and struct.unpack_from('<2I', own, 16) == (1, 11)
    offset = struct.unpack_from('<I', own, 12)[0]
    start = offset + struct.unpack_from('<I', own, offset)[0]
    assert own[start:start + 8] == bytes.fromhex('1062880000102111')[:7] + b'\x10' and len(own) - start - 20 == 65536


def test_building_without_glow_uses_the_plain_shader():
    data = building([scenery_model(b'STD-EmLmN', [[(0, 0, 1, 4), (1, 0, 3, 0), (0, 1, 17, 0)]])],
                    [colour_of(200), dlc.plain_texture(dlc.FLAT, 3)])
    assert b'PBB-LmN\0' in dlc.split(dlc.convert(data))[1]


def test_building_stays_inside_the_room_the_game_has():
    models = [scenery_model(b'STD-Lm', [[(k, 0, 1, 4), (0, 1, 17, 0)] for k in range(20)])]
    strengths = [127 + 6 * k for k in range(20)]
    shared = dlc.split(dlc.convert(building(models, [colour_of(a) for a in strengths])))[2]
    assert struct.unpack_from('<I', shared, 16)[0] == dlc.BUILDING_TEXTURES
    with pytest.raises(dlc.Unsupported):
        dlc.convert(building(models, [colour_of(255)] * 31))


def test_items_tell_the_kind_of_pack():
    def item(number, *files):
        return dlc.join([struct.pack('<II', number, len(files)) + b''.join(struct.pack('<II', n, 4) for n in files)])
    info = dlc.join([item(0xfa, 1, 2), item(0x1228, 3), item(0x776, 4), item(0x185a, 5),
                     item(0x624, 6, 7), item(0x1446, 8)])
    assert dlc.file_kinds(info) == {1: 'officer', 2: 'officer', 3: 'mount', 4: 'weapon',
                                    6: 'wallpaper', 7: 'wallpaper', 8: 'wallpaper'}


def test_models_are_never_copied_unconverted():
    models = dlc.join([bytes(16), b'MDLK0001' + bytes(8) + eye_model(), dlc.write_textures([])])
    with pytest.raises(dlc.Unsupported):
        dlc.convert(models)
    other = b'MDLK0001' + struct.pack('<I', 1) + b'PADDOC1G' + bytes(20)  # the same list without models
    assert dlc.convert(other) is other


def test_item_without_a_known_model_is_left_out(tmp_path, monkeypatch):
    """GitHub #54: the mount D03946 was copied as it is and the game crashed on it."""
    def item(number, *files):
        return dlc.join([struct.pack('<II', number, len(files)) + b''.join(struct.pack('<II', n, 4) for n in files)])
    source, output = tmp_path / 'RES', tmp_path / 'out'
    source.mkdir()
    info = dlc.join([item(0x5ca, 3946, 3976), item(0x7f4, 4180, 8685), item(1, 1)])
    assert dlc.model_files(info) == {3946, 4180}
    model = dlc.join([b'_M1G' + bytes(12), dlc.write_textures([])])
    dlc.check_model(model)
    for other in (b'', b'XL13' + bytes(12), dlc.join([b'_M1G' + bytes(12)]), dlc.join([bytes(16), dlc.write_textures([])])):
        with pytest.raises(dlc.Unsupported):
            dlc.check_model(other)
    # 08685, not the first file of its item, is no model and stays
    for name, data in {'1T.bin': info, 'D03946T.bin': bytes(range(1, 60)), 'D03976T.bin': b'BGIR' + bytes(12),
                       'D04180T.bin': model, 'D08685T.bin': b'_HWB' + bytes(12), 'D00001T.bin': b'XL13'}.items():
        (source / name).write_bytes(data)
    folder = output / (dlc.LABEL % 1) / 'USRDIR' / 'DLC'
    (folder / 'DATA').mkdir(parents=True)
    (folder / 'DATA' / '03946.bin').write_bytes(b'copied by v0.2.11')
    monkeypatch.setattr(dlc, 'convert_model', lambda model, textures, kind: (b'_M1Gdone', textures))
    monkeypatch.setattr(sys, 'argv', ['steam_dlc.py', str(source), str(output), '--jobs', '1'])
    assert dlc.main() == 0
    assert dlc.data_numbers((folder / 'INFO' / '1.bin').read_bytes()) == {4180, 8685, 1}
    assert not (folder / 'DATA' / '03946.bin').exists()
    assert (folder / 'DATA' / '08685.bin').read_bytes() == b'_HWB' + bytes(12)


def test_model_parts_handles_trailing_padding_and_extra_parts():
    colour = (2, bytes.fromhex('1008220000102110'), bytes.fromhex('0c0000000000000001000000'),
              alpha_block(255, 127, INDICES) + bytes(8))
    model = eye_model()
    g1t = dlc.write_textures([colour, dlc.plain_texture(0x1234)])
    # Container claims 5 extra trailing padding bytes on GT1G (like D03946's non-aligned size).
    padded = dlc.join([model, g1t + bytes(5)])[:-5]
    assert dlc.split(padded) is None
    dlc.check_model(padded)
    out_model, out_g1t = dlc.split(dlc.convert(padded))
    assert b'PBB-AN\0' in out_model and len(dlc.read_textures(out_g1t)) == 6
    # Extra non-model part (e.g., XF1G effect) is preserved while _M1G/GT1G are converted.
    extra = b'XF1G0000' + bytes(12)
    three = dlc.join([model, g1t, extra])
    dlc.check_model(three)
    parts = dlc.split(dlc.convert(three))
    assert len(parts) == 3 and b'PBB-AN\0' in parts[0] and parts[2] == extra
    # Nested _M1G in an extra part is still rejected.
    with pytest.raises(dlc.Unsupported):
        dlc.check_model(dlc.join([model, g1t, model]))
    # Unknown binary with a container-like table includes decoded table summary in the error.
    unknown = dlc.join([b'XXXX' + bytes(12), b'YYYY' + bytes(12)])
    with pytest.raises(dlc.Unsupported, match=r'table=\[0:@20\+16\(58585858\), 1:@36\+16\(59595959\)\]'):
        dlc.check_model(unknown)


def test_second_conversion_replaces_the_first(tmp_path, monkeypatch):
    def item(number, *files):
        return dlc.join([struct.pack('<II', number, len(files)) + b''.join(struct.pack('<II', n, 4) for n in files)])
    source, output = tmp_path / 'RES', tmp_path / 'out'
    source.mkdir()
    for name, data in {'1T.bin': dlc.join([item(1, 1), item(2, 2, 3)]), '2T.bin': dlc.join([item(3, 4)]),
                       'D00001T.bin': b'BGIR' + bytes(12), 'D00002T.bin': b'BGIR' + bytes(12),
                       'D00003T.bin': b'KOVS' + bytes(12), 'D00004T.bin': b'KOVS' + bytes(12)}.items():
        (source / name).write_bytes(data)
    first, second = (output / (dlc.LABEL % n) / 'USRDIR' / 'DLC' for n in (1, 2))
    for folder, pack, number in ((first, 1, 2), (second, 2, 4)):  # what an older converter left
        for kind, name in (('INFO', '%d.bin' % pack), ('DATA', '%05d.bin' % number)):
            (folder / kind).mkdir(parents=True, exist_ok=True)
            (folder / kind / name).write_bytes(b'old')
    monkeypatch.setattr(sys, 'argv', ['steam_dlc.py', str(source), str(output), '--jobs', '1'])
    assert dlc.main() == 0
    # 00002 converted fine and stays on disk for direct file-number loads even though item 2 is left out
    assert [p.name for p in sorted((first / 'DATA').iterdir())] == ['00001.bin', '00002.bin']
    assert dlc.data_numbers((first / 'INFO' / '1.bin').read_bytes()) == {1}
    assert not second.exists()


def test_items_without_data_are_left_out():
    def item(*numbers):
        files = struct.pack('<II', 1, len(numbers)) + b''.join(struct.pack('<II', n, 4) for n in numbers)
        return dlc.join([files, b'name'])
    info = dlc.join([item(1, 2), item(3), item(4, 5)])
    assert dlc.data_numbers(info) == {1, 2, 3, 4, 5}
    assert dlc.without_items(info, set()) is info
    assert dlc.split(dlc.without_items(info, {5, 3})) == [item(1, 2)]
    assert dlc.without_items(info, {1, 3, 4}) is None
    assert dlc.split(dlc.without_items(info, {2, 3}, keep={3})) == [item(3), item(4, 5)]


def test_stage_items_stay_when_only_terrain_shader_pack_is_missing(tmp_path, monkeypatch):
    def item(number, *files):
        return dlc.join([struct.pack('<II', number, len(files)) + b''.join(struct.pack('<II', n, 4) for n in files)])
    source, output = tmp_path / 'RES', tmp_path / 'out'
    source.mkdir()
    # item 0x5e8: stage table 6378 plus terrain bundle 6778; item 5: music file 6
    (source / '1T.bin').write_bytes(dlc.join([item(0x5e8, 6378, 6778), item(5, 6)]))
    (source / 'D06378T.bin').write_bytes(b'XL13' + bytes(12))
    (source / 'D06778T.bin').write_bytes(dlc.join([b'GT1G0600' + bytes(12), b'LHSK7110' + bytes(12)]))
    (source / 'D00006T.bin').write_bytes(b'KOVS' + bytes(12))
    monkeypatch.setattr(sys, 'argv', ['steam_dlc.py', str(source), str(output), '--jobs', '1'])
    assert dlc.main() == 0
    folder = output / (dlc.LABEL % 1) / 'USRDIR' / 'DLC'
    assert dlc.data_numbers((folder / 'INFO' / '1.bin').read_bytes()) == {6378, 6778, 11591, 22738}
    assert (folder / 'DATA' / '06378.bin').read_bytes() == b'XL13' + bytes(12)
    assert (folder / 'DATA' / '11591.bin').read_bytes() == dlc.stage_light_probe()
    assert not (folder / 'DATA' / '06778.bin').exists()


def test_stage_effects_get_the_ones_every_ps4_stage_has(tmp_path):
    def effect(name, size=600_000):
        return b'XF1G4200' + name.ljust(size, b'\0')

    def pack(effects):
        table = bytes(k in effects for k in range(dlc.EFFECT_TABLE))
        return dlc.join([table, *(effects[k] for k in sorted(effects))])
    # Two stages of the game with 0, 2 and 5, one of them with 9, and a file that is no stage.
    stages = [pack({0: effect(b'ps0'), 2: effect(b'ps2', 16), 5: effect(b'ps5', 16)}),
              pack({0: effect(b'ps0'), 2: effect(b'ps2', 16), 5: effect(b'ps5', 16), 9: effect(b'ps9', 16)}),
              pack({7: effect(b'ps7')})]
    index, archive = b'', b''
    for stage in stages:
        index += struct.pack('<4Q', len(archive), len(stage), len(stage), 0)
        archive += stage
    (tmp_path / 'LINKDATA1.IDX').write_bytes(index)
    (tmp_path / 'LINKDATA1.BIN').write_bytes(archive)
    steam = pack({0: effect(b'pc0', 16), 9: effect(b'pc9', 16), 11: effect(b'pc11', 16)})
    out = dlc.convert(steam, None, str(tmp_path))
    found = dlc.stage_effects(out)
    assert {k: v[8:12].rstrip(b'\0') for k, v in found.items()} == {
        0: b'ps0', 2: b'ps2', 5: b'ps5', 9: b'ps9', 11: b'pc11'}
    assert dlc.convert(out, None, str(tmp_path)) == out
    # without the game's archives, or with a few effects only (a base), the file stays as it is
    assert dlc.convert(steam) is steam
    few = pack({9: effect(b'pc9', 16)})
    assert dlc.convert(few, None, str(tmp_path)) is few


def test_convert_stage_builds_ps4_terrain_bundle(monkeypatch):
    def gt1g_pool(width_exp, height_exp, count):
        header = bytes((0x10, 6, (height_exp << 4) | width_exp, 0x10)) + bytes.fromhex('00102110')
        pixels = bytes(8 * ((1 << width_exp) // 4) * ((1 << height_exp) // 4))
        textures = [(0, header, dlc.PIC_EXTRA, pixels) for _ in range(count)]
        return dlc.write_textures(textures, 0)

    def sky_pool():
        header = bytes.fromhex('1106330011112110')
        return dlc.write_textures([(0, header, dlc.PIC_EXTRA, bytes(6 * 32))] * 2, 0)

    sarg = b'SARG' + bytes(124)
    parts = [
        gt1g_pool(8, 8, 3),       # 0: outer GT1G pool
        b'KFTK0620' + bytes(200),  # 1: material table (kept verbatim, embedded GT1G stays platform 0)
        sky_pool(),               # 2: two cube maps
        gt1g_pool(6, 8, 2),       # 3
        gt1g_pool(8, 8, 1),       # 4
        b'LHSK7110' + bytes(50),  # 5..7: PC DirectX grass shaders
        b'LHSK7110' + bytes(50),
        b'LHSK7110' + bytes(50),
        dlc.join([sarg, dlc.write_textures([colour_of(9)])]),  # 8: grass parameters + grass atlas GT1G
    ]
    donors = (b'_S2G1000s5', b'_S2G1000s6', b'_S2G1000s7')
    monkeypatch.setattr(dlc, 'stage_shaders', lambda gd: donors)
    out = dlc.convert(dlc.join(parts), gamedata='/fake/gamedata')
    got = dlc.split(out)
    assert len(got) == 9
    expected_kftk = bytearray(parts[1])
    expected_kftk[0x93] = 1
    assert got[1] == bytes(expected_kftk)  # KFTK0620 patched only with PS4 _S2G flag 0x93=1
    assert tuple(got[5:8]) == donors
    for i, expected_count in ((0, 3), (2, 2), (3, 2), (4, 1)):
        size, table, count, platform = struct.unpack_from('<4I', got[i], 8)
        assert platform == 11 and count == expected_count
    sub8 = dlc.split(got[8])
    assert sub8[0] == sarg and struct.unpack_from('<2I', sub8[1], 16) == (4, 11)


def test_convert_stage_patches_kftk_flag_missing_normals_and_technique_ids(monkeypatch):
    def gt1g_pool(width_exp, height_exp, count):
        header = bytes((0x10, 6, (height_exp << 4) | width_exp, 0x10)) + bytes.fromhex('00102110')
        pixels = bytes(8 * ((1 << width_exp) // 4) * ((1 << height_exp) // 4))
        return dlc.write_textures([(0, header, dlc.PIC_EXTRA, pixels) for _ in range(count)], 0)

    def sky_pool():
        header = bytes.fromhex('1106330011112110')
        return dlc.write_textures([(0, header, dlc.PIC_EXTRA, bytes(6 * 32))] * 2, 0)

    c0, c1, c2, c3, c4, c5, v6, v7 = 2, 0, 0, 0, 1, 4, 16, 16
    cnt5_off = 0xb0 + c0 * 0x20
    gt1g1 = cnt5_off + c5 * 0x18 + c4 * 8 + v6 + v7
    kftk = bytearray(gt1g1)
    kftk[0:8] = b'KFTK0620'
    struct.pack_into('<I', kftk, 20, gt1g1)
    struct.pack_into('<8I', kftk, 0x24, c0, c1, c2, c3, c4, c5, v6, v7)
    kftk[0x93] = 0
    struct.pack_into('<HHI', kftk, 0xb0, 0, 1, 0x01010001)
    struct.pack_into('<HHI', kftk, 0xb0 + 0x20, 2, 0xffff, 0x01010000)
    for i, tid in enumerate((0x0000, 0x2015, 0x2101, 0x3004)):
        struct.pack_into('<H', kftk, cnt5_off + i * 0x18, tid)

    parts = [
        gt1g_pool(8, 8, 3),
        bytes(kftk),
        sky_pool(),
        gt1g_pool(6, 8, 2),
        gt1g_pool(8, 8, 1),
        b'LHSK7110' + bytes(50),
        b'LHSK7110' + bytes(50),
        b'LHSK7110' + bytes(50),
        dlc.join([b'SARG' + bytes(124), dlc.write_textures([colour_of(9)])]),
    ]
    donors = (b'_S2G1000s5', b'_S2G1000s6', b'_S2G1000s7')
    monkeypatch.setattr(dlc, 'stage_shaders', lambda gd: donors)
    got = dlc.split(dlc.convert(dlc.join(parts), gamedata='/fake/gamedata'))

    assert len(got[1]) == len(parts[1])
    assert got[1][0x93] == 1
    assert struct.unpack_from('<2I', got[0], 16) == (4, 11)
    assert struct.unpack_from('<HHI', got[1], 0xb0) == (0, 1, 0x01010001)
    assert struct.unpack_from('<HHI', got[1], 0xb0 + 0x20) == (2, 3, 0x01010001)
    remapped = tuple(struct.unpack_from('<H', got[1], cnt5_off + i * 0x18)[0] for i in range(4))
    assert remapped == (0x0000, 0x2115, 0x2111, 0x3104)


def test_info_files_only_numeric_app_ids(tmp_path):
    for name in ('316440T.bin', '316866T.bin', 'D00001T.bin', 'abcT.bin', '316440E.bin', '1T.bin'):
        (tmp_path / name).write_bytes(b'x')
    assert [p.name for p in dlc.info_files(tmp_path, 'T')] == ['1T.bin', '316440T.bin', '316866T.bin']


def test_find_steam_res_direct_and_game_folder(tmp_path):
    res = tmp_path / 'RES'
    res.mkdir()
    (res / '316440T.bin').write_bytes(b'x')
    (res / '316866T.bin').write_bytes(b'x')
    (res / '316866E.bin').write_bytes(b'x')
    assert dlc.find_steam_res(res) == (res, 'T', 2)
    assert dlc.find_steam_res(tmp_path) == (res, 'T', 2)
    assert dlc.find_steam_res(tmp_path, 'E') == (res, 'E', 1)
    assert dlc.find_steam_res(tmp_path / 'missing') == (None, None, 0)


def test_find_steam_res_falls_back_to_language_with_files(tmp_path):
    (tmp_path / '316440J.bin').write_bytes(b'x')
    assert dlc.find_steam_res(tmp_path) == (tmp_path, 'J', 1)


def test_check_output_dir_refuses_source(tmp_path):
    src = tmp_path / 'RES'
    src.mkdir()
    with pytest.raises(ValueError):
        dlc.check_output_dir(src, src)
    with pytest.raises(ValueError):
        dlc.check_output_dir(src, src / 'out')
    assert dlc.check_output_dir(src, tmp_path / 'out') == (tmp_path / 'out').resolve()


def test_main_jobs_one_writes_progress_file(tmp_path, monkeypatch):
    def item(number, *files):
        return dlc.join([struct.pack('<II', number, len(files)) + b''.join(struct.pack('<II', n, 4) for n in files)])
    source, output = tmp_path / 'RES', tmp_path / 'out'
    source.mkdir()
    (source / '1T.bin').write_bytes(dlc.join([item(1, 1), item(2, 2)]))
    (source / 'D00001T.bin').write_bytes(b'BGIR' + bytes(12))
    (source / 'D00002T.bin').write_bytes(b'KOVS' + bytes(12))
    progress = tmp_path / 'progress.json'
    monkeypatch.setattr(sys, 'argv', ['steam_dlc.py', str(source), str(output), '--jobs', '1',
                                      '--progress-file', str(progress)])
    assert dlc.main() == 0
    data = __import__('json').loads(progress.read_text(encoding='utf-8'))
    assert data['finished'] is True and data['done'] == data['total'] == 2
    assert data['summary'] == {'packs': 1, 'files_total': 2, 'files_failed': 1, 'items_kept': 1, 'items_total': 2, 'dw8e_used': 0}
    # music item 2 is dropped from INFO; unconverted DATA 00002 is not written
    assert dlc.data_numbers((output / (dlc.LABEL % 1) / 'USRDIR' / 'DLC' / 'INFO' / '1.bin').read_bytes()) == {1}
    assert not (output / (dlc.LABEL % 1) / 'USRDIR' / 'DLC' / 'DATA' / '00002.bin').exists()


SINE = Path(__file__).parent / 'data' / 'sine.ogg'  # 6 s, 48 kHz stereo


def kovs(ogg, loop):
    return (b'KOVS' + struct.pack('<2I', len(ogg), loop) + bytes(20)
            + bytes(b ^ k for k, b in enumerate(ogg[:256])) + ogg[256:])


def music(content):
    return b'_L1G0000' + struct.pack('<5I', 28 + len(content), 28, 0, 1, 28) + content


def check_track(riff, ogg, loop):
    """The RIFF file as 0xc82dc0 of the game reads it, and the Ogg pages where they are needed."""
    chunks, at = {}, 12
    assert riff[:4] == b'RIFF' and riff[8:12] == b'WAVE'
    while at < 8 + struct.unpack_from('<I', riff, 4)[0]:
        size, = struct.unpack_from('<I', riff, at + 4)
        chunks[riff[at:at + 4]] = riff[at + 8:at + 8 + size]
        at += 8 + size
    fmt, data = chunks[b'fmt '], chunks[b'data']
    tag, channels, rate, _, block = struct.unpack_from('<HHIIH', fmt)
    assert (tag, channels, rate, struct.unpack_from('<H', fmt, 18)[0], fmt[24:40]) == (0xfffe, 2, 48000, 1024, dlc.ATRAC9)
    assert fmt[44:48] == b'V\x02' + struct.pack('<H', block)
    samples, _, skipped = struct.unpack('<3I', chunks[b'fact'])
    assert struct.unpack_from('<2I', chunks[b'smpl'], 0x2c) == (loop + skipped, samples - 1 + skipped)
    assert len(data) % block == 0 and (samples + skipped + 1023) // 1024 == len(data) // block
    delay = skipped // 1024
    heads = [struct.unpack_from('<IIHH', data, k) for k in range(0, len(data), block)]
    assert [h[0] for h in heads] == list(range(len(heads))) and {h[1:] for h in heads} == {(heads[0][1], delay, 0)}
    stream = b''.join(data[k + 12:k + block] for k in range(0, len(data), block))
    end, before = 0, 0
    for position, page in dlc.ogg_pages(ogg):
        start = stream.index(page, end)
        end = start + len(page)
        assert (end - 1) // (block - 12) - before // 1024 <= delay  # there in time for its first sample
        if before:  # and not too early for a start at the block of any of its samples
            assert start // (block - 12) >= before // 1024
        before = position
    assert samples == before


def test_music_becomes_blocks_the_ps4_game_reads():
    ogg = SINE.read_bytes()
    new = dlc.convert(music(kovs(ogg, 100_000)))
    assert new[:8] == b'_L1G0000' and struct.unpack_from('<5I', new, 8) == (len(new), 28, 11, 1, 28)
    check_track(new[28:], ogg, 100_000)


def test_music_with_a_table_keeps_its_parts():
    ogg = SINE.read_bytes()
    tracks = [kovs(ogg, 100_000), kovs(ogg, 5)]
    head, parts = 40 + 2 * 40 + 8, b'theparts'
    first = head + len(tracks[0]) + 3
    table = b'ATSL' + struct.pack('<I4s4s6I', 40, b'\x00\x03\x03\x01', b'\x00\x01\x02\x01', 1000, 2, 40, 0, head, 0)
    for k, (offset, loop) in enumerate(((head, 100_000), (first, 5))):
        table += struct.pack('<10I', k, offset, len(tracks[k]), 48000, 288_000, loop, 288_000 - loop, 0, 120, 1)
    new = dlc.convert(music(table + parts + tracks[0] + bytes(3) + tracks[1]))[28:]
    assert new[12:16] == b'\x00\x06\x02\x01' and new[120:128] == parts and new[16:40] == table[16:40]
    for k, loop in enumerate((100_000, 5)):
        number, offset, size, rate, samples, start, rest, *left = struct.unpack_from('<10I', new, 40 + 40 * k)
        assert (number, rate, samples, start, rest, left) == (k, 48000, 288_000, loop, 288_000 - 1 - loop, [0, 120, 1])
        check_track(new[offset:offset + size], ogg, loop)


def test_unusable_music_is_left_out():
    ogg = SINE.read_bytes()
    for bad in (kovs(ogg, 288_000), kovs(ogg, 0)[:-1], kovs(b'x' * 1000, 0), b'RIFF' + bytes(400)):
        with pytest.raises(dlc.Unsupported):
            dlc.convert(music(bad))
    mono = ogg.replace(b'\x01vorbis' + bytes(4) + b'\x02', b'\x01vorbis' + bytes(4) + b'\x01')
    assert mono != ogg
    with pytest.raises(dlc.Unsupported, match='48 kHz stereo'):
        dlc.convert(music(kovs(mono, 0)))


def test_main_refuses_output_inside_source(tmp_path, monkeypatch):
    source = tmp_path / 'RES'
    source.mkdir()
    monkeypatch.setattr(sys, 'argv', ['steam_dlc.py', str(source), str(source / 'out')])
    with pytest.raises(ValueError):
        dlc.main()


# --- _A2G -> _A1G motions and bare GT1G interface pictures (synthetic data, no game files) ---


def pack_vec(x, y, z, exp=3):
    """Encode three numbers into one _A2G 64-bit coefficient word (inverse of packed_vector)."""
    scale = 2.0 ** (exp - 27) * 4096
    out = exp << 60
    for pos, value in ((40, x), (20, y), (0, z)):
        k = round(value / scale)
        assert -2 ** 19 <= k < 2 ** 19
        out |= (k & 0xfffff) << pos
    return out


def make_a2g(tracks_by_bone, fps=60, frames=60):
    """Build a minimal _A2G0300. tracks_by_bone: {bone: [(kind, [(end, (cx, cy, cz)), ...])]} where
    each cx/cy/cz is a (const, linear, quad, cubic) coefficient tuple over the segment's 0..1 param."""
    bones = sorted(tracks_by_bone)
    nb = len(bones)
    tracks_off = 28 + 4 * nb
    entries, body, segments = [], bytearray(), []
    for bone in bones:
        rel = len(body) // 4
        tlist = tracks_by_bone[bone]
        entries.append(len(tlist) | (bone << 4) | (rel << 16))
        for kind, segs in tlist:
            first = len(segments)  # first/count/records count 32-byte (4 x u64) segment records
            keys = [0] + [s[0] for s in segs[:-1]]  # stored u16s are segment start frames
            body += struct.pack('<HHI', kind, len(segs), first)
            body += struct.pack('<%dH' % len(keys), *keys)
            if len(keys) % 2:
                body += b'\0\0'
            for _, (cx, cy, cz) in segs:
                segments.append(struct.pack('<4Q', *(
                    pack_vec(cx[d], cy[d], cz[d]) for d in range(4))))
    track_bytes = len(body)
    coef = b''.join(segments)
    records = segments
    header = b'_A2G0300' + struct.pack('<IfHHII', 0, fps, frames, nb << 4, track_bytes, len(records))
    return header + struct.pack('<%dI' % nb, *entries) + bytes(body) + coef


def parse_a1g(data):
    """{bone: (op, channels)} with channels as [(keys*4 floats, key end times)] + duration."""
    assert data[:8] == b'_A1G2400' and len(data) % 16 == 0
    dur, = struct.unpack_from('<f', data, 16)
    nb, = struct.unpack_from('<H', data, 0x30)
    chans = {2: 4, 4: 7, 6: 10}
    bones = {}
    for k in range(nb):
        bone, at = struct.unpack_from('<II', data, 0x34 + 8 * k)
        at = 0x30 + at * 16
        op, = struct.unpack_from('<I', data, at)
        ch = []
        for i in range(chans[op]):
            n, off = struct.unpack_from('<II', data, at + 4 + 8 * i)
            off = at + off * 16
            vals = struct.unpack_from('<%df' % (4 * n), data, off)
            ends = struct.unpack_from('<%df' % n, data, off + 16 * n)
            ch.append((vals, ends))
        bones[bone] = (op, ch)
    return dur, bones


def eval_a1g_channel(channel, t):
    vals, ends = channel
    idx = next((i for i, e in enumerate(ends) if t <= e + 1e-6), len(ends) - 1)
    start = ends[idx - 1] if idx else 0.0
    u = (t - start) / (ends[idx] - start) if ends[idx] > start else 0.0
    a, b, c, d = vals[4 * idx:4 * idx + 4]
    return ((a * u + b) * u + c) * u + d


def test_motion_a2g_to_a1g_quaternion_translation_duration_and_root():
    # Bone 5 rotates around Z by a linearly growing angle 0 -> pi/2 over 60 frames (1 s) and
    # translates linearly along X from 0 to 1; _A2G rotation segment stores angle*t in 0..1 param.
    angle = 1.57079632679
    # rotation vector around Z = angle*u over 1 s -> axis tuple (z) has linear coefficient angle
    rot = [(60, ((0.0,) * 4, (0.0,) * 4, (0.0, angle, 0.0, 0.0)))]
    move = [(30, ((0.0, 1.0, 0.0, 0.0),) * 3), (60, ((1.0, 0.5, 0.0, 0.0),) * 3)]
    src = make_a2g({5: [(0, rot), (1, move)]}, fps=60, frames=60)
    out = dlc.convert(src)
    assert b'_A2G' not in out
    dur, bones = parse_a1g(out)
    assert abs(dur - 1.0) < 1e-5
    assert set(bones) == {0, 5}  # PS4 motions carry an identity root bone 0
    root_op, root_ch = bones[0]
    assert root_op == 4
    assert eval_a1g_channel(root_ch[3], 0.5) == pytest.approx(1.0)  # quaternion w = 1
    op, ch = bones[5]
    assert op == 4 and len(ch) == 7
    for t in (0.0, 0.1, 0.25, 0.5, 0.75, 1.0):
        half = t * angle / 2
        assert eval_a1g_channel(ch[0], t) == pytest.approx(0.0, abs=1e-3)
        assert eval_a1g_channel(ch[1], t) == pytest.approx(0.0, abs=1e-3)
        assert eval_a1g_channel(ch[2], t) == pytest.approx(math.sin(half), abs=1e-3)
        assert eval_a1g_channel(ch[3], t) == pytest.approx(math.cos(half), abs=1e-3)
    # piecewise translation check (0->0.5s: 0 to 1, 0.5->1s: 1 to 1.5)
    assert eval_a1g_channel(ch[4], 0.25) == pytest.approx(0.5, abs=1e-4)
    assert eval_a1g_channel(ch[4], 0.75) == pytest.approx(1.25, abs=1e-4)
    for _, ends in ch:
        assert ends[-1] == pytest.approx(1.0, abs=1e-5)


def test_motion_a2g_in_nested_container_keeps_pack_paths():
    rot = [(10, ((0.0, 0.0, 0.3, 0.0),) * 3)]
    m = dlc.convert_motion(make_a2g({1: [(0, rot)]}, fps=30, frames=30))
    inner = dlc.join([b'XL\x13\x00' + bytes(8), make_a2g({1: [(0, rot)]}, fps=30, frames=30)])
    outer = dlc.join([b'HEAD' + bytes(12), inner])
    out = dlc.convert(outer)
    parts = dlc.split(out)
    inner_parts = dlc.split(parts[1])
    assert [len(inner_parts), parts[0][:4], inner_parts[0][:4]] == [2, b'HEAD', b'XL\x13\x00']
    assert inner_parts[1][:4] == b'_A1G'
    assert dlc.convert(m) == m  # already converted motions pass through unchanged


def untile32(data, width, height):
    out = bytearray(len(data))
    pos = 0
    for top in range(0, height, 8):
        for left in range(0, width, 8):
            for m, p in enumerate(dlc.MORTON_POS):
                src = pos + m * 4
                x, y = left + (p & 7), top + (p >> 3)
                dst = (y * width + x) * 4
                out[dst:dst + 4] = data[src:src + 4]
            pos += 256
    return bytes(out)


def test_tile32_matches_untile_and_preserves_bgra_bytes():
    width, height = 16, 16
    pixels = b''.join(bytes((x % 256, y % 256, (x * y) % 256, 255)) for y in range(height) for x in range(width))
    assert untile32(dlc.tile32(pixels, width, height), width, height) == pixels
    with pytest.raises(dlc.Unsupported):
        dlc.tile32(pixels[:-4], width, height)


def test_weapon_and_square_icons_layout_and_channel_order():
    pytest.importorskip('PIL.Image')
    # weapon: solid BGRA (blue=10, green=20, red=200, alpha=255) in 256x128
    bgra = bytes((10, 20, 200, 255))
    src = dlc.write_textures([(0, bytes.fromhex('1001780011112110'), dlc.PIC_EXTRA, bgra * (256 * 128))], 0)
    out = dlc.convert(src)
    # read_textures refuses platform 11, so clear the platform word on a copy before reading
    assert out[:8] == b'GT1G0600'
    assert struct.unpack_from('<4I', out, 8)[3] == 11
    # temporarily clear platform word to reuse the parser
    patched = bytearray(out)
    struct.pack_into('<I', patched, 20, 0)
    t = dlc.read_textures(bytes(patched))[0]
    assert t[1].hex() == '100a890011112110' and t[2] == dlc.PIC_EXTRA
    assert len(t[3]) == 512 * 256 * 4 and len(out) == 524344
    raw = untile32(t[3], 512, 256)
    # (0,0) and (383,191) inside 1.5x area are the solid colour; (400, 0) outside 384x192 is transparent
    assert raw[0:4] == bgra and raw[(191 * 512 + 383) * 4:][:4] == bgra
    assert raw[(0 * 512 + 400) * 4:][:4] == bytes(4)
    # square: same check for 256x256 -> 512x512
    src_sq = dlc.write_textures([(0, bytes.fromhex('1001880011112110'), dlc.PIC_EXTRA, bgra * (256 * 256))], 0)
    out_sq = dlc.convert(src_sq)
    patched = bytearray(out_sq)
    struct.pack_into('<I', patched, 20, 0)
    t = dlc.read_textures(bytes(patched))[0]
    assert t[1].hex() == '100a990011112110' and len(out_sq) == 1048632
    raw = untile32(t[3], 512, 512)
    assert raw[(383 * 512 + 383) * 4:][:4] == bgra and raw[(400 * 512 + 400) * 4:][:4] == bytes(4)


def solid_bc3(width, height, rgba):
    a = rgba[3]
    c = ((rgba[0] * 31 // 255) << 11) | ((rgba[1] * 63 // 255) << 5) | (rgba[2] * 31 // 255)
    blk = bytes((a, a)) + bytes(6) + struct.pack('<HHI', c, c, 0)
    return blk * ((width // 4) * (height // 4))


def test_title_and_wall_pictures_sizes_and_layout():
    pytest.importorskip('PIL.Image')
    # title: 512x64 BC3 solid red (R=255,G=0,B=0 -> byte2 of 0xa? BC3 decoded is RGB then encoded to BC3)
    src = dlc.write_textures([(0, bytes.fromhex('1008690011112110'), dlc.PIC_EXTRA,
                              solid_bc3(512, 64, (255, 0, 0, 255)))], 0)
    out = dlc.convert(src)
    assert struct.unpack_from('<4I', out, 8)[3] == 11 and len(out) == 131128
    patched = bytearray(out); struct.pack_into('<I', patched, 20, 0)
    t = dlc.read_textures(bytes(patched))[0]
    assert t[1].hex() == '10627a0000102110'
    # untangle PS4 block order back to row-major blocks and decode with Pillow
    order = dlc.block_order(256, 32)
    rm = bytearray(len(t[3]))
    for pos, idx in enumerate(order):
        rm[idx * 16:(idx + 1) * 16] = t[3][pos * 16:(pos + 1) * 16]
    im = dlc.dds_image(bytes(rm), 1024, 128, True)
    alpha = im.getchannel('A')
    # scaled content pasted at (0, 0) with size (768, 96): alpha > 128 box
    xs = [x for x in range(1024) if max(alpha.getpixel((x, y)) for y in (10, 50, 80)) > 128]
    assert min(xs) in (0, 1) and max(xs) in (766, 767, 768)
    r, g, b, _ = im.getpixel((10, 10))
    assert r > 250 and g < 5 and b < 5  # RGB preserved in BC3

    # wall_pic: 512x256 BC3 -> 1024x512 BC3 (0x62), 1.5x pasted at (0, 0), transparent margins
    src2 = dlc.write_textures([(0, bytes.fromhex('1008890000102110'), dlc.PIC_EXTRA,
                               solid_bc3(512, 256, (200, 30, 10, 255)))], 0)
    out2 = dlc.convert(src2)
    patched = bytearray(out2); struct.pack_into('<I', patched, 20, 0)
    t2 = dlc.read_textures(bytes(patched))[0]
    assert t2[1].hex() == '10629a0000102110' and len(t2[3]) == 256 * 128 * 16  # 1024x512 BC3
    order2 = dlc.block_order(256, 128)
    rm2 = bytearray(len(t2[3]))
    for pos, idx in enumerate(order2):
        rm2[idx * 16:(idx + 1) * 16] = t2[3][pos * 16:(pos + 1) * 16]
    im2 = dlc.dds_image(bytes(rm2), 1024, 512, True)
    r2, g2, b2, a2 = im2.getpixel((10, 10))
    assert r2 > 190 and g2 < 45 and b2 < 25 and a2 > 250
    assert im2.getpixel((800, 400)) == (0, 0, 0, 0)

    # wall_tiles: 15 BC1 tiles -> 40 32-bit tiles
    bc1 = struct.pack('<HHI', 0xF800, 0xF800, 0) * (64 * 64)  # pure red RGB565
    src3 = dlc.write_textures([(0, bytes.fromhex('1006880011112110'), dlc.PIC_EXTRA, bc1)] * 15, 0)
    out3 = dlc.convert(src3)
    patched = bytearray(out3); struct.pack_into('<I', patched, 20, 0)
    t3 = dlc.read_textures(bytes(patched))
    assert len(t3) == 40 and all(x[1].hex() == '100a880000102110' for x in t3)
    assert len(out3) == 10486908
    # first tile row 0, first 8x8 pixel block -> B=0, R=255
    raw0 = untile32(t3[0][3], 256, 256)
    assert raw0[0] == 0 and raw0[2] > 250


def test_preview_of_a_wallpaper_is_not_compressed():
    pytest.importorskip('PIL.Image')
    src = dlc.write_textures([(0, bytes.fromhex('1008890000102110'), dlc.PIC_EXTRA,
                               solid_bc3(512, 256, (200, 30, 10, 255)))], 0)
    out = bytearray(dlc.convert(src, 'wallpaper'))
    assert len(out) == 2097208 and struct.unpack_from('<I', out, 20)[0] == 11  # as slot 12649 of the PS4 version
    struct.pack_into('<I', out, 20, 0)
    (_, header, _, pixels), = dlc.read_textures(bytes(out))
    assert header.hex() == '100a9a0011112110'
    rows = untile32(pixels, 1024, 512)
    blue, green, red, alpha = rows[:4]
    assert red > 190 and green < 45 and blue < 25 and alpha > 250
    assert rows[(383 * 1024 + 760) * 4 + 3] > 250  # the picture is 768x384
    assert rows[(390 * 1024 + 10) * 4:][:4] == rows[(10 * 1024 + 780) * 4:][:4] == bytes(4)


def test_titles_in_three_languages_stay_a_list():
    pytest.importorskip('PIL.Image')
    titles = [dlc.write_textures([(0, bytes.fromhex('1008690011112110'), dlc.PIC_EXTRA,
                                   solid_bc3(512, 64, colour))], 0)
              for colour in ((255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255))]
    out = dlc.convert(dlc.join(titles))
    assert len(out) == 393412  # as the titles in the archive of CUSA00365
    assert dlc.split(out) == [dlc.convert(title) for title in titles]


def text_block(*strings):
    head = b'\0' * len(strings) + b'\xff' * (-len(strings) % 4)
    offsets, body = [], b''
    for string in strings:
        offsets.append(4 * len(strings) + len(body))
        body += string + b'\0'
    size = 16 + len(head) + 4 * len(strings) + len(body)
    return struct.pack('<4sHHHHI', b'XL\x13\0', size, len(strings), 1, 4 * len(strings), 16 + len(head)) \
        + head + struct.pack('<%dI' % len(strings), *offsets) + body


def strings_of(text):
    size, columns, _, _, head = struct.unpack_from('<HHHHI', text, 4)
    assert size == len(text)
    starts = [head + o for o in struct.unpack_from('<%dI' % columns, text, head)]
    return [text[start:text.index(0, start)] for start in starts]


def test_promotional_items_get_latin_names():
    def item(number, text):
        return dlc.join([struct.pack('<4I', number, 1, 7, 4), dlc.join([text, b'', b'']), b'settings'])
    weapon, other = '\u8679\u62cd'.encode('big5'), text_block(b'Storm Runner')
    info = dlc.join([item(0x1447, text_block(weapon, b'')), item(0x1a3, text_block(weapon)), item(0x5ca, other)])
    named = dlc.split(dlc.with_latin_names(info))
    texts = [dlc.split(dlc.split(i)[1]) for i in named]
    assert [strings_of(t[0]) for t in texts] == [[b'Hong Pai', b''], [b'7UP Costume'], [b'Storm Runner']]
    assert all(t[1:] == [b'', b''] for t in texts)
    assert [dlc.split(i)[::2] for i in named] == [dlc.split(i)[::2] for i in dlc.split(info)]
    assert named[2] == dlc.split(info)[2]


def test_unwrap_info_texts_flattens_multilang_container():
    def item(number, texts):
        return dlc.join([struct.pack('<4I', number, 1, 7, 4), dlc.join(texts), b'settings'])
    en, fr, de = text_block(b'DW Costume'), text_block(b'DW - Tenue'), text_block(b'DW - Kost\xfcm')
    nested = dlc.join([en, fr, de])
    promo = text_block('\u8679\u62cd'.encode('big5'))
    info = dlc.join([
        item(0x13c, [nested, b'', b'', b'', b'']),
        item(0x1447, [promo, b'', b'', b'', b'']),
        item(0x999, [b'', b'', b'', b'', b'']),
    ])
    flat = dlc.split(dlc.unwrap_info_texts(info))
    flat_texts = [dlc.split(dlc.split(i)[1]) for i in flat]
    assert [t[:4] for t in flat_texts[0][:3]] == [b'XL\x13\0', b'XL\x13\0', b'XL\x13\0']
    assert [strings_of(t) for t in flat_texts[0][:3]] == [
        [b'DW Costume'], [b'DW - Tenue'], [b'DW - Kost\xfcm']]
    assert flat_texts[0][3:] == [b'', b'']
    # Bare XL promotional item and empty item stay untouched by unwrap_info_texts.
    assert flat[1] == dlc.split(info)[1]
    assert flat[2] == dlc.split(info)[2]
    # with_latin_names(..., slots=3) fills EN/FR/DE slots for promotional items.
    named = dlc.split(dlc.with_latin_names(dlc.unwrap_info_texts(info), slots=3))
    promo_texts = dlc.split(dlc.split(named[1])[1])
    assert [strings_of(t) for t in promo_texts[:3]] == [[b'Hong Pai'], [b'Hong Pai'], [b'Hong Pai']]
    assert promo_texts[3:] == [b'', b'']
    assert named[0] == flat[0]


def test_unknown_bare_g1t_left_unchanged():
    other = dlc.write_textures([(0, bytes.fromhex('1001040011112110'), dlc.PIC_EXTRA, bytes(1024))], 0)
    assert dlc.convert(other) == other


def test_arrange_keeps_all_faces_of_a_cube_map():
    # 32x32 BC1, one level: 64 blocks for each of the six faces; the PS4 stores eight faces.
    faces = [struct.pack('<64Q', *range(100 * f, 100 * f + 64)) for f in range(6)]
    header = bytes.fromhex('1106550011112110')
    _, new, _, pixels = dlc.arrange((0, header, b'', b''.join(faces)))
    assert new == bytes.fromhex('1160550011112110')
    assert len(pixels) == 8 * 512
    for f in range(6):
        single = dlc.arrange((0, b'\x10' + header[1:], b'', faces[f]))[3]
        assert pixels[512 * f:512 * f + 512] == single
    assert pixels[6 * 512:] == bytes(1024)
    with pytest.raises(dlc.Unsupported):
        dlc.arrange((0, header, b'', b''.join(faces[:1])))


def bc1_texels(word):
    a, b, bits = word & 0xffff, word >> 16 & 0xffff, word >> 32
    rgb = [(c >> 11, c >> 5 & 63, c & 31) for c in (a, b)]
    mix = ((2, 1, 3), (1, 2, 3)) if a > b else ((1, 1, 2), (0, 0, 1))
    palette = rgb + [tuple((m * x + n * y) / d for x, y in zip(*rgb)) for m, n, d in mix]
    return [palette[bits >> 2 * k & 3] for k in range(16)]


def test_ground_normals_get_the_strength_of_the_colour():
    colour = (0, bytes.fromhex('1008330000202211'), b'', b''.join(struct.pack('<QQ', 100 + k, k) for k in range(4)))
    normal = (3, bytes.fromhex('1006330000202211'), b'', struct.pack('<4Q', *(0x1234567800000000 | 5 << 16 | 9,) * 4))
    alone = (3, bytes.fromhex('1006440000202211'), b'', bytes(128))
    new = dlc.ground_textures([colour, normal, alone])
    assert new[0] == colour and new[2] == alone
    assert new[1][1] == bytes.fromhex('1008330000202211')
    assert struct.unpack('<8Q', new[1][3])[0::2] == (100, 101, 102, 103)
    assert new[1][3][8:16] == normal[3][:8]


def test_three_colour_blocks_keep_their_ends():
    # a < b: indices 0 and 1 are the ends, 2 the middle
    word = 10 | 40000 << 16 | sum((0, 1, 2)[k % 3] << 2 * k for k in range(16)) << 32
    new, = struct.unpack('<Q', dlc.four_colours(struct.pack('<Q', word)))
    old = bc1_texels(word)
    for k, texel in enumerate(bc1_texels(new)):
        if k % 3 < 2:
            assert texel == old[k]
        else:
            assert all(abs(x - y) <= 11 for x, y in zip(texel, old[k]))


def test_sky_becomes_linear_with_smaller_levels():
    white = struct.pack('<HHI', 0xffff, 0, 0)
    pixels = b''.join(white * 4 if face == 2 else bytes(32) for face in range(6))
    flag, header, _, out = dlc.sky_cube((0, bytes.fromhex('1106330011112110'), b'', pixels))
    assert header == bytes.fromhex('410d330000102110')
    assert len(out) == 4 * 8 * 64 * 16
    for level in range(4):
        face = out[(level * 8 + 2) * 1024:(level * 8 + 3) * 1024]
        assert struct.unpack_from('<4f', face) == (1.0, 1.0, 1.0, 1.0)
        assert struct.unpack_from('<4f', out, level * 8 * 1024) == (0.0, 0.0, 0.0, 1.0)


def test_pictures_of_a_map_keep_their_size():
    extra = bytes.fromhex('0c0000000000000000000001')
    tiles = dlc.write_textures([(0, bytes.fromhex('1006880011112110'), extra, bytes(32768))] * 40)
    new = dlc.convert(tiles)
    assert len(new) == 28 + 40 * 4 + 40 * 4 + 40 * (20 + 65536)
    assert new[28 + 320:28 + 328] == bytes.fromhex('1062880000102110')
    new = dlc.convert(dlc.write_textures([(0, bytes.fromhex('1008a90000102110'), extra, bytes(524288))]))
    assert new[36:44] == bytes.fromhex('1062a90000102110')


def map_objects(models, textures):
    pack = b'MDLK0001' + struct.pack('<I', len(models)) + b'PADD' + b''.join(models)
    head = struct.pack('<2I', 1, len(pack))
    return dlc.join([head + bytes(8) + pack, dlc.write_textures(textures)])


def test_map_objects():
    sets = [[(0, 0, 1, 4), (1, 1, 17, 0)]]
    light = (0, bytes.fromhex('1006550000102111'), bytes.fromhex('0c0000000000000000000001'), bytes(512))
    source = map_objects([scenery_model(b'STD-Lm', sets)], [colour_of(100), light])
    new = dlc.convert(source)
    models, g1t = dlc.split(new)
    count, size = struct.unpack_from('<2I', models)
    assert count == 1 and len(models) == 16 + size and models[16:20] == b'MDLK'
    assert struct.unpack_from('<2I', g1t, 16) == (7, 11)
    _, sections, _ = dlc.model_sections(models[32:])
    part = {p[0]: p for p in dlc.split_geometry(sections[-1])[0]}
    assert b'PBB-Lm\0' in bytes(part[0x10009][2])
    assert [t[:4] for t in dlc.texture_sets(part)[0]] == [(0, 0, 1, 1), (6, 0, 2, 25), (1, 1, 17, 0)]


def test_join_keeps_the_alignment_of_the_original():
    head = struct.pack('<7I', 3, 32, 5, 48, 0, 48, 7) + bytes(4)
    source = head + b'aaaaa' + bytes(11) + b'ccccccc'
    assert dlc.split(source) == [b'aaaaa', b'', b'ccccccc']
    new = dlc.join([b'x' * 21, b'', b'y' * 3], source)
    assert dlc.split(new) == [b'x' * 21, b'', b'y' * 3]
    assert struct.unpack_from('<I', new, 4)[0] == 32 and struct.unpack_from('<I', new, 20)[0] == 64
    tight = dlc.join([b'aaaaa', b'bb'])
    assert dlc.join(dlc.split(tight), tight) == tight


def test_stage_light_probe_layout():
    probe = dlc.stage_light_probe()
    assert len(probe) == 144
    assert probe[:4] == b'PL1G'
    version, total_size, total_probes = struct.unpack_from('<III', probe, 4)
    assert (version, total_size, total_probes) == (0x50, 144, 1)
    cell_xyz = struct.unpack_from('<3f', probe, 0x10)
    min_xyz = struct.unpack_from('<3f', probe, 0x1c)
    assert cell_xyz == (200000.0, 200000.0, 200000.0)
    assert min_xyz == (-100000.0, -100000.0, -100000.0)
    assert struct.unpack_from('<HHHBBHH', probe, 0x28) == (1, 1, 1, 1, 1, 1, 1)
    entry = struct.unpack_from('<8I', probe, 0x40)
    assert entry[1] == 1 and entry[2] == 0 and entry[3] == 48 and entry[4] == 0
    pos = struct.unpack_from('<3f', probe, 0x60)
    grid_index, unk10 = struct.unpack_from('<II', probe, 0x6c)
    sh = probe[0x74:0x8f]
    assert pos[1] < 0 and grid_index == 0 and unk10 == 0 and len(sh) == 27


def make_info_item(item_number, files, extra=b'meta'):
    part0 = struct.pack('<II', item_number, len(files)) + b''.join(
        struct.pack('<II', n, sz) for n, sz in files)
    return dlc.join([part0, extra])


def stage_info(ambient):
    """A small OFNI stage info file of the Steam version with one ambient colour per light preset."""
    header = bytearray(0x80)
    header[0:4] = b'OFNI'
    struct.pack_into('<4I', header, 4, 1, 1, 1, 0)
    presets = b''.join(struct.pack('<4f', *colour, 7.0) + bytes(0x1e0) for colour in ambient)
    return dlc.join([bytes(header) + bytes(32 + 0x800 + 0x200) + presets + bytes(16), b'_COK' + bytes(12), b'x'])


def test_with_stage_files_registers_stage_items_idempotently():
    info = dlc.join([
        make_info_item(0x5e8, [(6338, 16)]),   # 316866 stage -> 11591, 22738
        make_info_item(0x5fc, [(6358, 16)]),   # 316448 stage -> 11611, 22758
        make_info_item(0x1229, [(9000, 16)]),  # second range -> 0x1229 + 0x3b7e = 19879, 22702
        make_info_item(0x5ce, [(3950, 16)]),   # mount, unchanged
        make_info_item(0x610, [(7652, 16)]),   # base/building, unchanged
    ])
    asked = []
    updated, extras = dlc.with_stage_files(info, asked.append)
    assert asked == [6538, 6558, 19435]  # the stage info files
    assert [(n, len(blob)) for n, blob in extras] == [
        (11591, 144), (22738, 144), (11611, 144), (22758, 144), (0x1229 + 0x3b7e, 144), (22702, 144)]
    items = dlc.split(updated)
    assert dlc.item_files(items[0]) == [6338, 11591, 22738]
    assert struct.unpack_from('<4I', dlc.split(items[0])[0], 8 + 8) == (11591, 144, 22738, 144)
    assert dlc.item_files(items[1]) == [6358, 11611, 22758]
    assert dlc.item_files(items[2]) == [9000, 0x1229 + 0x3b7e, 22702]
    assert dlc.item_files(items[3]) == [3950]
    assert dlc.item_files(items[4]) == [7652]
    assert dlc.split(items[0])[1] == b'meta'
    again, extras2 = dlc.with_stage_files(updated)
    assert again == updated and extras2 == []
    # INFO files of v0.2.11 have the light probe already
    older = dlc.join([make_info_item(0x5e8, [(6338, 16), (11591, 144)])])
    assert [n for n, _ in dlc.with_stage_files(older)[1]] == [22738]


def test_stage_effect_colours_are_the_ambient_light_of_the_presets():
    ambient = [(k / 8, k / 16, 0.5) for k in range(9)]
    colours = dlc.stage_effect_colours(stage_info(ambient))
    assert list(struct.iter_unpack('<4f', colours)) == [(*colour, 1.0) for colour in ambient]
    for unusable in (None, b'', stage_info(ambient)[:-0x40], dlc.join([b'OFNI', b'_COK', b'x'])):
        colours = dlc.stage_effect_colours(unusable)
        assert len(colours) == 144 and struct.unpack_from('<4f', colours) == pytest.approx((.025, .025, .025, 1))


def test_main_takes_the_language_of_the_game(tmp_path, monkeypatch):
    src = tmp_path / 'RES'
    src.mkdir()
    for language in 'TE':
        (src / ('316868%s.bin' % language)).write_bytes(dlc.join([make_info_item(0x185a, [(1, 1)])]))
        (src / ('D00001%s.bin' % language)).write_bytes(language.encode() * 16)
    for game, expected in (('E', b'E'), ('T', b'T')):
        out = tmp_path / game
        monkeypatch.setattr(dlc, 'find_ps4_gamedata', lambda folder: folder)
        monkeypatch.setattr(dlc, 'game_language', lambda folder, game=game: game)
        monkeypatch.setattr('sys.argv', ['steam_dlc.py', str(src), str(out), '--jobs', '1'])
        assert dlc.main() == 0
        assert (out / 'DW8XLDLC00316868' / 'USRDIR' / 'DLC' / 'DATA' / '00001.bin').read_bytes() == expected * 16


def test_main_writes_stage_probe_data_and_info(tmp_path, monkeypatch):
    src = tmp_path / 'RES'
    out = tmp_path / 'out'
    src.mkdir()
    (src / '316866T.bin').write_bytes(dlc.join([make_info_item(0x5e8, [(6338, 16)])]))
    (src / 'D06338T.bin').write_bytes(b'x' * 16)
    (src / 'D06538T.bin').write_bytes(stage_info([(0.25, 0.5, 0.75)] * 9))
    monkeypatch.setattr('sys.argv', ['steam_dlc.py', str(src), str(out), '--language', 'T', '--jobs', '1'])
    assert dlc.main() == 0
    dlc_dir = out / 'DW8XLDLC00316866' / 'USRDIR' / 'DLC'
    probe_path = dlc_dir / 'DATA' / '11591.bin'
    assert probe_path.is_file() and probe_path.stat().st_size == 144
    assert probe_path.read_bytes() == dlc.stage_light_probe()
    info = (dlc_dir / 'INFO' / '316866.bin').read_bytes()
    items = dlc.split(info)
    assert len(items) == 1 and dlc.item_files(items[0]) == [6338, 11591, 22738]
    assert (dlc_dir / 'DATA' / '22738.bin').read_bytes() == struct.pack('<4f', 0.25, 0.5, 0.75, 1.0) * 9


def test_stage_lights_get_the_strength_of_the_ps4_version():
    def fit(*colours):  # ambient, first, second, third lamp, factors for lamps and light map
        ambient, sun, second, third, lamps, light_map = colours
        rows = (ambient, sun, (34, 28.5, 0, 0), second, (60, -158, 0, 0), third, (-26, 138, 0, 0), lamps, light_map)
        out = dlc.fit_lights(b''.join(struct.pack('<4f', *(*row, 1)[:4]) for row in rows))
        assert len(out) == 0x90
        got = [struct.unpack_from('<4f', out, 16 * i) for i in range(9)]
        assert [got[i] for i in (2, 4, 6)] == [rows[2], rows[4], rows[6]]
        assert all(got[i][3] == 1 for i in (0, 1, 3, 5, 7, 8))
        return [pytest.approx(got[i][:3], rel=1e-5) for i in (0, 1, 3, 5, 7, 8)]

    # Weak ambient light, a second and a third lamp brighter than the first: a map of the DLC.
    assert fit((0.025, 0.025, 0.05), (2, 1.5, 1), (8, 9, 10), (4, 3, 2), (5, 5, 5), (10, 15, 20)) == [
        (0.15, 0.15, 0.3), (2, 1.5, 1), (0.56, 0.63, 0.7), (1.5, 1.125, 0.75), (2.25, 2.25, 2.25), (4, 6, 8)]
    # Lamps in proportion: the second at a fifth, the third as it is, the ambient light 2.5 times.
    assert fit((0.4, 0.2, 0.2), (6, 5, 4), (5, 5, 5), (3, 2, 1), (1, 1, 1), (10, 10, 10)) == [
        (1, 0.5, 0.5), (6, 5, 4), (1, 1, 1), (3, 2, 1), (0.45, 0.45, 0.45), (4, 4, 4)]
    # Unused presets.
    assert fit(*[(0, 0, 0)] * 6) == [(0, 0, 0)] * 6
    assert fit((0, 0, 0), (0, 0, 0), (1, 1, 1), (2, 2, 2), (1, 1, 1), (1, 1, 1))[3] == (2, 2, 2)


def test_stage_info_ofni_converts_nine_presets_and_keeps_the_rest():
    w, h, nlights, c1, c2 = 2, 2, 2, 1, 1
    header = bytearray(0x80)
    header[0:4] = b'OFNI'
    struct.pack_into('<4I', header, 4, 1, w, h, nlights)
    struct.pack_into('<2H', header, 0x74, c1, c2)
    table = bytes(range(256))[:1] * (w * h * 32 + 0x800 + 0x200 + c1 * 4 + c2 * 8)
    pos = 0x80 + len(table)

    steam_presets = []
    for i in range(9):
        p = bytearray(0x1f0)
        struct.pack_into('<4f', p, 0x000, 0.1 * i, 0.2 * i, 0.3 * i, 1.0)
        struct.pack_into('<24f', p, 0x010, *[float(i * 100 + k) for k in range(24)])
        struct.pack_into('<8f', p, 0x070, *[float(i * 10 + k + 1) for k in range(8)])
        struct.pack_into('<4f', p, 0x090, 0.2 + i * 0.05, 0.3 + i * 0.05, 0.4 + i * 0.05, 0.9)
        struct.pack_into('<4f', p, 0x0a0, 1000.0 + i * 100, 20000.0 + i * 500, 0.0, 0.0)
        p[0x0b0:0x1e0] = bytes([(i + k) % 256 for k in range(0x130)])
        struct.pack_into('<4I', p, 0x1e0, i, i + 1, 1, 0)
        steam_presets.append(bytes(p))

    lights = b''.join(struct.pack('<16f', *[float(j * 16 + k) for k in range(16)]) for j in range(nlights))
    sentinel = struct.pack('<4I', *(0x499602d2,) * 4)
    ofni = bytes(header) + table + b''.join(steam_presets) + lights + sentinel
    cok = b'_COK0100' + bytes(16)
    sub = b'sub'
    src = dlc.join([ofni, cok, sub])

    out = dlc.convert(src)
    parts = dlc.split(out)
    assert len(parts) == 3
    assert parts[1] == cok and parts[2] == sub
    out_ofni = parts[0]
    assert len(out_ofni) == len(ofni) + 9 * 0x100
    assert out_ofni[:pos] == ofni[:pos]

    for i, sp in enumerate(steam_presets):
        pp = out_ofni[pos + i * 0x2f0:pos + (i + 1) * 0x2f0]
        fitted = dlc.fit_lights(sp)
        assert pp[0x000:0x00c] == fitted[0x000:0x00c]
        assert pp[0x00c:0x010] == b'\0\0\0\0'
        assert struct.unpack_from('<4f', pp, 0x010) == (1.0, 1.0, 1.0, 0.0)
        assert pp[0x020:0x080] == fitted[0x010:0x070]
        assert pp[0x020:0x040] == sp[0x010:0x030]
        assert pp[0x080:0x0a0] == bytes(32)
        assert pp[0x0a0:0x0c0] == fitted[0x070:0x090]
        fr, fg, fb, fmax = struct.unpack_from('<4f', sp, 0x090)
        fnear, ffar = struct.unpack_from('<2f', sp, 0x0a0)
        expected_fog = struct.pack('<16f', fr, fg, fb, 0.0, fr, fg, fb, 0.0,
                                   0.0, 4.0, fmax, fnear, ffar, 0.0, 0.0, 0.0)
        assert pp[0x0c0:0x100] == expected_fog
        assert pp[0x100:0x230] == sp[0x0b0:0x1e0]
        assert pp[0x230:0x2e0] == dlc.STAGE_INFO_PBR_DEFAULTS
        assert pp[0x2e0:0x2f0] == sp[0x1e0:0x1f0]

    tail_at = pos + 9 * 0x2f0
    assert out_ofni[tail_at:tail_at + len(lights)] == lights
    assert out_ofni[tail_at + len(lights):] == sentinel
    assert dlc.convert(out) == out

    bad_src = dlc.join([ofni[:-16], cok, sub])
    with pytest.raises(dlc.Unsupported):
        dlc.convert(bad_src)


def test_a2g_motion_trimmed_padding_and_unknown_container_guard():
    # Valid _A2G0300 inside a container missing 8 bytes of trailing alignment padding converts cleanly.
    motion = struct.pack('<8sIfHHII', b'_A2G0300', 28, 30.0, 1, 0, 0, 0)
    packed = dlc.join([b'HEAD' + bytes(12), motion])
    assert packed.endswith(b'\x00' * 16) or len(packed) >= 32
    padded = dlc.join([b'HEAD' + bytes(12), motion + bytes(16)])
    trimmed = padded[:-8]
    assert dlc.split(trimmed) is None
    converted = dlc.convert(trimmed)
    parts = dlc.split(converted)
    assert parts and parts[1][:4] == b'_A1G'

    # Unknown container holding aligned b'_A2G0300' must raise Unsupported instead of copying raw bytes.
    unknown = b'XXXX' + bytes(12) + b'_A2G0300' + bytes(32)
    with pytest.raises(dlc.Unsupported, match='unconverted _A2G motion'):
        dlc.convert(unknown)


def test_conversion_meta_and_status(tmp_path, monkeypatch):
    import json
    # Regular PS4 DLC folder is not flagged as Steam DLC.
    ps4_dir = tmp_path / 'ps4'
    (ps4_dir / 'UP0000-CUSA00159').mkdir(parents=True)
    assert dlc.conversion_status(ps4_dir) == 'not_steam'

    # Legacy Steam DLC output without stamp is reported outdated.
    steam_out = tmp_path / 'steam-dlc'
    (steam_out / 'DW8XLDLC00316866').mkdir(parents=True)
    assert dlc.conversion_status(steam_out) == 'outdated'

    # Current stamp with no gamedata stays 'current' if no PS4 gamedata is configured.
    dlc.write_conversion_meta(steam_out, tmp_path / 'RES', 'T', '', summary={'packs': 1})
    meta = dlc.read_conversion_meta(steam_out)
    assert meta['converter_version'] == dlc.CONVERTER_VERSION
    assert meta['converter_fingerprint'] == dlc.converter_fingerprint()
    assert meta['has_gamedata'] is False
    monkeypatch.setattr(dlc, 'find_ps4_gamedata', lambda g: Path(g) if g else None)
    assert dlc.conversion_status(steam_out, None) == 'current'
    assert dlc.conversion_status(steam_out, tmp_path / 'GameData') == 'missing_gamedata'

    # Current stamp with gamedata is 'current'.
    dlc.write_conversion_meta(steam_out, tmp_path / 'RES', 'T', tmp_path / 'GameData')
    assert dlc.conversion_status(steam_out, tmp_path / 'GameData') == 'current'

    # Changing fingerprint alone (e.g. non-conversion helper edits) stays 'current',
    # while an older converter_version is reported 'outdated'.
    stale_path = steam_out / dlc.STAMP_NAME
    stale = json.loads(stale_path.read_text(encoding='utf-8'))
    stale['converter_fingerprint'] = 'v1-000000000000'
    stale_path.write_text(json.dumps(stale), encoding='utf-8')
    assert dlc.conversion_status(steam_out, tmp_path / 'GameData') == 'current'
    stale['converter_version'] = dlc.CONVERTER_VERSION - 1
    stale_path.write_text(json.dumps(stale), encoding='utf-8')
    assert dlc.conversion_status(steam_out, tmp_path / 'GameData') == 'outdated'


def test_rasterize_owner_maps_prevents_metal_bleed_into_skin():
    # Submesh 0 (skin): one large sparse-vertex triangle covering [0.05..0.55, 0.05..0.55].
    # Submesh 1 (metal): dense vertices strictly along a narrow strip at u=[0.57..0.60].
    verts = [
        (0.05, 0.05), (0.55, 0.05), (0.05, 0.55),  # skin (3 vertices)
        (0.57, 0.05), (0.60, 0.05), (0.57, 0.55), (0.60, 0.55),  # metal strip
        (0.575, 0.25), (0.595, 0.25), (0.575, 0.30), (0.595, 0.30),
    ]
    vb_data = struct.pack('<4I', 0, 8, len(verts), 0) + b''.join(struct.pack('<2f', u, v) for u, v in verts)
    ib0 = (0, 1, 2)
    ib1 = (3, 4, 5, 6)
    ib_data = (struct.pack('<3I', len(ib0), 16, 0) + struct.pack('<3H', *ib0) + b'\x00\x00' +
               struct.pack('<3I', len(ib1), 16, 0) + struct.pack('<4H', *ib1))
    layout = (struct.pack('<I1I', 1, 0) + struct.pack('<I', 1) +
              struct.pack('<4H', 0, 0, dlc.FLOAT2, dlc.UV))
    part = {
        0x10004: [0x10004, 1, vb_data],
        0x10005: [0x10005, 1, layout],
        0x10007: [0x10007, 2, ib_data],
    }
    submeshes = [
        [53, 0, 0, 0, 3, 0, 0, 0, 1, 3, 0, 3, 0, 3],
        [53, 0, 0, 1, 3, 0, 0, 1, 1, 4, 3, 8, 0, 4],
    ]
    used = [(0, 1, None), (0, 1, None)]
    uses = {0: ('PBB-ANSss', 'skin', 'STD-N'), 1: ('PBB-AN', 'metal', 'STD-EfN')}
    normals = {0: 1}
    maps = dlc.rasterize_owner_maps(part, submeshes, used, uses, normals, [(0, 1)])
    cells = maps[(0, 1)]
    # Point strictly inside the sparse skin triangle (u=0.25, v=0.20) must be skin, never metal!
    sx, sy = int(0.25 * dlc.GRID), int(0.20 * dlc.GRID)
    assert cells[sy * dlc.GRID + sx][0] == 'skin'
    # Point inside the metal strip (u=0.585, v=0.25) must be metal.
    mx, my = int(0.585 * dlc.GRID), int(0.25 * dlc.GRID)
    assert cells[my * dlc.GRID + mx][0] == 'metal'


def _ps4_dummy_g1t(kind='officer', platform=11):
    textures = []
    for w_exp, h_exp, mips in dlc.SLOTS[kind]:
        hdr = bytes(((mips << 4) | 0, 8, (h_exp << 4) | w_exp, 0x10)) + bytes.fromhex('00102110')
        textures.append((0, hdr, b'', bytes(16)))
    return dlc.write_textures(textures, platform=platform)


def _ps4_dummy_m1g(shader=b'PBB-AN', platform=b'PS4\x00', tex_idx=0):
    vertices = b''.join(struct.pack('<8f', v, 0, 0, 0, 0, 1, 0.5, 0.5) for v in range(3))
    group = [struct.pack('<9I', 0, 0, 0, 1, 0, 0, 1, 0xffffffff, 0) + shader.ljust(16, b'\0') +
             struct.pack('<4I', 0, 0xffffffff, 1, 0)]
    parts = [
        section(0x10002, 1, struct.pack('<4I6H', 0, 1, 1, 0, tex_idx, 0, 1, 4, 4, 4)),
        section(0x10004, 1, struct.pack('<4I', 0, 32, 3, 0) + vertices),
        section(0x10005, 1, struct.pack('<III12H', 1, 0, 3, 0, 0, 2, 0, 0, 12, 2, 3, 0, 24, 1, 5)),
        section(0x10008, 1, struct.pack('<14I', 53, 0, 0, 0, 0, 0, 0, 0, 1, 4, 0, 3, 0, 3)),
        section(0x10009, 1, b''.join(group))]
    body = platform + bytes(28) + struct.pack('<I', len(parts)) + b''.join(parts)
    geometry = b'GM1G4400' + struct.pack('<I', 12 + len(body)) + body
    return b'_M1G6300' + struct.pack('<4I', 24 + len(geometry), 24, 0, 1) + geometry


def test_dw8e_mapping_and_koei_unpack():
    assert dlc.dw8e_number_for(250, 'officer') == 35578
    assert dlc.dw8e_number_for(767, 'officer') == 36612
    assert dlc.dw8e_number_for(12546, 'officer') == 39872
    assert dlc.dw8e_number_for(13666, 'officer') == 42112
    assert dlc.dw8e_number_for(3950, 'mount') == 17990
    assert dlc.dw8e_number_for(3957, 'mount') == 17992
    assert dlc.dw8e_number_for(1910, 'weapon') is None
    assert dlc.dw8e_number_for(12546, None) is None

    import mod_tool
    raw = dlc.join([_ps4_dummy_m1g(), _ps4_dummy_g1t('officer')], align=16)
    assert dlc.unpack_koei(raw) == raw
    for chunk in (0x10000, 0x40000):
        packed = mod_tool.pack_koei_bytes(raw, chunk_size=chunk)
        assert dlc.unpack_koei(packed) == raw


def test_dw8e_index_validation_and_fallback(tmp_path):
    import zipfile
    import mod_tool

    valid_raw = dlc.join([_ps4_dummy_m1g(b'PBB-AN'), _ps4_dummy_g1t('officer')], align=16)
    bad_shader_raw = dlc.join([_ps4_dummy_m1g(b'FOO-BAD'), _ps4_dummy_g1t('officer')], align=16)
    std_shader_raw = dlc.join([_ps4_dummy_m1g(b'STD'), _ps4_dummy_g1t('officer')], align=16)
    bad_plat_raw = dlc.join([_ps4_dummy_m1g(b'PBB-AN', b'DX9\x00'), _ps4_dummy_g1t('officer')], align=16)
    bad_g1t_raw = dlc.join([_ps4_dummy_m1g(b'PBB-AN'), _ps4_dummy_g1t('officer', platform=0)], align=16)
    bad_slot_raw = dlc.join([_ps4_dummy_m1g(b'PBB-AN'), _ps4_dummy_g1t('mount')], align=16)

    for bad in (bad_shader_raw, bad_plat_raw, bad_g1t_raw, bad_slot_raw):
        with pytest.raises(dlc.Unsupported):
            dlc.validate_ps4_model(bad, kind='officer')
    assert dlc.validate_ps4_model(bad_shader_raw, kind='officer', allow_any_shader=True) == bad_shader_raw
    # Native DW8E 'STD' is remapped to PS4 'PBB' on load.
    assert b'PBB\0' in dlc.remap_dw8e_shaders(dlc.model_parts(std_shader_raw)[0])

    # Index loose .bin, .zip, and .g1m+.g1t folder with correct priority.
    root = tmp_path / 'dw8e'
    bin_dir = root / 'costumes'
    pair_dir = root / 'pairs' / 'e36612'
    bin_dir.mkdir(parents=True)
    pair_dir.mkdir(parents=True)
    (bin_dir / 'e39872.bin').write_bytes(mod_tool.pack_koei_bytes(valid_raw))
    zip_path = root / 'costumes.zip'
    with zipfile.ZipFile(zip_path, 'w') as zf:
        zf.writestr('e36666.bin', mod_tool.pack_koei_bytes(bad_shader_raw))
        zf.writestr('e39872.bin', b'lower-priority')
        zf.writestr('e39860.bin', mod_tool.pack_koei_bytes(valid_raw))
    (pair_dir / 'n1.g1m').write_bytes(_ps4_dummy_m1g(b'PBB-ANSss'))
    (pair_dir / 'n1.g1t').write_bytes(_ps4_dummy_g1t('officer'))

    idx = dlc.index_dw8e_source(root)
    assert idx[39872][0] == 'file'
    assert idx[36666][0] == 'zip'
    assert idx[39860][0] == 'zip'
    assert idx[36612][0] == 'pair'
    assert dlc.summarize_dw8e_source(root) == {'total': 4, 'costumes': 4, 'mounts': 0}

    # _convert_job uses DW8E native PS4 bytes directly for valid models...
    steam_src = tmp_path / 'D12546T.bin'
    colour = (2, bytes.fromhex('1008220000102110'), bytes.fromhex('0c0000000000000001000000'),
              (alpha_block(255, 127, INDICES) + bytes(8)))
    steam_bytes = dlc.join([eye_model(), dlc.write_textures([colour, dlc.plain_texture(0x1234)])])
    steam_src.write_bytes(steam_bytes)
    out_ok = tmp_path / 'out_ok.bin'
    _s, err, used = dlc._convert_job((str(steam_src), str(out_ok), 'officer', None, True, idx[39872]))
    assert err is None and used is True and out_ok.read_bytes() == valid_raw

    # ...and falls back seamlessly to Steam conversion when DW8E validation rejects a model.
    out_fb = tmp_path / 'out_fb.bin'
    _s, err, used = dlc._convert_job((str(steam_src), str(out_fb), 'officer', None, True, idx[36666]))
    assert err is None and used is False and b'PBB-AN\0' in out_fb.read_bytes()

    # mod_tool import-dw8e handles .zip --entry and --pack-koei.
    imported = tmp_path / 'exclusive.bin'
    assert mod_tool.main(['import-dw8e', str(zip_path), '--entry', 'e39860.bin', '-o', str(imported)]) == 0
    assert imported.read_bytes() == valid_raw
    packed_out = tmp_path / 'exclusive_packed.bin'
    assert mod_tool.main(['import-dw8e', str(bin_dir / 'e39872.bin'), '--pack-koei', '-o', str(packed_out)]) == 0
    assert dlc.unpack_koei(packed_out.read_bytes()) == valid_raw

    # conversion_status flags 'missing_dw8e' when a valid DW8E source is configured but not used yet.
    steam_out = tmp_path / 'steam-dlc'
    dlc.write_conversion_meta(steam_out, tmp_path / 'RES', 'T', tmp_path / 'GameData', dw8e=None)
    assert dlc.conversion_status(steam_out, None, dw8e_dir=root) == 'missing_dw8e'
    assert dlc.conversion_status(steam_out, None, dw8e_dir=None) == 'current'
    empty_dir = tmp_path / 'empty-dw8e'
    empty_dir.mkdir()
    assert dlc.conversion_status(steam_out, None, dw8e_dir=empty_dir) == 'current'
    dlc.write_conversion_meta(steam_out, tmp_path / 'RES', 'T', tmp_path / 'GameData', dw8e=root)
    assert dlc.conversion_status(steam_out, None, dw8e_dir=root) == 'current'


def test_dw8e_split_bone_palettes_limits_to_32(tmp_path):
    # Synthetic PS4 officer model with FM1G, a NUNO-style submesh 0 (pal 0) + unused partner
    # palette (pal 1), and a 48-bone skinned submesh 1 (pal 2) with FLOAT3 weights, UBYTE4
    # BLENDINDICES, 24 triangles spanning all 48 bones, and drawn + SHADOW groups.
    num_bones = 48
    orig_pal = [struct.pack('<3I', b, 0, b + 100) for b in range(num_bones)]
    partner0 = struct.pack('<3I', 777, 1, 1)
    partner1 = struct.pack('<3I', 888, 2, 2)
    verts0 = [struct.pack('<3f3f3f4B2f', 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0, 0, 0, 0, 0.0, 0.0)] * 3
    verts = []
    for vi in range(72):
        b0 = vi % num_bones
        b1 = (vi + 1) % num_bones
        if vi % 2 == 0:
            w = (0.75, 0.25, 0.0)
            inds = (b0 * 3, b1 * 3, 99, 123)  # stale nonzero indices on 0-weight slots
        else:
            b2 = (vi + 2) % num_bones
            b3 = (vi + 3) % num_bones
            w = (0.4, 0.3, 0.2)  # implicit w3 = 0.1
            inds = (b0 * 3, b1 * 3, b2 * 3, b3 * 3)
        verts.append(struct.pack('<3f3f3f4B2f', float(vi), 0.0, 0.0, 0.0, 0.0, 1.0, *w, *inds, 0.5, 0.5))
    stride = 48
    vb0 = struct.pack('<4I', 0, stride, len(verts0), 0) + b''.join(verts0)
    vb1 = struct.pack('<4I', 0, stride, len(verts), 0) + b''.join(verts)
    attrs_raw = (struct.pack('<I', 5) +
                 struct.pack('<4H', 0, 0, dlc.FLOAT3, 0) +
                 struct.pack('<4H', 0, 12, dlc.FLOAT3, 3) +
                 struct.pack('<4H', 0, 24, dlc.FLOAT3, 1) +
                 struct.pack('<4H', 0, 36, 5, 2) +
                 struct.pack('<4H', 0, 40, dlc.FLOAT2, 5))
    layouts_raw = struct.pack('<I1I', 1, 0) + attrs_raw + struct.pack('<I1I', 1, 1) + attrs_raw
    pal_bytes = (struct.pack('<I', 1) + partner0 +
                 struct.pack('<I', 1) + partner1 +
                 struct.pack('<I', num_bones) + b''.join(orig_pal))
    ib0 = struct.pack('<3I', 3, 16, 0) + struct.pack('<3H', 0, 1, 2) + b'\x00\x00'
    indices = tuple(range(72))
    ib1 = struct.pack('<3I', len(indices), 16, 0) + struct.pack('<%dH' % len(indices), *indices)
    sm0 = struct.pack('<14I', 53, 0, 0, 0, 1, 0, 0, 0, 1, 3, 0, 3, 0, 3)
    sm1 = struct.pack('<14I', 53, 1, 2, 0, 3, 0, 0, 1, 1, 3, 0, len(verts), 0, len(indices))
    g0 = (struct.pack('<9I', 0, 0, 0, 2, 0, 0, 1, 0xffffffff, 0) +
          b'PBAS-ACN'.ljust(16, b'\0') + struct.pack('<4I', 0, 0xffffffff, 1, 0) +
          b'PBB-ANSss'.ljust(16, b'\0') + struct.pack('<4I', 0, 0xffffffff, 1, 1))
    g1 = (struct.pack('<9I', 0, 1, 0, 2, 0, 0, 1, 0xffffffff, 0) +
          b'SDCTH'.ljust(16, b'\0') + struct.pack('<4I', 0, 0xffffffff, 1, 0) +
          b'SHADOW'.ljust(16, b'\0') + struct.pack('<4I', 0, 0xffffffff, 1, 1))
    fm1g = bytearray(204)
    fm1g[0:8] = b'FM1G3200'
    struct.pack_into('<I', fm1g, 8, 204)
    struct.pack_into('<11I', fm1g, 52, 2, 2, 2, 3, 50, 2, 2, 2, 2, 4, 4)
    parts = [
        section(0x10002, 1, struct.pack('<4I6H', 0, 1, 1, 0, 0, 0, 1, 4, 4, 4)),
        section(0x10004, 2, vb0 + vb1),
        section(0x10005, 2, layouts_raw),
        section(0x10006, 3, pal_bytes),
        section(0x10007, 2, ib0 + ib1),
        section(0x10008, 2, sm0 + sm1),
        section(0x10009, 2, g0 + g1),
    ]
    body = b'PS4\x00' + bytes(28) + struct.pack('<I', len(parts)) + b''.join(parts)
    geom = b'GM1G4400' + struct.pack('<I', 12 + len(body)) + body
    m1g = b'_M1G6300' + struct.pack('<4I', 24 + len(fm1g) + len(geom), 24, 0, 2) + bytes(fm1g) + geom
    raw = dlc.join([m1g, _ps4_dummy_g1t('officer')], align=16)

    path = tmp_path / 'e38010.bin'
    path.write_bytes(raw)
    out = dlc.load_dw8e_model(('file', str(path)), kind='officer')
    out_m1g = dlc.model_parts(out)[0]
    out_secs = dlc.model_sections(out_m1g)[1]
    out_fm = next(s for s in out_secs if s[:4] == b'FM1G')
    out_gm = next(s for s in out_secs if s[:4] == b'GM1G')
    oparts, _ = dlc.split_geometry(out_gm)
    opmap = {p[0]: p for p in oparts}

    # Parse output palettes: partner palettes 0 & 1 stay untouched, and all palettes <= 32.
    op_data = opmap[0x10006][2]
    at, out_pals = 0, []
    for _ in range(opmap[0x10006][1]):
        cnt, = struct.unpack_from('<I', op_data, at)
        at += 4
        assert cnt <= dlc.MAX_PS4_BONES
        out_pals.append([op_data[at + 12 * k:at + 12 * (k + 1)] for k in range(cnt)])
        at += 12 * cnt
    assert out_pals[0] == [partner0] and out_pals[1] == [partner1]
    assert len(out_pals) >= 4

    # Both drawn and SHADOW groups must keep submesh 0 at (0,) and expand submesh 1 identically.
    og = opmap[0x10009][2]
    gat, group_ids, mesh_cnt, id_sum = 0, [], 0, 0
    for _ in range(opmap[0x10009][1]):
        hdr = struct.unpack_from('<9I', og, gat)
        gat += 36
        for _ in range(hdr[3] + hdr[4]):
            mesh_cnt += 1
            num, = struct.unpack_from('<I', og, gat + 24)
            ids = struct.unpack_from('<%dI' % num, og, gat + 28)
            group_ids.append(ids)
            id_sum += num
            gat += 28 + 4 * num
    assert group_ids[0] == (0,) and group_ids[2] == (0,)
    assert group_ids[1] == group_ids[3] and len(group_ids[1]) >= 2

    # FM1G[13:24] must match the rebuilt GM1G counts exactly.
    obufs, olayouts = dlc.vertex_data(opmap)
    oibs = dlc.index_buffers(opmap)
    osubs = [struct.unpack_from('<14I', opmap[0x10008][2], 56 * k) for k in range(opmap[0x10008][1])]
    expected_fm = (len(obufs), len(olayouts), sum(len(u) for u, _ in olayouts),
                   len(out_pals), sum(len(p) for p in out_pals),
                   len(oibs), len(osubs), len(osubs),
                   opmap[0x10009][1], mesh_cnt, id_sum)
    assert struct.unpack_from('<11I', out_fm, 52) == expected_fm

    # Verify triangle count preserved and every vertex of split submesh 1 maps to orig_pal entries.
    total_indices = 0
    seen_orig_verts = set()
    for sm_i, sm in enumerate(osubs):
        if sm_i == 0:
            assert sm[2] == 0
            continue
        pal = out_pals[sm[2]]
        used, _attrs = olayouts[sm[1]]
        hdr, vb_out = obufs[used[0]]
        ib_out = oibs[sm[7]][sm[12]:sm[12] + sm[13]]
        total_indices += len(ib_out)
        for ni in ib_out:
            pos_x = struct.unpack_from('<f', vb_out, hdr[1] * ni)[0]
            vi = int(round(pos_x))
            seen_orig_verts.add(vi)
            w = struct.unpack_from('<3f', vb_out, hdr[1] * ni + 24)
            ws = (w[0], w[1], w[2], max(0.0, 1.0 - sum(w)))
            inds = struct.unpack_from('<4B', vb_out, hdr[1] * ni + 36)
            expected_inds = (vi % num_bones * 3, (vi + 1) % num_bones * 3,
                             (vi + 2) % num_bones * 3, (vi + 3) % num_bones * 3)
            for k in range(4):
                if ws[k] > 1e-5:
                    assert inds[k] % 3 == 0 and inds[k] // 3 < len(pal)
                    assert pal[inds[k] // 3] == orig_pal[expected_inds[k] // 3]
                else:
                    assert inds[k] == 0
    assert total_indices == 72 and len(seen_orig_verts) == 72


def test_dw8e_bounded_recursive_scan_and_incremental_meta(tmp_path):
    root = tmp_path / 'dw8e_root'
    # Nested valid file within MAX_SCAN_DEPTH.
    nested = root / 'a' / 'b' / 'c'
    nested.mkdir(parents=True)
    (nested / 'e35610.bin').write_bytes(b'x')
    # Deeper than MAX_SCAN_DEPTH should not be scanned.
    too_deep = root / 'a' / 'b' / 'c' / 'd' / 'e'
    too_deep.mkdir(parents=True)
    (too_deep / 'e35616.bin').write_bytes(b'y')
    # Skipped directory name should be ignored.
    skipped = root / 'GameData'
    skipped.mkdir(parents=True)
    (skipped / 'e35618.bin').write_bytes(b'z')

    idx = dlc.index_dw8e_source(root)
    assert 35610 in idx
    assert 35616 not in idx
    assert 35618 not in idx

    # Incremental dw8e_indexed detection in conversion_status.
    steam_out = tmp_path / 'steam-dlc'
    dlc.write_conversion_meta(steam_out, tmp_path / 'RES', 'T', '', dw8e=root, dw8e_indexed=0)
    assert dlc.conversion_status(steam_out, None, dw8e_dir=root) == 'missing_dw8e'
    dlc.write_conversion_meta(steam_out, tmp_path / 'RES', 'T', '', dw8e=root, dw8e_indexed=1)
    assert dlc.conversion_status(steam_out, None, dw8e_dir=root) == 'current'


def test_dw8e_7slot_officer_and_std_remap(tmp_path):
    import mod_tool

    # Build a synthetic 7-slot PS4 officer G1T (6 standard slots + 7th 2048x2048 BC1 slot).
    slots7 = dlc.ALLOWED_SLOTS['officer'][1]
    assert len(slots7) == 7
    textures = [
        (0, bytes(((mips << 4), 0x60, (h_exp << 4) | w_exp, 0)) + bytes.fromhex('00102110'), b'', bytes(8))
        for w_exp, h_exp, mips in slots7
    ]
    g1t7 = dlc.write_textures(textures, platform=11)
    raw7 = dlc.join([_ps4_dummy_m1g(b'STD'), g1t7], align=16)
    p = tmp_path / 'e35610.bin'
    p.write_bytes(mod_tool.pack_koei_bytes(raw7))
    loaded = dlc.load_dw8e_model(('file', str(p)), kind='officer')
    assert b'PBB\0' in dlc.model_parts(loaded)[0]
    assert b'STD\0' not in dlc.model_parts(loaded)[0]


def test_steam_dlc_visual_calibration_fixes():
    # STD-N / STD-CN with power=80 or warm specular must be 'glossy' (blue=0), not black 'metal'.
    assert dlc.surface_of('STD-N', (0,) * 8 + (2.0, 1.35, 0.6, 80.0) + (0,) * 4) == 'glossy'
    assert dlc.surface_of('STD-CN', (0,) * 8 + (1.1, 1.1, 1.1, 80.0) + (0,) * 4) == 'glossy'
    assert dlc.surface_of('STD-EfN', (0,) * 8 + (1.1, 1.1, 1.1, 80.0) + (0,) * 4) == 'metal'
    assert dlc.surface_of('STD-N', (0,) * 8 + (0.7, 0.7, 0.7, 45.0) + (0,) * 4) == 'skin'
    assert dlc.surface_of('STD-N', (0,) * 8 + (0.7, 0.7, 0.7, 20.0) + (0,) * 4) == 'cloth'
    assert dlc.surface_of('EYE-P', (0,) * 8 + (1.5, 1.5, 1.5, 600.0) + (0,) * 4) == 'eye'
    # Glossy & cloth specular colours must never set the metallic blue channel.
    assert all((c & 31) == 0 for c in dlc.SPECULAR['glossy'])
    assert all((c & 31) == 0 for c in dlc.SPECULAR['cloth'])
    # Metal ramps blue from 0 (non-specular) to 31 (max specular).
    assert (dlc.SPECULAR['metal'][0] & 31) == 0
    assert (dlc.SPECULAR['metal'][-1] & 31) == 31

    # Subtle gamma lift brightens mid-tones while preserving pure black/white and default lift=False.
    mid = struct.pack('<HHI', 0x4208, 0x2104, 0)
    dark_tex = (2, bytes.fromhex('1008220000102110'), bytes.fromhex('0c0000000000000001000000'),
                (alpha_block(255, 255, [0] * 16) + mid))
    no_lift = dlc.colour_texture(dark_tex, lift=False)[3][8:16]
    with_lift = dlc.colour_texture(dark_tex, lift=True)[3][8:16]
    assert no_lift == mid
    assert struct.unpack_from('<H', with_lift, 0)[0] > struct.unpack_from('<H', mid, 0)[0]

    # Dilated normal_texture flattens near-black normal gutter blocks adjacent to no-normal eye cells.
    n = dlc.GRID
    cells = [('cloth', True)] * (n * n)
    cells[10 * n + 10] = ('eye', False)
    black_nrm = struct.pack('<HHI', 0x001f, 0x001f, 0)  # (R=0, G=0, B=255) invalid black normal
    valid_nrm = struct.pack('<HHI', dlc.FLAT, dlc.FLAT, 0)
    # 16x16 texture = 4x4 blocks (Wait: need GRID-aligned cell hit, use 512x512? No, 1024x1024 = 256x256 blocks is 1:1 with GRID)
    # Put 1-level 1024x1024 texture with black_nrm at (11, 10) (1 cell away from eye) and (100, 100) (far).
    buf = bytearray(valid_nrm * (n * n))
    buf[(10 * n + 11) * 8:(10 * n + 12) * 8] = black_nrm
    buf[(100 * n + 100) * 8:(100 * n + 101) * 8] = black_nrm
    ntex = (3, bytes((0x10, 6, 0xaa, 0)) + bytes.fromhex('00102110'),
            bytes.fromhex('0c0000000000000000000000'), bytes(buf))
    out_px = dlc.normal_texture(ntex, cells)[3]
    assert out_px[(10 * n + 11) * 8:(10 * n + 12) * 8] == valid_nrm
    assert out_px[(100 * n + 100) * 8:(100 * n + 101) * 8] == black_nrm


def test_steam_media_encode_dds_and_reexports():
    import steam_media
    from PIL import Image
    # Re-exports on steam_dlc match steam_media objects.
    for name in ('encode_dds_bytes', 'ogg_to_bgm_slot', 'kovs_to_bgm_slot', 'bc3_encode',
                 'convert_picture', 'convert_music', 'music_track', 'ogg_pages'):
        assert getattr(dlc, name) is getattr(steam_media, name)
    img = Image.new('RGBA', (8, 8), (64, 192, 128, 255))
    dds = steam_media.encode_dds_bytes(img)
    assert len(dds) == 128 + 4 * 16
    assert dds[:4] == b'DDS ' and dds[84:88] == b'DXT5'
    decoded = steam_media.dds_image(dds[128:], 8, 8, True)
    r, g, b, a = decoded.getpixel((0, 0))
    assert abs(r - 64) <= 12 and abs(g - 192) <= 12 and abs(b - 128) <= 12 and a == 255
    with pytest.raises(ValueError):
        steam_media.encode_dds_bytes(Image.new('RGBA', (6, 8), (0, 0, 0, 255)))
