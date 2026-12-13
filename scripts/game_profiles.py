"""Per-game settings, by title id in sce_sys/param.sfo (after bc160201983's MediEvil port).

modules: bundled PRX files linked into the image (link_modules.py), in order; each is looked up in
         sce_module/, then at the root of the game folder (module_path).
env: default environment for the run (run.py); a value already set wins.
"""
import os
from pathlib import Path

# Red-zone protection always: the startup probe sees no overwrite, but a leaf function at
# 0x55c410 keeps pointers below the stack pointer and wrote to address 0 after a GPU write fault.
KNACK_ENV = {'SANCTUARY_NGS2_SKIP_UNKNOWN': '1', 'SANCTUARY_DISABLED_OPTIMIZATIONS': str(4096 | 8192),
             # The engine steps by the real time (48-120 FPS in play, normal speed), so the frame rate
             # limit may go up to the vblank rate; without this run.py took it for a 60 FPS engine.
             'SANCTUARY_VBLANK_HZ': '120', 'SANCTUARY_ENGINE_FPS': '120', 'SANCTUARY_RED_ZONE': '1',
             # The resolution patches of patches/Knack.xml (update 1.10, #6); the other sizes did nothing.
             'SANCTUARY_ALLOWED_RESOLUTIONS': 'native;1440p;3440x1440'}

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
    # WipEout Omega Collection. NpToolkit2 is the game's own PSN toolkit. Red-zone protection
    # always: the startup probe sees no overwrite, but 2048 races run at 0.3 FPS without it (a
    # loop at 0x40ff50 keeps its count below the stack pointer, under the GPU write faults).
    # The engine steps by the time between frames (rdtsc), so it runs at any frame rate: vblank
    # at 240 Hz, and the frame rate limit (launcher, in-game menu) caps it.
    # Vblank stays at the console's 60 Hz: the menu waits one vblank per frame, so a higher
    # rate ran it that many times faster (240 Hz = 4x). The race engine steps by rdtsc, not
    # vblank, so SANCTUARY_ENGINE_FPS=240 + a Frame rate limit above 60 still gets high-FPS races:
    # the frame limit turns on immediate flips, which flip above the vblank rate on demand.
    # SANCTUARY_ALLOWED_RESOLUTIONS: only these built-in sizes have a resolution patch in
    # patches/WipEout_Omega_Collection.xml; the other built-ins are hidden from the in-game menu.
    'CUSA07671': {'name': 'WipEout Omega Collection',
                  'modules': ('libc.prx', 'libSceFios2.prx', 'libSceNpToolkit2.prx'),
                  'env': {'SANCTUARY_RED_ZONE': '1', 'SANCTUARY_ENGINE_FPS': '240',
                          'SANCTUARY_ALLOWED_RESOLUTIONS': 'native;2560x1080;5120x2160'}},
    'CUSA05670': {'name': 'WipEout Omega Collection',
                  'modules': ('libc.prx', 'libSceFios2.prx', 'libSceNpToolkit2.prx'),
                  'env': {'SANCTUARY_RED_ZONE': '1', 'SANCTUARY_ENGINE_FPS': '240',
                          'SANCTUARY_ALLOWED_RESOLUTIONS': 'native;2560x1080;5120x2160'}},
    # Knack (US 1.10, the development target; EU CUSA00006/CUSA00202 untested). NGS2 parameters
    # not implemented yet (none in the first level) are skipped and logged instead of stopping, so a
    # later level plays on with that one effect missing.
    # The draw-preparation workers (prepared resources 4096, prepared draws 8192) read Knack's
    # resource descriptors before the game has written them: gameplay geometry exploded.
    # Vblank 120 Hz: the game steps by elapsed time, so it runs up to 120 FPS at normal speed.
    'CUSA00068': {'name': 'Knack', 'modules': ('libc.prx', 'libSceFios2.prx'), 'env': KNACK_ENV},
    'CUSA00006': {'name': 'Knack', 'modules': ('libc.prx', 'libSceFios2.prx'), 'env': KNACK_ENV},
    'CUSA00202': {'name': 'Knack', 'modules': ('libc.prx', 'libSceFios2.prx'), 'env': KNACK_ENV},
    'CUSA00004': {'name': 'Knack', 'modules': ('libc.prx', 'libSceFios2.prx'), 'env': KNACK_ENV},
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
