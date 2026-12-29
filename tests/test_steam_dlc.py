import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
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


def test_normal_maps_have_a_record():
    normal = (3, bytes.fromhex('1006000000102110')[:3] + b'\x10' + bytes.fromhex('00102110'),
              bytes.fromhex('0c0000000000000000000000'), bytes(8))
    data = dlc.write_textures([dlc.plain_texture(1), normal, normal])
    size, table, count, _, records = struct.unpack_from('<5I', data, 8)
    assert (size, records) == (len(data), 24)
    assert struct.unpack_from('<I', data, table)[0] == 4 * count + records
    assert dlc.read_textures(data)[1] == normal


def test_surfaces_share_one_texture():
    cells = dlc.owner_map({(10, 10): {('eye', False): 3, ('skin', True): 1}, (100, 100): {('skin', True): 1}})
    assert cells[12 * dlc.GRID + 12] == ('eye', False) and cells[99 * dlc.GRID + 90] == ('skin', True)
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
    info = dlc.join([item(0xfa, 1, 2), item(0x1228, 3), item(0x776, 4), item(0x185a, 5)])
    assert dlc.file_kinds(info) == {1: 'officer', 2: 'officer', 3: 'mount', 4: 'weapon'}


def test_models_are_never_copied_unconverted():
    models = dlc.join([bytes(16), b'MDLK0001' + bytes(8) + eye_model(), dlc.write_textures([])])
    with pytest.raises(dlc.Unsupported):
        dlc.convert(models)
    other = b'MDLK0001' + struct.pack('<I', 1) + b'PADDOC1G' + bytes(20)  # the same list without models
    assert dlc.convert(other) is other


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
    assert [p.name for p in (first / 'DATA').iterdir()] == ['00001.bin']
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
    assert data['summary'] == {'packs': 1, 'files_total': 2, 'files_failed': 1, 'items_kept': 1, 'items_total': 2}
    # music item 2 is dropped from INFO; unconverted DATA 00002 is not written
    assert dlc.data_numbers((output / (dlc.LABEL % 1) / 'USRDIR' / 'DLC' / 'INFO' / '1.bin').read_bytes()) == {1}
    assert not (output / (dlc.LABEL % 1) / 'USRDIR' / 'DLC' / 'DATA' / '00002.bin').exists()


def test_main_refuses_output_inside_source(tmp_path, monkeypatch):
    source = tmp_path / 'RES'
    source.mkdir()
    monkeypatch.setattr(sys, 'argv', ['steam_dlc.py', str(source), str(source / 'out')])
    with pytest.raises(ValueError):
        dlc.main()
