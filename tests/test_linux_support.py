import json
import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'launcher'))
sys.path.insert(0, str(ROOT / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(ROOT / 'scripts')
sys.path.insert(0, str(ROOT / 'tools'))

import diagnostics  # noqa: E402
import i18n  # noqa: E402
import make_linux_release  # noqa: E402
import run as run_mod  # noqa: E402

spec = spec_from_loader('dw8xl_launcher', SourceFileLoader('dw8xl_launcher', str(ROOT / 'launcher' / 'dw8xl_launcher.pyw')))
launcher = module_from_spec(spec)
spec.loader.exec_module(launcher)


def test_i18n_system_language_linux(monkeypatch):
    monkeypatch.setattr(i18n.os, 'name', 'posix')
    for var in ('LC_ALL', 'LC_MESSAGES', 'LANG'):
        monkeypatch.delenv(var, raising=False)
    assert i18n.system_language() == 'en'

    monkeypatch.setenv('LANG', 'zh_CN.UTF-8')
    assert i18n.system_language() == 'zh'

    monkeypatch.setenv('LC_MESSAGES', 'en_US.UTF-8')
    assert i18n.system_language() == 'en'

    monkeypatch.setenv('LC_ALL', 'zh_TW.UTF-8')
    assert i18n.system_language() == 'zh'


def test_find_runtime_exe_cross_platform(tmp_path, monkeypatch):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    linux_bin = bin_dir / 'dw8xl-runtime'
    win_bin = bin_dir / 'dw8xl-runtime.exe'
    linux_bin.write_bytes(b'elf')
    win_bin.write_bytes(b'pe')

    monkeypatch.setattr(launcher, 'EXE_SUFFIX', '')
    assert launcher.find_runtime_exe(tmp_path) == linux_bin

    monkeypatch.setattr(launcher, 'EXE_SUFFIX', '.exe')
    assert launcher.find_runtime_exe(tmp_path) == win_bin


def test_build_launch_env_linux_integrations(tmp_path):
    game_dir = tmp_path / 'game'
    game_dir.mkdir()
    cfg = {
        **launcher.DEFAULTS,
        'game_dir': str(game_dir),
        'gamemode': True,
        'mangohud': True,
    }
    linux_env = launcher.build_launch_env(
        cfg, tmp_path / 'dw8xl-runtime', data_dir=tmp_path / 'data',
        mods_dir=tmp_path / 'mods', mods_config=tmp_path / 'mods.json',
        lang='zh', base_env={'PATH': '/usr/bin'}, is_windows=False,
    )
    assert linux_env['SANCTUARY_GAMEMODE'] == '1'
    assert linux_env['SANCTUARY_MANGOHUD'] == '1'
    assert linux_env['SANCTUARY_LANG'] == 'zh'

    win_env = launcher.build_launch_env(
        cfg, tmp_path / 'dw8xl-runtime.exe', data_dir=tmp_path / 'data',
        mods_dir=tmp_path / 'mods', mods_config=tmp_path / 'mods.json',
        lang='en', base_env={'PATH': 'C:\\Windows'}, is_windows=True,
    )
    assert 'SANCTUARY_GAMEMODE' not in win_env
    assert 'SANCTUARY_MANGOHUD' not in win_env


def test_diagnostics_linux_summary(monkeypatch):
    orig_read_text = Path.read_text

    def fake_read_text(self, *args, **kwargs):
        s = str(self).replace('\\', '/')
        if s == '/proc/meminfo':
            return 'MemTotal:       16777216 kB\nMemAvailable:    8388608 kB\n'
        if s == '/etc/os-release':
            return 'NAME="SteamOS"\nPRETTY_NAME="SteamOS Holo"\n'
        if s == '/proc/cpuinfo':
            return 'processor\t: 0\nmodel name\t: AMD Custom APU 0405\n'
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(diagnostics.os, 'name', 'posix')
    monkeypatch.setattr(Path, 'read_text', fake_read_text)
    total, free = diagnostics.memory_gb()
    assert abs(total - 16.0) < 0.01
    assert abs(free - 8.0) < 0.01

    lines = diagnostics.pc_summary()
    assert lines[0] == 'OS: SteamOS Holo'
    assert 'AMD Custom APU 0405' in lines[1]
    assert '16.0 GB' in lines[2] and '8.0 GB free' in lines[2]


def test_make_linux_release_is_system_lib():
    for sys_lib in ('libc.so.6', 'libvulkan.so.1', 'libX11.so.6', 'libwayland-client.so.0',
                    'libstdc++.so.6', 'libgcc_s.so.1', 'libz.so.1', 'libdrm.so.2',
                    'linux-vdso.so.1', 'ld-linux-x86-64.so.2'):
        assert make_linux_release.is_system_lib(sys_lib) is True, sys_lib
    for bundled_lib in ('libSDL3.so.0', 'libavcodec.so.60', 'libfmt.so.9',
                        'libxxhash.so.0', 'libZydis.so.4.0', 'libsanctuarygpu.so'):
        assert make_linux_release.is_system_lib(bundled_lib) is False, bundled_lib


def test_run_startup_summary(tmp_path):
    dlc_dir = tmp_path / 'addcont'
    dlc_dir.mkdir()
    (dlc_dir / '.steam-dlc-meta.json').write_text(json.dumps({
        'converter_version': 10,
        'summary': {'dw8e_used': 410},
    }), encoding='utf-8')
    env = {'SANCTUARY_ENGINE_FPS': '60', 'SANCTUARY_ADDCONT_DIR': str(dlc_dir)}
    graphics = {'render_resolution': '1920x1200', 'engine_fps': '60'}
    ini = {'output_res': '1920x1200', 'temporal_aa': 'fsr3'}
    line = run_mod.startup_summary(env, graphics, ['p1', 'p2', 'p3'], ['soldier-crowd-spawn'], ini)
    assert 'res=1920x1200' in line
    assert 'out=1920x1200' in line
    assert 'aa=fsr3' in line
    assert 'fps=60' in line
    assert 'patches=3' in line
    assert 'mods=1 (soldier-crowd-spawn)' in line
    assert 'dlc=v10+dw8e(410)' in line
