import ast
import json
import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'launcher'))
sys.path.insert(0, str(ROOT / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(ROOT / 'scripts')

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
                                      executable=sys.executable, dw8e_dir='/dw8e')
    assert cmd2[0] == sys.executable and '--script' not in cmd2
    idx = cmd2.index('--dw8e')
    assert cmd2[idx + 1] == '/dw8e'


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
    targets = ('convert_steam_dlc', 'show_dlc_progress', 'dlc_progress_info', 'check_addcont',
               'check_dw8e', 'pick_dw8e_zip',
               'delete_steam_dlc', 'refresh_update_banner', 'clear_build_cache', 'page_game',
               'page_build', 'play')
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


def test_dlc_language_follows_the_game(tmp_path, monkeypatch):
    profiles = launcher.game_profiles
    for content, title, language in (
            ('HP0106-CUSA00159_00-SM7WXLGAMETW0000', '\u771f\u30fb\u4e09\u570b\u7121\u96d9', 'T'),
            ('EP0000-CUSA00365_00-0000000000000000', 'DYNASTY WARRIORS 8', 'E'),
            ('UP0000-CUSA00000_00-0000000000000000', 'DYNASTY WARRIORS 8', 'E'),
            ('JP0000-CUSA00000_00-0000000000000000', '\u771f\u30fb\u4e09\u570b\u7121\u53cc', 'J'),
            (None, 'DYNASTY WARRIORS 8', 'E'), (None, None, 'T')):
        values = {k: v for k, v in (('CONTENT_ID', content), ('TITLE', title)) if v}
        monkeypatch.setattr(profiles, 'sfo_values', lambda game, values=values: values)
        assert profiles.game_language(tmp_path) == language

    class Var:
        def get(self):
            return str(tmp_path)
    for name in ('316440T.bin', '316866T.bin', '316440E.bin'):
        (tmp_path / name).write_bytes(b'x')
    window = type('Window', (), {'v': {'game_dir': Var()}, 'cfg': {}})()
    monkeypatch.setattr(profiles, 'game_language', lambda game: 'E')
    assert launcher.Launcher.find_steam_res(window, tmp_path) == (tmp_path, 'E', 1)


def test_tab_selection_and_wheel_scroll(tmp_path, monkeypatch):
    import types
    monkeypatch.setattr(launcher, 'DATA', tmp_path)
    monkeypatch.setattr(launcher, 'CONFIG', tmp_path / 'launcher.json')
    monkeypatch.setattr(launcher, 'INI', tmp_path / 'dw8xl.ini')
    monkeypatch.setattr(launcher, 'MODS_DIR', tmp_path / 'mods')
    monkeypatch.setattr(launcher, 'MODS_CONFIG', tmp_path / 'mods.json')
    try:
        app = launcher.Launcher()
    except launcher.tk.TclError:
        import pytest
        pytest.skip('no display available for Tk test')
    try:
        app.withdraw()
        app.update_idletasks()
        # 1) build_tab and mods_tab must be real Notebook children (outer frames).
        assert str(app.build_tab) in app.tabs.tabs()
        assert str(app.mods_tab) in app.tabs.tabs()
        app.tabs.select(app.build_tab)
        app.update_idletasks()
        assert app.tabs.select() == str(app.build_tab)
        # 2) Switching to mods_tab lazily loads mods.
        assert app._mods_loaded is False
        app.tabs.select(app.mods_tab)
        app.event_generate('<<NotebookTabChanged>>')
        app.update()
        assert app.tabs.select() == str(app.mods_tab)
        assert app._mods_loaded is True
        # 3) Wheel scrolling on Tab 1 (!frame2) must not falsely match Tab 0 (!frame).
        outer0, canvas0, _frame0, _layout0 = app.scroll_pages[0]
        outer1, canvas1, frame1, layout1 = app.scroll_pages[1]
        assert str(outer1).startswith(str(outer0))
        assert not str(outer1).startswith(str(outer0) + '.')
        app.tabs.select(outer1)
        app.geometry('780x260')
        app.update()
        layout1()
        app.update()
        assert frame1.winfo_reqheight() > canvas1.winfo_height() + 1
        canvas1.yview_moveto(0.0)
        canvas0.yview_moveto(0.0)
        monkeypatch.setattr(app, 'winfo_containing', lambda _x, _y: frame1)
        ev = types.SimpleNamespace(x_root=0, y_root=0, delta=-120, num=0, widget=frame1)
        result = app.wheel(ev)
        assert result == 'break'
        assert canvas1.yview()[0] > 0.0
        assert canvas0.yview()[0] == 0.0
    finally:
        app.destroy()


def test_steam_dlc_output_target(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, 'DATA', tmp_path)

    class Var:
        def __init__(self, val=''):
            self.val = val
        def get(self):
            return self.val

    def make_win(addcont=''):
        return type('Win', (), {'v': {'addcont_dir': Var(str(addcont)), 'game_dir': Var('')}, 'cfg': {}})()

    # Nothing exists yet.
    assert launcher.Launcher.steam_dlc_output_target(make_win('')) is None

    # Custom converted Steam DLC dir (e.g. UserData-test/addcont-steam) is detected.
    custom = tmp_path / 'UserData-test' / 'addcont-steam'
    (custom / 'DW8XLDLC00316440').mkdir(parents=True)
    assert launcher.Launcher.steam_dlc_output_target(make_win(custom)) == custom

    # Raw Steam RES directory must never be returned for deletion.
    res = tmp_path / 'RES'
    res.mkdir()
    (res / '316440T.bin').write_bytes(b'x')
    assert launcher.Launcher.steam_dlc_output_target(make_win(res)) is None

    # Regular PS4 DLC folder must never be returned for deletion.
    ps4 = tmp_path / 'UP0000-CUSA00159'
    ps4.mkdir()
    assert launcher.Launcher.steam_dlc_output_target(make_win(ps4)) is None

    # Falls back to DATA / 'steam-dlc' when present.
    default_out = tmp_path / 'steam-dlc'
    default_out.mkdir()
    assert launcher.Launcher.steam_dlc_output_target(make_win(ps4)) == default_out
