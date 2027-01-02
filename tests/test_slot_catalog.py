import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'launcher'))
sys.path.insert(0, str(ROOT / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(ROOT / 'scripts')

import dw8e_models  # noqa: E402
import koei_format  # noqa: E402
import mod_tool  # noqa: E402
import mods_page  # noqa: E402
import run as run_mod  # noqa: E402
import slot_catalog  # noqa: E402
import steam_dlc  # noqa: E402


def test_slot_catalog_completeness_and_spot_checks():
    assert len(slot_catalog.OFFICERS) == 82
    assert len(slot_catalog.WEAPONS) == 82
    assert len({e['code'] for e in slot_catalog.OFFICERS}) == 82
    assert len({e['code'] for e in slot_catalog.WEAPONS}) == 82
    valid_packs = {'LINKDATA', 'LINKDATA1', 'LINKDATA2', 'LINKDATA3'}
    for e in slot_catalog.ALL_ENTRIES:
        assert e['pack'] in valid_packs
        assert e['slot'] >= 0

    lu = slot_catalog.search('吕玲绮', kind='officer')
    assert len(lu) == 1 and lu[0]['code'] == 'U081' and lu[0]['pack'] == 'LINKDATA1'
    assert lu[0]['slot'] == 7602 and lu[0]['patch_104'] == 'U081_Ryoreiki_00.bin.gz'

    sima_yi = slot_catalog.search('Sima Yi', kind='officer')
    assert sima_yi[0]['pack'] == 'LINKDATA' and sima_yi[0]['slot'] == 711

    guan_yu = slot_catalog.search('关羽', kind='officer')
    assert guan_yu[0]['pack'] == 'LINKDATA' and guan_yu[0]['slot'] == 740

    daqiao = slot_catalog.search('大乔', kind='officer')
    assert daqiao[0]['pack'] == 'LINKDATA2' and daqiao[0]['slot'] == 840
    assert daqiao[0]['patch_104'] == 'U043_Daikyou_00.bin.gz'

    crossed = slot_catalog.search('Crossed Pike', kind='weapon')
    assert len(crossed) == 1 and crossed[0]['code'] == 'W081'
    assert crossed[0]['slot'] == 7908 and crossed[0]['pack'] == 'LINKDATA'

    assert any(e['code'] == 'U081' for e in slot_catalog.lookup_by_slot(7602))


def test_mod_tool_lookup_json(capsys):
    assert mod_tool.main(['lookup', '吕玲绮', '--json']) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload['count'] == 1
    assert payload['matches'][0]['slot'] == 7602


def test_steam_dlc_split_reexports():
    for name in ('split', 'join', 'model_parts', 'read_textures', 'write_textures',
                 'split_geometry', 'join_geometry', 'linkdata_unpack', 'unpack_koei',
                 'SLOTS', 'PS4_SHADERS', 'MAX_PS4_BONES', 'Unsupported'):
        assert getattr(steam_dlc, name) is getattr(koei_format, name)
    for name in ('DW8E_MOUNT_MAP', 'index_dw8e_source', 'summarize_dw8e_source',
                 'validate_ps4_model', 'split_bone_palettes', 'load_dw8e_model'):
        assert getattr(steam_dlc, name) is getattr(dw8e_models, name)


def test_convert_and_install_model_dw8e_and_patch104(tmp_path):
    # Minimal valid native PS4 [_M1G, GT1G] container (platform 11, 1 texture, 1 PS4 GM1G, 0 bones > 32)
    tex_hdr = bytes((1 << 4, 0x06, (2 << 4) | 2, 0)) + bytes.fromhex('00102110')
    tex_data = tex_hdr + bytes(8)
    g1t = b'GT1G0600' + struct.pack('<5I', 28 + 8 + len(tex_data), 28, 1, 11, 0) + struct.pack('<2I', 0, 4) + tex_data
    body = b'PS4\0' + bytes(28) + struct.pack('<I', 0)
    gm1g = b'GM1G4400' + struct.pack('<I', 12 + len(body)) + body
    m1g = b'_M1G6300' + struct.pack('<4I', 24 + len(gm1g), 24, 0, 1) + gm1g
    raw_container = koei_format.join([m1g, g1t], align=16)

    src_bin = tmp_path / 'e39860.bin'
    src_bin.write_bytes(raw_container)
    target_mod = tmp_path / 'mods' / 'llq-costume'

    res = mods_page.convert_and_install_model(
        source_mode='dw8e',
        source_path=str(src_bin),
        target_mod_dir=target_mod,
        pack='LINKDATA1',
        slot=7602,
        kind='none',
        pack_koei=True,
        write_patch_104='U081_Ryoreiki_00.bin.gz',
        label='lu_lingqi',
        new_mod_name='Lu Lingqi Costume',
    )
    assert res['written'] == target_mod / 'linkdata' / 'LINKDATA1' / '7602_lu_lingqi.bin'
    assert res['written'].is_file()
    assert res['patch_written'] == target_mod / 'PATCH' / 'DATA' / 'U081_Ryoreiki_00.bin.gz'
    assert res['patch_written'].is_file()
    assert res['validation']['ok'] is True


def test_run_top_health_line(tmp_path):
    dlc_dir = tmp_path / 'addcont'
    dlc_dir.mkdir()
    (dlc_dir / '.steam-dlc-meta.json').write_text(json.dumps({
        'converter_version': 10,
        'summary': {'dw8e_used': 410},
    }), encoding='utf-8')
    env = {'SANCTUARY_PATCH_DIR': str(tmp_path / 'upd'), 'SANCTUARY_ADDCONT_DIR': str(dlc_dir)}
    graphics = {'render_resolution': 'native'}
    ini = {'output_res': '2560x1440', 'temporal_aa': 'fsr3'}
    line = run_mod.top_health_line(env, graphics, ['soldier-crowd-spawn'], ini)
    assert line.startswith('Health: os=')
    assert 'res=native out=2560x1440 aa=fsr3' in line
    assert 'update=on' in line
    assert 'mods=1 (soldier-crowd-spawn)' in line
    assert 'dlc=v10+dw8e(410)' in line
