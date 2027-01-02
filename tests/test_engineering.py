import sys
import zipfile
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'launcher'))
sys.path.insert(0, str(ROOT / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(ROOT / 'scripts')
sys.path.insert(0, str(ROOT / 'tools'))

import check_repo  # noqa: E402
import diagnostics  # noqa: E402
import port_version  # noqa: E402

spec = spec_from_loader('dw8xl_launcher', SourceFileLoader('dw8xl_launcher', str(ROOT / 'launcher' / 'dw8xl_launcher.pyw')))
launcher = module_from_spec(spec)
spec.loader.exec_module(launcher)


def test_port_version_reads_version_file(tmp_path):
    (tmp_path / 'VERSION').write_text('v0.3.2\n', encoding='utf-8')
    assert port_version.get_version(tmp_path) == 'v0.3.2'
    assert port_version.get_version(tmp_path, include_source_tag=True) == 'v0.3.2'
    assert port_version.short_version(tmp_path) == 'v0.3.2'


def test_port_version_short_format(monkeypatch, tmp_path):
    monkeypatch.setattr(port_version, 'get_version', lambda root, include_source_tag=False: 'v0.3.1-4-gabcdef-dirty')
    assert port_version.short_version(tmp_path) == 'v0.3.1-dev'
    monkeypatch.setattr(port_version, 'get_version', lambda root, include_source_tag=False: 'unknown')
    assert port_version.short_version(tmp_path) == 'dev'


def test_diagnostics_includes_version(tmp_path):
    app = tmp_path / 'app'
    data = app / 'UserData'
    (app / 'Runtime').mkdir(parents=True)
    (app / 'Runtime' / 'VERSION').write_text('v0.3.2-test\n', encoding='utf-8')
    data.mkdir(parents=True)
    target = diagnostics.create(app, data, {'game_dir': ''})
    with zipfile.ZipFile(target) as zf:
        summary = zf.read('summary.txt').decode('utf-8')
    assert 'Version: v0.3.2-test' in summary


def test_filter_mod_entries():
    rows = [
        {'id': 'soldier-crowd-spawn', 'name': '同屏小兵', 'author': 'DW8XL', 'description': '上限 200',
         'enabled': True, 'conflicts': 0, 'has_settings': True},
        {'id': 'lu-lingqi-costume', 'name': '吕玲绮服装', 'author': 'Alice', 'description': '2K PBR',
         'enabled': False, 'conflicts': 1, 'has_settings': False},
        {'id': 'hud-clean', 'name': 'Clean HUD', 'author': 'Bob', 'description': 'Minimal UI',
         'enabled': True, 'conflicts': 2, 'has_settings': False},
    ]
    assert [r['id'] for r in launcher.filter_mod_entries(rows)] == [
        'soldier-crowd-spawn', 'lu-lingqi-costume', 'hud-clean']
    assert [r['id'] for r in launcher.filter_mod_entries(rows, mode='enabled')] == [
        'soldier-crowd-spawn', 'hud-clean']
    assert [r['id'] for r in launcher.filter_mod_entries(rows, mode='conflicts')] == [
        'lu-lingqi-costume', 'hud-clean']
    assert [r['id'] for r in launcher.filter_mod_entries(rows, mode='settings')] == [
        'soldier-crowd-spawn']
    assert [r['id'] for r in launcher.filter_mod_entries(rows, query='alice')] == [
        'lu-lingqi-costume']
    assert [r['id'] for r in launcher.filter_mod_entries(rows, query='200', mode='enabled')] == [
        'soldier-crowd-spawn']


def test_check_repo_skip_pytest():
    assert check_repo.main(['--skip-pytest']) == 0
