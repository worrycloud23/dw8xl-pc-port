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
import runpy
import multiprocessing
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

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

TITLE = 'DW8XL Port'
CONFIG = DATA / 'launcher.json'
INI = DATA / 'dw8xl.ini'
MODS_DIR = DATA / 'mods'
MODS_CONFIG = DATA / 'mods.json'
LOG = DATA / 'run.log'
BUILD_LOG = DATA / 'build.log'   # the Build page's output of the last build (GitHub #5)
TITLE_IDS = ('CUSA00159',)       # tested: HK / Asia, Chinese
TOOLCHAIN = DATA / 'toolchain' / 'msys64'
BUILD_DIR = DATA / 'build' / 'source'
SOURCE_ZIP = APP / 'Source' / 'dw8xl-source.zip'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

DEFAULTS = {'game_dir': '', 'update_dir': '', 'addcont_dir': '', 'dw8e_dir': '', 'voice_dir': '', 'use_update': False, 'gamma': 1.0, 'vsync': True,
            'mods_enabled': True,
            'keys': dict(game_profiles.DW8XL_KEYS), 'pad': {}, 'perf_stats': False, 'diagnostics': False, 'gpu_checkpoints': False, 'shared_memory': True,
            'mirror': '', 'dlss_mirror': 'ghfast', 'language': 'auto'}
INI_DEFAULTS = {'display_mode': 'windowed', 'anisotropy': '16', 'fxaa': '0', 'rcas': '0',
                'rcas_strength': '75', 'show_fps': '0', 'vibration': '100', 'pad_speaker': '0', 'mouse_lock': '0',
                'block_title_combo': '0',
                'mouse_camera': '0', 'mouse_aim_sensitivity': '100',
                'temporal_aa': 'off', 'frame_generation': '0', 'object_motion': '1',
                'render_resolution': 'native', 'camera_distance': '100', 'soldier_detail': '100', 'soldier_shadow': '100',
                'output_res': '1920x1080',
                'glyph_style': 'auto', 'glyph_variant': 'drawn', 'depth_of_field': '1', 'dof_strength': '100', 'preset': '0', 'shadow_detail': '0',
                'dlss_preset': 'default'}
# dw8xl.ini shadow_detail (GitHub #42): small shadow casters left out at medium/low.
SHADOW_DETAILS = [('0', tr('游戏原样')), ('1', tr('中（省去小物体阴影）')), ('2', tr('低（省去更多）'))]
# dw8xl.ini glyph_style: the button icons in the game (run.py, scripts/button_icons.py).
GLYPH_STYLES = [('auto', tr('自动（按连接的手柄）')), ('xbox', 'Xbox'), ('playstation', 'PlayStation')]
# dw8xl.ini glyph_variant: which drawing of the Xbox icons (scripts/button_icons.py VARIANT_DIRS).
GLYPH_VARIANTS = [('drawn', tr('重绘版')), ('pc', tr('PC 版 mod 原图')), ('custom', tr('自定义'))]
# GitHub #44: the player's own Xbox icon pieces (scripts/button_icons.py, variant 'custom').
CUSTOM_ICONS = DATA / 'button_icons' / 'xbox_custom'
TEMPORAL_AA = [('off', tr('关')), ('fsr3', 'FSR 3'), ('dlss', tr('DLSS（NVIDIA RTX）'))]
# dw8xl.ini preset: the 3D scene's size for FSR 3 / DLSS, the output divided by
# SceneResolution::PresetScale (docs/RESOLUTION.md); stored values, listed by size. The in-game menu
# changes it live.
PRESETS = [('0', tr('原生（只抗锯齿）')), ('5', tr('超级质量（77%）')), ('1', tr('质量（67%）')),
           ('2', tr('平衡（59%）')), ('3', tr('性能（50%）')), ('4', tr('超高性能（33%）'))]
# dw8xl.ini dlss_preset: the DLSS model (SanctuarySettings::DlssPresets); the in-game menu changes it live.
DLSS_MODELS = [('default', tr('默认（按超分档位自动选）')), ('K', tr('K（Transformer，最清晰）')),
               ('J', tr('J（与 K 相近，拖影略少）')), ('M', tr('M（适合「性能」档，很吃显卡）')),
               ('L', tr('L（适合「超高性能」档，很吃显卡）'))]
MIRRORS = [('', tr('官方源')), ('tuna', tr('清华 TUNA 镜像')), ('ustc', tr('中科大 USTC 镜像'))]   # scripts/toolchain.py
DISPLAY_MODES = [('windowed', tr('窗口')), ('borderless', tr('无边框全屏')), ('fullscreen', tr('独占全屏'))]
ANISOTROPY = ['0', '2', '4', '8', '16']
# dw8xl.ini render_resolution: the wide sizes patches/DW8XL.xml supports (1080 lines; run.py).
ASPECTS = [('native', tr('16:9（1920×1080）')), ('2560x1080', tr('21:9 超宽（2560×1080）')),
           ('3840x1080', tr('32:9 超宽（3840×1080）')), ('1920x1200', tr('16:10（1920×1200，测试中）'))]
# dw8xl.ini output_res: the size the 3D scene and the HUD are drawn at and shown (the game itself keeps
# its size; docs/RESOLUTION.md). Per aspect ratio (ASPECTS key), its native size first. Older launchers
# stored 1920x1080 with the ultrawide sizes too: the runtime reads 1920x1080 as native for every aspect.
OUTPUT_RESOLUTIONS = {
    'native': [('1920x1080', tr('1920×1080（原生）')), ('2560x1440', tr('2560×1440（实验性）')),
               ('3840x2160', tr('3840×2160（实验性）'))],
    '2560x1080': [('2560x1080', tr('2560×1080（原生）')), ('3440x1440', tr('3440×1440（实验性）')),
                  ('5120x2160', tr('5120×2160（实验性）'))],
    '3840x1080': [('3840x1080', tr('3840×1080（原生）')), ('5120x1440', tr('5120×1440（实验性）'))],
    '1920x1200': [('1920x1200', tr('1920×1200（原生）'))],
}


def output_choices(aspect):
    """(output_res, label) choices for an ASPECTS key; a size set by hand gets the 16:9 list."""
    return OUTPUT_RESOLUTIONS.get(aspect, OUTPUT_RESOLUTIONS['native'])


def output_label(aspect, value):
    """The label of an output_res value: 1920x1080 is native for every aspect; a size the list has not
    got (set by hand) is shown as it is."""
    choices = output_choices(aspect)
    return choices[0][1] if value == '1920x1080' else dict(choices).get(value, value)


def output_value(aspect, label):
    """The output_res value of a label (the inverse of output_label)."""
    return {n: k for k, n in output_choices(aspect)}.get(label, label)
# dw8xl.ini camera_distance: percent of the game's battle camera distance (Camera Distance patch).
LANGUAGES = [('auto', '自动 / Auto'), ('zh', '中文'), ('en', 'English')]   # i18n.py; shown as they are
CAMERA_DISTANCES = [('100', tr('默认')), ('115', '115%'), ('130', '130%'), ('150', '150%'), ('175', '175%'),
                    ('200', '200%')]
# dw8xl.ini soldier_detail: how far away common soldiers keep their full model (Soldier Detail patch).
SOLDIER_DETAILS = [('100', tr('默认')), ('150', '150%'), ('200', '200%'), ('300', '300%'), ('400', '400%'),
                   ('500', '500%')]
# dw8xl.ini soldier_shadow: how far away soldiers cast shadows (Soldier Shadow Distance patch).
SOLDIER_SHADOWS = [('100', tr('默认')), ('150', '150%')]

# Keyboard rows: (PS4 button, action in DW8XL).
KEY_ROWS = [
    ('square', tr('□ 普通攻击')), ('triangle', tr('△ 蓄力攻击')), ('circle', tr('○ 无双乱舞 / 确认')),
    ('cross', tr('✕ 跳跃 / 返回')), ('l1', tr('L1 防御 / 视角')), ('r1', tr('R1 切换武器')), ('l2', tr('L2 呼唤战马')),
    ('r2', tr('R2 切换地图')), ('r3', tr('R3 觉醒 (Rage)')), ('l3', 'L3'), ('options', tr('OPTIONS 信息 / 跳过')),
    ('touchpad_left', tr('触摸板 暂停菜单')), ('touchpad_right', tr('触摸板(右)')),
    ('move_up', tr('移动 前')), ('move_down', tr('移动 后')), ('move_left', tr('移动 左')), ('move_right', tr('移动 右')),
    ('look_up', tr('镜头 上')), ('look_down', tr('镜头 下')), ('look_left', tr('镜头 左')), ('look_right', tr('镜头 右')),
    ('up', tr('十字键 上 (护卫指令)')), ('down', tr('十字键 下')), ('left', tr('十字键 左')), ('right', tr('十字键 右')),
]
# Controller rows: PS4 buttons the pad map can move (sticks and the analog L2/R2 stay as they are).
PAD_ROWS = [('cross', tr('✕ 跳跃 / 返回')), ('circle', tr('○ 无双 / 确认')), ('square', tr('□ 普通攻击')),
            ('triangle', tr('△ 蓄力攻击')), ('l1', tr('L1 防御')), ('r1', tr('R1 切换武器')), ('l3', 'L3'),
            ('r3', tr('R3 觉醒')), ('options', 'OPTIONS'), ('touchpad_right', tr('触摸板(右)'))]
PAD_BUTTONS = [('a', 'A'), ('b', 'B'), ('x', 'X'), ('y', 'Y'), ('leftshoulder', 'LB'),
               ('rightshoulder', 'RB'), ('leftstick', tr('按下左摇杆 LS')), ('rightstick', tr('按下右摇杆 RS')),
               ('start', 'Start / Menu'), ('back', 'Back / View'), ('touchpad', tr('触摸板')), ('None', tr('（不使用）'))]
PAD_SDL_DEFAULT = {'cross': 'a', 'circle': 'b', 'square': 'x', 'triangle': 'y', 'l1': 'leftshoulder',
                   'r1': 'rightshoulder', 'l3': 'leftstick', 'r3': 'rightstick', 'options': 'start',
                   'touchpad_right': 'back'}
PAD_PRESETS = {'xbox': {'cross': 'b', 'circle': 'a'}, 'ps': {}}
# Tk keysyms that differ from SDL key names; letters are upper-cased, other names kept.
TK_TO_SDL = {'space': 'Space', 'BackSpace': 'Backspace', 'Shift_L': 'Left Shift', 'Shift_R': 'Right Shift',
             'Control_L': 'Left Ctrl', 'Control_R': 'Right Ctrl', 'comma': 'Comma', 'period': '.',
             'slash': '/', 'semicolon': ';', 'apostrophe': "'", 'bracketleft': '[', 'bracketright': ']',
             'backslash': '\\', 'minus': '-', 'equal': 'Equals', 'grave': '`', 'Prior': 'PageUp',
             'Next': 'PageDown', 'Caps_Lock': 'CapsLock', 'KP_Enter': 'Keypad Enter',
             'KP_Add': 'Keypad +', 'KP_Subtract': 'Keypad -', 'KP_Multiply': 'Keypad *',
             'KP_Divide': 'Keypad /', 'KP_Decimal': 'Keypad .'}
RESERVED = {'Insert', 'Alt_L', 'Alt_R', 'F11', 'F12', 'Win_L', 'Win_R', 'Super_L', 'Super_R'}


def sdl_key(keysym):
    if keysym in RESERVED:
        return None
    if keysym in TK_TO_SDL:
        return TK_TO_SDL[keysym]
    if keysym.startswith('KP_') and keysym[3:].isdigit():
        return 'Keypad ' + keysym[3:]
    return keysym.upper() if len(keysym) == 1 else keysym


def atomic_write_text(path, text, encoding='utf-8'):
    """Writes text atomically via a temporary sibling file and os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f'{target.name}.tmp.{os.getpid()}')
    tmp.write_text(text, encoding=encoding)
    os.replace(tmp, target)


def enable_dpi_awareness():
    """Enables Per-Monitor High-DPI awareness on Windows so fonts and widgets stay sharp."""
    if os.name != 'nt':
        return
    try:
        import ctypes
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 (-4)
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def save_config(cfg):
    atomic_write_text(CONFIG, json.dumps(cfg, ensure_ascii=False, indent=2))


def clamp_int(value, low, high, default):
    try:
        return max(low, min(high, int(round(float(value)))))
    except (TypeError, ValueError):
        return default


def load_config():
    try:
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    config = {**DEFAULTS, **data}
    config['keys'] = {**game_profiles.DW8XL_KEYS, **data.get('keys', {})}
    if data.get('pad_layout') == 'xbox' and 'pad' not in data:          # older launcher.json
        config['pad'] = dict(PAD_PRESETS['xbox'])
    return config


def read_ini():
    values = {}
    try:
        for line in INI.read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                key, value = line.split('=', 1)
                values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def write_ini(changes):
    try:
        lines = INI.read_text(encoding='utf-8').splitlines()
    except OSError:
        lines = ['# DW8XL Port settings (also edited by the in-game menu: Insert / LT + right stick)']
    done = set()
    for i, line in enumerate(lines):
        key = line.split('=', 1)[0].strip() if '=' in line and not line.lstrip().startswith('#') else None
        if key in changes:
            lines[i] = f'{key}={changes[key]}'
            done.add(key)
    lines += [f'{k}={v}' for k, v in changes.items() if k not in done]
    atomic_write_text(INI, '\n'.join(lines) + '\n')


def ini_widget_values():
    """What the settings page shows for dw8xl.ini: {name in Launcher.v: value}."""
    ini = {**INI_DEFAULTS, **{k: v for k, v in read_ini().items() if k in INI_DEFAULTS}}
    return {
        'display': dict(DISPLAY_MODES).get(ini['display_mode'], tr('窗口')),
        'show_fps': ini['show_fps'] == '1',
        'anisotropy': ini['anisotropy'] if ini['anisotropy'] in ANISOTROPY else '16',
        'fxaa': ini['fxaa'] == '1',
        'temporal_aa': dict(TEMPORAL_AA).get(ini['temporal_aa'], tr('关')),
        'preset': dict(PRESETS).get(ini['preset'], PRESETS[0][1]),
        'dlss_preset': dict(DLSS_MODELS).get(
            ini['dlss_preset'].upper() if ini['dlss_preset'] != 'default' else 'default', DLSS_MODELS[0][1]),
        'frame_gen': ini['frame_generation'] == '1',
        'object_motion': ini['object_motion'] == '1',
        'rcas': ini['rcas'] == '1',
        'rcas_strength': int(ini['rcas_strength'] or 75),
        'depth_of_field': ini['depth_of_field'] != '0',
        'shadow_detail': dict(SHADOW_DETAILS).get(ini['shadow_detail'], SHADOW_DETAILS[0][1]),
        'dof_strength': int(ini['dof_strength'] or 100),
        'vibration': int(ini['vibration'] or 100),
        'pad_speaker': int(ini['pad_speaker'] or 0),
        'block_title_combo': ini['block_title_combo'] == '1',
        'mouse_lock': ini['mouse_lock'] == '1',
        'mouse_camera': ini['mouse_camera'] == '1',
        'mouse_aim_sensitivity': int(ini['mouse_aim_sensitivity'] or 100),
        'glyph_style': dict(GLYPH_STYLES).get(ini['glyph_style'], GLYPH_STYLES[0][1]),
        'glyph_variant': dict(GLYPH_VARIANTS).get(ini['glyph_variant'], GLYPH_VARIANTS[0][1]),
        # A size the list has not got (set by hand) is shown as it is and kept.
        'aspect': dict(ASPECTS).get(ini['render_resolution'], ini['render_resolution']),
        'output_res': output_label(ini['render_resolution'], ini['output_res']),
        'camera_distance': dict(CAMERA_DISTANCES).get(ini['camera_distance'], ini['camera_distance']),
        'soldier_detail': dict(SOLDIER_DETAILS).get(ini['soldier_detail'], tr('默认')),
        'soldier_shadow': dict(SOLDIER_SHADOWS).get(ini['soldier_shadow'], tr('默认')),
    }


def game_info(folder):
    folder = Path(folder)
    if not (folder / 'eboot.bin').is_file():
        raise ValueError(tr('该文件夹里没有 eboot.bin'))
    sfo_path = folder / 'sce_sys' / 'param.sfo'
    if not sfo_path.is_file():
        raise ValueError(tr('该文件夹里没有 sce_sys/param.sfo'))
    from prepare import sfo
    values = sfo(sfo_path.read_bytes())
    return values.get('TITLE_ID', '?'), values.get('TITLE', '?'), values.get('APP_VER', '')


def update_info(folder, game_dir):
    """(usable, text) for the update box: what the folder holds, or how to fix a wrong choice."""
    folder = Path(folder)
    if not folder.is_dir():
        return False, tr('找不到这个文件夹。')
    from prepare import sfo

    def category(path):
        sfo_path = path / 'sce_sys' / 'param.sfo'
        return sfo(sfo_path.read_bytes()).get('CATEGORY', '') if sfo_path.is_file() else ''
    if not (folder / 'eboot.bin').is_file():
        inner = [p for p in folder.iterdir() if p.is_dir() and (p / 'eboot.bin').is_file() and category(p) != 'gd']
        if inner:
            return False, tr('补丁在子文件夹「{name}」里，请选到那一层。').format(name=inner[0].name)
        return False, tr('这里没有 eboot.bin。请选补丁解包后的那一层文件夹（里面有 eboot.bin 和 sce_sys）。')
    sfo_path = folder / 'sce_sys' / 'param.sfo'
    if not sfo_path.is_file():
        return False, tr('这里没有 sce_sys/param.sfo，补丁可能没有完整解包。')
    values = sfo(sfo_path.read_bytes())
    title_id, version = values.get('TITLE_ID', '?'), values.get('APP_VER', '')
    if values.get('CATEGORY') == 'gd':
        return False, tr('这是游戏本体（{title_id} {version}），不是更新补丁。本体请填在上面的「游戏目录」。').format(
            title_id=title_id, version=version)
    if game_dir:
        game, update = Path(game_dir).resolve(), folder.resolve()
        if game == update or game in update.parents or update in game.parents:
            return False, tr('补丁目录不能和游戏目录相同或互相包含，请把补丁解包到单独的文件夹。')
        try:
            game_id = game_info(game)[0]
        except (ValueError, OSError):
            game_id = None
        if game_id and game_id != title_id:
            return False, tr('这个补丁属于 {title_id}，和游戏目录的 {game_id} 不是同一个版本的游戏。').format(
                title_id=title_id, game_id=game_id)
    return True, tr('已识别：{title_id} 更新补丁 v{version}').format(title_id=title_id, version=version.lstrip('0'))


def game_title_id(game_dir):
    """The game's TITLE_ID from its param.sfo; the tested one when there is no usable game folder."""
    if game_dir:
        title_id = game_profiles.title_id(Path(game_dir))
        if title_id:
            return title_id
    return TITLE_IDS[0]


def addcont_dirs(folder):
    """The add-on folders in a folder: the runtime lists only subfolders named with a 16-character
    label (src/runtime_content.c), which is how the PS4 installs them."""
    try:
        return sorted((p for p in Path(folder).iterdir() if p.is_dir() and len(p.name) == 16),
                      key=lambda p: p.name)
    except OSError:
        return []


def addcont_location(folder, game_dir=''):
    """The folder that holds the add-on folders, or None when there is none: the chosen folder
    itself, or the <TITLE_ID> folder under it when the player chose the addcont folder above it."""
    folder = Path(folder)
    if addcont_dirs(folder):
        return folder
    try:
        children = [p for p in folder.iterdir() if p.is_dir()]
    except OSError:
        return None
    # The game's own title id first, then the tested one, then any other title id folder.
    game_id = game_title_id(game_dir)
    title_ids = [game_id] + [t for t in TITLE_IDS if t != game_id]
    for candidate in [folder / t for t in title_ids] + sorted(children, key=lambda p: p.name):
        if candidate.is_dir() and addcont_dirs(candidate):
            return candidate
    return None


def addcont_info(folder, game_dir):
    """(the folder the runtime gets, its add-on folders) for a chosen DLC folder; (None, []) if
    neither it nor its <TITLE_ID> subfolder holds any."""
    where = addcont_location(folder, game_dir)
    return where, addcont_dirs(where) if where else []


def find_runtime_exe():
    for path in (RUNTIME / 'bin' / 'dw8xl-runtime.exe', RUNTIME / 'out' / 'dw8xl-runtime.exe'):
        if path.is_file():
            return path
    return None


def game_command():
    if FROZEN:
        return [sys.executable, '--run']
    exe = Path(sys.executable)
    if exe.name.lower() == 'pythonw.exe' and (exe.parent / 'python.exe').is_file():
        exe = exe.parent / 'python.exe'
    return [str(exe), str(RUNTIME / 'run.py')]


def steam_dlc_command(res, out_dir, language, progress_file, frozen=None, executable=None, game_dir=None, dw8e_dir=None):
    """Command converting Steam DLC in a child process. In a packaged build it runs the exe's built-in
    --steam-dlc entry (imports steam_dlc normally so ProcessPoolExecutor workers work). Progress is read
    from a JSON file because stdout of a --windowed exe is not reliable."""
    if frozen is None:
        frozen = FROZEN
    if executable is None:
        executable = sys.executable
    common = [str(res), str(out_dir), '--language', language, '--progress-file', str(progress_file)]
    if game_dir:  # the shaders of the maps come from the user's own game files
        common += ['--gamedata', str(game_dir)]
    if dw8e_dir:
        common += ['--dw8e', str(dw8e_dir)]
    if frozen:
        return [executable, '--steam-dlc'] + common
    script = str(RUNTIME / 'scripts' / 'steam_dlc.py')
    exe = Path(executable)
    if exe.name.lower() == 'pythonw.exe' and (exe.parent / 'python.exe').is_file():
        exe = exe.parent / 'python.exe'
    return [str(exe), script] + common


def dlc_progress_info(path):
    """(fraction 0..1 or None, status text) read from steam_dlc's JSON progress file (worker thread safe)."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None, tr('正在准备转换 Steam DLC…')
    done, total = data.get('done', 0), data.get('total', 0)
    if not total:
        return 0.0, tr('正在准备转换 Steam DLC…')
    return done / total, tr('正在转换 Steam DLC：{done} / {total} 个文件…').format(done=done, total=total)


def open_path(path):
    os.startfile(path) if os.name == 'nt' else subprocess.Popen(['xdg-open', str(path)])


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


def symbol_font(root):
    """A font that draws ✕ ○ □ △ at the body size (Windows: Segoe UI Symbol); '' for the default."""
    import tkinter.font as tkfont
    try:
        families = set(tkfont.families(root))
        size = tkfont.nametofont('TkDefaultFont').actual('size')
    except tk.TclError:
        return ''
    for name in ('Segoe UI Symbol', 'Segoe UI', 'Arial Unicode MS', 'DejaVu Sans'):
        if name in families:
            return (name, size)
    return ''


class FlowRow:
    """A row of controls packed side by side that moves its later controls onto further lines when
    the page is narrower than the row (large display scale, long English labels), instead of
    running past the window's right edge."""

    def __init__(self, frame):
        self.frame = frame
        self.items = []
        for child in frame.winfo_children():
            info = child.pack_info()
            padx = info.get('padx', 0)
            padx = tuple(int(str(v)) for v in padx) if isinstance(padx, (tuple, list)) else (int(str(padx)),) * 2
            self.items.append((child, padx))
            child.pack_forget()
        self.layout = None
        self.place(10 ** 6)

    @staticmethod
    def suitable(frame):
        children = frame.winfo_children()
        if len(children) < 2:
            return False
        try:
            return all(c.winfo_manager() == 'pack' and c.pack_info().get('side') == 'left' for c in children)
        except tk.TclError:
            return False

    def place(self, width):
        lines, x, line = [], 0, []
        for child, padx in self.items:
            need = child.winfo_reqwidth() + padx[0] + padx[1]
            if line and x + need > width:
                lines.append(line)
                line, x = [], 0
            line.append((child, padx))
            x += need
        if line:
            lines.append(line)
        layout = [len(line) for line in lines]
        if layout == self.layout:
            return
        self.layout = layout
        for r, line in enumerate(lines):
            for c, (child, padx) in enumerate(line):
                child.grid(row=r, column=c, sticky='w', padx=(0 if c == 0 else padx[0], padx[1]),
                           pady=(0 if r == 0 else 3, 0))

    def reflow(self):
        try:
            top = self.frame.winfo_toplevel()
            width = top.winfo_rootx() + top.winfo_width() - self.frame.winfo_rootx() - 40
        except tk.TclError:
            return
        if width > 50:
            self.place(width)


class Tooltip:
    """A hover hint: <Enter> shows a borderless Toplevel under the widget, <Leave> hides it.

    The checkboxes keep a short label; the explanation of what they do lives in the tooltip.
    """

    def __init__(self, widget, text, wraplength=420):
        self.widget = widget
        self.text = text
        self.wraplength = wraplength
        self.tip = None
        widget.bind('<Enter>', self.show, add='+')
        widget.bind('<Leave>', self.hide, add='+')
        widget.bind('<ButtonPress>', self.hide, add='+')
        widget.bind('<Destroy>', self.hide, add='+')

    def show(self, _event=None):
        if self.tip or not self.text:
            return
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        try:
            self.tip.attributes('-topmost', True)
        except tk.TclError:
            pass
        tk.Label(self.tip, text=self.text, justify='left', background='#1f2937', foreground='#f9fafb',
                 relief='flat', borderwidth=0, wraplength=self.wraplength, padx=8, pady=5).pack()
        self.tip.update_idletasks()
        tip_w = self.tip.winfo_reqwidth()
        tip_h = self.tip.winfo_reqheight()
        screen_w = self.widget.winfo_screenwidth()
        screen_h = self.widget.winfo_screenheight()
        x = max(4, min(self.widget.winfo_rootx() + 16, screen_w - tip_w - 8))
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        if y + tip_h > screen_h - 8:
            y = max(4, self.widget.winfo_rooty() - tip_h - 4)
        self.tip.geometry(f'+{x}+{y}')

    def hide(self, _event=None):
        if self.tip:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None


class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f'{TITLE} — Dynasty Warriors 8: Xtreme Legends')
        for icon in (RUNTIME / 'launcher' / 'dw8xl.ico', APP / 'dw8xl.ico'):
            if icon.is_file():
                try:
                    self.iconbitmap(default=str(icon))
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
        if os.name == 'nt':
            try:
                families = set(tkfont.families(self))
                preferred = ('Microsoft YaHei UI', 'Segoe UI') if i18n.LANG == 'zh' else ('Segoe UI', 'Microsoft YaHei UI')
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

    def open_custom_icons(self):
        CUSTOM_ICONS.mkdir(parents=True, exist_ok=True)
        open_path(CUSTOM_ICONS)

    def import_icons(self):
        """GitHub #44: copies the .dds pieces of a zip or a folder (subfolders too) into CUSTOM_ICONS."""
        import zipfile
        source = filedialog.askopenfilename(title=tr('选择图标 .zip（取消则选择文件夹）'),
                                            filetypes=[('ZIP', '*.zip'), (tr('所有文件'), '*.*')])
        if not source:
            source = filedialog.askdirectory(title=tr('选择图标文件夹'))
        if not source:
            return
        found = {}
        try:
            if source.lower().endswith('.zip'):
                with zipfile.ZipFile(source) as archive:
                    for name in archive.namelist():
                        base = name.replace('\\', '/').rsplit('/', 1)[-1]
                        if base.lower().endswith('.dds'):
                            found[base] = archive.read(name)
            else:
                for path in Path(source).rglob('*.dds'):
                    found[path.name] = path.read_bytes()
        except (OSError, zipfile.BadZipFile) as error:
            messagebox.showerror('DW8XL', str(error))
            return
        if not found:
            messagebox.showwarning('DW8XL', tr('没有找到 .dds 图标文件。'))
            return
        CUSTOM_ICONS.mkdir(parents=True, exist_ok=True)
        for old in CUSTOM_ICONS.glob('*.dds'):
            old.unlink()
        for name, data in found.items():
            (CUSTOM_ICONS / name).write_bytes(data)
        self.v['glyph_variant'].set(dict(GLYPH_VARIANTS)['custom'])
        messagebox.showinfo('DW8XL', tr('已导入 {n} 个图标文件到 {path}，样式已切换为「自定义」，下次启动游戏生效。').format(
            n=len(found), path=CUSTOM_ICONS))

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

    def page_game(self, page):
        page.columnconfigure(0, weight=1)
        box = ttk.LabelFrame(page, text=tr('游戏目录（已解包的游戏，含 eboot.bin）'), padding=6)
        box.grid(row=0, column=0, sticky='ew')
        box.columnconfigure(0, weight=1)
        ttk.Entry(box, textvariable=self.v['game_dir'], width=62).grid(row=0, column=0, sticky='ew')
        ttk.Button(box, text=tr('浏览…'), command=lambda: self.pick_dir('game_dir', self.check_game)).grid(row=0, column=1, padx=4)
        ttk.Label(box, textvariable=self.v['game_status'], foreground='#555').grid(row=1, column=0, columnspan=2, sticky='w')
        upd = ttk.LabelFrame(page, text=tr('更新补丁目录（可选）'), padding=6)
        upd.grid(row=1, column=0, sticky='ew', pady=(6, 0))
        upd.columnconfigure(0, weight=1)
        ttk.Entry(upd, textvariable=self.v['update_dir'], width=62).grid(row=0, column=0, sticky='ew')
        ttk.Button(upd, text=tr('浏览…'), command=lambda: self.pick_dir('update_dir')).grid(row=0, column=1, padx=4)
        self.update_label = ttk.Label(upd, textvariable=self.v['update_status'], foreground='#555',
                                      justify='left', wraplength=600)
        self.update_label.grid(row=1, column=0, columnspan=2, sticky='w')
        self.wrap_labels.append(self.update_label)
        ttk.Checkbutton(upd, variable=self.v['use_update'], text=tr('启动时叠加更新补丁（不勾选则只运行本体）')).grid(
            row=2, column=0, columnspan=2, sticky='w')
        dlc = ttk.LabelFrame(page, text=tr('DLC 文件夹（可选）'), padding=6)
        dlc.grid(row=2, column=0, sticky='ew', pady=(6, 0))
        dlc.columnconfigure(0, weight=1)
        dlc_entry = ttk.Entry(dlc, textvariable=self.v['addcont_dir'], width=62)
        dlc_entry.grid(row=0, column=0, sticky='ew')
        dlc_browse = ttk.Button(dlc, text=tr('浏览…'), command=lambda: self.pick_dir('addcont_dir', self.check_addcont))
        dlc_browse.grid(row=0, column=1, padx=4)
        for widget in (dlc_entry, dlc_browse):
            self.tip(widget, tr('支持解包好的 PS4 DLC 文件夹（16 位编号子目录），也支持 Steam 版游戏的 RES 目录或游戏根目录'
                                '（识别后点下方按钮转换）。加密的 PKG 不能直接用。'))
        self.dlc_label = ttk.Label(dlc, textvariable=self.v['addcont_status'], foreground='#555',
                                   justify='left', wraplength=600)
        self.dlc_label.grid(row=1, column=0, columnspan=2, sticky='w')
        self.wrap_labels.append(self.dlc_label)
        dlc_tools = ttk.Frame(dlc)
        dlc_tools.grid(row=2, column=0, columnspan=2, sticky='w', pady=(4, 0))
        self.steam_convert_btn = ttk.Button(dlc_tools, text=tr('转换 Steam DLC…'), command=self.convert_steam_dlc)
        self.steam_convert_btn.pack(side='left')
        self.tip(self.steam_convert_btn, tr('把 Steam 版的原始 DLC（RES 下的数字编号文件）转换成 PS4 版能读的文件夹，'
                                            '输出到 UserData\\steam-dlc 并自动设为当前 DLC 目录。不会改动原文件。'))
        self.steam_delete_btn = ttk.Button(dlc_tools, text=tr('删除旧转换结果'), command=self.delete_steam_dlc)
        self.steam_delete_btn.pack(side='left', padx=(6, 0))
        self.tip(self.steam_delete_btn, tr('删除 UserData\\steam-dlc 中已转换的旧 DLC 文件，方便干净重新转换（不会改动 Steam 原版游戏文件）。'))
        self.dlc_progress = ttk.Progressbar(dlc_tools, mode='determinate', length=240)
        self.dlc_progress.pack(side='left', padx=(12, 0))
        self.dlc_progress.pack_forget()
        dw8e_row = ttk.Frame(dlc)
        dw8e_row.grid(row=3, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        dw8e_row.columnconfigure(1, weight=1)
        ttk.Label(dw8e_row, text=tr('DW8E 原生 PS4 服装源（可选）：')).grid(row=0, column=0, sticky='w', padx=(0, 6))
        dw8e_entry = ttk.Entry(dw8e_row, textvariable=self.v['dw8e_dir'])
        dw8e_entry.grid(row=0, column=1, sticky='ew')
        dw8e_dir_btn = ttk.Button(dw8e_row, text=tr('浏览文件夹…'),
                                  command=lambda: self.pick_dir('dw8e_dir', self.check_dw8e))
        dw8e_dir_btn.grid(row=0, column=2, padx=(4, 0))
        dw8e_zip_btn = ttk.Button(dw8e_row, text=tr('选 .zip…'), command=self.pick_dw8e_zip)
        dw8e_zip_btn.grid(row=0, column=3, padx=(4, 0))
        dw8e_tip = tr('可选：选择 PS4 版《真三国无双7 帝国》DLC 提取文件夹或 .zip 压缩包（无需手动解压）。'
                      '转换 Steam DLC 时会自动把匹配的服装和支援兽直接替换为原生 PS4 2K PBR 模型，'
                      '不匹配或不兼容的文件会自动回退到 Steam 转换。')
        for widget in (dw8e_entry, dw8e_dir_btn, dw8e_zip_btn):
            self.tip(widget, dw8e_tip)
        self.dw8e_label = ttk.Label(dlc, textvariable=self.v['dw8e_status'], foreground='#555',
                                    justify='left', wraplength=600)
        self.dw8e_label.grid(row=4, column=0, columnspan=2, sticky='w', pady=(2, 0))
        self.wrap_labels.append(self.dw8e_label)
        # Voices from another release (GitHub #36): its LINKDATA, read in place of the game's voices.
        voice = ttk.LabelFrame(page, text=tr('语音数据（可选）'), padding=6)
        voice.grid(row=3, column=0, sticky='ew', pady=(6, 0))
        voice.columnconfigure(0, weight=1)
        voice_entry = ttk.Entry(voice, textvariable=self.v['voice_dir'], width=62)
        voice_entry.grid(row=0, column=0, sticky='ew')
        voice_browse = ttk.Button(voice, text=tr('浏览…'), command=lambda: self.pick_dir('voice_dir', self.check_voice))
        voice_browse.grid(row=0, column=1, padx=4)
        for widget in (voice_entry, voice_browse):
            self.tip(widget, tr('另一个版本（如亚洲版、日版）的游戏目录，里面要有 LINKDATA.IDX 和 LINKDATA.BIN'
                                '（LINKDATA1、LINKDATA2 和 movie 文件夹也会用上）。对话、战斗语音和过场动画'
                                '会改用其中的，你自己的游戏文件不会被改动。'))
        self.voice_label = ttk.Label(voice, textvariable=self.v['voice_status'], foreground='#555',
                                     justify='left', wraplength=600)
        self.voice_label.grid(row=1, column=0, columnspan=2, sticky='w')
        self.wrap_labels.append(self.voice_label)
        self.v['voice_dir'].trace_add('write', lambda *_: self.check_voice())
        self.check_voice()
        # The PKG unpacking is a first-time step: collapsed to one line unless it is needed.
        self.pkg_open = not self.v['game_dir'].get().strip()
        self.pkg_toggle = ttk.Button(page, command=self.toggle_pkg)
        self.pkg_toggle.grid(row=4, column=0, sticky='w', pady=(8, 3))
        self.pkg_box = pkg = ttk.Frame(page)
        pkg.grid(row=5, column=0, sticky='ew')
        pkg_buttons = ttk.Frame(pkg)
        pkg_buttons.grid(row=0, column=0, sticky='w')
        ttk.Button(pkg_buttons, text=tr('解包本体 PKG…'), command=lambda: self.unpack_pkg('game_dir')).pack(side='left')
        ttk.Button(pkg_buttons, text=tr('解包更新补丁 PKG…'), command=lambda: self.unpack_pkg('update_dir')).pack(side='left', padx=6)
        self.pkg_bar = ttk.Progressbar(pkg, length=560, mode='determinate')
        self.pkg_bar.grid(row=1, column=0, sticky='ew', pady=(4, 0))
        self.note(pkg, 2, tr('只支持从你自己的主机导出的 fake PKG（fPKG）；零售加密 PKG 需要主机密钥，不支持。'
                             '本项目不提供任何游戏文件。解包可中断，再次运行会继续。'))
        self.show_pkg(self.pkg_open)
        buttons = ttk.Frame(page)
        buttons.grid(row=6, column=0, sticky='w', pady=(8, 0))
        ttk.Button(buttons, text=tr('打开存档文件夹'), command=self.open_saves).pack(side='left')
        ttk.Button(buttons, text=tr('查看日志'), command=self.open_log).pack(side='left', padx=6)

    def page_display(self, page):
        self.row(page, 0, tr('显示模式'), ttk.Combobox(page, textvariable=self.v['display'], state='readonly', width=22,
                                               values=[n for _, n in DISPLAY_MODES]))
        self.row(page, 1, tr('垂直同步'), ttk.Checkbutton(page, variable=self.v['vsync'], text=tr('防止画面撕裂（略增输入延迟）')))
        self.row(page, 2, tr('帧率显示'), ttk.Checkbutton(page, variable=self.v['show_fps'], text=tr('在画面角落显示 FPS')))
        gamma = ttk.Frame(page)
        value = ttk.Label(gamma, width=5)
        def show(_=None):
            value.config(text=f'{self.v["gamma"].get():.2f}')
        ttk.Scale(gamma, from_=0.5, to=2.0, variable=self.v['gamma'], length=240, command=show).pack(side='left')
        value.pack(side='left', padx=6)
        ttk.Button(gamma, text=tr('重置'), width=5, command=lambda: (self.v['gamma'].set(1.0), show())).pack(side='left')
        show()
        self.row(page, 3, tr('亮度（1.00 = 原样）'), gamma)
        self.row(page, 4, tr('各向异性过滤'), ttk.Combobox(page, textvariable=self.v['anisotropy'], state='readonly',
                                                 width=6, values=ANISOTROPY))
        aa = ttk.Frame(page)
        ttk.Label(aa, text=tr('时间抗锯齿')).pack(side='left')
        temporal = ttk.Combobox(aa, textvariable=self.v['temporal_aa'], state='readonly', width=18,
                                values=[n for _, n in TEMPORAL_AA])
        temporal.pack(side='left', padx=(4, 0))
        temporal.bind('<<ComboboxSelected>>', self.temporal_aa_chosen)
        self.temporal_aa_shown = self.v['temporal_aa'].get()
        ttk.Label(aa, text=tr('超分档位')).pack(side='left', padx=(12, 0))
        preset = ttk.Combobox(aa, textvariable=self.v['preset'], state='readonly', width=14,
                              values=[n for _, n in PRESETS])
        preset.pack(side='left', padx=(4, 0))
        self.tip(preset, tr('FSR 3 / DLSS 时 3D 场景先按这个比例缩小渲染，再放大到「渲染分辨率」，界面保持清晰：'
                            '更流畅，画面略软。原生 = 不缩小，只做抗锯齿（DLSS 下即 DLAA）。游戏里也能改。'))
        fxaa = ttk.Checkbutton(aa, variable=self.v['fxaa'], text=tr('FXAA'))
        fxaa.pack(side='left', padx=12)
        self.tip(fxaa, tr('配合 FSR 3 / DLSS 可再平滑光效边缘，略微变软。'))
        self.row(page, 5, tr('抗锯齿'), aa)
        dlss = ttk.Frame(page)
        model = ttk.Combobox(dlss, textvariable=self.v['dlss_preset'], state='readonly', width=32,
                             values=[n for _, n in DLSS_MODELS])
        model.pack(side='left')
        self.dlss_model_boxes.append(model)
        self.tip(model, tr('DLSS 用哪个模型画画面。默认：NVIDIA 按超分档位自动选（原生、超级质量、质量、平衡用 K，'
                           '性能用 M，超高性能用 L）。M 和 L 画质更好，但很吃显卡：2K 下比 K 每帧多约 5 ms'
                           '（RTX 3060 笔记本），中端显卡和笔记本选「性能」档时反而可能比「质量」档更慢，'
                           '这时建议手动选 K。游戏里也能改。'))
        ttk.Label(dlss, textvariable=self.v['dlss_short'], foreground='#666').pack(side='left', padx=8)
        self.row(page, 6, tr('DLSS 模型'), dlss)
        sharpen = ttk.Frame(page)
        rcas = ttk.Checkbutton(sharpen, variable=self.v['rcas'], text=tr('RCAS 锐化'))
        rcas.pack(side='left')
        self.tip(rcas, tr('强度 0–100：数值越大，边缘越锐利，也越容易出现白边。'
                          '选 FSR 3 时不用它：FSR 3 自己锐化（游戏内「FSR sharpness」），画面只锐化一次。'))
        strength = ttk.Scale(sharpen, from_=0, to=100, variable=self.v['rcas_strength'], length=160)
        strength.pack(side='left', padx=6)
        self.rcas_widgets = (rcas, strength)
        self.row(page, 7, tr('锐化'), sharpen)
        frame_gen = ttk.Checkbutton(page, variable=self.v['frame_gen'], text=tr('FSR 3 帧生成（实验性）'))
        self.tip(frame_gen, tr('在两帧之间插入一帧，需要开启时间抗锯齿、120Hz 以上显示器，并使用全屏或无边框全屏。2K/4K 输出下会多占一些显存；显卡已经跑满时，原本的帧率会下降。'))
        self.row(page, 8, tr('帧生成'), frame_gen)
        motion = ttk.Checkbutton(page, variable=self.v['object_motion'], text=tr('人物运动矢量'))
        self.tip(motion, tr('告诉 FSR 3 / DLSS 每个人物怎么移动（减少人群中的闪烁和拖影）；画面异常时可关闭'))
        self.row(page, 9, tr('运动矢量'), motion)
        aspect = ttk.Combobox(page, textvariable=self.v['aspect'], state='readonly', width=27,
                              values=[n for _, n in ASPECTS])
        self.tip(aspect, tr('超宽画面：3D 场景铺满全宽，界面和过场影片保持 16:9 居中；16:9 屏幕上会上下留黑边。'))
        self.row(page, 10, tr('画面比例'), aspect)
        output_res = ttk.Combobox(page, textvariable=self.v['output_res'], state='readonly', width=24,
                                  values=[n for _, n in output_choices(self.aspect_key())])
        self.tip(output_res, tr('3D 场景和界面按这个尺寸绘制（界面素材仍是 1080p 的）；高于原生的尺寸是实验性的，'
                                '对显卡要求高。可选的尺寸随「画面比例」变化。'))
        self.row(page, 11, tr('渲染分辨率'), output_res)

        def aspect_changed(_event=None):
            # The other aspect ratio's sizes: the same size if it has it, else its native size.
            choices = output_choices(self.aspect_key())
            output_res['values'] = [n for _, n in choices]
            if self.v['output_res'].get() not in output_res['values']:
                self.v['output_res'].set(choices[0][1])
        aspect.bind('<<ComboboxSelected>>', aspect_changed)
        camera = ttk.Combobox(page, textvariable=self.v['camera_distance'], state='readonly',
                              width=8, values=[n for _, n in CAMERA_DISTANCES])
        self.tip(camera, tr('战斗中镜头离人物的远近。'))
        self.row(page, 12, tr('镜头距离'), camera)
        dof = ttk.Frame(page)
        dof_check = ttk.Checkbutton(dof, variable=self.v['depth_of_field'], text=tr('远景 / 近景模糊'))
        dof_check.pack(side='left')
        self.tip(dof_check, tr('战斗中远处背景（和贴近镜头的物体）的模糊。强度 0–100：100 为游戏原样，'
                               '数值越小越清晰；关闭等于 0。'))
        ttk.Scale(dof, from_=0, to=100, variable=self.v['dof_strength'], length=160).pack(side='left', padx=6)
        self.row(page, 13, tr('景深'), dof)
        shadows = ttk.Combobox(page, textvariable=self.v['shadow_detail'], state='readonly', width=22,
                               values=[n for _, n in SHADOW_DETAILS])
        self.tip(shadows, tr('大规模战斗里，远处士兵和小物件的影子占了不少 CPU 和显卡时间。「中」「低」不画这些小物体的影子，'
                             '老 CPU / 低端显卡掉帧时可以试试；近处人物的影子不受影响。游戏里也能改。'))
        self.row(page, 14, tr('阴影细节'), shadows)
        soldiers = ttk.Combobox(page, textvariable=self.v['soldier_detail'], state='readonly',
                                width=8, values=[n for _, n in SOLDIER_DETAILS])
        self.tip(soldiers, tr('小兵离镜头多远时还显示完整模型（带护甲和头盔）；更远的换成游戏自带的简化模型。'
                              '调大后人多的战斗更吃 CPU 和显卡。'))
        self.row(page, 15, tr('士兵细节距离'), soldiers)
        soldier_shadows = ttk.Combobox(page, textvariable=self.v['soldier_shadow'], state='readonly',
                                       width=8, values=[n for _, n in SOLDIER_SHADOWS])
        self.tip(soldier_shadows, tr('小兵离镜头多远时还有影子。再远就超出游戏阴影贴图的范围了，所以最多 150%。'))
        self.row(page, 16, tr('士兵影子距离'), soldier_shadows)
        self.note(page, 17, tr('以上设置都在下次启动游戏时生效；把鼠标停在选项上会显示详细说明。'))
        self.note(page, 18, tr('游戏中 Alt+Enter 切换窗口 / 无边框全屏；Insert 或手柄 LT + 按下右摇杆打开设置菜单（可退出游戏）；'
                              'Alt+F4 直接退出。'))

    def page_keys(self, page):
        self.capture = None
        grid = ttk.Frame(page)
        grid.grid(row=0, column=0, sticky='nw')
        half = (len(KEY_ROWS) + 1) // 2
        for i, (button, label) in enumerate(KEY_ROWS):
            col, r = (0, i) if i < half else (3, i - half)
            self.symbol_label(grid, label).grid(row=r, column=col, sticky='w', pady=1)
            b = ttk.Button(grid, textvariable=self.key_vars[button], width=18,
                           command=lambda btn=button: self.start_capture(btn, False))
            b.grid(row=r, column=col + 1, sticky='w', pady=1, padx=(0, 16))
            b.bind('<Control-Button-1>', lambda _e, btn=button: self.start_capture(btn, True) or 'break')
            b.bind('<Button-3>', lambda _e, btn=button: self.key_vars[btn].set(''))
        bar = ttk.Frame(page)
        bar.grid(row=1, column=0, sticky='w', pady=(8, 0))
        ttk.Button(bar, text=tr('恢复官方 PC 版键位'), command=self.reset_keys).pack(side='left')
        self.capture_label = ttk.Label(bar, foreground='#b00')
        self.capture_label.pack(side='left', padx=10)
        self.note(page, 2, tr('点击按钮后按下新按键（或鼠标键、滚轮）即替换；Ctrl+点击：追加一个备用键（如 L|Return）；右键：清空。'
                              '默认值参考 KOEI TECMO 官方 PC 版（DW8XL Complete Edition）说明书的键盘设置。'
                              'Insert、Alt、F11、F12 为保留键。'))
        self.bind_all('<KeyPress>', self.on_key, add='+')
        # While a key is captured every click goes to the label (grab), so a mouse button or the
        # wheel can be the new key too; the runtime reads these names (runtime_pad.c mouse_names).
        self.capture_label.bind('<ButtonPress>', self.on_mouse)
        self.capture_label.bind('<MouseWheel>', self.on_wheel)

    def page_pad(self, page):
        ttk.Label(page, text=tr('预设：')).grid(row=0, column=0, sticky='w')
        presets = ttk.Frame(page)
        presets.grid(row=0, column=1, columnspan=3, sticky='w')
        ttk.Button(presets, text=tr('Xbox 习惯（A 确认 / B 返回）'), command=lambda: self.pad_preset('xbox')).pack(side='left')
        ttk.Button(presets, text=tr('PS4 港版原样（B=○ 确认 / A=✕ 返回）'), command=lambda: self.pad_preset('ps')).pack(side='left', padx=6)
        names = [n for _, n in PAD_BUTTONS]
        for i, (button, label) in enumerate(PAD_ROWS):
            self.symbol_label(page, label).grid(row=1 + i, column=0, sticky='w', pady=2, padx=(0, 12))
            ttk.Combobox(page, textvariable=self.pad_vars[button], values=names, state='readonly', width=22).grid(
                row=1 + i, column=1, sticky='w', pady=2)
        glyphs = ttk.Frame(page)
        top = ttk.Frame(glyphs)
        top.pack(side='top', anchor='w')
        ttk.Combobox(top, textvariable=self.v['glyph_style'], state='readonly',
                     width=36, values=[n for _, n in GLYPH_STYLES]).pack(side='left')
        # GitHub #44: the Xbox icon style and the custom icons on their own line (a wide row hid them).
        line = ttk.Frame(glyphs)
        line.pack(side='top', anchor='w', pady=(4, 0))
        ttk.Label(line, text=tr('Xbox 图标样式')).pack(side='left', padx=(0, 4))
        ttk.Combobox(line, textvariable=self.v['glyph_variant'], state='readonly',
                     width=16, values=[n for _, n in GLYPH_VARIANTS]).pack(side='left')
        importer = ttk.Button(line, text=tr('导入…'), command=self.import_icons)
        importer.pack(side='left', padx=(6, 0))
        self.tip(importer, tr('选择一个 .zip 或文件夹，里面是 icon_A.dds 这类图标文件（文件名和格式与 '
                              'launcher\\button_icons\\xbox 里的相同）。导入后样式切换为「自定义」，'
                              '缺少的图标仍用重绘版。'))
        folder = ttk.Button(line, text=tr('打开文件夹'), command=self.open_custom_icons)
        folder.pack(side='left', padx=(6, 0))
        self.tip(folder, tr('自定义图标的文件夹：也可以手动把 .dds 文件放进去，再把样式选为「自定义」。'))
        self.row(page, 11, tr('按键图标'), glyphs)
        self.row(page, 12, tr('震动强度'), ttk.Scale(page, from_=0, to=100, variable=self.v['vibration'], length=220))
        speaker = ttk.Frame(page)
        ttk.Scale(speaker, from_=0, to=100, variable=self.v['pad_speaker'], length=220).pack(side='left')
        ttk.Label(speaker, textvariable=self.v['pad_speaker_text']).pack(side='left', padx=6)

        def speaker_text(*_):
            percent = int(self.v['pad_speaker'].get())
            self.v['pad_speaker_text'].set(f'{percent}%' if percent else tr('关（静音）'))
        self.v['pad_speaker'].trace_add('write', speaker_text)
        speaker_text()
        self.row(page, 13, tr('手柄喇叭'), speaker)
        self.tip(speaker, tr('把游戏送往手柄喇叭的声音（人声、兵器碰撞）放到用 USB 连接的 PS4 / PS5 手柄上，'
                             '数值是音量；0 = 关闭（不输出到电脑音箱，避免语音重复叠加）。蓝牙连接的手柄不支持，'
                             '也不会回退到电脑音箱。'))
        self.row(page, 14, tr('鼠标'), ttk.Checkbutton(page, variable=self.v['mouse_lock'], text=tr('把鼠标锁在游戏窗口内')))
        camera = ttk.Checkbutton(page, variable=self.v['mouse_camera'], text=tr('移动鼠标转动视角'))
        self.row(page, 15, '', camera)
        self.tip(camera, tr('鼠标移动当作右摇杆（转动镜头），同时把鼠标锁在窗口内；暂停键或切到别的窗口会放开鼠标。'
                            '游戏的镜头有最高转速，甩得太快会被限住。'))
        speed = ttk.Frame(page)
        ttk.Scale(speed, from_=10, to=200, variable=self.v['mouse_aim_sensitivity'], length=220).pack(side='left')
        speed_text = ttk.Label(speed)
        speed_text.pack(side='left', padx=6)

        def show_speed(*_):
            speed_text.configure(text=f"{int(self.v['mouse_aim_sensitivity'].get())}%")
        self.v['mouse_aim_sensitivity'].trace_add('write', show_speed)
        show_speed()
        self.row(page, 16, tr('鼠标视角速度'), speed)
        title = ttk.Checkbutton(page, variable=self.v['block_title_combo'], text=tr('防止误回标题画面'))
        self.row(page, 17, 'Start + Back', title)
        self.tip(title, tr('游戏里同时按 Start 和 Back 会直接回到标题画面。打开后只有先按下的那个键有效。'))
        self.note(page, 18, tr('摇杆、十字键以及模拟扳机 LT/RT（= L2 呼唤战马 / R2 地图）保持原位。'))

    def page_build(self, page):
        ttk.Label(page, textvariable=self.v['status'], justify='left').grid(row=0, column=0, columnspan=3, sticky='w')
        buttons = ttk.Frame(page)
        buttons.grid(row=1, column=0, columnspan=3, sticky='w', pady=6)
        self.build_button = ttk.Button(buttons, text=tr('编译并安装运行时'), command=self.build_runtime)
        self.build_button.pack(side='left')
        ttk.Button(buttons, text=tr('删除工具链（释放空间）'), command=self.remove_toolchain).pack(side='left', padx=6)
        clear_cache_btn = ttk.Button(buttons, text=tr('清理编译缓存'), command=self.clear_build_cache)
        clear_cache_btn.pack(side='left', padx=(0, 6))
        self.tip(clear_cache_btn, tr('只删除 UserData\\build 中的旧编译产物与源码缓存，保留已下载的工具链；怀疑编译异常或需要完全重编时使用。'))
        ttk.Label(buttons, text=tr('下载源')).pack(side='left', padx=(12, 4))
        ttk.Combobox(buttons, textvariable=self.v['mirror'], state='readonly', width=21,
                     values=[n for _, n in MIRRORS]).pack(side='left')
        self.build_bar = ttk.Progressbar(page, length=600, mode='indeterminate')
        self.build_bar.grid(row=2, column=0, columnspan=3, sticky='ew')
        self.build_log = scrolledtext.ScrolledText(
            page, width=86, height=14, font=('Consolas', 9), state='disabled',
            background=self.palette['log_bg'], foreground=self.palette['log_fg'],
            insertbackground=self.palette['log_fg'], relief='flat', borderwidth=1, padx=6, pady=4)
        self.build_log.grid(row=3, column=0, columnspan=3, sticky='ew', pady=(6, 0))
        dlss = ttk.LabelFrame(page, text=tr('DLSS（NVIDIA RTX 显卡）'), padding=8)
        dlss.grid(row=5, column=0, columnspan=3, sticky='ew', pady=(14, 0))
        ttk.Label(dlss, textvariable=self.v['dlss_status']).grid(row=0, column=0, columnspan=2, sticky='w')
        buttons = ttk.Frame(dlss)
        buttons.grid(row=1, column=0, columnspan=2, sticky='w', pady=6)
        self.dlss_button = ttk.Button(buttons, text=tr('下载并安装 DLSS'), command=self.setup_dlss)
        self.dlss_button.pack(side='left')
        remove = ttk.Button(buttons, text=tr('删除 DLSS 编译工具（释放约 1.7 GB）'), command=self.remove_dlss_downloads)
        remove.pack(side='left', padx=6)
        self.tip(remove, tr('安装 DLSS 时下载的 NVIDIA SDK 和微软编译器只在安装时用到。'
                            '删除后 DLSS 照常能用，只是以后重新安装 DLSS 时要再下载。'))
        ttk.Label(buttons, text=tr('GitHub 下载源')).pack(side='left', padx=(12, 4))
        ttk.Combobox(buttons, textvariable=self.v['dlss_mirror'], state='readonly', width=18,
                     values=[n for _, n in dlss_setup.MIRROR_NAMES]).pack(side='left')
        choice = ttk.Frame(dlss)
        choice.grid(row=2, column=0, columnspan=2, sticky='w')
        ttk.Label(choice, text=tr('DLSS 模型')).pack(side='left', padx=(0, 8))
        model = ttk.Combobox(choice, textvariable=self.v['dlss_preset'], state='readonly', width=32,
                             values=[n for _, n in DLSS_MODELS])
        model.pack(side='left')
        self.tip(model, tr('DLSS 用哪个模型画画面。默认：NVIDIA 按超分档位自动选（原生、超级质量、质量、平衡用 K，'
                           '性能用 M，超高性能用 L）。M 和 L 画质更好，但很吃显卡：2K 下比 K 每帧多约 5 ms'
                           '（RTX 3060 笔记本），中端显卡和笔记本选「性能」档时反而可能比「质量」档更慢，'
                           '这时建议手动选 K。游戏里也能改。'))
        self.dlss_model_boxes.append(model)
        explain = ttk.Label(dlss, foreground='#666', justify='left', wraplength=600, text=tr(
            'NVIDIA 的许可不允许下载包附带 DLSS，所以要在你的电脑上安装：「下载并安装 DLSS」从 NVIDIA 的 GitHub '
            '下载 DLSS SDK（约 63 MB，逐个校验，用加速镜像也安全），从微软下载编译器（不安装到系统），'
            '编译后装进 Runtime\\bin。装好后在「时间抗锯齿」里选 DLSS，模型在这里或「显示与画质」页选。'
            '以后重新编译运行时会自动带上 DLSS。'))
        explain.grid(row=3, column=0, columnspan=2, sticky='w', pady=(6, 0))
        self.wrap_labels.append(explain)
        self.note(page, 4, tr('首次编译会自动下载便携版 MSYS2 编译工具链（约 1.5 GB，放在 UserData\\toolchain，'
                              '不会安装到系统），然后用随附的源代码编译 dw8xl-runtime.exe 并安装到 Runtime\\bin。'
                              '后续更新只编译有改动的文件（增量编译），会快很多。'
                              '在中国大陆下载很慢时，可把「下载源」改为清华或中科大镜像。'))

    def page_mods(self, page):
        self.mod_order = []
        self.mod_disabled = set()
        self.mod_winners = {}
        self.all_conflicts = []
        self.mod_dep_issues = {'missing_requires': [], 'cycles': []}
        self.mod_conflicts = {}
        self.mod_preview_img = None
        top = ttk.Frame(page)
        top.grid(row=0, column=0, sticky='ew', pady=(0, 6))
        ttk.Checkbutton(top, variable=self.v['mods_enabled'], text=tr('启用模组'),
                        command=self.save).pack(side='left')
        ttk.Label(top, text=tr('无需手动排序：无冲突自动生效；仅在多个模组改同一资源时点「解决冲突…」选择生效项。'),
                  style='Muted.TLabel').pack(side='left', padx=(12, 0))

        bar = ttk.Frame(page)
        bar.grid(row=1, column=0, sticky='ew', pady=(0, 6))
        ttk.Button(bar, text=tr('导入模组…'), command=self.import_mod_ui).pack(side='left')
        ttk.Button(bar, text=tr('启用 / 禁用'), command=self.toggle_selected_mod).pack(side='left', padx=(6, 0))
        self.mod_settings_btn = ttk.Button(bar, text=tr('模组设置…'), command=self.open_mod_settings_dialog, state='disabled')
        self.mod_settings_btn.pack(side='left', padx=(6, 0))
        self.mod_resolve_btn = ttk.Button(bar, text=tr('解决冲突…'), command=self.resolve_conflicts_dialog, state='disabled')
        self.mod_resolve_btn.pack(side='left', padx=(6, 0))
        ttk.Button(bar, text=tr('刷新'), command=self.refresh_mods).pack(side='left', padx=(10, 0))
        ttk.Button(bar, text=tr('打开模组目录'), command=self.open_mods_dir).pack(side='left', padx=(6, 0))
        ttk.Button(bar, text=tr('删除'), command=self.delete_selected_mod).pack(side='right')

        list_frame = ttk.Frame(page)
        list_frame.grid(row=2, column=0, sticky='nsew')
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        cols = ('on', 'name', 'version', 'content', 'conflicts')
        self.mod_tree = ttk.Treeview(list_frame, columns=cols, show='headings', height=10, selectmode='browse')
        for col, label, width, anchor in (
            ('on', tr('启用'), 52, 'center'),
            ('name', tr('名称'), 240, 'w'),
            ('version', tr('版本'), 80, 'center'),
            ('content', tr('内容'), 210, 'w'),
            ('conflicts', tr('冲突'), 70, 'center'),
        ):
            self.mod_tree.heading(col, text=label)
            self.mod_tree.column(col, width=width, anchor=anchor, stretch=(col in ('name', 'content')))
        scroll = ttk.Scrollbar(list_frame, orient='vertical', command=self.mod_tree.yview)
        self.mod_tree.configure(yscrollcommand=scroll.set)
        self.mod_tree.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        self.mod_tree.bind('<<TreeviewSelect>>', self._on_mod_select)
        self.mod_tree.bind('<Double-1>', lambda _e: self.toggle_selected_mod())

        detail = ttk.LabelFrame(page, text=tr('模组详情'), padding=8)
        detail.grid(row=3, column=0, sticky='ew', pady=(8, 0))
        detail.columnconfigure(1, weight=1)
        self.mod_preview_lbl = ttk.Label(detail, width=18, anchor='center')
        self.mod_preview_lbl.grid(row=0, column=0, rowspan=3, padx=(0, 10), sticky='nw')
        self.mod_detail_title = ttk.Label(detail, text=tr('未选择模组'), font=('TkDefaultFont', 10, 'bold'))
        self.mod_detail_title.grid(row=0, column=1, sticky='w')
        self.mod_detail_meta = ttk.Label(detail, text='', style='Muted.TLabel')
        self.mod_detail_meta.grid(row=1, column=1, sticky='w', pady=(2, 4))
        self.mod_detail_desc = ttk.Label(detail, text='', justify='left', wraplength=540)
        self.mod_detail_desc.grid(row=2, column=1, sticky='nw')
        self.wrap_labels.append(self.mod_detail_desc)
        self.mod_status_lbl = ttk.Label(page, text='', style='Muted.TLabel', justify='left', wraplength=680)
        self.mod_status_lbl.grid(row=4, column=0, sticky='w', pady=(6, 0))
        self.wrap_labels.append(self.mod_status_lbl)

        self.mod_tree.tag_configure('even', background=self.palette['surface'])
        self.mod_tree.tag_configure('odd', background=self.palette['stripe'])
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)

    def _read_mod_settings(self):
        try:
            return mods_lib.read_config(MODS_CONFIG)
        except (OSError, ValueError):
            return [], [], {}

    def _persist_mods(self):
        mods_lib.save_config(MODS_CONFIG, self.mod_order, sorted(self.mod_disabled), self.mod_winners)

    def _selected_mod_name(self):
        sel = self.mod_tree.selection()
        return sel[0] if sel else None

    def refresh_mods(self, keep_selection=None):
        if keep_selection is None:
            keep_selection = self._selected_mod_name()
        game = self.v['game_dir'].get().strip() or None
        mods_lib.seed_bundled_mods(RUNTIME / 'mods', MODS_DIR, MODS_CONFIG, game)
        available = mods_lib.discover(MODS_DIR, game)
        order, disabled, winners = self._read_mod_settings()
        self.mod_winners = dict(winners)
        chosen = list(dict.fromkeys(n for n in [*order, *available] if n in available))
        self.mod_disabled = {n for n in disabled if n in available}
        enabled_raw = [n for n in chosen if n not in self.mod_disabled]
        enabled_names = mods_lib.resolve_order(MODS_DIR, enabled_raw, game)
        self.mod_order = enabled_names + [n for n in chosen if n in self.mod_disabled]
        self.mod_dep_issues = mods_lib.dependency_issues(MODS_DIR, enabled_names, game)
        conflict_list = mods_lib.conflicts(MODS_DIR, enabled_names, game)
        self.all_conflicts = conflict_list
        self.mod_conflicts = {}
        for path, owners in conflict_list:
            winner = mods_lib.resolved_winner(path, owners, self.mod_winners)
            for owner in owners:
                self.mod_conflicts.setdefault(owner, []).append((path, winner))
        self.mod_resolve_btn.config(state='normal' if conflict_list else 'disabled')
        self.mod_tree.delete(*self.mod_tree.get_children())
        self._mods_loaded = True
        for row_idx, name in enumerate(self.mod_order):
            folder = MODS_DIR / name
            info = mods_lib.mod_info(folder, game)
            summary = mods_lib.mod_summary(folder, game)
            parts = []
            if summary['linkdata']:
                parts.append(tr('槽位 {n}').format(n=summary['linkdata']))
            if summary['textures']:
                parts.append(tr('贴图 {n}').format(n=summary['textures']))
            if summary['patches']:
                parts.append(tr('补丁 {n}').format(n=summary['patches']))
            if summary['files']:
                parts.append(tr('文件 {n}').format(n=summary['files']))
            if summary.get('settings'):
                parts.append(tr('参数 {n}').format(n=summary['settings']))
            c_count = len(self.mod_conflicts.get(name, ()))
            self.mod_tree.insert('', 'end', iid=name, tags=('odd' if row_idx % 2 else 'even',), values=(
                ' ' if name in self.mod_disabled else '✓',
                info['name'],
                info['version'],
                ' · '.join(parts) or '-',
                f'⚠ {c_count}' if c_count else '',
            ))
        if keep_selection and keep_selection in self.mod_order:
            self.mod_tree.selection_set(keep_selection)
        elif self.mod_order:
            self.mod_tree.selection_set(self.mod_order[0])
        self._on_mod_select()
        status = tr('共 {total} 个模组（已启用 {enabled} 个，{conflicts} 处冲突）· 目录：{path}').format(
            total=len(self.mod_order), enabled=len(enabled_names), conflicts=len(conflict_list), path=MODS_DIR)
        missing = self.mod_dep_issues.get('missing_requires', [])
        if missing:
            pairs = ', '.join(f'{m}→{d}' for m, d in missing[:4])
            status += '\n' + tr('缺少前置模组：{pairs}').format(pairs=pairs)
        self.mod_status_lbl.config(text=status)

    def _on_mod_select(self, _event=None):
        name = self._selected_mod_name()
        self.mod_preview_img = None
        self.mod_preview_lbl.config(image='', text='')
        if not name:
            self.mod_detail_title.config(text=tr('未选择模组'))
            self.mod_detail_meta.config(text='')
            self.mod_detail_desc.config(text='')
            self.mod_settings_btn.config(state='disabled')
            return
        game = self.v['game_dir'].get().strip() or None
        folder = MODS_DIR / name
        info = mods_lib.mod_info(folder, game)
        schema = mods_lib.mod_settings_schema(folder, game)
        self.mod_settings_btn.config(state='normal' if schema else 'disabled')
        self.mod_detail_title.config(text=info['name'])
        meta = [tr('文件夹：{name}').format(name=name)]
        if info['author']:
            meta.append(tr('作者：{author}').format(author=info['author']))
        if info['version']:
            meta.append(tr('版本：{version}').format(version=info['version']))
        self.mod_detail_meta.config(text='   |   '.join(meta))
        desc = info['description']
        if schema:
            saved = mods_lib.read_mod_settings(MODS_CONFIG).get(name, {})
            current = mods_lib.effective_mod_settings(folder, saved, game)
            label_key = 'label_en' if i18n.LANG == 'en' else 'label'
            summary_items = []
            for spec in schema:
                val = current[spec['key']]
                val_text = ('✓' if val else '✗') if spec['type'] == 'bool' else str(val)
                summary_items.append(f'{spec[label_key]}={val_text}')
            desc = (desc + '\n\n' if desc else '') + tr('当前参数：') + ' · '.join(summary_items)
        conflicts = self.mod_conflicts.get(name, ())
        if conflicts:
            lines = [tr('冲突资源（当前生效）：')]
            for path, winner in conflicts[:6]:
                lines.append(f'  • {path} → {winner}')
            if len(conflicts) > 6:
                lines.append(tr('  … 还有 {n} 处').format(n=len(conflicts) - 6))
            desc = (desc + '\n\n' if desc else '') + '\n'.join(lines)
        self.mod_detail_desc.config(text=desc)
        if info['image']:
            try:
                from PIL import Image, ImageTk
                with Image.open(info['image']) as img:
                    img.thumbnail((140, 100))
                    self.mod_preview_img = ImageTk.PhotoImage(img.convert('RGBA'))
                self.mod_preview_lbl.config(image=self.mod_preview_img)
            except Exception:
                self.mod_preview_lbl.config(text=tr('（预览失败）'))

    def import_mod_ui(self):
        source = filedialog.askopenfilename(title=tr('选择模组 .zip（取消则选择文件夹）'),
                                            filetypes=[('ZIP', '*.zip'), (tr('所有文件'), '*.*')])
        if not source:
            source = filedialog.askdirectory(title=tr('选择模组文件夹'))
        if not source:
            return
        try:
            name = mods_lib.install_mod(source, MODS_DIR, self.v['game_dir'].get().strip() or None)
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror(TITLE, str(error))
            return
        self.refresh_mods(keep_selection=name)
        self._persist_mods()
        self.v['task'].set(tr('已导入模组：{name}').format(name=name))

    def toggle_selected_mod(self):
        name = self._selected_mod_name()
        if not name:
            return
        if name in self.mod_disabled:
            self.mod_disabled.remove(name)
        else:
            self.mod_disabled.add(name)
        self._persist_mods()
        self.refresh_mods(keep_selection=name)

    def open_mod_settings_dialog(self):
        name = self._selected_mod_name()
        if not name:
            return
        game = self.v['game_dir'].get().strip() or None
        folder = MODS_DIR / name
        schema = mods_lib.mod_settings_schema(folder, game)
        if not schema:
            return
        info = mods_lib.mod_info(folder, game)
        saved = mods_lib.read_mod_settings(MODS_CONFIG).get(name, {})
        current = mods_lib.effective_mod_settings(folder, saved, game)
        label_key = 'label_en' if i18n.LANG == 'en' else 'label'
        desc_key = 'description_en' if i18n.LANG == 'en' else 'description'

        win = tk.Toplevel(self)
        win.title(tr('模组设置 — {name}').format(name=info['name']))
        win.configure(background=self.palette['bg'])
        win.transient(self)
        win.grab_set()
        frame = ttk.Frame(win, padding=14)
        frame.grid(sticky='nsew')
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        ttk.Label(frame, text=tr('以下参数将在下次启动游戏且该模组启用时生效：'),
                  style='Muted.TLabel').grid(row=0, column=0, columnspan=3, sticky='w', pady=(0, 10))
        vars_by_key = {}
        for idx, spec in enumerate(schema, start=1):
            key = spec['key']
            kind = spec['type']
            lbl = ttk.Label(frame, text=spec[label_key])
            lbl.grid(row=idx, column=0, sticky='w', padx=(0, 14), pady=4)
            tip_text = spec.get(desc_key) or ''
            if tip_text:
                self.tip(lbl, tip_text)
            if kind == 'bool':
                var = tk.BooleanVar(value=bool(current[key]))
                cb = ttk.Checkbutton(frame, variable=var)
                cb.grid(row=idx, column=1, columnspan=2, sticky='w', pady=4)
                if tip_text:
                    self.tip(cb, tip_text)
                vars_by_key[key] = (spec, var)
            elif kind == 'choice':
                var = tk.StringVar(value=str(current[key]))
                box = ttk.Combobox(frame, textvariable=var, values=spec['choices'], state='readonly', width=20)
                box.grid(row=idx, column=1, columnspan=2, sticky='w', pady=4)
                if tip_text:
                    self.tip(box, tip_text)
                vars_by_key[key] = (spec, var)
            else:
                var = (tk.IntVar if kind == 'int' else tk.DoubleVar)(value=current[key])
                lo, hi, step = spec.get('min'), spec.get('max'), spec.get('step', 1)
                if lo is not None and hi is not None:
                    def make_scale_cb(s, v):
                        def _on_scale(raw):
                            num = float(raw)
                            if s['type'] == 'int':
                                st = s.get('step') or 1
                                base = s.get('min') or 0
                                v.set(max(s['min'], min(s['max'], base + int(round((num - base) / st)) * st)))
                            else:
                                v.set(round(num, 3))
                        return _on_scale
                    sc = ttk.Scale(frame, from_=lo, to=hi, length=210, variable=var, command=make_scale_cb(spec, var))
                    sc.grid(row=idx, column=1, sticky='ew', pady=4, padx=(0, 8))
                    if tip_text:
                        self.tip(sc, tip_text)
                spin = ttk.Spinbox(frame, from_=lo if lo is not None else -100000,
                                   to=hi if hi is not None else 100000,
                                   increment=step, width=8, textvariable=var)
                spin.grid(row=idx, column=2, sticky='w', pady=4)
                if tip_text:
                    self.tip(spin, tip_text)
                vars_by_key[key] = (spec, var)
        frame.columnconfigure(1, weight=1)

        btns = ttk.Frame(frame)
        btns.grid(row=len(schema) + 1, column=0, columnspan=3, sticky='ew', pady=(14, 0))

        def reset_defaults():
            for spec, var in vars_by_key.values():
                var.set(spec['default'])

        def save_values():
            raw_vals = {}
            for key, (spec, var) in vars_by_key.items():
                try:
                    raw_vals[key] = var.get()
                except tk.TclError:
                    raw_vals[key] = spec['default']
            validated = mods_lib.effective_mod_settings(folder, raw_vals, game)
            mods_lib.save_mod_settings(MODS_CONFIG, name, validated)
            self._on_mod_select()
            self.v['task'].set(tr('已保存模组设置：{name}').format(name=info['name']))
            win.destroy()

        ttk.Button(btns, text=tr('恢复默认'), command=reset_defaults).pack(side='left')
        ttk.Button(btns, text=tr('取消'), command=win.destroy).pack(side='right')
        ttk.Button(btns, text=tr('保存'), style='Accent.TButton', command=save_values).pack(side='right', padx=(0, 6))

    def resolve_conflicts_dialog(self):
        if not self.all_conflicts:
            return
        win = tk.Toplevel(self)
        win.title(tr('解决模组冲突'))
        win.transient(self)
        win.grab_set()
        frame = ttk.Frame(win, padding=12)
        frame.grid(sticky='nsew')
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        ttk.Label(frame, text=tr('只需为发生冲突的资源选择哪个模组生效，不用调整整个列表顺序：'),
                  foreground='#555').grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
        choices = {}
        for i, (path, owners) in enumerate(self.all_conflicts, start=1):
            ttk.Label(frame, text=path).grid(row=i, column=0, sticky='w', padx=(0, 12), pady=2)
            cur = mods_lib.resolved_winner(path, owners, self.mod_winners)
            var = tk.StringVar(value=cur)
            box = ttk.Combobox(frame, textvariable=var, values=owners, state='readonly', width=28)
            box.grid(row=i, column=1, sticky='ew', pady=2)
            choices[path] = var
        btns = ttk.Frame(frame)
        btns.grid(row=len(self.all_conflicts) + 1, column=0, columnspan=2, sticky='e', pady=(10, 0))

        def apply_choices():
            for path, var in choices.items():
                self.mod_winners[path.replace('\\', '/').casefold()] = var.get()
            self._persist_mods()
            self.refresh_mods()
            win.destroy()

        ttk.Button(btns, text=tr('取消'), command=win.destroy).pack(side='right')
        ttk.Button(btns, text=tr('保存'), command=apply_choices).pack(side='right', padx=(0, 6))
        frame.columnconfigure(1, weight=1)

    def delete_selected_mod(self):
        name = self._selected_mod_name()
        if not name:
            return
        if not messagebox.askokcancel(TITLE, tr('删除模组「{name}」及其目录？此操作无法撤销。').format(name=name)):
            return
        target = MODS_DIR / name
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=False)
        archive = MODS_DIR / f'{name}.zip'
        if archive.is_file():
            archive.unlink()
        self.mod_order = [n for n in self.mod_order if n != name]
        self.mod_disabled.discard(name)
        self._persist_mods()
        mods_lib.save_mod_settings(MODS_CONFIG, name, {})
        self.refresh_mods()

    def open_mods_dir(self):
        MODS_DIR.mkdir(parents=True, exist_ok=True)
        open_path(MODS_DIR)

    def page_advanced(self, page):
        perf = ttk.Checkbutton(page, variable=self.v['perf_stats'], text=tr('每 10 秒写入日志'))
        self.tip(perf, tr('每 10 秒把帧率、帧时间和 GPU 耗时写入日志'))
        self.row(page, 0, tr('性能统计'), perf)
        diag = ttk.Checkbutton(page, variable=self.v['diagnostics'], text=tr('F11 抓帧（很慢）'))
        self.tip(diag, tr(r'F11 抓帧到 UserData\user\captures，并转储渲染目标（很慢）'))
        self.row(page, 1, tr('诊断模式'), diag)
        shared = ttk.Checkbutton(page, variable=self.v['shared_memory'], text=tr('CPU 与 GPU 共用（实验性）'))
        self.tip(shared, tr('CPU 与 GPU 共用特效粒子内存（实验性；解决火计等特效掉帧，画面异常时可关闭）'))
        self.row(page, 2, tr('共享内存'), shared)
        crash = ttk.Checkbutton(page, variable=self.v['gpu_checkpoints'], text=tr('记录显卡崩溃位置'))
        self.tip(crash, tr('显卡驱动出错（device lost）时，在日志里写明显卡当时在画什么；会降低一点帧率，只在排查崩溃时打开'))
        self.row(page, 3, tr('显卡崩溃定位'), crash)
        package = ttk.Button(page, text=tr('导出诊断包…'), command=self.export_diagnostics)
        self.tip(package, tr('反馈问题时用：把日志、设置和电脑配置打包成一个 zip，拖进 GitHub 的评论框即可。'
                             '用户名和文件夹路径会隐去，不含游戏文件和存档。'))
        self.row(page, 4, tr('反馈问题'), package)
        links = ttk.Frame(page)
        links.grid(row=5, column=0, columnspan=2, sticky='w', pady=(10, 0))
        ttk.Button(links, text=tr('打开数据文件夹'), command=lambda: open_path(DATA)).pack(side='left')
        ttk.Button(links, text=tr('清除着色器缓存'), command=self.clear_shader_cache).pack(side='left', padx=6)
        ttk.Button(links, text=tr('导入 shadPS4 存档…'), command=self.import_shadps4_saves).pack(side='left')
        files = ttk.Frame(page)
        files.grid(row=6, column=0, columnspan=2, sticky='w', pady=(6, 0))
        for name in ('LICENSE', 'NOTICE.md', 'THIRD_PARTY_NOTICES.md'):
            path = next((p for p in (APP / name, RUNTIME / name) if p.is_file()), None)
            if path:
                ttk.Button(files, text=name, command=lambda p=path: open_path(p)).pack(side='left', padx=2)
        self.note(page, 7, tr('{title}：非官方的 PS4 版《真三国无双7 猛将传》PC 运行时，GNU GPL v2。'
                              '不包含任何游戏文件。基于 SanctuaryPort 与 shadPS4（见 NOTICE.md）。').format(title=TITLE))

    # ---------------------------------------------------------------- helpers
    def show_pkg(self, open_):
        """Show or fold the PKG box; the toggle button is its one-line header."""
        self.pkg_open = open_
        self.pkg_toggle.config(text=f'{"▾" if open_ else "▸"} {tr("从自己的 PKG 解包（首次使用）")}')
        if open_:
            self.pkg_box.grid()
        else:
            self.pkg_box.grid_remove()

    def toggle_pkg(self):
        self.show_pkg(not self.pkg_open)

    def pick_dir(self, key, after=None):
        folder = filedialog.askdirectory(initialdir=self.v[key].get() or str(DATA))
        if folder:
            self.v[key].set(str(Path(folder)))
            if after:
                after()

    def check_game(self):
        folder = self.v['game_dir'].get().strip()
        if not folder:
            self.v['game_status'].set(tr('请选择游戏目录，或在下方用自己的 PKG 准备游戏。'))
            return False
        try:
            title_id, title, version = game_info(folder)
        except (ValueError, OSError) as error:
            self.v['game_status'].set(tr('无效：{error}').format(error=error))
            return False
        note = '' if title_id in TITLE_IDS else tr('  （未测试的版本，可能无法运行）')
        self.v['game_status'].set(f'{title}  [{title_id} {version}]{note}')
        self.refresh_update_banner()
        return True

    def check_update(self):
        """The update box's status line; returns the problem that stops a start with the update."""
        folder = self.v['update_dir'].get().strip()
        use = self.v['use_update'].get()
        if not folder:
            usable, text = False, (tr('未设置，只运行游戏本体。有更新补丁时，点「浏览…」选择补丁解包后的文件夹'
                                      '（里面有 eboot.bin 和 sce_sys），或用下面的「解包更新补丁 PKG…」。'))
        else:
            try:
                usable, text = update_info(folder, self.v['game_dir'].get().strip())
            except (ValueError, OSError) as error:
                usable, text = False, tr('无法读取：{error}').format(error=error)
            if usable:
                text += tr('，开始游戏时会叠加在本体上使用。') if use else tr('。勾选下面的选项后才会使用，现在只运行本体。')
        self.v['update_status'].set(text)
        self.update_label.config(foreground='#555' if usable or not folder else ('#b00000' if use else '#a06000'))
        if use and not usable:
            return text if folder else tr('勾选了「叠加更新补丁」，但还没有选择补丁目录。')
        return None

    def check_voice(self):
        """The voice box's status line: whether the folder holds the LINKDATA the runtime reads."""
        folder = self.v['voice_dir'].get().strip()
        if not folder:
            self.v['voice_status'].set(tr('未设置：使用游戏自带的语音。'))
            self.voice_label.config(foreground='#555')
            return
        where = Path(folder)
        if not (where / 'LINKDATA.IDX').is_file() or not (where / 'LINKDATA.BIN').is_file():
            self.v['voice_status'].set(tr('这个文件夹里没有 LINKDATA.IDX 和 LINKDATA.BIN。'))
            self.voice_label.config(foreground='#b00000')
            return
        self.v['voice_status'].set(tr('启动时比较两份索引，只换语音；结果写在 run.log 的「Voice:」一行。'))
        self.voice_label.config(foreground='#555')

    def is_runtime_outdated(self):
        if not find_runtime_exe() or not SOURCE_ZIP.is_file():
            return False
        import toolchain
        src_hash = toolchain.source_zip_hash(SOURCE_ZIP)
        built_hash = toolchain.runtime_source_hash(RUNTIME)
        return bool(src_hash and built_hash != src_hash)

    def steam_dlc_status(self):
        folder = self.v['addcont_dir'].get().strip()
        if not folder or not Path(folder).is_dir():
            return 'not_steam'
        where = addcont_location(folder, self.v['game_dir'].get().strip() or self.cfg.get('game_dir')) or Path(folder)
        game = self.v['game_dir'].get().strip() or self.cfg.get('game_dir')
        dw8e_dir = self.v['dw8e_dir'].get().strip() if getattr(self, '_dw8e_has_models', False) else None
        return steam_dlc.conversion_status(where, game, dw8e_dir=dw8e_dir)

    def refresh_update_banner(self):
        if getattr(self, '_initializing', False) or not hasattr(self, 'notice_bar'):
            return
        lines = []
        rt_old = self.is_runtime_outdated()
        dlc_st = self.steam_dlc_status()
        if rt_old:
            lines.append(tr('检测到新版本：运行时仍为旧版，请到「编译运行时」页重新编译（支持增量编译）。'))
            self.notice_build_btn.pack(side='left')
        else:
            self.notice_build_btn.pack_forget()
        if dlc_st == 'outdated':
            lines.append(tr('检测到旧版 Steam DLC 转换结果，可能缺少最新修复或地图特效，请重新转换或先删除旧结果。'))
            self.notice_dlc_btn.pack(side='left', padx=(6, 0) if rt_old else (0, 0))
        elif dlc_st == 'missing_gamedata':
            lines.append(tr('当前 Steam DLC 转换时未关联 PS4 游戏目录，可能缺少地图特效，请重新转换。'))
            self.notice_dlc_btn.pack(side='left', padx=(6, 0) if rt_old else (0, 0))
        elif dlc_st == 'missing_dw8e':
            lines.append(tr('已选择 DW8E 原生 PS4 服装源，但当前 Steam DLC 尚未重新转换，请点「转换 Steam DLC…」使其生效。'))
            self.notice_dlc_btn.pack(side='left', padx=(6, 0) if rt_old else (0, 0))
        else:
            self.notice_dlc_btn.pack_forget()
        if lines:
            self.notice_label.config(text='\n'.join(lines))
            self.notice_bar.grid()
        else:
            self.notice_bar.grid_remove()

    def steam_dlc_output_target(self):
        """Converted Steam DLC folder eligible for deletion: the selected addcont_dir when it is
        a converted Steam DLC output (never a raw RES folder or shallow drive root), else DATA/steam-dlc."""
        folder = self.v['addcont_dir'].get().strip()
        game = self.v['game_dir'].get().strip() or self.cfg.get('game_dir')
        if folder and Path(folder).is_dir():
            where = addcont_location(folder, game) or Path(folder)
            try:
                resolved = where.resolve()
                is_safe_depth = len(resolved.parts) > 2
            except OSError:
                is_safe_depth = False
            if (is_safe_depth and where.is_dir() and steam_dlc.looks_like_steam_dlc_dir(where)
                    and steam_dlc.find_steam_res(where)[0] is None):
                return where
        default_out = DATA / 'steam-dlc'
        if default_out.exists():
            return default_out
        return None

    def check_addcont(self):
        """The DLC box's status line: the folder the runtime gets and how many add-ons it holds."""
        if hasattr(self, 'steam_delete_btn'):
            has_old = (self.steam_dlc_output_target() is not None
                       or (DATA / 'steam-dlc-progress.json').exists())
            self.steam_delete_btn.config(state='normal' if has_old else 'disabled')
        folder = self.v['addcont_dir'].get().strip()
        title_id = game_title_id(self.v['game_dir'].get().strip())
        if not folder:
            self.v['addcont_status'].set(
                tr('未设置：按游戏目录旁的 addcont 自动查找。有 DLC 时，点「浏览…」选择 addcont 文件夹，'
                   '或其中 {title_id} 那一级。').format(title_id=title_id))
            self.dlc_label.config(foreground='#555')
            self.refresh_update_banner()
            return
        if not Path(folder).is_dir():
            self.v['addcont_status'].set(tr('找不到这个文件夹。'))
            self.dlc_label.config(foreground='#b00000')
            self.refresh_update_banner()
            return
        try:
            where, labels = addcont_info(folder, self.v['game_dir'].get().strip())
        except (ValueError, OSError) as error:
            self.v['addcont_status'].set(tr('无法读取：{error}').format(error=error))
            self.dlc_label.config(foreground='#b00000')
            self.refresh_update_banner()
            return
        if not labels:
            res, lang, count = self.find_steam_res(folder)
            if res:
                lang_names = {'T': tr('繁体中文'), 'E': tr('英文'), 'J': tr('日文')}
                self.v['addcont_status'].set(tr(
                    '识别到 Steam 版原始 DLC（{count} 个数据包，语言 {lang}），尚未转换。'
                    '点下方「转换 Steam DLC…」，转换完成后会自动使用。').format(
                        count=count, lang=lang_names.get(lang, lang)))
            else:
                self.v['addcont_status'].set(
                    tr('没有找到 DLC。请选 PS4 解包 DLC 的 addcont（或其中 {title_id} 一级），'
                       '也可以直接选 Steam 版的 RES 文件夹进行转换。').format(title_id=title_id))
            self.dlc_label.config(foreground='#a06000')
            self.refresh_update_banner()
            return
        names = tr('、').join(p.name for p in labels[:6]) + ('…' if len(labels) > 6 else '')
        if where.resolve() == Path(folder).resolve():
            text = tr('找到 {count} 个 DLC：{names}').format(count=len(labels), names=names)
        else:
            text = tr('找到 {count} 个 DLC（在 {folder} 里）：{names}').format(
                count=len(labels), folder=where.name, names=names)
        color = '#555'
        game = self.v['game_dir'].get().strip() or self.cfg.get('game_dir')
        dw8e_dir = self.v['dw8e_dir'].get().strip() if getattr(self, '_dw8e_has_models', False) else None
        status = steam_dlc.conversion_status(where, game, dw8e_dir=dw8e_dir)
        if status == 'outdated':
            text += '\n' + tr('⚠ 由旧版本转换，可能缺少最新修复或地图特效，建议点下方重新转换（或先删除旧转换结果）。')
            color = '#a06000'
        elif status == 'missing_gamedata':
            text += '\n' + tr('⚠ 转换时未关联 PS4 游戏目录，可能缺少地图特效，建议重新转换。')
            color = '#a06000'
        elif status == 'missing_dw8e':
            text += '\n' + tr('⚠ 已选择 DW8E 原生源，但当前转换结果尚未包含原生模型，请重新点击下方「转换 Steam DLC…」。')
            color = '#a06000'
        self.v['addcont_status'].set(text)
        self.dlc_label.config(foreground=color)
        self.refresh_update_banner()

    def find_steam_res(self, folder):
        """steam_dlc.find_steam_res with the language of the chosen game."""
        game = self.v['game_dir'].get().strip() or self.cfg.get('game_dir')
        return steam_dlc.find_steam_res(folder, game_profiles.game_language(game) if game else 'T')

    def pick_dw8e_zip(self):
        chosen = filedialog.askopenfilename(
            title=tr('选择 DW8E 原生 PS4 服装 .zip'),
            filetypes=[('ZIP', '*.zip'), (tr('所有文件'), '*.*')])
        if chosen:
            self.v['dw8e_dir'].set(str(Path(chosen)))
            self.check_dw8e()

    def check_dw8e(self):
        if not hasattr(self, 'dw8e_label'):
            return
        folder = self.v['dw8e_dir'].get().strip()
        if not folder:
            self._dw8e_has_models = False
            self.v['dw8e_status'].set(
                tr('未设置（仅使用 Steam 版模型转换；如有 DW8E PS4 服装提取包或 .zip，选好后转换可自动替换为原生 2K PBR）'))
            self.dw8e_label.config(foreground='#555')
        elif not Path(folder).exists():
            self._dw8e_has_models = False
            self.v['dw8e_status'].set(tr('找不到这个文件夹或压缩包。'))
            self.dw8e_label.config(foreground='#b00000')
        else:
            summary = steam_dlc.summarize_dw8e_source(Path(folder))
            if summary['total'] == 0:
                self._dw8e_has_models = False
                self.v['dw8e_status'].set(tr('未识别到 DW8E 模型文件（需包含 e*.bin、.zip 或 .g1m/.g1t）。'))
                self.dw8e_label.config(foreground='#a06000')
            else:
                self._dw8e_has_models = True
                self.v['dw8e_status'].set(
                    tr('已识别 {costumes} 套原生 PS4 服装、{mounts} 只支援兽（转换 Steam DLC 时自动替换匹配模型）。').format(
                        costumes=summary['costumes'], mounts=summary['mounts']))
                self.dw8e_label.config(foreground='#166534')
        if not getattr(self, '_initializing', False):
            self.check_addcont()

    def delete_steam_dlc(self):
        if self.busy:
            messagebox.showinfo(TITLE, tr('另一个任务正在进行。'))
            return
        out_dir = self.steam_dlc_output_target()
        progress_file = DATA / 'steam-dlc-progress.json'
        if out_dir is None and not progress_file.exists():
            messagebox.showinfo(TITLE, tr('没有可删除的旧 Steam DLC 转换结果。'))
            return
        meta = steam_dlc.read_conversion_meta(out_dir) if out_dir else {}
        meta = meta or {}
        if not messagebox.askokcancel(TITLE, tr(
                '删除已转换的 Steam DLC 文件夹？\n\n{path}\n\n'
                '不会删除或修改你的 Steam 原版游戏文件，之后可以重新点击「转换 Steam DLC…」干净重转。').format(
                    path=out_dir or progress_file)):
            return
        if out_dir and out_dir.exists():
            shutil.rmtree(out_dir)
        progress_file.unlink(missing_ok=True)
        cur = self.v['addcont_dir'].get().strip()
        if cur and out_dir:
            try:
                cur_res, out_res = Path(cur).resolve(), out_dir.resolve()
                is_out = cur_res == out_res or cur_res in out_res.parents
            except OSError:
                is_out = False
            if is_out:
                saved_src = meta.get('source', '')
                new_val = saved_src if saved_src and Path(saved_src).is_dir() else ''
                self.v['addcont_dir'].set(new_val)
                self.cfg['addcont_dir'] = new_val
                save_config(self.cfg)
        self.check_addcont()
        self.v['task'].set(tr('已删除旧的 Steam DLC 转换结果'))

    def convert_steam_dlc(self):
        if self.busy:
            messagebox.showinfo(TITLE, tr('另一个任务正在进行。'))
            return
        folder = self.v['addcont_dir'].get().strip()
        res, lang, count = (None, None, 0)
        if folder and Path(folder).is_dir():
            res, lang, count = self.find_steam_res(folder)
        if res is None:
            for meta_dir in ([folder] if folder else []) + [DATA / 'steam-dlc']:
                meta = steam_dlc.read_conversion_meta(meta_dir)
                saved_src = meta.get('source', '') if meta else ''
                if saved_src and Path(saved_src).is_dir():
                    res, lang, count = self.find_steam_res(saved_src)
                    if res is not None:
                        break
        if res is None:
            chosen = filedialog.askdirectory(title=tr('选择 Steam 版游戏的 RES 文件夹（或游戏根目录）'))
            if not chosen:
                return
            res, lang, count = self.find_steam_res(chosen)
        if res is None:
            messagebox.showerror(TITLE, tr('这个文件夹里没有找到 Steam 版 DLC 的 INFO 文件（形如 316440T.bin）。'))
            return
        out_dir = DATA / 'steam-dlc'
        dw8e_path = self.v['dw8e_dir'].get().strip()
        dw8e_summary = steam_dlc.summarize_dw8e_source(dw8e_path) if (dw8e_path and Path(dw8e_path).exists()) else None
        use_dw8e = dw8e_path if (dw8e_summary and dw8e_summary['total'] > 0) else None
        lang_names = {'T': tr('繁体中文'), 'E': tr('英文'), 'J': tr('日文')}
        dw8e_line = (tr('\nDW8E 原生源：{dw8e}（已识别 {n} 个原生 PS4 模型）').format(
            dw8e=use_dw8e, n=dw8e_summary['total']) if use_dw8e else '')
        if not messagebox.askokcancel(TITLE, tr(
                '把 Steam 版 DLC 转换成 PS4 版目录？\n\n来源：{src}\n语言：{lang}（{count} 个数据包）\n输出：{out}{dw8e_line}\n\n'
                '不会修改 Steam 原文件。支持服装、坐骑、武器、基地建筑、地图和音乐；少数格式不明的模型不能转换，'
                '对应道具不会放进游戏列表。转换完成后会自动设为当前 DLC 目录并保存。').format(
                    src=res, lang=lang_names.get(lang, lang), count=count, out=out_dir, dw8e_line=dw8e_line)):
            return
        progress_file = DATA / 'steam-dlc-progress.json'
        log_path = DATA / 'steam-dlc-convert.log'
        progress_file.unlink(missing_ok=True)
        cmd = steam_dlc_command(res, out_dir, lang, progress_file,
                                game_dir=self.v['game_dir'].get().strip() or self.cfg.get('game_dir'),
                                dw8e_dir=use_dw8e)
        self.dlc_summary = None

        def work():
            with open(log_path, 'w', encoding='utf-8') as log:
                process = subprocess.Popen(cmd, cwd=str(RUNTIME), stdout=log, stderr=subprocess.STDOUT,
                                           creationflags=NO_WINDOW)
                last_text = ''
                while process.poll() is None:
                    fraction, text = dlc_progress_info(progress_file)
                    if text != last_text:
                        last_text = text
                        self.events.put(('call', lambda f=fraction, t=text: self.show_dlc_progress(f, t)))
                    time.sleep(0.5)
            if process.returncode != 0:
                raise RuntimeError(tr('Steam DLC 转换失败（退出代码 {code}），详情见 {log}').format(
                    code=process.returncode, log=log_path))
            try:
                data = json.loads(progress_file.read_text(encoding='utf-8'))
                self.dlc_summary = data.get('summary')
            except (OSError, ValueError):
                self.dlc_summary = None
            if not self.dlc_summary:
                raise RuntimeError(tr('转换程序没有写出结果汇总，详情见 {log}').format(log=log_path))

        def done(error):
            self.dlc_progress.pack_forget()
            self.steam_convert_btn.config(state='normal')
            if hasattr(self, 'steam_delete_btn'):
                self.steam_delete_btn.config(state='normal')
            if error:
                self.check_addcont()
                messagebox.showerror(TITLE, str(error))
                return
            self.v['addcont_dir'].set(str(out_dir))
            self.cfg['addcont_dir'] = str(out_dir)
            if dw8e_path:
                self.cfg['dw8e_dir'] = dw8e_path
            save_config(self.cfg)
            self.check_addcont()
            self.v['task'].set(tr('Steam DLC 转换完成'))
            dw8e_used = self.dlc_summary.get('dw8e_used', 0)
            dw8e_done = (tr('\n其中 {dw8e} 个服装/坐骑已直接替换为 DW8E 原生 PS4 2K 模型。').format(
                dw8e=dw8e_used) if dw8e_used > 0 else '')
            messagebox.showinfo(TITLE, tr(
                'Steam DLC 转换完成：{kept} / {total} 个道具可用（共 {packs} 个数据包）。{dw8e_done}\n\n'
                '已设为当前 DLC 目录并保存。不能转换的道具未放入列表，原因见 steam-dlc-convert.log。').format(
                    kept=self.dlc_summary.get('items_kept', 0), total=self.dlc_summary.get('items_total', 0),
                    packs=self.dlc_summary.get('packs', 0), dw8e_done=dw8e_done))

        self.dlc_progress['value'] = 0
        self.dlc_progress.pack(side='left', padx=(12, 0))
        self.steam_convert_btn.config(state='disabled')
        if hasattr(self, 'steam_delete_btn'):
            self.steam_delete_btn.config(state='disabled')
        self.run_task(work, done)

    def show_dlc_progress(self, fraction, text):
        if fraction is not None:
            self.dlc_progress['value'] = fraction * 100
        self.v['addcont_status'].set(text)
        self.dlc_label.config(foreground='#555')

    def start_capture(self, button, append):
        self.capture = (button, append)
        what = tr('追加的备用键') if append else tr('新按键')
        self.capture_label.config(text=tr('请按下「{key}」的{what}…').format(key=dict(KEY_ROWS)[button], what=what))
        try:
            self.capture_label.grab_set()
        except tk.TclError:
            pass                                # not viewable: keys still work

    def on_key(self, event):
        if not self.capture:
            return
        button, append = self.capture
        if append and event.keysym in ('Control_L', 'Control_R'):
            return 'break'                      # still holding Ctrl from the click
        name = sdl_key(event.keysym)
        if not name:
            self.capture_label.config(text=tr('{key} 是保留键，请换一个').format(key=event.keysym))
            return
        return self.captured(name)

    def captured(self, name):
        button, append = self.capture
        current = [k for k in self.key_vars[button].get().split('|') if k]
        self.key_vars[button].set('|'.join(current + [name]) if append and name not in current else name)
        self.capture = None
        self.capture_label.grab_release()
        self.capture_label.config(text='')
        return 'break'

    def on_mouse(self, event):
        # Tk numbers the side buttons 4/5 on Windows (8/9 in Tk 9).
        name = {1: 'Mouse Left', 2: 'Mouse Middle', 3: 'Mouse Right', 4: 'Mouse Back', 5: 'Mouse Forward',
                8: 'Mouse Back', 9: 'Mouse Forward'}.get(event.num)
        if self.capture and name:
            return self.captured(name)
        return 'break'

    def on_wheel(self, event):
        if self.capture and event.delta:
            return self.captured('Wheel Up' if event.delta > 0 else 'Wheel Down')
        return 'break'

    def reset_keys(self):
        for button, var in self.key_vars.items():
            var.set(game_profiles.DW8XL_KEYS.get(button, ''))

    def pad_preset(self, preset):
        names = dict(PAD_BUTTONS)
        mapping = {**PAD_SDL_DEFAULT, **PAD_PRESETS[preset]}
        for button, var in self.pad_vars.items():
            var.set(names[mapping[button]])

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

    # ---------------------------------------------------------------- PKG
    def unpack_pkg(self, key):
        pkg = filedialog.askopenfilename(title=tr('选择你自己的 PKG'), filetypes=[('PS4 PKG', '*.pkg'), (tr('所有文件'), '*.*')])
        if not pkg:
            return
        import pkg_extract
        try:
            info = pkg_extract.Pkg(pkg)
            title_id = (info.content_id.split('-')[1][:9] if getattr(info, 'content_id', '') else '')
        except Exception as error:
            messagebox.showerror(TITLE, tr('无法读取 PKG：{error}').format(error=error))
            return
        default = APP / ('GameData' if key == 'game_dir' else 'UpdateData')
        self.show_pkg(True)                  # the progress bar must be visible while it runs
        target = filedialog.askdirectory(title=tr('选择解包到的文件夹（建议空文件夹）'), initialdir=str(APP))
        target = Path(target) if target else default
        if not messagebox.askokcancel(TITLE, tr('把\n{pkg}\n解包到\n{target}\n？{title_id}').format(
                pkg=pkg, target=target, title_id=f' ({title_id})' if title_id else '')):
            return
        start = time.time()

        def progress(done, total, rate):
            self.events.put(('pkg', done * 100 / total if total else 0))
            self.set_task(tr('解包中 {done:.1f} / {total:.1f} GB，{rate:.0f} MB/s').format(
                done=done / 2**30, total=total / 2**30, rate=rate))

        def work():
            pkg_extract.extract(info, str(target), progress=progress)

        def done(error):
            if error:
                messagebox.showerror(TITLE, tr('解包失败：{error}').format(error=error))
                self.set_task(tr('解包失败'))
                return
            self.v[key].set(str(target))
            self.events.put(('pkg', 100))
            self.set_task(tr('解包完成（{minutes:.1f} 分钟）').format(minutes=(time.time() - start) / 60))
            self.check_game()
            self.save()
        self.run_task(work, done)

    # ---------------------------------------------------------------- build
    def source_dir(self):
        """Where to build: the bundled source (release) or this source tree."""
        if SOURCE_ZIP.is_file():
            return BUILD_DIR
        if (RUNTIME / 'build.sh').is_file():
            return RUNTIME
        return None

    def set_build_progress(self, done, total):
        def apply():
            self.build_bar.stop()
            self.build_bar.config(mode='determinate', maximum=max(1, total), value=done)
        self.after(0, apply)

    def refresh_build_status(self):
        import toolchain
        exe = find_runtime_exe()
        tc = toolchain.Toolchain(TOOLCHAIN)
        src_hash = toolchain.source_zip_hash(SOURCE_ZIP) if SOURCE_ZIP.is_file() else ''
        built_hash = toolchain.runtime_source_hash(RUNTIME)
        has_cache = toolchain.has_incremental_cache(BUILD_DIR)
        if exe and src_hash and built_hash == src_hash:
            runtime_text = tr('运行时：{}（与当前源代码一致，无需重新编译）').format(exe)
        elif exe and src_hash and has_cache:
            runtime_text = tr('运行时：{}（源代码已更新，可增量编译）').format(exe)
        elif exe:
            runtime_text = tr('运行时：{}').format(exe)
        else:
            runtime_text = tr('运行时：未安装')
        source = SOURCE_ZIP if SOURCE_ZIP.is_file() else (RUNTIME if self.source_dir() else tr('未找到'))
        lines = [runtime_text,
                 tr('工具链：{}').format(tr('已就绪 {}').format(TOOLCHAIN) if tc.ready() else tr('未下载（编译时自动下载）')),
                 tr('源代码：{}').format(source)]
        self.v['status'].set('\n'.join(lines))
        self.refresh_dlss_status()
        self.refresh_update_banner()

    def build_runtime(self):
        import runtime_install
        import toolchain
        source = self.source_dir()
        if not source:
            messagebox.showerror(TITLE, tr('找不到源代码（Source\\dw8xl-source.zip）。'))
            return
        exe = find_runtime_exe()
        tc = toolchain.Toolchain(TOOLCHAIN, self.cfg['mirror'])
        src_hash = toolchain.source_zip_hash(SOURCE_ZIP) if SOURCE_ZIP.is_file() else ''
        built_hash = toolchain.runtime_source_hash(RUNTIME)
        has_cache = toolchain.has_incremental_cache(BUILD_DIR)
        if exe and src_hash and built_hash == src_hash:
            prompt = tr('当前已安装的运行时与源代码一致，通常无需重新编译。仍要重新检查并编译？')
        elif tc.ready() and has_cache:
            prompt = tr('将增量编译运行时（仅编译有改动的文件，通常只需几十秒至几分钟）。继续？')
        else:
            prompt = tr('将下载编译工具链（首次约 1.5 GB）并从源代码编译运行时，'
                        '首次约需 5–15 分钟，之后更新仅需增量编译。继续？')
        if not messagebox.askokcancel(TITLE, prompt):
            return
        self.save()
        self.build_bar.config(mode='indeterminate', value=0)
        self.build_bar.start(12)
        self.build_button.config(state='disabled')
        self.build_tail.clear()
        try:
            self.build_file = open(BUILD_LOG, 'w', encoding='utf-8', errors='replace')
        except OSError:
            self.build_file = None
        place = str(DATA.resolve())

        def work():
            self.log_build(f'DW8XL Port build, data folder {place}')
            if not tc.ready():
                tc.install(self.log_build, self.set_task)
            else:
                tc.set_mirror(self.log_build)
                tc.ensure_packages(self.log_build, self.set_task)
            if source == BUILD_DIR:
                self.set_task(tr('解压源代码 …'))
                toolchain.unpack_source(SOURCE_ZIP, BUILD_DIR, self.log_build)
            exe = toolchain.build(tc, source, self.log_build, self.set_task,
                                  on_percent=self.set_build_progress)
            self.set_task(tr('安装运行时 …'))
            count, packages, _ = runtime_install.install_runtime(exe, RUNTIME, tc.clang_bin)
            if src_hash:
                toolchain.write_runtime_source_hash(RUNTIME, src_hash)
            self.log_build(f'Installed {RUNTIME / "bin" / "dw8xl-runtime.exe"} with {count} DLLs '
                           f'({packages} MSYS2 packages, licenses in Runtime\\licenses)')
            if dlss_setup.Setup(DATA).install(RUNTIME / 'bin', RUNTIME / 'licenses'):
                self.log_build(f'DLSS: {", ".join(dlss_setup.DLLS)} from {DATA / "dlss"}')

        def done(error):
            self.build_bar.stop()
            self.build_bar.config(mode='indeterminate', value=0)
            self.build_button.config(state='normal')
            self.refresh_build_status()
            if self.build_file:
                self.build_file.close()
                self.build_file = None
            if error:
                self.set_task(tr('编译失败，见下方日志'))
                tail = '\n'.join(line[:160] for line in self.build_tail)
                hint = (tr('\n\n提示：文件夹路径含有空格或非英文字符，编译工具可能无法处理，'
                           r'请把整个文件夹移到例如 D:\Games\DW8XL 后重试。')) if (' ' in place or not place.isascii()) else ''
                messagebox.showerror(TITLE, tr('编译失败：{error}\n\n最后的输出：\n{tail}{hint}\n\n'
                                               '完整日志：{log}\n反馈问题时请附上这个文件。').format(
                    error=error, tail=tail, hint=hint, log=BUILD_LOG))
            else:
                self.set_task(tr('运行时已编译并安装'))
                messagebox.showinfo(TITLE, tr('运行时已编译并安装。'))
        self.run_task(work, done)

    def clear_build_cache(self):
        if self.busy:
            messagebox.showinfo(TITLE, tr('另一个任务正在进行。'))
            return
        stamp = RUNTIME / 'bin' / '.source-hash'
        if not BUILD_DIR.parent.exists() and not stamp.exists():
            messagebox.showinfo(TITLE, tr('没有可清理的编译缓存。'))
            return
        if messagebox.askokcancel(TITLE, tr('清理旧编译缓存 {build}？\n\n'
                                            '已下载的编译工具链会保留，下次点击「编译并安装运行时」将从头干净编译。').format(
                build=BUILD_DIR.parent)):
            shutil.rmtree(BUILD_DIR.parent, ignore_errors=True)
            stamp.unlink(missing_ok=True)
            self.refresh_build_status()
            self.v['task'].set(tr('编译缓存已清理'))

    def remove_toolchain(self):
        if not TOOLCHAIN.parent.exists():
            messagebox.showinfo(TITLE, tr('没有已下载的工具链。'))
            return
        if messagebox.askokcancel(TITLE, tr('删除工具链 {toolchain} 和编译临时目录 {build}？\n\n'
                                            '已安装的运行时（{runtime}）不受影响，游戏照常可以启动；'
                                            '只是以后重新编译时需要再下载工具链。').format(
                toolchain=TOOLCHAIN.parent, build=BUILD_DIR.parent, runtime=RUNTIME / 'bin')):
            import shutil
            shutil.rmtree(TOOLCHAIN.parent, ignore_errors=True)
            shutil.rmtree(BUILD_DIR.parent, ignore_errors=True)
            self.refresh_build_status()

    # ---------------------------------------------------------------- DLSS
    def dlss_source(self):
        """gpu/dlss_bridge comes from the release's source zip or this source tree."""
        if SOURCE_ZIP.is_file():
            return SOURCE_ZIP
        if (RUNTIME / 'gpu' / 'dlss_bridge').is_dir():
            return RUNTIME
        return None

    @staticmethod
    def dlss_installed():
        """Both DLLs are next to dw8xl-runtime.exe (DLSS can be chosen)."""
        return all((RUNTIME / 'bin' / name).is_file() for name in dlss_setup.DLLS)

    def temporal_aa_chosen(self, _event=None):
        """DLSS cannot be chosen before it is set up: back to the previous choice, and the way to
        set it up."""
        dlss = dict(TEMPORAL_AA)['dlss']
        if self.v['temporal_aa'].get() == dlss and not self.dlss_installed():
            self.v['temporal_aa'].set(self.temporal_aa_shown if self.temporal_aa_shown != dlss
                                      else dict(TEMPORAL_AA)['fsr3'])
            if messagebox.askyesno(TITLE, tr('DLSS 还没有安装，暂时不能选。\n\n'
                                             '在「编译运行时」页点「下载并安装 DLSS」即可安装（需要 NVIDIA RTX 显卡）。'
                                             '现在去安装吗？')):
                self.tabs.select(self.build_tab)
        self.temporal_aa_shown = self.v['temporal_aa'].get()
        self.update_sharpening()

    def update_sharpening(self):
        """One sharpening: FSR 3 sharpens its own output, so RCAS is not used with it
        (SanctuarySettings::UpscalerSharpens)."""
        fsr3 = self.v['temporal_aa'].get() == dict(TEMPORAL_AA)['fsr3']
        for widget in self.rcas_widgets:
            widget.state(['disabled'] if fsr3 else ['!disabled'])

    def refresh_dlss_status(self):
        setup = dlss_setup.Setup(DATA)
        installed = self.dlss_installed()
        # A DLSS choice saved before (or the DLLs removed since) would run FSR 3.1: shown as it.
        if not installed and self.v['temporal_aa'].get() == dict(TEMPORAL_AA)['dlss']:
            self.v['temporal_aa'].set(dict(TEMPORAL_AA)['fsr3'])
            self.temporal_aa_shown = self.v['temporal_aa'].get()
        for box in self.dlss_model_boxes:
            box.config(state='readonly' if installed else 'disabled')
        self.update_sharpening()
        if installed:
            text = tr('状态：已安装（DLSS {version}）').format(version=dlss_setup.SDK_TAG)
        elif setup.ready():
            text = tr('状态：已编译好，编译运行时后自动装上')
        else:
            text = tr('状态：未安装，点下面的「下载并安装 DLSS」')
        self.v['dlss_status'].set(text)
        self.v['dlss_short'].set(tr('已安装') if installed else tr('未安装（见「编译运行时」页）'))

    def setup_dlss(self):
        source = self.dlss_source()
        if not source:
            messagebox.showerror(TITLE, tr('找不到源代码（Source\\dw8xl-source.zip）。'))
            return
        if not messagebox.askyesno(TITLE, tr(
                '将在你的电脑上下载并编译 DLSS 所需的文件：\n\n'
                '1. NVIDIA DLSS SDK {version}（约 63 MB），来自 NVIDIA 的 GitHub 仓库。\n'
                '   使用即表示同意 NVIDIA DLSS SDK 许可：\n   {nvidia}\n'
                '2. 便携版 MSVC 编译器和 Windows SDK，来自微软服务器，不安装到系统（解压后约 1.6 GB，配置好后可删除）。\n'
                '   使用即表示同意 Visual Studio 生成工具许可：\n   {msvc}\n\n'
                'DLSS 文件只供你自己使用，请不要再分发。同意并继续？').format(
                    version=dlss_setup.SDK_TAG, nvidia=dlss_setup.NVIDIA_LICENSE_URL,
                    msvc=dlss_setup.MSVC_LICENSE_URL)):
            return
        self.save()
        setup = dlss_setup.Setup(DATA, self.cfg['dlss_mirror'])
        self.build_bar.start(12)
        self.dlss_button.config(state='disabled')
        self.build_tail.clear()

        def work():
            self.log_build(f'DLSS setup, data folder {DATA.resolve()}')
            setup.run(source, self.log_build, self.set_task)
            if (RUNTIME / 'bin').is_dir():
                setup.install(RUNTIME / 'bin', RUNTIME / 'licenses')
                self.log_build(f'Installed {", ".join(dlss_setup.DLLS)} into {RUNTIME / "bin"}')

        def done(error):
            self.build_bar.stop()
            self.dlss_button.config(state='normal')
            self.refresh_dlss_status()
            if error:
                self.set_task(tr('DLSS 安装失败，见下方日志'))
                tail = '\n'.join(line[:160] for line in self.build_tail)
                messagebox.showerror(TITLE, tr('DLSS 安装失败：{error}\n\n最后的输出：\n{tail}\n\n'
                                               '下载失败时可以换一个「GitHub 下载源」再试。').format(error=error, tail=tail))
            else:
                self.set_task(tr('DLSS 安装完成'))
                messagebox.showinfo(TITLE, tr('DLSS 已安装。在「显示与画质」页的「时间抗锯齿」里选 DLSS 即可使用'
                                              '（需要 NVIDIA RTX 显卡）。'))
        self.run_task(work, done)

    def remove_dlss_downloads(self):
        setup = dlss_setup.Setup(DATA)
        if not setup.root.exists():
            messagebox.showinfo(TITLE, tr('没有可删除的 DLSS 编译工具。'))
            return
        if messagebox.askokcancel(TITLE, tr('删除 {folder} 里为安装 DLSS 下载的 NVIDIA SDK 和微软编译器（约 1.7 GB）？\n\n'
                                            '已安装的 DLSS 不受影响，游戏照常可以用 DLSS；'
                                            '只是以后重新安装 DLSS 时需要再下载。').format(folder=setup.root)):
            setup.remove_downloads()

    # ---------------------------------------------------------------- settings & play
    def save(self):
        DATA.mkdir(parents=True, exist_ok=True)
        pad_codes = {n: c for c, n in PAD_BUTTONS}
        pad = {b: pad_codes[v.get()] for b, v in self.pad_vars.items() if pad_codes[v.get()] != PAD_SDL_DEFAULT[b]}
        self.cfg.update(game_dir=self.v['game_dir'].get().strip(), update_dir=self.v['update_dir'].get().strip(),
                        addcont_dir=self.v['addcont_dir'].get().strip(), dw8e_dir=self.v['dw8e_dir'].get().strip(),
                        voice_dir=self.v['voice_dir'].get().strip(),
                        use_update=self.v['use_update'].get(), mods_enabled=self.v['mods_enabled'].get(),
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
        env = {k: v for k, v in os.environ.items() if not k.startswith('SANCTUARY_')}
        exe = find_runtime_exe()
        env.update(SANCTUARY_GAME_DIR=str(Path(self.cfg['game_dir']).resolve()),
                   SANCTUARY_DATA_DIR=str(DATA.resolve()), SANCTUARY_PROBE=str(exe),
                   SANCTUARY_GAMMA=f'{float(self.cfg["gamma"]):.2f}',
                   SANCTUARY_VSYNC='1' if self.cfg['vsync'] else '0',
                   SANCTUARY_KEY_MAP=game_profiles.key_map_spec(self.cfg['keys']),
                   SANCTUARY_LANG=i18n.LANG,  # the in-game menu's language
                   PYTHONIOENCODING='utf-8')
        # F10 in the game: thread stacks and audio voices into run.log (for a game stuck waiting).
        dump_request = DATA / 'user' / 'dump.request'
        dump_request.unlink(missing_ok=True)
        env['SANCTUARY_DUMP_FILE'] = str(dump_request.resolve())
        if self.cfg['pad']:
            env['SANCTUARY_PAD_MAP'] = ','.join(f'{b}={c}' for b, c in self.cfg['pad'].items())
        if self.cfg['use_update'] and self.cfg['update_dir']:
            env['SANCTUARY_PATCH_DIR'] = str(Path(self.cfg['update_dir']).resolve())
        # The folder holding the DLC subfolders, one per label; without it run.py looks for
        # addcont/<TITLE_ID> beside the game on its own.
        if self.cfg['addcont_dir']:
            where = addcont_location(self.cfg['addcont_dir'], self.cfg['game_dir'])
            if where:
                env['SANCTUARY_ADDCONT_DIR'] = str(where.resolve())
        voice_dir = self.cfg.get('voice_dir', '')
        if voice_dir and (Path(voice_dir) / 'LINKDATA.IDX').is_file():
            env['SANCTUARY_VOICE_DIR'] = str(Path(voice_dir).resolve())
        # Particle buffers the CPU and GPU both write every frame (BufferCache shared regions).
        env['SANCTUARY_SHARED_BUFFERS'] = '1' if self.cfg.get('shared_memory', True) else '0'
        env['SANCTUARY_MODS_ENABLED'] = '1' if self.cfg.get('mods_enabled', True) else '0'
        env['SANCTUARY_MODS_DIR'] = str(MODS_DIR.resolve())
        env['SANCTUARY_MODS_CONFIG'] = str(MODS_CONFIG.resolve())
        if self.cfg['perf_stats']:
            env.update(SANCTUARY_FRAME_STATS='1', SANCTUARY_PERF_DIAG='1', SANCTUARY_GPU_PROFILE='1')
        if self.cfg.get('gpu_checkpoints'):
            env['SANCTUARY_GPU_CHECKPOINTS'] = '1'
        if self.cfg['diagnostics']:
            env.update(SANCTUARY_FRAME_CAPTURE_KEY='1', SANCTUARY_CAPTURE_BYTES='1024',
                       SANCTUARY_CAPTURE_DISPLAY_PASSES='4', SANCTUARY_CAPTURE_BY_FLIP='1', SANCTUARY_DIAG_IMAGES='1',
                       SANCTUARY_DIAG_DIR=str(DATA / 'user' / 'diag'),
                       SANCTUARY_DUMP_DIR=str(DATA / 'user' / 'fsr_dump'), SANCTUARY_DUMP_FRAMES='2',
                       SANCTUARY_CAPTURE_DRAWS='4000')
        return env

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
            messagebox.showerror(TITLE, tr('还没有运行时程序（dw8xl-runtime.exe），请先在「编译运行时」页编译。'))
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
                            font=('Consolas', 8))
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

    def export_diagnostics(self):
        """One zip for a GitHub issue (diagnostics.py), shown in its folder."""
        self.save()
        made = []

        def done(error):
            if error:
                messagebox.showerror(TITLE, tr('诊断包没有做成：{error}').format(error=error))
                return
            if os.name == 'nt':
                subprocess.Popen(f'explorer /select,"{made[0]}"')
            else:
                open_path(made[0].parent)
            messagebox.showinfo(TITLE, tr('诊断包已保存：\n{path}\n\n把这个 zip 拖进 GitHub 的评论框即可。用户名和文件夹路径已隐去；'
                                          '发送前可以打开看看里面的内容。').format(path=made[0]))
        self.run_task(lambda: made.append(diagnostics.create(APP, DATA, self.cfg, find_runtime_exe())), done)

    def open_saves(self):
        folder = DATA / 'user' / 'savedata'
        folder.mkdir(parents=True, exist_ok=True)
        open_path(folder)

    def open_log(self):
        if LOG.is_file():
            open_path(LOG)
        else:
            messagebox.showinfo(TITLE, tr('还没有日志。'))

    def import_shadps4_saves(self):
        import save_backup
        source = filedialog.askdirectory(
            title=tr(r'选择 shadPS4 的存档文件夹（…\savedata\1\CUSA00159，或其中的 SAVEDATA00）'))
        if not source:
            return
        saves = save_backup.shadps4_saves(source)
        if not saves:
            messagebox.showerror(TITLE, tr('这个文件夹里没有找到存档。\n\n'
                                           r'请选 shadPS4 的 user\savedata\1\CUSA00159 文件夹，'
                                           '或其中的存档文件夹（里面有 APP.BIN）。'))
            return
        try:
            title_id = game_info(self.cfg['game_dir'])[0] if self.cfg['game_dir'] else 'CUSA00159'
        except Exception:  # noqa: BLE001
            title_id = 'CUSA00159'
        savedata = DATA / 'user' / 'savedata'
        profiles = sorted(p.name for p in savedata.iterdir() if p.is_dir()) if savedata.is_dir() else []
        profile = '1' if '1' in profiles or not profiles else profiles[0]
        target = savedata / profile / title_id
        names = tr('、').join(p.name for p in saves)
        same = tr('、').join(p.name for p in saves if (target / p.name).exists())
        warning = tr('\n\n这些存档会被替换：{same}（替换前会自动备份到 UserData\\user\\savedata_backups）。').format(
            same=same) if same else ''
        if not messagebox.askokcancel(TITLE, tr('把 shadPS4 存档 {names} 导入 {title_id}？{warning}').format(
                names=names, title_id=title_id, warning=warning)):
            return
        try:
            imported, backup = save_backup.import_shadps4(DATA / 'user', source, title_id, profile)
        except Exception as error:  # noqa: BLE001
            messagebox.showerror(TITLE, tr('导入失败：{error}').format(error=error))
            return
        note = tr('\n原有存档已备份到 {backup}').format(backup=backup) if backup else ''
        messagebox.showinfo(TITLE, tr('已导入：') + tr('、').join(imported) + note)
        self.v['task'].set(tr('shadPS4 存档已导入'))

    def clear_shader_cache(self):
        import shutil
        cache = DATA / 'user' / 'cache'
        if cache.exists() and messagebox.askokcancel(TITLE, tr('清除着色器缓存？下次进入游戏会重新编译着色器（短暂卡顿）。')):
            shutil.rmtree(cache, ignore_errors=True)
            self.v['task'].set(tr('着色器缓存已清除'))


if __name__ == '__main__':
    enable_dpi_awareness()
    Launcher().mainloop()
