"""DW8XL Port launcher: prepares the game from your own PKG, builds the runtime, edits the settings
and key bindings, and starts the game.

Layouts:
  release (DW8XL.exe, PyInstaller)  <dir>/DW8XL.exe, <dir>/Runtime/, <dir>/Source/, data <dir>/UserData
  source tree                       python launcher/dw8xl_launcher.pyw; runtime and data: the repo
SANCTUARY_DATA_DIR overrides the data folder.

The packaged exe also runs the game scripts, so a release needs no Python installed:
  DW8XL.exe --run [args]            run.py
  DW8XL.exe --script <file> [args]  one of scripts/*.py (run.py starts them this way)

SPDX-License-Identifier: GPL-2.0-or-later
"""
import collections
import json
import os
import queue
import re
import runpy
import multiprocessing
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

WINDOWS = sys.platform == 'win32'
EXE_SUFFIX = '.exe' if WINDOWS else ''
FROZEN = getattr(sys, 'frozen', False)
if FROZEN:
    APP = Path(sys.executable).resolve().parent
    RUNTIME = APP / 'Runtime'
    DEFAULT_DATA = APP / 'UserData'
else:
    APP = RUNTIME = Path(__file__).resolve().parent.parent
    DEFAULT_DATA = RUNTIME
DATA = Path(os.environ.get('SANCTUARY_DATA_DIR') or DEFAULT_DATA)
sys.path.insert(0, str(RUNTIME / 'scripts'))
import script_paths                                    # noqa: E402
script_paths.add_script_paths(RUNTIME / 'scripts')
_LAUNCHER_DIR = str(Path(__file__).resolve().parent)
if _LAUNCHER_DIR not in sys.path:
    sys.path.insert(0, _LAUNCHER_DIR)


def dispatch():
    """--run / --script: the packaged exe acting as Python for run.py and its scripts."""
    # Child processes spawned by ProcessPoolExecutor (Steam DLC conversion) re-run DW8XL.exe; handle them here.
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == '--steam-dlc':
        # Import steam_dlc as a normal module (not runpy's temporary __main__) so ProcessPoolExecutor
        # workers can unpickle convert_file by module name.
        sys.argv = ['steam_dlc.py'] + sys.argv[2:]
        import steam_dlc
        sys.exit(steam_dlc.main())
    if len(sys.argv) > 1 and sys.argv[1] == '--mod-tool':
        sys.argv = ['mod_tool.py'] + sys.argv[2:]
        import mod_tool
        sys.exit(mod_tool.main())
    if len(sys.argv) > 1 and sys.argv[1] == '--run':
        sys.argv = [str(RUNTIME / 'run.py')] + sys.argv[2:]
        runpy.run_path(sys.argv[0], run_name='__main__')
        return True
    if len(sys.argv) > 1 and sys.argv[1] == '--play':
        sys.exit(headless_play(sys.argv[2:]))
    if len(sys.argv) > 2 and sys.argv[1] == '--script':
        sys.argv = sys.argv[2:]
        sys.path.insert(0, str(Path(sys.argv[0]).parent))
        runpy.run_path(sys.argv[0], run_name='__main__')
        return True
    return False


if dispatch():
    sys.exit(0)

import tkinter as tk                                   # noqa: E402  (not needed by --run/--script)
from tkinter import filedialog, messagebox, scrolledtext, ttk   # noqa: E402

import game_profiles                                   # noqa: E402
import steam_dlc                                       # noqa: E402
import i18n                                            # noqa: E402
from i18n import tr                                    # noqa: E402
import diagnostics                                     # noqa: E402
import exit_diagnosis                                  # noqa: E402
import dlss_setup                                      # noqa: E402
import mods as mods_lib                                # noqa: E402
import mod_tool                                        # noqa: E402
import port_version                                    # noqa: E402
import launcher_config                                 # noqa: E402
from launcher_config import (                          # noqa: E402, F401
    ANISOTROPY, ASPECTS, CAMERA_DISTANCES, DEFAULTS, DISPLAY_MODES, DLSS_MODELS,
    GLYPH_STYLES, GLYPH_VARIANTS, INI_DEFAULTS, KEY_ROWS, LANGUAGES, LIGHT_SHADOWS,
    LOW_VRAM_MODES, MIRRORS, OUTPUT_RESOLUTIONS, PAD_BUTTONS, PAD_PRESETS, PAD_ROWS, PAD_SDL_DEFAULT,
    PRESETS, QUALITY_PRESETS, RESERVED, SHADOW_DETAILS, SOLDIER_DETAILS, SOLDIER_SHADOWS,
    TEMPORAL_AA, TEXTURE_LOD_BIASES, TITLE_IDS, TK_TO_SDL, addcont_dirs, addcont_info, addcont_location,
    atomic_write_text, clamp_int, dlc_progress_info, game_info, game_title_id,
    open_path, output_choices, output_label, output_value, sdl_key, update_info,
)
from pages import (                                   # noqa: E402, F401
    AdvancedPageMixin, BuildPageMixin, ControlsPageMixin, DisplayPageMixin,
    GamePageMixin, ModsPageMixin, filter_mod_entries,
)
from widgets import FlowRow, Tooltip, enable_dpi_awareness, mono_font, symbol_font  # noqa: E402, F401

TITLE = 'DW8XL Port'
CONFIG = DATA / 'launcher.json'
INI = DATA / 'dw8xl.ini'
MODS_DIR = DATA / 'mods'
MODS_CONFIG = DATA / 'mods.json'
LOG = DATA / 'run.log'
BUILD_LOG = DATA / 'build.log'   # the Build page's output of the last build (GitHub #5)
TOOLCHAIN = DATA / 'toolchain' / 'msys64'
BUILD_DIR = DATA / 'build' / 'source'
SOURCE_ZIP = APP / 'Source' / 'dw8xl-source.zip'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
# GitHub #44: the player's own Xbox icon pieces (scripts/button_icons.py, variant 'custom').
CUSTOM_ICONS = DATA / 'button_icons' / 'xbox_custom'


def save_config(cfg):
    launcher_config.save_config_file(CONFIG, cfg)


def load_config():
    return launcher_config.load_config_file(CONFIG)


def read_ini():
    return launcher_config.read_ini_file(INI)


def write_ini(changes):
    launcher_config.write_ini_file(INI, changes)


def ini_widget_values():
    """What the settings page shows for dw8xl.ini: {name in Launcher.v: value}."""
    return launcher_config.format_ini_widget_values(read_ini())


def find_runtime_exe(runtime_dir=None):
    return launcher_config.find_runtime_exe(runtime_dir if runtime_dir is not None else RUNTIME,
                                            exe_suffix=EXE_SUFFIX)


def build_launch_env(cfg, runtime_exe, data_dir=None, mods_dir=None, mods_config=None,
                     lang=None, base_env=None, is_windows=None):
    return launcher_config.build_launch_env(
        cfg, runtime_exe,
        data_dir=DATA if data_dir is None else data_dir,
        mods_dir=MODS_DIR if mods_dir is None else mods_dir,
        mods_config=MODS_CONFIG if mods_config is None else mods_config,
        lang=lang, base_env=base_env, is_windows=is_windows,
    )


def headless_play(extra_args=()):
    """Launches the game directly from saved launcher.json (no Tk required; for SteamOS Gaming Mode)."""
    cfg = load_config()
    game_dir = Path(cfg.get('game_dir', '').strip()) if cfg.get('game_dir', '').strip() else None
    if not game_dir or not (game_dir / 'eboot.bin').is_file() or not (game_dir / 'sce_sys' / 'param.sfo').is_file():
        print(f'Error: game_dir in {CONFIG} is missing or invalid (needs eboot.bin and sce_sys/param.sfo). '
              'Configure it in the launcher first.', file=sys.stderr)
        return 1
    exe = find_runtime_exe()
    if not exe:
        print(f'Error: dw8xl-runtime{EXE_SUFFIX} not found in {RUNTIME / "bin"} or {RUNTIME / "out"}.', file=sys.stderr)
        return 1
    DATA.mkdir(parents=True, exist_ok=True)
    env = build_launch_env(cfg, exe)
    with open(LOG, 'w', encoding='utf-8', errors='replace') as log:
        process = subprocess.Popen([*game_command(), *extra_args], cwd=str(RUNTIME), env=env,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=NO_WINDOW)
        return process.wait()


def game_command():
    if FROZEN:
        return [sys.executable, '--run']
    exe = Path(sys.executable)
    if exe.name.lower() == 'pythonw.exe' and (exe.parent / 'python.exe').is_file():
        exe = exe.parent / 'python.exe'
    return [str(exe), str(RUNTIME / 'run.py')]


def steam_dlc_command(res, out_dir, language, progress_file, frozen=None, executable=None, game_dir=None, dw8e_dir=None):
    return launcher_config.steam_dlc_command(
        res, out_dir, language, progress_file,
        frozen=FROZEN if frozen is None else frozen,
        executable=sys.executable if executable is None else executable,
        runtime_dir=RUNTIME,
        game_dir=game_dir,
        dw8e_dir=dw8e_dir,
    )


CRASH_LOGS = DATA / 'crash-logs'
CRASH_LOGS_KEPT = 10


def keep_crash_log():
    """A copy of run.log after the game ended with an error (GitHub #29: the next start overwrote
    the log of the crash before it was sent). The newest CRASH_LOGS_KEPT are kept. None if there
    is no log or it cannot be copied."""
    if not LOG.is_file():
        return None
    try:
        CRASH_LOGS.mkdir(parents=True, exist_ok=True)
        target = CRASH_LOGS / time.strftime('run-%Y%m%d-%H%M%S.log')
        shutil.copyfile(LOG, target)
        for old in sorted(CRASH_LOGS.glob('run-*.log'))[:-CRASH_LOGS_KEPT]:
            old.unlink()
        return target
    except OSError:
        return None


class Launcher(GamePageMixin, DisplayPageMixin, ControlsPageMixin,
               BuildPageMixin, AdvancedPageMixin, ModsPageMixin, tk.Tk):
    def _launcher_paths(self):
        return {
            'app': APP, 'data': DATA, 'runtime_dir': RUNTIME, 'title': TITLE,
            'config': CONFIG, 'ini': INI, 'log': LOG, 'build_log': BUILD_LOG,
            'mods_dir': MODS_DIR, 'mods_config': MODS_CONFIG,
            'toolchain': TOOLCHAIN, 'build_dir': BUILD_DIR, 'source_zip': SOURCE_ZIP,
            'custom_icons': CUSTOM_ICONS, 'no_window': NO_WINDOW,
            'exe_suffix': EXE_SUFFIX, 'windows': WINDOWS, 'frozen': FROZEN,
            'steam_dlc_command': steam_dlc_command,
            'find_runtime_exe': find_runtime_exe,
            'save_config': save_config,
        }

    def steam_dlc_output_target(self, data_dir=None):
        return GamePageMixin.steam_dlc_output_target(
            self, data_dir=DATA if data_dir is None else data_dir)

    def __init__(self):
        super().__init__()
        self.app_version = port_version.short_version(RUNTIME if (RUNTIME / 'VERSION').is_file() else APP)
        self.title(f'{TITLE} {self.app_version} — Dynasty Warriors 8: Xtreme Legends')
        if WINDOWS:
            for icon in (RUNTIME / 'launcher' / 'dw8xl.ico', APP / 'dw8xl.ico'):
                if icon.is_file():
                    try:
                        self.iconbitmap(default=str(icon))
                    except tk.TclError:
                        pass
                    break
        else:
            for icon in (RUNTIME / 'launcher' / 'dw8xl.png', APP / 'dw8xl.png'):
                if icon.is_file():
                    try:
                        self._icon_photo = tk.PhotoImage(file=str(icon))
                        self.iconphoto(True, self._icon_photo)
                    except tk.TclError:
                        pass
                    break
        self.cfg = load_config()
        self._initializing = True
        self._mods_loaded = False
        self._dw8e_has_models = False
        self.events = queue.Queue()
        self.busy = False
        self.build_file = None
        self.build_tail = collections.deque(maxlen=12)
        self.v = {
            'game_dir': tk.StringVar(value=self.cfg['game_dir']),
            'update_dir': tk.StringVar(value=self.cfg['update_dir']),
            'addcont_dir': tk.StringVar(value=self.cfg['addcont_dir']),
            'dw8e_dir': tk.StringVar(value=self.cfg.get('dw8e_dir', '')), 'dw8e_status': tk.StringVar(),
            'voice_dir': tk.StringVar(value=self.cfg.get('voice_dir', '')), 'voice_status': tk.StringVar(),
            'use_update': tk.BooleanVar(value=bool(self.cfg['use_update'])),
            'mods_enabled': tk.BooleanVar(value=bool(self.cfg.get('mods_enabled', True))),
            'gamemode': tk.BooleanVar(value=bool(self.cfg.get('gamemode', False))),
            'mangohud': tk.BooleanVar(value=bool(self.cfg.get('mangohud', False))),
            'vsync': tk.BooleanVar(value=bool(self.cfg['vsync'])),
            'gamma': tk.DoubleVar(value=float(self.cfg['gamma'])),
            'perf_stats': tk.BooleanVar(value=bool(self.cfg['perf_stats'])),
            'shared_memory': tk.BooleanVar(value=bool(self.cfg['shared_memory'])),
            'diagnostics': tk.BooleanVar(value=bool(self.cfg['diagnostics'])),
            'gpu_checkpoints': tk.BooleanVar(value=bool(self.cfg.get('gpu_checkpoints'))),
            'mirror': tk.StringVar(value=dict(MIRRORS).get(self.cfg['mirror'], MIRRORS[0][1])),
            'dlss_mirror': tk.StringVar(value=dict(dlss_setup.MIRROR_NAMES).get(self.cfg['dlss_mirror'],
                                                                            dlss_setup.MIRROR_NAMES[1][1])),
            'dlss_status': tk.StringVar(), 'dlss_short': tk.StringVar(),
            'language': tk.StringVar(value=dict(LANGUAGES).get(self.cfg['language'], LANGUAGES[0][1])),
            'mod_search': tk.StringVar(),
            'mod_filter': tk.StringVar(value=tr('全部')),
            'status': tk.StringVar(), 'game_status': tk.StringVar(), 'update_status': tk.StringVar(),
            'addcont_status': tk.StringVar(), 'pad_speaker_text': tk.StringVar(),
            'task': tk.StringVar(value=tr('就绪')),
        }
        for name, value in ini_widget_values().items():
            kind = {bool: tk.BooleanVar, int: tk.IntVar}.get(type(value), tk.StringVar)
            self.v[name] = kind(value=value)
        self.key_vars = {b: tk.StringVar(value=self.cfg['keys'].get(b, '')) for b, _ in KEY_ROWS}
        pad_names = dict(PAD_BUTTONS)
        self.pad_vars = {b: tk.StringVar(value=pad_names[self.cfg['pad'].get(b, PAD_SDL_DEFAULT[b])])
                         for b, _ in PAD_ROWS}
        self.build_ui()
        self.check_game()
        # An update unpacked by the launcher goes to UpdateData: offer it when none is chosen yet.
        if not self.v['update_dir'].get().strip() and update_info(APP / 'UpdateData', self.v['game_dir'].get().strip())[0]:
            self.v['update_dir'].set(str(APP / 'UpdateData'))
        for key in ('update_dir', 'use_update', 'game_dir'):
            self.v[key].trace_add('write', lambda *_: self.check_update())
        self.check_update()
        self.v['dw8e_dir'].trace_add('write', lambda *_: self.check_dw8e())
        self.check_dw8e()
        for key in ('addcont_dir', 'game_dir'):
            self.v[key].trace_add('write', lambda *_: self.check_addcont())
        self.check_addcont()
        self.refresh_build_status()
        self._initializing = False
        self.refresh_update_banner()
        self.after(100, self.pump)

    # ---------------------------------------------------------------- theme
    def apply_theme(self):
        """Modern clean light ttk theme (pure stdlib Tk/ttk, zero extra dependencies)."""
        import tkinter.font as tkfont
        self.palette = {
            'bg': '#f4f6f9',
            'surface': '#ffffff',
            'border': '#d8dee9',
            'text': '#1f2937',
            'muted': '#5b6472',
            'accent': '#2563eb',
            'accent_hover': '#1d4ed8',
            'accent_pressed': '#1e40af',
            'tab_idle': '#e8edf3',
            'notice_bg': '#fff7ed',
            'notice_fg': '#9a3412',
            'notice_border': '#fdba74',
            'log_bg': '#111827',
            'log_fg': '#e5e7eb',
            'stripe': '#f8fafc',
        }
        p = self.palette
        style = ttk.Style(self)
        try:
            if 'clam' in style.theme_names():
                style.theme_use('clam')
        except tk.TclError:
            pass
        try:
            families = set(tkfont.families(self))
            if WINDOWS:
                preferred = ('Microsoft YaHei UI', 'Segoe UI') if i18n.LANG == 'zh' else ('Segoe UI', 'Microsoft YaHei UI')
            else:
                preferred = ('Noto Sans CJK SC', 'WenQuanYi Micro Hei', 'Noto Sans', 'DejaVu Sans') \
                    if i18n.LANG == 'zh' else ('Noto Sans', 'DejaVu Sans', 'Liberation Sans')
            chosen = next((f for f in preferred if f in families), None)
            if chosen:
                for fname in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont'):
                    tkfont.nametofont(fname).configure(family=chosen, size=9)
                tkfont.nametofont('TkHeadingFont').configure(family=chosen, size=9, weight='bold')
        except tk.TclError:
            pass
        self.configure(background=p['bg'])
        style.configure('.', background=p['bg'], foreground=p['text'])
        style.configure('TFrame', background=p['bg'])
        style.configure('Card.TFrame', background=p['surface'])
        style.configure('TLabel', background=p['bg'], foreground=p['text'])
        style.configure('Muted.TLabel', background=p['bg'], foreground=p['muted'])
        style.configure('Version.TLabel', background=p['surface'], foreground=p['muted'],
                        bordercolor=p['border'], lightcolor=p['border'], darkcolor=p['border'],
                        relief='solid', borderwidth=1, padding=(6, 2), font=('TkDefaultFont', 8))
        style.configure('TLabelframe', background=p['surface'], bordercolor=p['border'],
                        lightcolor=p['border'], darkcolor=p['border'], relief='solid', borderwidth=1)
        style.configure('TLabelframe.Label', background=p['bg'], foreground=p['text'],
                        font=('TkDefaultFont', 9, 'bold'))
        style.configure('TCheckbutton', background=p['bg'], foreground=p['text'])
        style.map('TCheckbutton', background=[('active', p['bg'])])
        style.configure('TButton', background=p['surface'], foreground=p['text'],
                        bordercolor=p['border'], padding=(10, 4), relief='solid', borderwidth=1)
        style.map('TButton',
                  background=[('pressed', '#e2e8f0'), ('active', '#eff3f8'), ('disabled', '#f1f5f9')],
                  foreground=[('disabled', '#94a3b8')])
        style.configure('Accent.TButton', background=p['accent'], foreground='#ffffff',
                        bordercolor=p['accent'], padding=(16, 6), font=('TkDefaultFont', 9, 'bold'))
        style.map('Accent.TButton',
                  background=[('pressed', p['accent_pressed']), ('active', p['accent_hover']), ('disabled', '#93c5fd')],
                  foreground=[('disabled', '#eff6ff')])
        style.configure('TNotebook', background=p['bg'], borderwidth=0, tabmargins=(2, 4, 2, 0))
        style.configure('TNotebook.Tab', background=p['tab_idle'], foreground=p['muted'],
                        padding=(14, 6), borderwidth=1, bordercolor=p['border'])
        style.map('TNotebook.Tab',
                  background=[('selected', p['surface']), ('active', '#f1f5f9')],
                  foreground=[('selected', p['text']), ('active', p['text'])])
        style.configure('Treeview', background=p['surface'], fieldbackground=p['surface'],
                        foreground=p['text'], rowheight=26, bordercolor=p['border'], relief='solid', borderwidth=1)
        style.configure('Treeview.Heading', background=p['tab_idle'], foreground=p['text'],
                        padding=(6, 5), relief='flat')
        style.map('Treeview', background=[('selected', '#dbeafe')], foreground=[('selected', '#1e3a8a')])
        style.configure('Notice.TFrame', background=p['notice_bg'], bordercolor=p['notice_border'],
                        lightcolor=p['notice_border'], darkcolor=p['notice_border'], relief='solid', borderwidth=1)
        style.configure('Notice.TLabel', background=p['notice_bg'], foreground=p['notice_fg'])
        style.configure('NoticeBtn.TFrame', background=p['notice_bg'])
        style.configure('Horizontal.TProgressbar', background=p['accent'], troughcolor=p['tab_idle'],
                        bordercolor=p['border'], thickness=10)
        style.configure('TEntry', fieldbackground=p['surface'], bordercolor=p['border'], padding=3)
        style.configure('TCombobox', fieldbackground=p['surface'], bordercolor=p['border'], padding=3)
        style.configure('TSpinbox', fieldbackground=p['surface'], bordercolor=p['border'], padding=2)

    # ---------------------------------------------------------------- layout
    def build_ui(self):
        self.apply_theme()
        self.symbol_font = symbol_font(self)
        self.dlss_model_boxes = []
        self.wrap_labels = []                # notes whose wraplength follows the window width
        self.scroll_pages = []               # (tab, canvas, page) of each scrolling page
        self.wrap_rows = []                  # control rows whose parts flow onto more lines
        root = ttk.Frame(self, padding=10)
        root.grid(sticky='nsew')
        self.columnconfigure(0, weight=1)    # the pages fill the window as it grows
        self.rowconfigure(0, weight=1)
        # Start and save on top, the language at the right (the choice applies after a restart):
        # at a large display scale (300%) the window is taller than the screen and a button row
        # under the tabs was off it (GitHub #37).
        top = ttk.Frame(root)
        top.grid(row=0, column=0, columnspan=3, sticky='ew', pady=(0, 8))
        self.language_box = ttk.Combobox(top, textvariable=self.v['language'], state='readonly', width=14,
                                         values=[n for _, n in LANGUAGES])
        self.language_box.pack(side='right')
        ttk.Label(top, text='语言 / Language', style='Muted.TLabel').pack(side='right', padx=(0, 6))
        ttk.Label(top, text=self.app_version, style='Version.TLabel').pack(side='right', padx=(0, 10))
        # Packed after the language: a long task line is cut, not the language box.
        self.play_button = ttk.Button(top, text=tr('▶ 开始游戏'), style='Accent.TButton', command=self.play)
        self.play_button.pack(side='left')
        ttk.Button(top, text=tr('保存设置'), command=self.save).pack(side='left', padx=8)
        ttk.Label(top, textvariable=self.v['task'], style='Muted.TLabel').pack(side='left', padx=(6, 0))
        self.language_box.bind('<<ComboboxSelected>>',
                               lambda _e: messagebox.showinfo(TITLE, tr('语言更改将在重新启动启动器后生效。')))
        self.notice_bar = ttk.Frame(root, style='Notice.TFrame', padding=(10, 6))
        self.notice_bar.grid(row=1, column=0, columnspan=3, sticky='ew', pady=(0, 8))
        self.notice_bar.columnconfigure(0, weight=1)
        self.notice_label = ttk.Label(self.notice_bar, text='', style='Notice.TLabel',
                                      justify='left', wraplength=600)
        self.notice_label.grid(row=0, column=0, sticky='w')
        self.wrap_labels.append(self.notice_label)
        notice_btns = ttk.Frame(self.notice_bar, style='NoticeBtn.TFrame')
        notice_btns.grid(row=0, column=1, sticky='e', padx=(8, 0))
        self.notice_build_btn = ttk.Button(notice_btns, text=tr('去编译运行时'),
                                           command=lambda: self.tabs.select(self.build_tab))
        self.notice_dlc_btn = ttk.Button(notice_btns, text=tr('去处理 Steam DLC'),
                                         command=lambda: self.tabs.select(0))
        self.notice_bar.grid_remove()
        self.tabs = ttk.Notebook(root)
        self.tabs.grid(row=2, column=0, columnspan=3, sticky='nsew')
        self.page_game(self.add_tab(tr('游戏')))
        self.page_display(self.add_tab(tr('显示与画质')))
        self.page_keys(self.add_tab(tr('键盘键位')))
        self.page_pad(self.add_tab(tr('手柄')))
        mods_page = self.add_tab(tr('模组'))
        self.mods_tab = self.scroll_pages[-1][0]
        self.page_mods(mods_page)
        build_page = self.add_tab(tr('编译运行时'))
        self.build_tab = self.scroll_pages[-1][0]
        self.page_build(build_page)
        self.page_advanced(self.add_tab(tr('高级')))
        self.tabs.bind('<<NotebookTabChanged>>', self._on_tab_changed, add='+')
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)
        self.bind('<Configure>', self.rewrap)
        self.bind_all('<MouseWheel>', self.wheel, add='+')
        self.bind_all('<Button-4>', self.wheel, add='+')
        self.bind_all('<Button-5>', self.wheel, add='+')
        self.fit_to_screen()

    def _on_tab_changed(self, _event=None):
        """Lazily populates the Mods tab on first visit and refreshes the active tab's scroll region."""
        selected = str(self.tabs.select())
        if not self._mods_loaded and hasattr(self, 'mods_tab') and selected == str(self.mods_tab):
            self._mods_loaded = True
            self.refresh_mods()
        for outer, _canvas, _frame, layout in self.scroll_pages:
            if str(outer) == selected:
                self.after_idle(layout)
                break

    def fit_to_screen(self):
        """Opens at the size the pages want, but never larger than the screen's work area (the
        pages scroll), and centred on it; the floor stays small enough for any screen."""
        self.update_idletasks()
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        # The widest page, every page at full height: the window as large as the old fixed layout
        # (about 780x660 at 100%), only cut down to the screen, never smaller than the content.
        want_w = max(frame.winfo_reqwidth() for _o, _c, frame, _l in self.scroll_pages) + 50
        want_h = max(frame.winfo_reqheight() for _o, _c, frame, _l in self.scroll_pages) + 120
        width = min(max(want_w, 780), int(screen_w * 0.92))
        height = min(want_h, int(screen_h * 0.86))
        self.minsize(min(640, width), min(420, height))
        self.geometry(f'{width}x{height}+{max(0, (screen_w - width) // 2)}+{max(0, (screen_h - height) // 3)}')

    def rewrap(self, event=None):
        """Notes wrap at the window width, so a narrower window (or a larger DPI) cuts nothing."""
        if event is not None and event.widget is not self:
            return                           # a child's <Configure> also reaches the toplevel's bindtag
        width = max(320, self.winfo_width() - 92)
        if width == getattr(self, 'wrap_width', None):
            return
        self.wrap_width = width
        for label in self.wrap_labels:
            label.config(wraplength=width)
        self.after_idle(self.reflow_rows)

    def reflow_rows(self):
        for flow in self.wrap_rows:
            flow.reflow()

    def aspect_key(self):
        """The dw8xl.ini render_resolution of the aspect choice (ASPECTS; a size set by hand as it is)."""
        return {n: k for k, n in ASPECTS}.get(self.v['aspect'].get(), self.v['aspect'].get())

    def tip(self, widget, text):
        """A hover hint on a widget: the label stays short, the explanation lives in the tooltip."""
        Tooltip(widget, text)

    def symbol_label(self, parent, text):
        """A row label whose leading ✕ ○ □ △ is drawn in the symbol font, the text in the body font
        (one font for both would leave the Chinese to an unpredictable fallback)."""
        if self.symbol_font and text[:1] in '✕○□△':
            frame = ttk.Frame(parent)
            ttk.Label(frame, text=text[0], font=self.symbol_font).pack(side='left')
            ttk.Label(frame, text=text[1:]).pack(side='left')
            return frame
        return ttk.Label(parent, text=text)

    def add_tab(self, name):
        """A page in a vertically scrolling canvas: a page taller than the window (large display
        scale, small screen, longer English labels) scrolls instead of being cut off."""
        outer = ttk.Frame(self.tabs)
        self.tabs.add(outer, text=name)
        canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0,
                           background=self.palette['bg'], yscrollincrement=16)
        bar = ttk.Scrollbar(outer, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        canvas.grid(row=0, column=0, sticky='nsew')
        outer.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        frame = ttk.Frame(canvas, padding=10)
        window = canvas.create_window(0, 0, window=frame, anchor='nw')

        def layout(_event=None):
            canvas.itemconfigure(window, width=canvas.winfo_width())
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), frame.winfo_reqheight()))
            if frame.winfo_reqheight() > canvas.winfo_height() + 1:
                bar.grid(row=0, column=1, sticky='ns')
            else:
                bar.grid_remove()
                canvas.yview_moveto(0)
        frame.bind('<Configure>', layout)
        canvas.bind('<Configure>', layout)
        # A hidden page misses the canvas resize: fit it again when it is shown.
        outer.bind('<Map>', lambda _e: self.after(30, layout), add='+')
        outer.bind('<Configure>', lambda _e: self.after_idle(layout), add='+')
        self.scroll_pages.append((outer, canvas, frame, layout))
        return frame

    def wheel(self, event):
        """The mouse wheel scrolls the active page under the pointer (not inner scrolling lists)."""
        widget = self.winfo_containing(event.x_root, event.y_root) or getattr(event, 'widget', None)
        if widget is None or isinstance(widget, (tk.Listbox, tk.Text)) or \
                str(widget).endswith('.popdown.f.l'):
            return
        if isinstance(widget, ttk.Treeview):
            lo, hi = widget.yview()
            if (lo, hi) != (0.0, 1.0):
                return
        selected = str(self.tabs.select())
        wstr = str(widget)
        for outer, canvas, frame, _layout in self.scroll_pages:
            ostr = str(outer)
            if ostr != selected:
                continue
            if widget is not self.tabs and wstr != ostr and not wstr.startswith(ostr + '.'):
                return
            if frame.winfo_reqheight() <= canvas.winfo_height() + 1:
                return
            delta = event.delta if event.delta else (120 if event.num == 4 else -120)
            steps = int(-delta / 120) or (-1 if delta > 0 else 1)
            canvas.yview_scroll(steps * 3, 'units')
            return 'break'

    def row(self, parent, row, label, widget):
        """A labelled control row: the label column takes the widest label of the page (no width
        limit, so the longer English labels are not cut off). A row of several controls wraps
        onto more lines when the page is narrower than it (FlowRow)."""
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky='w', pady=3, padx=(0, 12))
        widget.grid(row=row, column=1, columnspan=3, sticky='w', pady=3)
        for frame in [widget] + [c for c in widget.winfo_children() if isinstance(c, ttk.Frame)]:
            if isinstance(frame, ttk.Frame) and FlowRow.suitable(frame):
                self.wrap_rows.append(FlowRow(frame))

    def note(self, parent, row, text):
        label = ttk.Label(parent, text=text, foreground='#666', justify='left', wraplength=600)
        label.grid(row=row, column=0, columnspan=4, sticky='w', pady=(8, 0))
        self.wrap_labels.append(label)
        return label

    def set_task(self, text):
        self.events.put(('task', text))

    def log_build(self, line):
        self.events.put(('log', line))
        # During a build also into BUILD_LOG, and the last lines for the error message.
        if self.build_file:
            self.build_file.write(line + '\n')
            self.build_file.flush()
            if not line.startswith('Traceback'):
                self.build_tail.extend(part for part in line.splitlines() if part.strip())

    def pump(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'task':
                    self.v['task'].set(value)
                elif kind == 'log':
                    self.build_log.config(state='normal')
                    self.build_log.insert('end', value + '\n')
                    lines = int(self.build_log.index('end-1c').split('.')[0])
                    if lines > 3000:
                        self.build_log.delete('1.0', f'{lines - 3000}.0')
                    self.build_log.see('end')
                    self.build_log.config(state='disabled')
                elif kind == 'pkg':
                    self.pkg_bar['value'] = value
                elif kind == 'call':
                    value()
        except queue.Empty:
            pass
        self.after(100, self.pump)

    def run_task(self, work, done):
        """Runs work() on a thread; done(error or None) on the UI thread."""
        if self.busy:
            messagebox.showinfo(TITLE, tr('另一个任务正在进行。'))
            return
        self.busy = True

        def worker():
            error = None
            try:
                work()
            except Exception as e:  # reported to the user
                error = e
                self.log_build(traceback.format_exc())
            self.events.put(('call', lambda: (setattr(self, 'busy', False), done(error))))
        threading.Thread(target=worker, daemon=True).start()

    # ---------------------------------------------------------------- settings & play
    def save(self):
        DATA.mkdir(parents=True, exist_ok=True)
        pad_codes = {n: c for c, n in PAD_BUTTONS}
        pad = {b: pad_codes[v.get()] for b, v in self.pad_vars.items() if pad_codes[v.get()] != PAD_SDL_DEFAULT[b]}
        self.cfg.update(game_dir=self.v['game_dir'].get().strip(), update_dir=self.v['update_dir'].get().strip(),
                        addcont_dir=self.v['addcont_dir'].get().strip(), dw8e_dir=self.v['dw8e_dir'].get().strip(),
                        voice_dir=self.v['voice_dir'].get().strip(),
                        use_update=self.v['use_update'].get(), mods_enabled=self.v['mods_enabled'].get(),
                        gamemode=self.v['gamemode'].get(), mangohud=self.v['mangohud'].get(),
                        gamma=round(self.v['gamma'].get(), 2),
                        vsync=self.v['vsync'].get(), keys={b: v.get() for b, v in self.key_vars.items()},
                        pad=pad, perf_stats=self.v['perf_stats'].get(), diagnostics=self.v['diagnostics'].get(),
                        gpu_checkpoints=self.v['gpu_checkpoints'].get(),
                        shared_memory=self.v['shared_memory'].get(),
                        mirror={n: c for c, n in MIRRORS}[self.v['mirror'].get()],
                        dlss_mirror={n: c for c, n in dlss_setup.MIRROR_NAMES}.get(self.v['dlss_mirror'].get(), 'ghfast'),
                        language={n: c for c, n in LANGUAGES}.get(self.v['language'].get(), 'auto'))
        self.cfg.pop('pad_layout', None)
        save_config(self.cfg)
        temporal_aa = {n: k for k, n in TEMPORAL_AA}.get(self.v['temporal_aa'].get(), 'off')
        aspect = self.aspect_key()
        output_res = output_value(aspect, self.v['output_res'].get())
        write_ini({'display_mode': {n: k for k, n in DISPLAY_MODES}.get(self.v['display'].get(), 'windowed'),
                   'vsync': int(self.v['vsync'].get()),
                   'anisotropy': self.v['anisotropy'].get(), 'fxaa': int(self.v['fxaa'].get()),
                   'rcas': int(self.v['rcas'].get()), 'rcas_strength': int(self.v['rcas_strength'].get()),
                   'depth_of_field': int(self.v['depth_of_field'].get()),
                   'dof_strength': int(self.v['dof_strength'].get()),
                   'shadow_detail': {n: k for k, n in SHADOW_DETAILS}.get(self.v['shadow_detail'].get(), '0'),
                   'light_shadows': {n: k for k, n in LIGHT_SHADOWS}.get(self.v['light_shadows'].get(), '1'),
                   'low_vram': {n: k for k, n in LOW_VRAM_MODES}.get(self.v['low_vram'].get(), '0'),
                   'texture_lod_bias': {n: k for k, n in TEXTURE_LOD_BIASES}.get(self.v['texture_lod_bias'].get(), '0'),
                   'show_fps': int(self.v['show_fps'].get()), 'vibration': int(self.v['vibration'].get()),
                   'pad_speaker': int(self.v['pad_speaker'].get()),
                   'block_title_combo': int(self.v['block_title_combo'].get()),
                   'mouse_lock': int(self.v['mouse_lock'].get()),
                   'mouse_camera': int(self.v['mouse_camera'].get()),
                   'mouse_aim_sensitivity': int(self.v['mouse_aim_sensitivity'].get()),
                   'glyph_style': {n: k for k, n in GLYPH_STYLES}.get(self.v['glyph_style'].get(), 'auto'),
                   'glyph_variant': {n: k for k, n in GLYPH_VARIANTS}.get(self.v['glyph_variant'].get(), 'drawn'),
                   'temporal_aa': temporal_aa,
                   'preset': {n: k for k, n in PRESETS}.get(self.v['preset'].get(), '0'),
                   'dlss_preset': {n: k for k, n in DLSS_MODELS}.get(self.v['dlss_preset'].get(), 'default'),
                   'frame_generation': int(self.v['frame_gen'].get() and temporal_aa != 'off'),
                   'object_motion': int(self.v['object_motion'].get()),
                   'render_resolution': aspect,
                   'output_res': output_res,
                   'camera_distance': {n: k for k, n in CAMERA_DISTANCES}.get(self.v['camera_distance'].get(),
                                                                             self.v['camera_distance'].get()),
                   'soldier_detail': {n: k for k, n in SOLDIER_DETAILS}.get(self.v['soldier_detail'].get(), '100'),
                   'soldier_shadow': {n: k for k, n in SOLDIER_SHADOWS}.get(self.v['soldier_shadow'].get(), '100')})
        self.v['task'].set(tr('设置已保存'))

    def environment(self):
        return build_launch_env(self.cfg, find_runtime_exe())

    def play(self):
        if not self.check_game():
            self.tabs.select(0)
            messagebox.showerror(TITLE, tr('请先选择有效的游戏目录（含 eboot.bin 和 sce_sys/param.sfo）。'))
            return
        problem = self.check_update()
        if problem:
            self.tabs.select(0)
            messagebox.showerror(TITLE, tr('更新补丁：{problem}\n\n请改正补丁目录，或取消勾选「启动时叠加更新补丁」只运行本体。').format(
                problem=problem))
            return
        if not find_runtime_exe():
            self.tabs.select(self.build_tab)
            messagebox.showerror(TITLE, tr('还没有运行时程序（{exe}），请先在「编译运行时」页编译。').format(
                exe='dw8xl-runtime' + EXE_SUFFIX))
            return
        rt_old = self.is_runtime_outdated()
        dlc_st = self.steam_dlc_status()
        if rt_old or dlc_st in ('outdated', 'missing_gamedata', 'missing_dw8e'):
            reasons = []
            if rt_old:
                reasons.append(tr('- 运行时仍为旧版本编译产物，可能缺少最新修复。'))
            if dlc_st == 'outdated':
                reasons.append(tr('- Steam DLC 为旧版本转换结果，可能缺少最新修复或地图特效。'))
            elif dlc_st == 'missing_gamedata':
                reasons.append(tr('- Steam DLC 转换时未关联 PS4 游戏目录，可能缺少地图特效。'))
            elif dlc_st == 'missing_dw8e':
                reasons.append(tr('- 已选择 DW8E 原生源，但当前 Steam DLC 尚未重新转换（未生效）。'))
            if not messagebox.askyesno(TITLE, tr(
                    '检测到以下内容尚未随更新重新处理：\n\n{items}\n\n'
                    '仍要直接启动游戏吗？（选「否」将跳转到对应页面更新）').format(items='\n'.join(reasons))):
                self.tabs.select(self.build_tab if rt_old else 0)
                return
        self.save()
        log = open(LOG, 'w', encoding='utf-8', errors='replace')
        try:
            process = subprocess.Popen(game_command(), cwd=str(RUNTIME), env=self.environment(),
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=NO_WINDOW)
        except OSError as error:
            log.close()
            messagebox.showerror(TITLE, str(error))
            return
        self.play_button.config(state='disabled')
        self.withdraw()

        def wait():
            code = process.wait()
            log.close()
            self.events.put(('call', lambda: self.game_ended(code)))
        threading.Thread(target=wait, daemon=True).start()

    def game_ended(self, code):
        self.deiconify()
        self.play_button.config(state='normal')
        self.reload_ini()
        if code:
            self.show_exit_error(code, keep_crash_log())

    def reload_ini(self):
        """Takes over what the in-game menu changed: the next save() writes every value shown here, and
        used to put the ones from before the game back (GitHub #43: the overlay was off again)."""
        for name, value in ini_widget_values().items():
            if self.v[name].get() != value:
                self.v[name].set(value)
        vsync = read_ini().get('vsync', '')   # the launcher's own copy (launcher.json) goes to the game
        if vsync in ('0', '1') and self.cfg['vsync'] != (vsync == '1'):
            self.cfg['vsync'] = vsync == '1'
            self.v['vsync'].set(self.cfg['vsync'])
            save_config(self.cfg)

    def show_exit_error(self, code, saved=None):
        """The reason in plain words, what to try and the log lines it is based on
        (exit_diagnosis.py), instead of a bare exit code. `saved`: the copy of this run's log."""
        log = saved or LOG
        result = exit_diagnosis.diagnose(code, exit_diagnosis.read_tail(log))
        window = tk.Toplevel(self)
        window.title(f"{TITLE} - {tr('游戏异常退出')}")
        window.transient(self)
        frame = ttk.Frame(window, padding=14)
        frame.pack(fill='both', expand=True)
        import tkinter.font as tkfont
        window.bold = tkfont.nametofont('TkDefaultFont').copy()   # kept: Tk drops unreferenced fonts
        window.bold.configure(weight='bold')
        # Tk wraps at spaces only: the ones inside Chinese text would break the line early.
        keep = (lambda text: text.replace(' ', ' ')) if exit_diagnosis.is_chinese() else str
        ttk.Label(frame, text=keep(result.reason), wraplength=560, justify='left',
                  font=window.bold).pack(anchor='w')
        if result.advice:
            ttk.Label(frame, text=tr('可以试试：')).pack(anchor='w', pady=(10, 2))
            items = ttk.Frame(frame)
            items.pack(anchor='w', padx=(8, 0))
            for number, advice in enumerate(result.advice, 1):
                ttk.Label(items, text=f'{number}.').grid(row=number, column=0, sticky='nw')
                ttk.Label(items, text=keep(advice), wraplength=530, justify='left').grid(
                    row=number, column=1, sticky='w', padx=(4, 0))
        ttk.Label(frame, text=tr('日志里的关键信息（退出代码 {code}）：').format(code=result.code),
                  foreground='#666').pack(anchor='w', pady=(10, 2))
        if result.evidence:
            lines = tk.Text(frame, height=min(6, len(result.evidence)), width=90, wrap='none',
                            font=mono_font(8))
            lines.insert('1.0', '\n'.join(result.evidence))
            lines.config(state='disabled')
            lines.pack(fill='x')
        if saved:
            ttk.Label(frame, text=tr('这次的日志已另存为：{path}').format(path=saved), foreground='#666',
                      wraplength=560, justify='left').pack(anchor='w', pady=(8, 0))
        buttons = ttk.Frame(frame)
        buttons.pack(anchor='e', pady=(12, 0))

        def copy():
            window.clipboard_clear()
            window.clipboard_append(result.text())
            copy_button.config(text=tr('已复制'))
        ttk.Button(buttons, text=tr('打开日志'),
                   command=lambda: open_path(log) if log.is_file() else self.open_log()).pack(side='left', padx=(0, 6))
        ttk.Button(buttons, text=tr('打开日志所在文件夹'),
                   command=lambda: open_path(log.parent)).pack(side='left', padx=(0, 6))
        ttk.Button(buttons, text=tr('导出诊断包…'), command=self.export_diagnostics).pack(side='left', padx=(0, 6))
        copy_button = ttk.Button(buttons, text=tr('复制错误信息'), command=copy)
        copy_button.pack(side='left', padx=(0, 6))
        ttk.Button(buttons, text=tr('关闭'), command=window.destroy).pack(side='left')
        window.focus_set()

if __name__ == '__main__':
    enable_dpi_awareness()
    Launcher().mainloop()
