#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Startup graphics options of dw8xl.ini (gpu/shim/sanctuary_graphics.h) for run.py.

The in-game menu and the launcher write them; run.py turns them into game patches and
environment variables at every start, so "Apply and restart" uses the new values. After a
restart the game confirms them (restart_unconfirmed=0) once it shows frames; when a launch
never did, the next start goes back to the last confirmed values.
"""
import json
import math
import struct
from pathlib import Path

RESOLUTIONS = ('native', '480p', '720p', '900p', '1440p', '1800p', '4K',
               '2560x1080', '3440x1440', '3840x1600', '5120x1440', '1920x1200', '2560x1600', '1280x800',
               '1440x900', '1360x768',
               '1280x960', '1440x1080', '1920x1440', '2048x1536', '2560x1920',
               '5120x2160')
# The ultrawide, 16:10 and 4:3 sizes of the Ultrawide mod (#202), built in: beta until more players confirm
# them, except the ones tested in game.
TESTED_RESOLUTIONS = ('1280x800', '1440x900', '1360x768', '1280x960')
BETA_RESOLUTIONS = tuple(r for r in RESOLUTIONS[7:] if r not in TESTED_RESOLUTIONS)
SIZES = {'native': (1920, 1080), '480p': (854, 480), '720p': (1280, 720), '900p': (1600, 900),
         '1440p': (2560, 1440), '1800p': (3200, 1800), '4K': (3840, 2160)}
ASPECTS = (('16:9', 16 / 9), ('16:10', 16 / 10), ('21:9', 2.37), ('32:9', 32 / 9), ('4:3', 4 / 3))
ENGINE_FPS = (60, 100, 120, 240)
DEFAULTS = {'render_resolution': 'native', 'engine_fps': '120', 'deferred_readback': '1',
            'stale_readback': '1', 'async_shaders': '1'}
RESOLUTION_PREFIX = 'Resolution Patch'
FPS_PREFIX = 'Frame Rate Patch'
TEXTURE_FIX = 'Bug Fix - Texture Corruption Fix'
# Any render size "<width>x<height>" within these limits (even numbers) can be given in dw8xl.ini
# (render_resolution=1700x956): the Resolution Patch takes its values from resolution_values.
MIN_RENDER_SIZE, MAX_RENDER_SIZE = (640, 360), (7680, 4320)
MIN_ASPECT, MAX_ASPECT = 1.0, 4.0
# Dynasty Warriors 8: dw8xl.ini camera_distance (percent of the game's own, 100 = unchanged) pulls the
# battle camera back ("Camera Distance - 125%", patches/DW8XL.xml).
CAMERA_DISTANCE_PATCH = 'Camera Distance'
CAMERA_DISTANCE_RANGE = (50, 300)
GAME_CAMERA_DISTANCE = (450.0, 500.0)
# dw8xl.ini camera_steady (default 1): the battle camera settles without shaking (GitHub #51).
STEADY_CAMERA_PATCH = 'Steady Camera'
# dw8xl.ini fire_shadow_fix (default 1): shadows of fires do not flicker (GitHub #55).
FIRE_SHADOW_PATCH = 'Fire Shadow Clear'
# dw8xl.ini soldier_detail (percent, 100 = the game's own): how far away common soldiers keep their full
# model with armour and helmet (GitHub #43). The Presets of patches/DW8XL.xml have the values.
SOLDIER_DETAIL_PATCH = 'Soldier Detail'
SOLDIER_DETAILS = ('150', '200', '300', '400', '500')
# dw8xl.ini soldier_shadow (percent, 100 = the game's own): how far away soldiers cast shadows.
SOLDIER_SHADOW_PATCH = 'Soldier Shadow Distance'
SOLDIER_SHADOWS = ('150',)   # the sun's shadow map ends there

# Parameterised patches (patches/DW8XL.xml, Params=): one patch per setting whose values come from the
# choice. Their Presets carry the names the lists here use ("Resolution Patch - 1440p"); with_values
# turns such a name into the patch plus its values for patches.py, and only names a Preset has are
# converted, so the choices offered stay those the file had.
RESOLUTION_PATCH = RESOLUTION_PREFIX


def read_ini(path):
    values = {}
    try:
        lines = Path(path).read_text(encoding='utf-8').splitlines()
    except OSError:
        return values
    for line in lines:
        if '=' in line and not line.lstrip().startswith('#'):
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip()
    return values


def write_keys(path, updates):
    """Rewrites `updates` in place and appends missing keys, keeping every other line."""
    path = Path(path)
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except OSError:
        lines = ['# sanctuary settings (in-game menu: Insert / R3+L2)']
    done, out = set(), []
    for line in lines:
        key = line.split('=', 1)[0].strip() if '=' in line and not line.lstrip().startswith('#') else None
        if key in updates:
            out.append(f'{key}={updates[key]}')
            done.add(key)
        else:
            out.append(line)
    out += [f'{k}={v}' for k, v in updates.items() if k not in done]
    path.write_text('\n'.join(out) + '\n', encoding='utf-8')


def resolutions(extra=()):
    """The render resolutions: the built-in ones and those the enabled mods' patch files add."""
    return RESOLUTIONS + tuple(e for e in extra if e not in RESOLUTIONS)


def aspect_name(width, height):
    """The marketing name of the aspect ratio ("21:9" covers 2560x1080 to 3840x1600), else the reduced ratio."""
    ratio = width / height
    for name, value in ASPECTS:
        if abs(ratio - value) < 0.05:
            return name
    divisor = math.gcd(width, height)
    return f'{width // divisor}:{height // divisor}'



def resolution_size(name):
    """(width, height) of a built-in name or a mod's "<width>x<height>"; None for anything else."""
    try:
        width, height = SIZES.get(name) or map(int, name.split('x'))
    except ValueError:
        return None
    return width, height


def aspect_of(name):
    """The aspect ratio a render resolution belongs to ('16:9', '21:9', a mod's '5:4'), None if unknown."""
    size = resolution_size(name)
    return aspect_name(*size) if size else None


def aspects(names):
    """The aspect ratios of these resolutions: the named ones in ASPECTS order, then the others."""
    present = {aspect_of(n) for n in names} - {None}
    order = [a for a, _r in ASPECTS]
    return [a for a in order if a in present] + sorted(present - set(order))


def resolutions_for(aspect, names):
    """The resolutions of one aspect ratio, smallest first, with native on top of its list."""
    chosen = [n for n in names if aspect_of(n) == aspect]
    pixels = lambda n: (n != 'native', resolution_size(n)[0] * resolution_size(n)[1])
    return sorted(chosen, key=pixels)


def closest_resolution(aspect, current, names):
    """The resolution of `aspect` nearest to `current` in pixels (`current` itself when it is of it)."""
    chosen = resolutions_for(aspect, names)
    if current in chosen or not chosen:
        return current if current in chosen else None
    size = resolution_size(current) or SIZES['native']
    return min(chosen, key=lambda n: abs(resolution_size(n)[0] * resolution_size(n)[1] - size[0] * size[1]))


def resolution_label(name, aspect=True):
    """What the lists show for a render resolution: '1440p · 2560 × 1440 · 16:9', '3440 × 1440 · 21:9 (beta)'.
    `name` is a built-in name or a mod's "<width>x<height>"; anything else is shown as it is. Without
    `aspect` the ratio is left out (the launcher's list beside the Aspect ratio filter)."""
    try:
        width, height = SIZES.get(name) or map(int, name.split('x'))
    except ValueError:
        return name
    title = 'Native' if name == 'native' else name if name in SIZES else None
    label = ' · '.join(p for p in (title, f'{width} × {height}', aspect and aspect_name(width, height)) if p)
    return label + (' (beta)' if name in BETA_RESOLUTIONS else '')


def custom_resolution(name):
    """(width, height) of a render size given as "<width>x<height>" that no list has (dw8xl.ini,
    --set render_resolution=1700x956): even numbers within MIN_RENDER_SIZE..MAX_RENDER_SIZE and an
    aspect ratio from MIN_ASPECT to MAX_ASPECT; None for anything else."""
    parts = name.split('x') if isinstance(name, str) else ()
    if len(parts) != 2 or not all(p.isdigit() and len(p) <= 5 for p in parts):
        return None
    width, height = int(parts[0]), int(parts[1])
    if width % 2 or height % 2:
        return None
    if not (MIN_RENDER_SIZE[0] <= width <= MAX_RENDER_SIZE[0] and MIN_RENDER_SIZE[1] <= height <= MAX_RENDER_SIZE[1]):
        return None
    if not MIN_ASPECT <= width / height <= MAX_ASPECT:
        return None
    return width, height


def startup_options(ini, extra=()):
    """The startup options, normalized; unknown values fall back to the defaults. `extra`: the
    resolutions of the enabled mods (a mod that is off leaves its resolution out: native). A render
    size no list has is kept when custom_resolution accepts it."""
    options = {key: ini.get(key, value) for key, value in DEFAULTS.items()}
    if options['render_resolution'] not in resolutions(extra) and not custom_resolution(options['render_resolution']):
        options['render_resolution'] = 'native'
    if options['engine_fps'] not in {str(f) for f in ENGINE_FPS}:
        options['engine_fps'] = '120'
    for key in ('deferred_readback', 'stale_readback', 'async_shaders'):
        options[key] = '0' if options[key] == '0' else '1'
    return options


def prepare(config, state_path, extra=()):
    """(options, reverted): the startup options of this launch, restoring the last confirmed
    ones when the previous launch after a restart never confirmed its own."""
    ini = read_ini(config)
    state = {}
    try:
        state = json.loads(Path(state_path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        pass
    options = startup_options(ini, extra)
    reverted = False
    if ini.get('restart_unconfirmed') == '1':
        # The attempt is the options a restart tried. The same ones again: that launch never
        # confirmed them. Others: it did (they were changed in game afterwards) and the game is
        # restarting a second time in one session, so they become the last good ones.
        tried = state.get('attempt')
        if isinstance(tried, dict) and tried != options:
            state['last_good'] = tried
            tried = None
        if tried and state.get('last_good'):
            options = startup_options(state['last_good'], extra)
            write_keys(config, {**options, 'restart_unconfirmed': '0'})
            state['attempt'] = False
            reverted = True
        else:
            state['attempt'] = options
    else:
        state = {'last_good': options, 'attempt': False}
    Path(state_path).write_text(json.dumps(state, indent=2), encoding='utf-8')
    return options, reverted


def patch_names(names, options, texture_fix_available=True):
    """The launcher's patch list with the resolution and frame rate patches of `options`."""
    names = [n for n in names if not n.startswith(RESOLUTION_PREFIX) and not n.startswith(FPS_PREFIX)]
    resolution = options['render_resolution']
    if resolution != 'native':
        names = [n for n in names if n != TEXTURE_FIX] + [f'{RESOLUTION_PREFIX} - {resolution}']
    if options['engine_fps'] != '60':
        names.append(f'{FPS_PREFIX} - {options["engine_fps"]} FPS')
    return names


def resolution_values(name):
    """The Resolution Patch values of a render resolution ("1440p", "2560x1080"): the size, the camera's
    aspect ratio (float32 width / height, written for the sizes that are not 16:9), the 1080p fonts below
    1080 lines and, on 1.00, the larger display heap above 1600x900."""
    width, height = resolution_size(name)
    aspect = struct.unpack('<f', struct.pack('<f', width / height))[0]
    # The camera keeps the game's 16:9 for the 16:9 sizes (854x480 is 1.779); any other shape gets its
    # own ratio, also a free size near 16:9 (1800x1000), which the 16:9 camera would stretch.
    return {'render_width': str(width), 'render_height': str(height), 'render_aspect': repr(aspect),
            'camera_aspect': '0' if abs(width / height - 16 / 9) < 0.005 else '1',
            'small_fonts': '1' if height < 1080 else '0',
            'big_heap': '1' if width * height > 1600 * 900 else '0',
            # Taller than 16:9 (16:10, 4:3): the heights the widths-only patch left at 1080 as well.
            'tall_height': '1' if width / height < 16 / 9 - 0.005 else '0'}


def camera_distance(ini):
    """dw8xl.ini camera_distance: a whole percent within CAMERA_DISTANCE_RANGE, else 100."""
    value = ini.get('camera_distance', '100').strip().rstrip('%')
    if not value.isdigit():
        return 100
    low, high = CAMERA_DISTANCE_RANGE
    return int(value) if low <= int(value) <= high else 100


def camera_distance_percent(name):
    """The percent of a "Camera Distance - <n>%" name, or None."""
    prefix = f'{CAMERA_DISTANCE_PATCH} - '
    value = name[len(prefix):].rstrip('%') if name.startswith(prefix) and name.endswith('%') else ''
    return int(value) if value.isdigit() else None


def camera_distance_values(name):
    """The Camera Distance values of a "Camera Distance - <n>%" name: the game's nearest and farthest
    distances times n / 100."""
    scale = camera_distance_percent(name) / 100
    return {'camera_near': f'{GAME_CAMERA_DISTANCE[0] * scale:g}', 'camera_far': f'{GAME_CAMERA_DISTANCE[1] * scale:g}'}


def camera_distance_names(names, ini):
    """The patch list with the Camera Distance patch of dw8xl.ini camera_distance (none at 100)."""
    names = [n for n in names if not n.startswith(CAMERA_DISTANCE_PATCH)]
    percent = camera_distance(ini)
    return names if percent == 100 else names + [f'{CAMERA_DISTANCE_PATCH} - {percent}%']



def steady_camera_names(names, ini):
    """The patch list with the Steady Camera patch, unless dw8xl.ini has camera_steady=0."""
    names = [n for n in names if n != STEADY_CAMERA_PATCH]
    return names if ini.get('camera_steady', '1').strip() == '0' else names + [STEADY_CAMERA_PATCH]


def fire_shadow_names(names, ini):
    """The patch list with the Fire Shadow Clear patch, unless dw8xl.ini has fire_shadow_fix=0."""
    names = [n for n in names if n != FIRE_SHADOW_PATCH]
    return names if ini.get('fire_shadow_fix', '1').strip() == '0' else names + [FIRE_SHADOW_PATCH]


def soldier_names(names, ini):
    """The patch list with the patches of dw8xl.ini soldier_detail and soldier_shadow (none at 100)."""
    for key, patch, choices in (('soldier_detail', SOLDIER_DETAIL_PATCH, SOLDIER_DETAILS),
                                ('soldier_shadow', SOLDIER_SHADOW_PATCH, SOLDIER_SHADOWS)):
        names = [n for n in names if not n.startswith(patch)]
        percent = ini.get(key, '100').strip().rstrip('%')
        if percent in choices:
            names.append(f'{patch} - {percent}%')
    return names


VALUE_FORMULAS = ((f'{RESOLUTION_PREFIX} - ', RESOLUTION_PATCH, lambda name: resolution_values(name.split(' - ', 1)[1])),
                  (f'{CAMERA_DISTANCE_PATCH} - ', CAMERA_DISTANCE_PATCH, camera_distance_values))


def with_values(names, presets):
    """(names, values, chosen_as) for patches.py: each name in `presets` ({preset name: (patch, values)},
    patches.preset_choices) that one of the formulas above covers becomes its patch, with the values worked
    out from the choice; other names (a mod's own entry) are passed on as they are.
    chosen_as maps the patch back to the name, for the applied list."""
    out, values, chosen_as = [], {}, {}
    for name in names:
        patch = presets.get(name, (None, None))[0] or free_value_patch(name, presets)
        formula = next((f for prefix, own, f in VALUE_FORMULAS if patch == own and name.startswith(prefix)), None)
        if formula is None:
            out.append(name)
            continue
        out.append(patch)
        values.update(formula(name))
        chosen_as[patch] = name
    return out, values, chosen_as


def free_value_patch(name, presets):
    """The parameterised patch a name no Preset has stands for, when its values can be worked out: a
    "Resolution Patch - <w>x<h>" custom_resolution accepts, or a "Camera Distance - <n>%" within its
    range, and only when the file has that patch (one of its Presets names it). None otherwise."""
    if name in presets:
        return None
    patches = {patch for patch, _values in presets.values()}
    prefix = f'{RESOLUTION_PREFIX} - '
    if name.startswith(prefix) and custom_resolution(name[len(prefix):]) and RESOLUTION_PATCH in patches:
        return RESOLUTION_PATCH
    percent = camera_distance_percent(name)
    if percent is not None and CAMERA_DISTANCE_RANGE[0] <= percent <= CAMERA_DISTANCE_RANGE[1] \
            and CAMERA_DISTANCE_PATCH in patches:
        return CAMERA_DISTANCE_PATCH
    return None


def free_value_names(names, presets):
    """The names of `names` that free_value_patch turns into a patch: available although no Preset
    has them (restrict_to_available keeps them)."""
    return {n for n in names if free_value_patch(n, presets)}


def restrict_to_available(names, available):
    """names without the patches this XML lacks. A missing frame rate patch is replaced by the
    highest one it has below the requested rate; an XML without any drops the request silently."""
    kept = [n for n in names if n in available]
    has_rates = any(n.startswith(f'{FPS_PREFIX} - ') for n in available)
    for name in names:
        if name in available:
            continue
        if name.startswith(f'{FPS_PREFIX} - ') and not has_rates:
            continue  # a game build without frame rate patches: nothing to report
        print(f'Patches: {name} is not available for this game build: skipped', flush=True)
        if name.startswith(f'{FPS_PREFIX} - '):
            wanted = int(name.split(' - ')[1].split()[0])
            lower = [int(n.split(' - ')[1].split()[0]) for n in available if n.startswith(f'{FPS_PREFIX} - ')
                     and int(n.split(' - ')[1].split()[0]) <= wanted]
            if lower:
                kept.append(f'{FPS_PREFIX} - {max(lower)} FPS')
                print(f'Patches: using {kept[-1]} instead', flush=True)
    return kept


def applied_engine_fps(names):
    """The engine rate the applied patch list gives: 60 without a frame rate patch."""
    return max((int(n.split(' - ')[1].split()[0]) for n in names if n.startswith(f'{FPS_PREFIX} - ')), default=60)


def environment(options):
    return {'SANCTUARY_DEFERRED_READBACK': options['deferred_readback'],
            'SANCTUARY_STALE_READBACK': options['stale_readback'],
            'SANCTUARY_ASYNC_SHADERS': options['async_shaders']}
