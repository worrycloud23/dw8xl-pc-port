# SPDX-License-Identifier: GPL-2.0-or-later
import json
import struct
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(Path(__file__).resolve().parents[1] / 'scripts')
import mod_tool  # noqa: E402
import mods  # noqa: E402
import steam_dlc as dlc  # noqa: E402


def make_fake_game(game_dir, slots):
    """Create minimal LINKDATA1.IDX/BIN with given raw bytes per slot."""
    game_dir = Path(game_dir)
    game_dir.mkdir(parents=True, exist_ok=True)
    idx, body, offset = [], bytearray(), 0
    for data, flags in slots:
        stored = mod_tool.pack_koei_bytes(data, 0x40000) if flags else data
        idx.append(struct.pack('<4Q', offset, len(data), len(stored), flags))
        body += stored
        pad = -len(body) % 0x100
        body += bytes(pad)
        offset = len(body)
    (game_dir / 'LINKDATA1.IDX').write_bytes(b''.join(idx))
    (game_dir / 'LINKDATA1.BIN').write_bytes(bytes(body))


def test_koei_pack_detect_and_roundtrip(tmp_path):
    raw = (b'Hello DW8XL! ' * 10000) + bytes(range(256))
    packed = mod_tool.pack_koei_bytes(raw, 0x10000)
    path = tmp_path / '7602.bin'
    path.write_bytes(packed)
    unpacked_size, flags = mods.detect_koei_compressed(path)
    assert (unpacked_size, flags) == (len(raw), 1)
    assert dlc.linkdata_unpack(packed, unpacked_size, flags) == raw
    plain = tmp_path / 'plain.bin'
    plain.write_bytes(b'raw data here')
    assert mods.detect_koei_compressed(plain) == (13, 0)


def test_discover_conflicts_manifest_and_install(tmp_path):
    mods_dir = tmp_path / 'mods'
    a = mods_dir / 'Alpha'
    b = mods_dir / 'Beta'
    (a / 'linkdata' / 'LINKDATA1').mkdir(parents=True)
    (a / 'textures').mkdir(parents=True)
    (b / 'linkdata' / 'LINKDATA1').mkdir(parents=True)
    (b / 'textures').mkdir(parents=True)
    (b / 'patches').mkdir(parents=True)
    raw_a = b'A' * 64
    raw_b = b'B' * 96
    (a / 'linkdata' / 'LINKDATA1' / '7602_old.bin').write_bytes(raw_a)
    (b / 'linkdata' / 'LINKDATA1' / '7602.bin').write_bytes(mod_tool.pack_koei_bytes(raw_b))
    (b / 'linkdata' / 'LINKDATA1' / '7603.bin').write_bytes(b'C' * 32)
    (a / 'textures' / '0123456789abcdef.dds').write_bytes(b'DDS ' + bytes(124))
    (b / 'textures' / '0123456789ABCDEF.dds').write_bytes(b'DDS ' + bytes(124))
    (b / 'patches' / 'extra.xml').write_text('<Patch/>', encoding='utf-8')

    found = mods.discover(mods_dir)
    assert found == ['Alpha', 'Beta']
    assert mods.mod_summary(a) == {
        'files': 0, 'patches': 0, 'textures': 1, 'linkdata': 1, 'addcont': 0, 'tables': 0, 'settings': 0,
    }
    assert mods.mod_summary(b) == {
        'files': 0, 'patches': 1, 'textures': 1, 'linkdata': 2, 'addcont': 0, 'tables': 0, 'settings': 0,
    }
    # mod_files() yields nothing (no error) for slot/texture/patch-only mods
    assert list(mods.mod_files(a)) == []
    assert list(mods.mod_files(b)) == []

    # Conflicts include both textures and linkdata slots
    hit = mods.conflicts(mods_dir, ['Alpha', 'Beta'])
    assert hit == [
        ('linkdata/LINKDATA1/7602', ['Alpha', 'Beta']),
        ('textures/0123456789abcdef.dds', ['Alpha', 'Beta']),
    ]

    # Manifest resolves later mod winning
    manifest = tmp_path / 'manifest.txt'
    count, overrides = mods.write_linkdata_manifest(mods_dir, ['Alpha', 'Beta'], manifest)
    assert count == 2
    assert overrides[(1, 7602)][0] == 'Beta'
    assert overrides[(1, 7602)][1:3] == (len(raw_b), 1)
    assert overrides[(1, 7603)][1:3] == (32, 0)
    lines = [l for l in manifest.read_text(encoding='utf-8').splitlines() if not l.startswith('#')]
    assert len(lines) == 2 and lines[0].startswith('1\t7602\t96\t1\t')

    # Save config & install zip
    cfg = tmp_path / 'mods.json'
    mods.save_config(cfg, ['Beta', 'Alpha'], ['Alpha'])
    assert mods.selected(mods_dir, cfg) == ['Beta']
    assert mods.enabled_texture_dirs(mods_dir, cfg) == [b / 'textures']

    zpath = tmp_path / 'Gamma.zip'
    with zipfile.ZipFile(zpath, 'w') as zf:
        zf.writestr('Gamma/mod.json', json.dumps({'name': 'Gamma'}))
        zf.writestr('Gamma/textures/aaaaaaaaaaaaaaaa.dds', b'DDS ' + bytes(124))
    assert mods.install_mod(zpath, mods_dir) == 'Gamma'
    assert (mods_dir / 'Gamma' / 'Gamma' / 'textures' / 'aaaaaaaaaaaaaaaa.dds').is_file()


def test_mod_tool_cli_commands(tmp_path, capsys):
    game = tmp_path / 'GameData'
    make_fake_game(game, [
        (b'RAW0' + bytes(60), 0),
        (dlc.join([b'_M1G6300' + bytes(24), dlc.write_textures([dlc.plain_texture(0xffff)])]), 1),
    ])

    # inspect --json
    assert mod_tool.main(['inspect', str(game), 'LINKDATA1', '1', '--json']) == 0
    info = json.loads(capsys.readouterr().out)
    assert info['pack'] == 'LINKDATA1' and info['slot'] == 1 and info['flags'] == 1
    assert info['content']['container_parts'][1]['g1t']['count'] == 1

    # extract (unpacked and raw)
    out_unpacked = tmp_path / 'slot1.bin'
    out_raw = tmp_path / 'slot1_raw.bin'
    assert mod_tool.main(['extract', str(game), 'LINKDATA1', '1', '-o', str(out_unpacked)]) == 0
    assert mod_tool.main(['extract', str(game), 'LINKDATA1', '1', '-o', str(out_raw), '--raw']) == 0
    assert out_unpacked.read_bytes() != out_raw.read_bytes()

    # init + pack-koei + validate --json
    mod_dir = tmp_path / 'mods' / 'Demo'
    assert mod_tool.main(['init', str(mod_dir), '--name', 'Demo', '--author', 'Tester']) == 0
    assert mod_tool.main(['pack-koei', str(out_unpacked), '-o', str(mod_dir / 'linkdata' / 'LINKDATA1' / '1.bin')]) == 0
    (mod_dir / 'textures' / '0123456789abcdef.dds').write_bytes(b'DDS ' + bytes(124))
    (mod_dir / 'patches' / 'ok.xml').write_text('<Patch/>', encoding='utf-8')
    capsys.readouterr()
    assert mod_tool.main(['validate', str(mod_dir), '--game', str(game), '--json']) == 0
    val = json.loads(capsys.readouterr().out)
    assert val['ok'] is True and val['errors'] == [] and val['summary']['linkdata'] == 1

    # invalid mod caught (bad DDS, bad XML, out-of-range slot)
    bad = tmp_path / 'mods' / 'Bad'
    (bad / 'textures').mkdir(parents=True)
    (bad / 'patches').mkdir(parents=True)
    (bad / 'linkdata' / 'LINKDATA1').mkdir(parents=True)
    (bad / 'textures' / 'nothex.dds').write_bytes(b'BAD!')
    (bad / 'patches' / 'broken.xml').write_text('<Patch>', encoding='utf-8')
    (bad / 'linkdata' / 'LINKDATA1' / '99.bin').write_bytes(b'x' * 8)
    capsys.readouterr()
    assert mod_tool.main(['validate', str(bad), '--game', str(game), '--json']) == 1
    bad_val = json.loads(capsys.readouterr().out)
    assert bad_val['ok'] is False
    assert any('missing DDS header' in e for e in bad_val['errors'])
    assert any('invalid XML' in e for e in bad_val['errors'])
    assert any('out of range' in e for e in bad_val['errors'])

    # conflicts --json
    capsys.readouterr()
    assert mod_tool.main(['conflicts', str(tmp_path / 'mods'), '--game', str(game), '--json']) == 0
    conf = json.loads(capsys.readouterr().out)
    assert set(conf['enabled']) == {'Bad', 'Demo'}

    # convert-steam on a plain GT1G or model
    pc_pic = tmp_path / 'pc.bin'
    pc_pic.write_bytes(b'BGIR' + bytes(12))
    out_pic = tmp_path / 'out.bin'
    assert mod_tool.main(['convert-steam', str(pc_pic), '-o', str(out_pic)]) == 0
    assert out_pic.read_bytes() == pc_pic.read_bytes()


def test_dependency_order_and_per_asset_winners(tmp_path):
    mods_dir = tmp_path / 'mods'
    for name, meta in (
        ('Base', {'id': 'base-pack', 'name': 'Base'}),
        ('Patch', {'id': 'patch-pack', 'name': 'Patch', 'requires': ['base-pack']}),
        ('Pre', {'id': 'pre-pack', 'name': 'Pre', 'before': ['base-pack']}),
    ):
        d = mods_dir / name
        (d / 'linkdata' / 'LINKDATA1').mkdir(parents=True)
        (d / 'textures').mkdir(parents=True)
        (d / 'mod.json').write_text(json.dumps(meta), encoding='utf-8')
        (d / 'linkdata' / 'LINKDATA1' / '10.bin').write_bytes(name.encode() * 4)
        (d / 'textures' / 'aaaaaaaaaaaaaaaa.dds').write_bytes(b'DDS ' + name.encode().ljust(124, b'\0'))

    # Topological order: Pre -> Base -> Patch regardless of input order
    assert mods.resolve_order(mods_dir, ['Patch', 'Base', 'Pre']) == ['Pre', 'Base', 'Patch']
    assert mods.dependency_issues(mods_dir, ['Patch', 'Base', 'Pre']) == {
        'missing_requires': [], 'cycles': [], 'declared_conflicts': [],
    }
    assert mods.dependency_issues(mods_dir, ['Patch'])['missing_requires'] == [('Patch', 'base-pack')]

    # Per-asset winners override order for both LINKDATA and textures
    winners = {'linkdata/linkdata1/10': 'Pre', 'textures/aaaaaaaaaaaaaaaa.dds': 'Base'}
    cfg = tmp_path / 'mods.json'
    mods.save_config(cfg, ['Pre', 'Base', 'Patch'], [], winners)
    assert mods.read_config(cfg)[2] == winners
    manifest = tmp_path / 'manifest.txt'
    count, overrides = mods.write_linkdata_manifest(mods_dir, ['Pre', 'Base', 'Patch'], manifest, winners)
    assert count == 1 and overrides[(1, 10)][0] == 'Pre'
    tex_out = tmp_path / 'tex-win'
    packs = mods.prepare_texture_packs(mods_dir, ['Pre', 'Base', 'Patch'], tex_out, winners)
    assert packs[-1] == tex_out
    assert (tex_out / 'aaaaaaaaaaaaaaaa.dds').read_bytes()[4:8] == b'Base'


def _make_bc3_dds(width, height, block, dx10=False):
    header = bytearray(128)
    header[0:4] = b'DDS '
    struct.pack_into('<I', header, 4, 124)
    struct.pack_into('<III', header, 12, height, width, width * height)
    struct.pack_into('<I', header, 28, 1)
    header[84:88] = b'DX10' if dx10 else b'DXT5'
    extra = struct.pack('<5I', 77, 3, 0, 1, 0) if dx10 else b''
    blocks = max(1, width // 4) * max(1, height // 4)
    return bytes(header) + extra + block * blocks


def test_import_pc_model_and_scanners(tmp_path, capsys):
    # Minimal PC model with EYE-P shader (like test_steam_dlc.eye_model)
    vertices = b''.join(struct.pack('<8f', v, 0, 0, 0, 0, 1, 0.5, 0.5) for v in range(3))
    group = [struct.pack('<9I', 0, shadow, 0, 1, 0, 0, 1, 0xffffffff, 0) + name.ljust(16, b'\0') +
             struct.pack('<4I', 0, 0xffffffff, 1, 0) for shadow, name in enumerate((b'EYE-P', b'SHADOW'))]
    def sec(kind, count, data):
        return struct.pack('<III', kind, 12 + len(data), count) + data
    parts = [
        sec(0x10001, 1, bytes(4) + struct.pack('<16f', *[1] * 7, 0, 1.5, 1.5, 1.5, 600, 0, 0, 0, 0)),
        sec(0x10002, 1, struct.pack('<4I6H6H', 0, 2, 1, 0, 0, 0, 1, 4, 4, 4, 1, 0, 128, 128, 4, 4)),
        sec(0x10003, 1, struct.pack('<I', 0)),
        sec(0x10004, 1, struct.pack('<4I', 0, 32, 3, 0) + vertices),
        sec(0x10005, 1, struct.pack('<III12H', 1, 0, 3, 0, 0, 2, 0, 0, 12, 2, 3, 0, 24, 1, 5)),
        sec(0x10008, 1, struct.pack('<14I', 53, 0, 0, 0, 0, 0, 0, 0, 1, 4, 0, 3, 0, 3)),
        sec(0x10009, 2, b''.join(group))]
    body = b'DX9\0' + bytes(28) + struct.pack('<I', len(parts)) + b''.join(parts)
    geom = b'GM1G4400' + struct.pack('<I', 12 + len(body)) + body
    m1g = b'_M1G6300' + struct.pack('<4I', 24 + len(geom), 24, 0, 1) + geom

    g1m_path = tmp_path / 'hero.g1m'
    dds0 = tmp_path / 'tex0.dds'
    dds1 = tmp_path / 'tex1.dds'
    g1m_path.write_bytes(m1g)
    dds0.write_bytes(_make_bc3_dds(4, 4, b'\xff\x7f' + bytes(14), dx10=False))
    dds1.write_bytes(_make_bc3_dds(4, 4, b'\xff\xff' + bytes(14), dx10=True))
    out_bin = tmp_path / 'hero_ps4.bin'
    assert mod_tool.main(['import-pc-model', str(g1m_path), str(dds0), str(dds1), '-o', str(out_bin)]) == 0
    out_parts = dlc.split(out_bin.read_bytes())
    assert len(out_parts) == 2 and b'PBB-AN\0' in out_parts[0] and out_parts[1][:4] == b'GT1G'

    # scan-update
    upd = tmp_path / 'UpdateData'
    (upd / 'PATCH' / 'DATA').mkdir(parents=True)
    (upd / 'PATCH' / 'DATA' / 'U081_Ryoreiki_00.bin.gz').write_bytes(b'x' * 10)
    (upd / 'PATCH' / 'DATA' / 'other.bin').write_bytes(b'y' * 5)
    capsys.readouterr()
    assert mod_tool.main(['scan-update', str(upd), '--filter', 'ryoreiki', '--json']) == 0
    upd_json = json.loads(capsys.readouterr().out)
    assert upd_json['count'] == 1 and upd_json['files'][0]['name'] == 'U081_Ryoreiki_00.bin.gz'

    # scan-slots
    gd = tmp_path / 'GameData'
    make_fake_game(gd, [(b'RAW0' + bytes(60), 0), (dlc.join([m1g, bytes(16)]), 1)])
    capsys.readouterr()
    assert mod_tool.main(['scan-slots', str(gd), 'LINKDATA1', '--magic', '_M1G', '--json']) == 0
    scan_json = json.loads(capsys.readouterr().out)
    assert [m['slot'] for m in scan_json['matches']] == [1]


def test_pack_mod_skips_junk_and_validates(tmp_path):
    mod_dir = tmp_path / 'sample-mod'
    (mod_dir / 'textures').mkdir(parents=True)
    (mod_dir / '__pycache__').mkdir()
    (mod_dir / '.git').mkdir()
    (mod_dir / 'mod.json').write_text(json.dumps({'name': 'Sample', 'version': '1.0'}), encoding='utf-8')
    (mod_dir / 'textures' / '0123456789abcdef.dds').write_bytes(b'DDS ' + bytes(124))
    (mod_dir / '__pycache__' / 'helper.pyc').write_bytes(b'junk')
    (mod_dir / '.git' / 'HEAD').write_text('ref: refs/heads/main\n', encoding='utf-8')
    (mod_dir / 'Thumbs.db').write_bytes(b'junk')

    out_zip = tmp_path / 'dist' / 'sample-mod.zip'
    assert mod_tool.main(['pack', str(mod_dir), '-o', str(out_zip)]) == 0
    with zipfile.ZipFile(out_zip) as zf:
        names = sorted(zf.namelist())
    assert names == ['sample-mod/mod.json', 'sample-mod/textures/0123456789abcdef.dds']

    # Validation failure blocks pack unless --no-validate
    bad_mod = tmp_path / 'bad-mod'
    (bad_mod / 'textures').mkdir(parents=True)
    (bad_mod / 'textures' / '0123456789abcdef.dds').write_bytes(b'NOTDDS')
    bad_zip = tmp_path / 'bad.zip'
    assert mod_tool.main(['pack', str(bad_mod), '-o', str(bad_zip)]) == 1
    assert not bad_zip.exists()
    assert mod_tool.main(['pack', str(bad_mod), '-o', str(bad_zip), '--no-validate']) == 0
    assert bad_zip.is_file()


def test_validate_settings_params_and_32_bone_limit(tmp_path):
    mod_dir = tmp_path / 'cfg-mod'
    (mod_dir / 'patches').mkdir(parents=True)
    (mod_dir / 'linkdata' / 'LINKDATA1').mkdir(parents=True)
    (mod_dir / 'mod.json').write_text(json.dumps({
        'name': 'CfgMod',
        'preview': 'missing.png',
        'settings': [
            {'key': 'bad_range', 'type': 'int', 'min': 20, 'max': 10, 'default': 15},
            {'key': 'bad_type', 'type': 'str', 'default': 'x'},
            {'key': 'unused_opt', 'type': 'bool', 'default': True},
        ],
    }), encoding='utf-8')
    (mod_dir / 'patches' / 'p.xml').write_text(
        '<Patch><Metadata Name="P" Params="missing_param" AppVer="01.00">'
        '<PatchList><Line Type="bytes" Address="0x1000" Value="{param:missing_param:u8}"/></PatchList>'
        '</Metadata></Patch>',
        encoding='utf-8',
    )
    # Build minimal _M1G with a 33-bone 0x10006 palette
    bp_payload = struct.pack('<I', 33) + (bytes(12) * 33)
    bp_part = struct.pack('<3I', 0x10006, 12 + len(bp_payload), 1) + bp_payload
    body = b'DX9\0' + bytes(28) + struct.pack('<I', 1) + bp_part
    geom = b'GM1G4400' + struct.pack('<I', 12 + len(body)) + body
    m1g = b'_M1G6300' + struct.pack('<4I', 24 + len(geom), 24, 0, 1) + geom
    (mod_dir / 'linkdata' / 'LINKDATA1' / '100.bin').write_bytes(m1g)

    report = mod_tool._validate_folder(mod_dir)
    assert report['ok'] is False
    errs = '\n'.join(report['errors'])
    warns = '\n'.join(report['warnings'])
    assert 'min (20) > max (10)' in errs
    assert 'invalid type' in errs
    assert '33 bones' in errs and '32-bone palette limit' in errs
    assert 'missing.png' in warns
    assert "'unused_opt'" in warns
    assert "'missing_param'" in warns
