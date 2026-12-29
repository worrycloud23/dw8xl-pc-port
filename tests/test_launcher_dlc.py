import ast
import json
import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'launcher'))
sys.path.insert(0, str(ROOT / 'scripts'))

spec = spec_from_loader('dw8xl_launcher', SourceFileLoader('dw8xl_launcher', str(ROOT / 'launcher' / 'dw8xl_launcher.pyw')))
launcher = module_from_spec(spec)
spec.loader.exec_module(launcher)
import i18n  # noqa: E402


def test_steam_dlc_command_frozen_and_script():
    cmd = launcher.steam_dlc_command('/g/RES', '/out', 'T', '/p.json', frozen=True, executable='DW8XL.exe')
    assert cmd[0:2] == ['DW8XL.exe', '--steam-dlc']
    assert cmd[2:6] == ['/g/RES', '/out', '--language', 'T']
    assert '--progress-file' in cmd
    cmd2 = launcher.steam_dlc_command('/g/RES', '/out', 'J', '/p.json', frozen=False,
                                      executable=sys.executable)
    assert cmd2[0] == sys.executable and '--script' not in cmd2


def test_dlc_progress_info_reads_file(tmp_path):
    p = tmp_path / 'progress.json'
    # missing file is fine
    frac, text = launcher.dlc_progress_info(p)
    assert frac is None and text
    p.write_text(json.dumps({'done': 30, 'total': 120, 'finished': False}), encoding='utf-8')
    frac, text = launcher.dlc_progress_info(p)
    assert frac == 0.25 and '30' in text and '120' in text


def test_tr_strings_in_steam_methods_translated():
    path = ROOT / 'launcher' / 'dw8xl_launcher.pyw'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    targets = ('convert_steam_dlc', 'show_dlc_progress', 'dlc_progress_info', 'check_addcont')
    missing = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.FunctionDef) and node.name in targets):
            continue
        for call in ast.walk(node):
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'tr'
                    and call.args and isinstance(call.args[0], ast.Constant)):
                text = call.args[0].value
                if text not in i18n.EN:
                    missing.add(text)
    assert not missing
