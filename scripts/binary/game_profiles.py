"""Per-game settings, by title id in sce_sys/param.sfo (after bc160201983's MediEvil port).

modules: bundled PRX files linked into the image (link_modules.py), in order; each is looked up in
         sce_module/, then at the root of the game folder (module_path).
env: default environment for the run (run.py); a value already set wins.
"""
import os
from pathlib import Path

# Dynasty Warriors 8: Xtreme Legends keyboard defaults: the official PC release's (KOEI TECMO's
# DW8XL Complete Edition manual, "Battle Controls") on the PS4 buttons that do the same:
# J/I/L/M attacks and jump, Left Shift guard, O switch weapon (R1), / call horse (L2), . map (R2),
# R rage (R3), , pause (touchpad), F1 info (OPTIONS), WASD move, T/F/G/H camera. The HK release
# confirms with circle and goes back with cross, so Enter and Escape are added there; the arrow
# keys are the d-pad (menus, bodyguard orders). Each value: SDL key names, alternatives by '|'.
DW8XL_KEYS = {
    'square': 'J', 'triangle': 'I', 'circle': 'L|Return', 'cross': 'M|Escape',
    'l1': 'Left Shift', 'r1': 'O', 'l2': '/', 'r2': '.', 'l3': 'Z', 'r3': 'R',
    'options': 'F1|Space', 'touchpad_left': 'Comma|Tab', 'touchpad_right': 'Backspace',
    'up': 'Up|1', 'down': 'Down|2', 'left': 'Left|3', 'right': 'Right|4',
    'move_up': 'W', 'move_down': 'S', 'move_left': 'A', 'move_right': 'D',
    'look_up': 'T', 'look_down': 'G', 'look_left': 'F', 'look_right': 'H',
}


def key_map_spec(keys):
    """A SANCTUARY_KEY_MAP value from {ps4 button: 'Key|Key'} (empty: the button gets no key)."""
    return ','.join(f'{button}={value or "None"}' for button, value in keys.items())


PROFILES = {
    'CUSA00159': {'name': 'Dynasty Warriors 8: Xtreme Legends',
                  'modules': ('libc.prx', 'libSceFios2.prx'),
                  'env': {'SANCTUARY_NGS2_SKIP_UNKNOWN': '1',
                          # The CPU reads a few small render targets (exposure); the copy finishing
                          # one frame later is fine and spares a full GPU wait every frame.
                          'SANCTUARY_DEFERRED_READBACK': '1',
                          'SANCTUARY_STALE_READBACK': '1',
                          'SANCTUARY_DISABLED_OPTIMIZATIONS': str(4096 | 8192),
                          'SANCTUARY_VSYNC': '0',
                          # GitHub #29: a GPU write-tracking fault in a leaf function (0xdc9de0,
                          # index buffer fill at the Ambition base) zeroed its red zone although
                          # the start-up probe found it safe on that PC. Always protect (~2 s).
                          'SANCTUARY_RED_ZONE': '1',
                          # Fire event (Changshan): the CPU refills ~40 particle buffers a frame that a
                          # compute shader wrote; one wide download per frame instead of a GPU wait each.
                          'SANCTUARY_FAULT_DOWNLOAD_KB': '32768',
                          # FSR 3 / frame generation hooks (vk_camera_motion.h, docs/UPSCALER.md).
                          'SANCTUARY_SCENE_LAYOUT': 'dw8xl',
                          # patches/DW8XL.xml widens the game to 1080-line sizes only (run.py adds
                          # 3840x1080); the in-game menu hides the other render resolutions.
                          'SANCTUARY_ALLOWED_RESOLUTIONS': 'native;2560x1080;1920x1200',
                          'SANCTUARY_KEY_MAP': key_map_spec(DW8XL_KEYS)}},
}
# Dynasty Warriors 8: Xtreme Legends Complete Edition (CUSA00365, untested here): the same engine and
# sound code. Without the profile it stopped at an NGS2 effect the runtime skips for CUSA00159
# (custom module 0x12, GitHub #7-#9). The render size and camera patches are CUSA00159's only.
PROFILES['CUSA00365'] = PROFILES['CUSA00159']
DEFAULT = {'name': None, 'modules': ('libc.prx', 'libSceFios2.prx')}


def sfo_values(game):
    """The values of a game folder's param.sfo ({} when it cannot be read)."""
    try:
        from prepare import sfo
        return sfo((Path(game) / 'sce_sys' / 'param.sfo').read_bytes())
    except (OSError, ValueError, ImportError, TypeError):
        return {}


def title_id(game):
    """TITLE_ID of a game folder, or None."""
    return sfo_values(game).get('TITLE_ID')


def game_language(game):
    """Which Steam DLC files suit a game folder (GitHub #58): 'E' (English, French and German), 'J' or
    'T' (traditional Chinese). Each release reads texts in its own encoding and layout only. The
    first letters of the content id are the region: UP America, EP Europe, JP Japan, HP Asia."""
    values = sfo_values(game)
    region, name = str(values.get('CONTENT_ID', ''))[:2], str(values.get('TITLE', ''))
    if region == 'JP':
        return 'J'
    return 'E' if region in ('UP', 'EP') or name and name.isascii() else 'T'


def game_layers(game):
    """The folders /app0 is read from: the game, then the base game under an update read in place
    (SANCTUARY_APP0_LOWER, run.py); an update ships no sce_module of its own."""
    lower = os.environ.get('SANCTUARY_APP0_LOWER')
    return [Path(game)] + ([Path(lower)] if lower and Path(lower).resolve() != Path(game).resolve() else [])


def module_path(game, name):
    """Where a bundled module is: sce_module/, or the folder's root (/app0/dlcldr.prx), or None."""
    for folder in game_layers(game):
        for path in (folder / 'sce_module' / name, folder / name):
            if path.is_file():
                return path
    return None


def profile(game):
    """The profile of a game folder (DEFAULT for unknown games)."""
    values = sfo_values(game)
    found = PROFILES.get(values.get('TITLE_ID') or '', DEFAULT)
    # Only modules the dump actually ships are linked.
    modules = tuple(m for m in found['modules'] if module_path(game, m))
    return {**found, 'modules': modules}
