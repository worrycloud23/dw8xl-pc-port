# SPDX-License-Identifier: GPL-2.0-or-later
"""Launcher option tables, config/INI persistence, folder checks, and launch environment helpers."""
import json
import os
import subprocess
import sys
from pathlib import Path

import game_profiles
import i18n
import script_paths
from i18n import tr

WINDOWS = sys.platform == 'win32'
EXE_SUFFIX = '.exe' if WINDOWS else ''
TITLE_IDS = ('CUSA00159',)       # tested: HK / Asia, Chinese

DEFAULTS = {'game_dir': '', 'update_dir': '', 'addcont_dir': '', 'dw8e_dir': '', 'voice_dir': '', 'use_update': False, 'gamma': 1.0, 'vsync': True,
            'mods_enabled': True, 'gamemode': False, 'mangohud': False,
            'keys': dict(game_profiles.DW8XL_KEYS), 'pad': {}, 'perf_stats': False, 'diagnostics': False, 'gpu_checkpoints': False, 'shared_memory': True,
            'mirror': '', 'dlss_mirror': 'ghfast', 'language': 'auto'}
INI_DEFAULTS = {'display_mode': 'windowed', 'anisotropy': '16', 'fxaa': '0', 'rcas': '0',
                'rcas_strength': '75', 'show_fps': '0', 'vibration': '100', 'pad_speaker': '0', 'mouse_lock': '0',
                'block_title_combo': '0',
                'mouse_camera': '0', 'mouse_aim_sensitivity': '100',
                'temporal_aa': 'off', 'frame_generation': '0', 'object_motion': '1',
                'render_resolution': 'native', 'camera_distance': '100', 'soldier_detail': '100', 'soldier_shadow': '100',
                'output_res': '1920x1080',
                'glyph_style': 'auto', 'glyph_variant': 'drawn', 'depth_of_field': '1', 'dof_strength': '100', 'preset': '0', 'shadow_detail': '0', 'light_shadows': '1',
                'low_vram': '0', 'texture_lod_bias': '0',
                'dlss_preset': 'default'}
# dw8xl.ini shadow_detail (GitHub #42): small shadow casters left out at medium/low.
SHADOW_DETAILS = [('0', tr('游戏原样')), ('1', tr('中（省去小物体阴影）')), ('2', tr('低（省去更多）'))]
# dw8xl.ini light_shadows (GitHub #46): 256x256 fire/brazier cube shadow quality & cost.
LIGHT_SHADOWS = [('1', tr('平滑·省杂兵（推荐）')), ('2', tr('平滑（全投影）')), ('0', tr('原版')), ('3', tr('关（仅保留火光照明）'))]
# dw8xl.ini low_vram & texture_lod_bias: 4GB GPU protection mode and 3D scene mip bias.
LOW_VRAM_MODES = [('0', tr('自动（≤4GB 显存自动启用）')), ('1', tr('关')), ('2', tr('开（省显存防爆显存）'))]
TEXTURE_LOD_BIASES = [('0', tr('默认（0.0）')), ('50', tr('轻度省显存（+0.5）')), ('100', tr('中度省显存（+1.0）')), ('150', tr('强力省显存（+1.5）'))]
# One-click hardware quality presets on the Display page.
QUALITY_PRESETS = [
    ('high', tr('高画质（原版）'),
     tr('全火光阴影投影、16× 各向异性过滤与原版景深，适合独显富余的电脑。'),
     {'shadow_detail': '0', 'light_shadows': '2', 'anisotropy': '16',
      'soldier_detail': '100', 'soldier_shadow': '100',
      'depth_of_field': True, 'dof_strength': 100,
      'low_vram': '0', 'texture_lod_bias': '0'}),
    ('balanced', tr('均衡推荐'),
     tr('保留全部主阴影并启用平滑·省杂兵火光阴影、8× 各向异性过滤，大幅改善室内与火攻关卡帧率。'),
     {'shadow_detail': '0', 'light_shadows': '1', 'anisotropy': '8',
      'soldier_detail': '100', 'soldier_shadow': '100',
      'depth_of_field': True, 'dof_strength': 100,
      'low_vram': '0', 'texture_lod_bias': '0'}),
    ('lowend', tr('老硬件 / 掌机性能档'),
     tr('降低小物体太阳阴影、关闭火盆阴影计算、4× 各向异性过滤、关闭景深与人物运动矢量，并启用 FSR 3 质量档。'),
     {'shadow_detail': '2', 'light_shadows': '3', 'anisotropy': '4',
      'soldier_detail': '100', 'soldier_shadow': '100',
      'depth_of_field': False, 'temporal_aa': 'fsr3', 'preset': '1', 'object_motion': False,
      'low_vram': '2', 'texture_lod_bias': '50'}),
]
# dw8xl.ini glyph_style: the button icons in the game (run.py, scripts/button_icons.py).
GLYPH_STYLES = [('auto', tr('自动（按连接的手柄）')), ('xbox', 'Xbox'), ('playstation', 'PlayStation')]
# dw8xl.ini glyph_variant: which drawing of the Xbox icons (scripts/button_icons.py VARIANT_DIRS).
GLYPH_VARIANTS = [('drawn', tr('重绘版')), ('pc', tr('PC 版 mod 原图')), ('custom', tr('自定义'))]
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
# its size; docs/RESOLUTION.md). Per aspect ratio (ASPECTS key), its native size first.
OUTPUT_RESOLUTIONS = {
    'native': [('1920x1080', tr('1920×1080（原生）')), ('2560x1440', tr('2560×1440（实验性）')),
               ('3840x2160', tr('3840×2160（实验性）'))],
    '2560x1080': [('2560x1080', tr('2560×1080（原生）')), ('3440x1440', tr('3440×1440（实验性）')),
                  ('5120x2160', tr('5120×2160（实验性）'))],
    '3840x1080': [('3840x1080', tr('3840×1080（原生）')), ('5120x1440', tr('5120×1440（实验性）'))],
    '1920x1200': [('1920x1200', tr('1920×1200（原生）'))],
}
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


def clamp_int(value, low, high, default):
    try:
        return max(low, min(high, int(round(float(value)))))
    except (TypeError, ValueError):
        return default


def load_config_file(config_path):
    try:
        data = json.loads(Path(config_path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    config = {**DEFAULTS, **data}
    config['keys'] = {**game_profiles.DW8XL_KEYS, **data.get('keys', {})}
    if data.get('pad_layout') == 'xbox' and 'pad' not in data:          # older launcher.json
        config['pad'] = dict(PAD_PRESETS['xbox'])
    return config


def save_config_file(config_path, cfg):
    atomic_write_text(config_path, json.dumps(cfg, ensure_ascii=False, indent=2))


def read_ini_file(ini_path):
    values = {}
    try:
        for line in Path(ini_path).read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                key, value = line.split('=', 1)
                values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def write_ini_file(ini_path, changes):
    try:
        lines = Path(ini_path).read_text(encoding='utf-8').splitlines()
    except OSError:
        lines = ['# DW8XL Port settings (also edited by the in-game menu: Insert / LT + right stick)']
    done = set()
    for i, line in enumerate(lines):
        key = line.split('=', 1)[0].strip() if '=' in line and not line.lstrip().startswith('#') else None
        if key in changes:
            lines[i] = f'{key}={changes[key]}'
            done.add(key)
    lines += [f'{k}={v}' for k, v in changes.items() if k not in done]
    atomic_write_text(ini_path, '\n'.join(lines) + '\n')


def format_ini_widget_values(raw_ini):
    """What the settings page shows for dw8xl.ini: {name in Launcher.v: value}."""
    ini = {**INI_DEFAULTS, **{k: v for k, v in raw_ini.items() if k in INI_DEFAULTS}}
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
        'light_shadows': dict(LIGHT_SHADOWS).get(ini['light_shadows'], LIGHT_SHADOWS[0][1]),
        'low_vram': dict(LOW_VRAM_MODES).get(ini['low_vram'], LOW_VRAM_MODES[0][1]),
        'texture_lod_bias': dict(TEXTURE_LOD_BIASES).get(ini['texture_lod_bias'], TEXTURE_LOD_BIASES[0][1]),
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


def find_runtime_exe(runtime_dir, exe_suffix=EXE_SUFFIX):
    root = Path(runtime_dir)
    name = 'dw8xl-runtime' + exe_suffix
    for path in (root / 'bin' / name, root / 'out' / name):
        if path.is_file():
            return path
    return None


def build_launch_env(cfg, runtime_exe, data_dir, mods_dir, mods_config,
                     lang=None, base_env=None, is_windows=None):
    """Builds the SANCTUARY_* environment dictionary used to launch run.py."""
    data_path = Path(data_dir)
    mods_path = Path(mods_dir)
    mods_cfg_path = Path(mods_config)
    win = WINDOWS if is_windows is None else is_windows
    source_env = os.environ if base_env is None else base_env
    env = {k: v for k, v in source_env.items() if not k.startswith('SANCTUARY_')}
    env.update(SANCTUARY_GAME_DIR=str(Path(cfg['game_dir']).resolve()),
               SANCTUARY_DATA_DIR=str(data_path.resolve()), SANCTUARY_PROBE=str(runtime_exe),
               SANCTUARY_GAMMA=f'{float(cfg["gamma"]):.2f}',
               SANCTUARY_VSYNC='1' if cfg['vsync'] else '0',
               SANCTUARY_KEY_MAP=game_profiles.key_map_spec(cfg['keys']),
               SANCTUARY_LANG=lang if lang is not None else i18n.LANG,
               PYTHONIOENCODING='utf-8')
    # F10 in the game: thread stacks and audio voices into run.log (for a game stuck waiting).
    dump_request = data_path / 'user' / 'dump.request'
    dump_request.unlink(missing_ok=True)
    env['SANCTUARY_DUMP_FILE'] = str(dump_request.resolve())
    if cfg.get('pad'):
        env['SANCTUARY_PAD_MAP'] = ','.join(f'{b}={c}' for b, c in cfg['pad'].items())
    if cfg.get('use_update') and cfg.get('update_dir'):
        env['SANCTUARY_PATCH_DIR'] = str(Path(cfg['update_dir']).resolve())
    if cfg.get('addcont_dir'):
        where = addcont_location(cfg['addcont_dir'], cfg['game_dir'])
        if where:
            env['SANCTUARY_ADDCONT_DIR'] = str(where.resolve())
    voice_dir = cfg.get('voice_dir', '')
    if voice_dir and (Path(voice_dir) / 'LINKDATA.IDX').is_file():
        env['SANCTUARY_VOICE_DIR'] = str(Path(voice_dir).resolve())
    env['SANCTUARY_SHARED_BUFFERS'] = '1' if cfg.get('shared_memory', True) else '0'
    env['SANCTUARY_MODS_ENABLED'] = '1' if cfg.get('mods_enabled', True) else '0'
    env['SANCTUARY_MODS_DIR'] = str(mods_path.resolve())
    env['SANCTUARY_MODS_CONFIG'] = str(mods_cfg_path.resolve())
    if not win:
        if cfg.get('gamemode'):
            env['SANCTUARY_GAMEMODE'] = '1'
        if cfg.get('mangohud'):
            env['SANCTUARY_MANGOHUD'] = '1'
    if cfg.get('perf_stats'):
        env.update(SANCTUARY_FRAME_STATS='1', SANCTUARY_PERF_DIAG='1', SANCTUARY_GPU_PROFILE='1')
    if cfg.get('gpu_checkpoints'):
        env['SANCTUARY_GPU_CHECKPOINTS'] = '1'
    if cfg.get('diagnostics'):
        env.update(SANCTUARY_FRAME_CAPTURE_KEY='1', SANCTUARY_CAPTURE_BYTES='1024',
                   SANCTUARY_CAPTURE_DISPLAY_PASSES='4', SANCTUARY_CAPTURE_BY_FLIP='1', SANCTUARY_DIAG_IMAGES='1',
                   SANCTUARY_DIAG_DIR=str(data_path / 'user' / 'diag'),
                   SANCTUARY_DUMP_DIR=str(data_path / 'user' / 'fsr_dump'), SANCTUARY_DUMP_FRAMES='2',
                   SANCTUARY_CAPTURE_DRAWS='4000')
    return env


def steam_dlc_command(res, out_dir, language, progress_file, frozen, executable, runtime_dir,
                      game_dir=None, dw8e_dir=None):
    """Command converting Steam DLC in a child process."""
    common = [str(res), str(out_dir), '--language', language, '--progress-file', str(progress_file)]
    if game_dir:  # the shaders of the maps come from the user's own game files
        common += ['--gamedata', str(game_dir)]
    if dw8e_dir:
        common += ['--dw8e', str(dw8e_dir)]
    if frozen:
        return [executable, '--steam-dlc'] + common
    script = str(script_paths.resolve_script('steam_dlc.py', Path(runtime_dir) / 'scripts'))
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
