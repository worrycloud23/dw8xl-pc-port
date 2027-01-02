#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prepares the game image and starts dw8xl-runtime (Windows and Linux; run.sh wraps it on Linux).

Environment variables (SANCTUARY_GAME_DIR, SANCTUARY_DATA_DIR, SANCTUARY_PATCHES, SANCTUARY_MODS_*,
SANCTUARY_USER_DIR, ...). Extra arguments go to dw8xl-runtime.
The in-game "Apply and restart" runs this script again through SANCTUARY_RESTART_COMMAND;
`--after PID` waits for the previous game process to end first (its GPU device and memory).
"""
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import time

WINDOWS = sys.platform == 'win32'
EXE_SUFFIX = '.exe' if WINDOWS else ''
if WINDOWS:
    import ctypes

PORT = Path(__file__).resolve().parent
_SCRIPTS_DIR = str(PORT / 'scripts')
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
import script_paths  # noqa: E402
script_paths.add_script_paths(PORT / 'scripts')


def fail(message):
    print(message, file=sys.stderr)
    sys.exit(1)


def wait_for(pid):
    if not WINDOWS:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            except PermissionError:
                pass
            time.sleep(0.1)
        return
    kernel32 = ctypes.windll.kernel32
    SYNCHRONIZE = 0x00100000
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if handle:
        kernel32.WaitForSingleObject(handle, 30000)
        kernel32.CloseHandle(handle)


def no_console():
    """Started without a console (the launcher): console programs must not open their own."""
    if not WINDOWS:
        return 0
    return 0 if ctypes.windll.kernel32.GetConsoleWindow() else subprocess.CREATE_NO_WINDOW


def parse_cpu_features(output):
    """Instruction sets `dw8xl-runtime --cpu-features` reports missing ([] when complete)."""
    for line in output.splitlines():
        if line.startswith('CPU: missing '):
            return [name.strip() for name in line[len('CPU: missing '):].split(',') if name.strip()]
    return []


def isa_rewrite_wanted(missing, env):
    """SANCTUARY_ISA_REWRITE=1 forces the ISA rewrite table, 0 disables it; otherwise the CPU decides."""
    policy = env.get('SANCTUARY_ISA_REWRITE')
    if policy in ('0', '1'):
        return policy == '1'
    return bool(missing)


def run_script(name, *args, capture=False, check=True):
    # Inside the packaged launcher executable (PyInstaller) the executable runs scripts itself.
    script = ['--script'] if getattr(sys, 'frozen', False) else []
    command = [sys.executable, *script, str(script_paths.resolve_script(name, PORT / 'scripts')), *map(str, args)]
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}
    if capture:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True,
                                encoding='utf-8', env=env, creationflags=no_console())
        if not check:
            return result.returncode, result.stdout
        if result.returncode:
            sys.exit(result.returncode)
        return result.stdout
    # stdin given: the output handles are passed explicitly (a windowed launcher child would
    # get none otherwise).
    result = subprocess.run(command, stdin=subprocess.DEVNULL, env=env, creationflags=no_console())
    if result.returncode:
        sys.exit(result.returncode)
    return None


def launch_prefix(env):
    """Linux integrations chosen in the launcher: MangoHud is its Vulkan layer (an environment
    variable), GameMode a command that starts the game."""
    if WINDOWS:
        return []
    if env.get('SANCTUARY_LAUNCH_PREFIX'):  # development: e.g. "gdb -q -batch -x script --args"
        import shlex
        return shlex.split(env['SANCTUARY_LAUNCH_PREFIX'])
    if env.get('SANCTUARY_MANGOHUD') == '1':
        env.setdefault('MANGOHUD', '1')
    if env.get('SANCTUARY_GAMEMODE') == '1':
        if gamemode := shutil.which('gamemoderun'):
            return [gamemode]
        print('GameMode: gamemoderun not found, starting without it', flush=True)
    return []


def find_executable(name):
    """bin/ (packaged), else out/ (built with build.sh)."""
    for candidate in (PORT / 'bin' / name, PORT / 'out' / name):
        if candidate.is_file():
            return candidate
    return None


def _dlc_tag(env):
    addcont = env.get('SANCTUARY_ADDCONT_DIR', '')
    if not addcont:
        return 'none'
    first_dir = Path(addcont.split(os.pathsep)[0])
    meta_path = first_dir / '.steam-dlc-meta.json'
    if not meta_path.is_file():
        return 'ps4'
    try:
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
        ver = meta.get('converter_version')
        dw8e = (meta.get('summary') or {}).get('dw8e_used', 0) if isinstance(meta.get('summary'), dict) else 0
        tag = f'v{ver}' if ver is not None else 'steam'
        return f'{tag}+dw8e({dw8e})' if dw8e else tag
    except (OSError, ValueError):
        return 'steam'


def top_health_line(env, graphics, enabled_mods=(), ini=None):
    """Returns the unified top-of-log health line printed before preparation scripts run."""
    os_name = f'{platform.system()}-{platform.release()}'
    ini_map = ini if ini is not None else {}
    res = graphics.get('render_resolution', 'native')
    out_res = ini_map.get('output_res') or '1920x1080'
    aa = ini_map.get('temporal_aa') or 'off'
    upd = 'on' if env.get('SANCTUARY_PATCH_DIR') else 'off'
    mods_list = list(enabled_mods)
    mods_text = f'{len(mods_list)} ({", ".join(mods_list)})' if mods_list else '0'
    return (f'Health: os={os_name} | res={res} out={out_res} aa={aa} | '
            f'update={upd} | mods={mods_text} | dlc={_dlc_tag(env)}')


def startup_summary(env, graphics, applied_patches=(), enabled_mods=(), ini=None):
    """Returns a concise single-line launch health summary for run.log."""
    os_name = f'{platform.system()}-{platform.release()}'
    ini_map = ini if ini is not None else {}
    res = graphics.get('render_resolution', 'native')
    out_res = ini_map.get('output_res') or '1920x1080'
    aa = ini_map.get('temporal_aa') or 'off'
    fps = env.get('SANCTUARY_ENGINE_FPS') or graphics.get('engine_fps', '60')
    mods_list = list(enabled_mods)
    mods_text = f'{len(mods_list)} ({", ".join(mods_list)})' if mods_list else '0'
    return (f'Summary: os={os_name} | res={res} out={out_res} aa={aa} fps={fps} | '
            f'patches={len(list(applied_patches))} | mods={mods_text} | dlc={_dlc_tag(env)}')


def port_version():
    """The release's tag (Runtime/VERSION, written by tools/make_release.py); from git in a
    source checkout."""
    script_paths.add_script_paths(PORT / 'scripts')
    import port_version as pv
    return pv.get_version(PORT, include_source_tag=True)


def main():
    args = sys.argv[1:]
    if len(args) >= 2 and args[0] == '--after':
        wait_for(int(args[1]))
        args = args[2:]
    # As run.sh: relative paths (SANCTUARY_GAME_DIR, SANCTUARY_DATA_DIR, fsr4_shaders/) are from the port.
    os.chdir(PORT)
    try:
        print(f'DW8XL PC Port {port_version()}', flush=True)
    except OSError:
        # The output we were given is gone (a restart from an older runtime handed on its log
        # pipe): carry on without console output rather than stop.
        sys.stdout = sys.stderr = open(os.devnull, 'w', encoding='utf-8')
    env = os.environ
    caller_env = set(os.environ)  # what the caller set, before dw8xl.ini and profiles add theirs
    data = Path(env.get('SANCTUARY_DATA_DIR', PORT))
    out = data / 'out'
    out.mkdir(parents=True, exist_ok=True)
    # Debugging: SANCTUARY_* settings from <data>/debug_env.txt (KEY=VALUE lines), which the
    # launcher would otherwise not pass on. Counted as set by the caller.
    debug_env = data / 'debug_env.txt'
    if debug_env.is_file():
        # Notepad may save with a byte order mark (UTF-8) or as UTF-16 ("Unicode").
        raw = debug_env.read_bytes()
        text = raw.decode('utf-16') if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else \
            raw.decode('utf-8-sig', errors='replace')
        for line in text.splitlines():
            key, sep, value = line.strip().partition('=')
            if sep and key.startswith('SANCTUARY_'):
                env[key] = value
                caller_env.add(key)
                print(f'Debug setting from {debug_env.name}: {key}={value}', flush=True)
    # GitHub #15: one round of AMD tests, a single debug_env.txt line SANCTUARY_AMD_TEST=1..8 per
    # run instead of several settings. 1: as shipped (scene clean-up on); 2-4: clean-up off and one
    # suspect changed (NVIDIA's shader paths, full barriers, GCN log2/exp2 results); 5: clean-up
    # off, F11 statistics and the per-draw check of the scene colour.
    amd_tests = {
        '1': {},
        '2': {'SANCTUARY_SANITIZE_SCENE': '0', 'SANCTUARY_SAME_SPIRV': '1'},
        '3': {'SANCTUARY_SANITIZE_SCENE': '0', 'SANCTUARY_FULL_BARRIERS': '1'},
        '4': {'SANCTUARY_SANITIZE_SCENE': '0', 'SANCTUARY_STRICT_LOG_EXP': '1'},
        '5': {'SANCTUARY_SANITIZE_SCENE': '0', 'SANCTUARY_DIAG_STATS': '1',
              'SANCTUARY_DIAG_DRAWS': '1'},
        # Round 2: the heat-haze effect ps f7cec8557a910366 put every bad texel in the scene.
        # 6: its alpha clamped to 0..1; 7: alpha and RGB clamped; 8: as 7 with the clean-up on.
        '6': {'SANCTUARY_SANITIZE_SCENE': '0', 'SANCTUARY_CLAMP_PS': 'f7cec8557a910366',
              'SANCTUARY_CLAMP_PS_MODE': '1'},
        '7': {'SANCTUARY_SANITIZE_SCENE': '0', 'SANCTUARY_CLAMP_PS': 'f7cec8557a910366',
              'SANCTUARY_CLAMP_PS_MODE': '2'},
        '8': {'SANCTUARY_CLAMP_PS': 'f7cec8557a910366', 'SANCTUARY_CLAMP_PS_MODE': '2'},
    }
    amd_test = env.get('SANCTUARY_AMD_TEST', '').strip()
    if amd_test in amd_tests:
        for key, value in amd_tests[amd_test].items():
            env[key] = value
            caller_env.add(key)
        settings = ' '.join(f'{k}={v}' for k, v in amd_tests[amd_test].items()) or 'defaults'
        print(f'AMD test {amd_test}: {settings}', flush=True)
    # Older names of the settings file (upstream's gow3.ini and sanctuary.ini) are taken over.
    for old_name in ('sanctuary.ini', 'gow3.ini'):
        if not (data / 'dw8xl.ini').exists() and (data / old_name).is_file():
            (data / old_name).rename(data / 'dw8xl.ini')
    env.setdefault('SANCTUARY_CONFIG', str(data / 'dw8xl.ini'))
    # Values this script derived on the previous start ("Apply and restart" inherits them) are
    # derived again from the new options.
    for key in env.pop('SANCTUARY_DERIVED', '').split(','):
        env.pop(key, None)
    derived = []
    script_paths.add_script_paths(PORT / 'scripts')
    import graphics_options
    try:
        import discord_presence
    except Exception:
        discord_presence = None
    import mods
    import patches
    # The enabled mods' patch files: their "Resolution Patch - <size>" entries are render resolutions too
    # (the launcher and the in-game menu list them; SANCTUARY_EXTRA_RESOLUTIONS tells the game).
    mods_dir = env.get('SANCTUARY_MODS_DIR', data / 'mods')
    mods_config = env.get('SANCTUARY_MODS_CONFIG', data / 'mods.json')
    mods_enabled = env.get('SANCTUARY_MODS_ENABLED', '1') != '0'
    mods_game = env.get('SANCTUARY_GAME_DIR', PORT.parent / 'CUSA00159')
    mod_patch_files = mods.enabled_patch_files(mods_dir, mods_config, mods_enabled, mods_game)
    mod_texture_dirs = []
    mod_addcont_dir = None
    enabled_mod_names = []
    mod_manifest = out / 'linkdata-mods.txt'
    if mods_enabled:
        _, _, mod_winners = mods.read_config(mods_config)
        enabled_mod_names = mods.selected(mods_dir, mods_config, mods_game)
        mod_texture_dirs = mods.prepare_texture_packs(
            mods_dir, enabled_mod_names, out / 'mod-texture-winners', mod_winners, mods_game)
        if mod_texture_dirs:
            print(f'Mods: {len(mod_texture_dirs)} texture pack(s)', flush=True)
        ld_count, _ = mods.write_linkdata_manifest(
            mods_dir, enabled_mod_names, mod_manifest, mod_winners,
            game_dir=mods_game, table_out_dir=out / 'mod-tables',
        )
        if ld_count:
            env['SANCTUARY_LINKDATA_MODS'] = str(mod_manifest.resolve())
            derived.append('SANCTUARY_LINKDATA_MODS')
            print(f'Mods: {ld_count} LINKDATA slot override(s)', flush=True)
        else:
            env.pop('SANCTUARY_LINKDATA_MODS', None)
        ac_count, mod_addcont_dir = mods.prepare_addcont_dir(
            mods_dir, enabled_mod_names, out / 'mod-addcont', mod_winners)
        if ac_count:
            print(f'Mods: {ac_count} add-on DLC pack(s)', flush=True)
    else:
        mod_manifest.unlink(missing_ok=True)
        env.pop('SANCTUARY_LINKDATA_MODS', None)
    extra_resolutions = [s for s in patches.resolution_names(mod_patch_files) if s not in graphics_options.RESOLUTIONS]
    env['SANCTUARY_EXTRA_RESOLUTIONS'] = ';'.join(extra_resolutions)
    derived.append('SANCTUARY_EXTRA_RESOLUTIONS')
    graphics, reverted = graphics_options.prepare(env['SANCTUARY_CONFIG'], out / 'graphics_state.json', extra_resolutions)
    if reverted:
        print('Graphics: the last restart never reached the game; previous options restored', flush=True)
    for key, value in graphics_options.environment(graphics).items():  # the environment wins (A/B tests)
        if key not in env:
            env[key] = value
            derived.append(key)  # else "Apply and restart" would keep the old value
    if not env.get('SANCTUARY_FSR411_DIR') and not (PORT / 'fsr4_411').is_dir() and (data / 'fsr4_411').is_dir():
        env['SANCTUARY_FSR411_DIR'] = str(data / 'fsr4_411')

    probe = Path(env['SANCTUARY_PROBE']) if env.get('SANCTUARY_PROBE') else find_executable('dw8xl-runtime' + EXE_SUFFIX)
    if not probe or not probe.is_file():
        fail(f'dw8xl-runtime{EXE_SUFFIX} not found: build it with build.sh or use a packaged build.')
    # Development builds run from the MSYS2 tree: its CLANG64 DLLs (SDL3, FFmpeg, ...).
    if WINDOWS and not (probe.parent / 'SDL3.dll').is_file():
        clang64 = Path(env.get('MSYS2_ROOT', r'C:\msys64')) / 'clang64' / 'bin'
        if clang64.is_dir():
            env['PATH'] = f'{clang64}{os.pathsep}{env.get("PATH", "")}'
    # Instruction sets this CPU lacks (MOVBE, BMI1, LZCNT): the ISA rewrite covers them; exit 20
    # is a set nothing covers.
    features = subprocess.run([str(probe), '--cpu-features'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              text=True, creationflags=no_console())
    if features.returncode == 20:
        print(features.stdout, end='', flush=True)
        sys.exit(20)
    missing = parse_cpu_features(features.stdout)

    # Button icons (GitHub #13): dw8xl.ini glyph_style = auto (the connected gamepad), xbox or
    # playstation. Xbox icons are textures drawn over the game's (tools/make_button_icons.py).
    import gamepad
    choice = env.get('SANCTUARY_GLYPH_STYLE') or \
        graphics_options.read_ini(env['SANCTUARY_CONFIG']).get('glyph_style', 'auto')
    probe_output = ''
    if choice == 'auto':
        try:
            probe_output = subprocess.run([str(probe), '--gamepad'], stdin=subprocess.DEVNULL,
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                          timeout=15, creationflags=no_console()).stdout
        except (OSError, subprocess.TimeoutExpired):
            pass
    style, _, pad_name = gamepad.resolve(choice, probe_output)
    variant = ''
    if style == 'xbox':
        import button_icons
        icons = out / 'button_icons'
        try:
            variant = env.get('SANCTUARY_GLYPH_VARIANT') or \
                graphics_options.read_ini(env['SANCTUARY_CONFIG']).get('glyph_variant', '')
            custom = Path(env['SANCTUARY_CONFIG']).parent / 'button_icons' / 'xbox_custom'
            count = button_icons.build(icons, env.get('SANCTUARY_PAD_MAP', ''), variant, custom)
        except OSError as error:
            print(f'Button icons: {error}', flush=True)
            count = 0
        if count:
            packs = env.get('SANCTUARY_TEXTURE_PACKS')
            env['SANCTUARY_TEXTURE_PACKS'] = os.pathsep.join(p for p in (str(icons), packs) if p)
        else:
            style = 'playstation'
    print(f'Button icons: {"xbox" if style == "xbox" else "playstation"}'
          + (f', {variant} style' if style == 'xbox' and variant else '')
          + (f' ({pad_name})' if pad_name else ''), flush=True)
    if mod_texture_dirs:
        existing_packs = env.get('SANCTUARY_TEXTURE_PACKS')
        env['SANCTUARY_TEXTURE_PACKS'] = os.pathsep.join(
            p for p in (existing_packs, *(str(Path(d).resolve()) for d in mod_texture_dirs)) if p)
        derived.append('SANCTUARY_TEXTURE_PACKS')

    game = Path(env.get('SANCTUARY_GAME_DIR', PORT.parent / 'CUSA00159'))
    if not (game / 'eboot.bin').is_file():
        fail(f'No eboot.bin in {game} (set SANCTUARY_GAME_DIR).')
    base_game = game  # the dump itself, also when an update is laid over it below
    update_view = None
    layers = [game]  # where game files are looked up, the update first

    def run_mods(folder):
        return Path(run_script('mods.py', folder, '--out', out,
                               '--mods-dir', env.get('SANCTUARY_MODS_DIR', data / 'mods'),
                               '--config', env.get('SANCTUARY_MODS_CONFIG', data / 'mods.json'),
                               '--enabled', env.get('SANCTUARY_MODS_ENABLED', '1'), capture=True).strip())

    def combined_view():
        nonlocal game, update_view, layers
        try:
            update_view = game_update.create_view(base_game, env['SANCTUARY_PATCH_DIR'], out)
        except (ValueError, OSError) as error:
            fail(str(error))
        game, layers = update_view, [update_view]
        env.pop('SANCTUARY_APP0_LOWER', None)
        print(f'Game and update combined from {env["SANCTUARY_PATCH_DIR"]}', flush=True)

    if env.get('SANCTUARY_PATCH_DIR'):
        import game_update
        if env.get('SANCTUARY_UPDATE_VIEW') == '1':
            combined_view()
        else:
            # GitHub #22: the runtime reads the update over the game, so nothing is copied, on any
            # drive (exFAT/FAT32 copied ~27 GB per start) or across drives.
            try:
                game = game_update.layered(base_game, env['SANCTUARY_PATCH_DIR'], out)
            except (ValueError, OSError) as error:
                fail(str(error))
            layers = [game, Path(base_game).resolve()]
            env['SANCTUARY_APP0_LOWER'] = str(layers[1])
            print(f'Game and update read in place from {env["SANCTUARY_PATCH_DIR"]}', flush=True)
    original_game = game.resolve()
    game = run_mods(game)
    mod_view = game if game.resolve() != original_game else None
    if mod_view and update_view is None and env.get('SANCTUARY_APP0_LOWER'):
        # Mods build one folder from one source: they get the combined game and update.
        shutil.rmtree(mod_view, ignore_errors=True)
        combined_view()
        original_game = game.resolve()
        game = run_mods(game)
        mod_view = game if game.resolve() != original_game else None
    try:
        print(top_health_line(env, graphics, enabled_mod_names,
                              graphics_options.read_ini(env['SANCTUARY_CONFIG'])), flush=True)
        run_script('prepare.py', game, '--out', out)
        run_script('link_libc.py', game, '--out', out)
        import game_profiles
        profile = game_profiles.profile(game)
        if profile['name']:
            print(f'Game profile: {profile["name"]} ({", ".join(profile["modules"])})', flush=True)
        for name, value in profile.get('env', {}).items():
            # The profile overrides dw8xl.ini's graphics options; the caller's environment wins.
            if name not in caller_env:
                env[name] = value
        run_script('link_modules.py', game, '--out', out, '--modules', *profile['modules'])
        if WINDOWS:  # function starts for the loader's red-zone protection (src/redzone.cpp)
            run_script('function_starts.py', game, '--out', out, '--modules', *profile['modules'])
        # A failed rewrite prints its reason and the game starts without the table.
        isa_args = []
        if isa_rewrite_wanted(missing, env):
            code, output = run_script('isa_rewrite.py', out / 'boot-linked.bin', '--out', out,
                                      capture=True, check=False)
            print(output, end='', flush=True)
            if code == 0:
                isa_args = ['--isa-rewrite', str(out / 'isa-rewrite.bin')]
        run_script('content_profile.py', game, '--out', out, '--sku', env.get('SANCTUARY_CONTENT_SKU', 'full'))
        # Add-ons installed beside the game, as <game folder>/../addcont/<TITLE_ID>/<label>.
        title = game_profiles.title_id(game)
        # Also where the launcher installs add-on PKGs (Games/PS4/addcont in the home folder; on
        # Windows older launchers resolved it against their own folder, GitHub #13): add-ons
        # installed there were checked in the launcher but never reached the game.
        addcont_roots = []
        for root in (Path(base_game).resolve().parent / 'addcont',
                     Path.home() / 'Games' / 'PS4' / 'addcont',
                     PORT / 'Games' / 'PS4' / 'addcont',
                     Path.cwd() / 'Games' / 'PS4' / 'addcont'):
            if root.is_dir() and root.resolve() not in [r.resolve() for r in addcont_roots]:
                addcont_roots.append(root)
        titles = [title] if title else []
        # Every such folder counts (the runtime lists the labels of all of them, os.pathsep between
        # folders): a player's add-ons can sit under different title IDs (GitHub #21).
        if 'SANCTUARY_ADDCONT_DIR' not in env:
            found = []
            for addcont_root in addcont_roots:
                for candidate in titles:
                    addcont = addcont_root / candidate
                    if addcont.is_dir() and addcont.resolve() not in [f.resolve() for f in found]:
                        found.append(addcont)
                        print(f'Add-ons: {addcont}', flush=True)
                if found:
                    break
            if found:
                env['SANCTUARY_ADDCONT_DIR'] = os.pathsep.join(str(f) for f in found[:1])
        if mod_addcont_dir:
            existing_ac = [p for p in env.get('SANCTUARY_ADDCONT_DIR', '').split(os.pathsep) if p]
            mod_ac_str = str(mod_addcont_dir.resolve())
            if mod_ac_str not in existing_ac:
                existing_ac.append(mod_ac_str)
            env['SANCTUARY_ADDCONT_DIR'] = os.pathsep.join(existing_ac)

        from patches import game_profile_for, patch_requirements, patch_status, selected_patches
        profile = game_profile_for(game)
        engine_fps, frame_rates = 60, False
        applied = []
        # The window shows the game's icon (BMP: the format SDL loads without extra libraries); on
        # Linux the launcher's own icon (the AppImage ships the one chosen when it was built) and
        # an application id the desktop entry matches, so the shell shows the same icon.
        icon_file = game / 'sce_sys' / 'icon0.png'
        if not WINDOWS:
            # An application id the desktop entry matches; the launcher icon belongs to the port.
            env.setdefault('SDL_APP_ID', 'dw8xl')
            if (PORT / 'launcher' / 'dw8xl.png').is_file():
                icon_file = PORT / 'launcher' / 'dw8xl.png'
        try:
            from PIL import Image
            with Image.open(icon_file) as icon:
                icon.convert('RGBA').resize((64, 64), Image.LANCZOS).save(out / 'window_icon.bmp')
            env.setdefault('SANCTUARY_WINDOW_ICON', str(out / 'window_icon.bmp'))
        except (ImportError, OSError):
            pass
        # FSR 3 / DLSS: the render scale is dw8xl.ini preset (launcher, in-game menu; 0 = native
        # anti-aliasing). Linear image readbacks fix its corrupted textures.
        env.setdefault('SANCTUARY_READBACK_LINEAR', '1')
        patch_xml = profile[1] if profile else None
        mod_params = {}
        if profile and mod_patch_files:
            # The built-in patches plus the enabled mods' (the same file for the selection and the notes).
            patch_xml = patches.merge_patch_files(profile[1], mod_patch_files, out / 'patches-merged.xml')
        if profile:
            names = selected_patches(patch_xml, profile[2], env.get('SANCTUARY_PATCHES', ''), env.get('SANCTUARY_PATCHES_ONLY') == '1')
            # A mod's patches that are on by default (isEnabled) stay on when the launcher chose the list.
            names += [n for n in patches.default_enabled(mod_patch_files, profile[2]) if n not in names]
            # dw8xl.ini decides the resolution and frame rate patches (in-game menu, launcher).
            names = graphics_options.patch_names(names, graphics)
            # DW8XL (patches/DW8XL.xml): wider sizes of 1080 lines only (21:9, 32:9). The GPU stretches
            # the game's 16:9 scene viewports to them and centers its 16:9 HUD and menus
            # (SANCTUARY_WIDE_VIEWPORT, below); other sizes are not supported.
            dw8_wide = dw8_tall = None
            dw8 = profile[3].startswith('Dynasty Warriors 8')
            if dw8:
                # The in-game menu offers 2560x1080 (game_profiles) and 32:9 too.
                if '3840x1080' not in extra_resolutions:
                    extra_resolutions = extra_resolutions + ['3840x1080']
                    env['SANCTUARY_EXTRA_RESOLUTIONS'] = ';'.join(extra_resolutions)
                size = graphics_options.resolution_size(graphics['render_resolution'])
                if size and size[1] == 1080 and size[0] > 1920:
                    dw8_wide = size[0]
                elif size == (1920, 1200):
                    # 16:10 (beta): the patch also writes the heights (tall_height); the 2D stays
                    # in 1080 lines, centered (SANCTUARY_TALL_VIEWPORT, below).
                    dw8_tall = size[1]
                else:
                    names = [n for n in names if not n.startswith(graphics_options.RESOLUTION_PREFIX)]
            # DW8XL: dw8xl.ini camera_distance (launcher Display page) pulls the battle camera back.
            # camera_steady (on by default) keeps it from shaking after the character stops.
            # fire_shadow_fix (on by default) keeps the shadows of fires from flickering.
            if dw8:
                dw8_ini = graphics_options.read_ini(env['SANCTUARY_CONFIG'])
                names = graphics_options.camera_distance_names(names, dw8_ini)
                names = graphics_options.steady_camera_names(names, dw8_ini)
                names = graphics_options.fire_shadow_names(names, dw8_ini)
                names = graphics_options.soldier_names(names, dw8_ini)
            mod_params = mods.enabled_patch_params(mods_dir, mods_config, mods_enabled, mods_game)
            available = patches.available_patches(patch_xml, profile[2])
            available |= patches.parameterised_available(patch_xml, profile[2], mod_params)
            frame_rates = any(n.startswith(graphics_options.FPS_PREFIX) for n in available)
            # A render size given freely in dw8xl.ini (render_resolution=1700x956) is the
            # parameterised patch with values from its formula.
            presets = patches.preset_choices(patch_xml, profile[2])
            names = graphics_options.restrict_to_available(
                names, available | graphics_options.free_value_names(names, presets))
            # The game lists such a size with the mods' ones, so its menu and window keep it.
            resolution = graphics['render_resolution']
            if f'{graphics_options.RESOLUTION_PREFIX} - {resolution}' in names and \
                    resolution not in graphics_options.resolutions(extra_resolutions):
                env['SANCTUARY_EXTRA_RESOLUTIONS'] = ';'.join(extra_resolutions + [resolution])
            env['SANCTUARY_PATCHES'] = ';'.join(names)
            env['SANCTUARY_PATCHES_ONLY'] = '1'
        # The choices that are one parameterised patch (the render size, the camera distance) go to
        # patches.py as that patch plus its values; SANCTUARY_PATCHES keeps the choices' names.
        patch_values, chosen_as = {}, {}
        run_names = env.get('SANCTUARY_PATCHES', '')
        if profile:
            run_names, patch_values, chosen_as = graphics_options.with_values(names, presets)
            for key, value in mod_params.items():
                patch_values.setdefault(key, value)
            run_names = ';'.join(run_names)
        (out / 'patch_status.json').unlink(missing_ok=True)
        run_script('patches.py', '--out', out, '--extra', run_names, '--game-dir', game,
                   *[arg for key, value in sorted(patch_values.items()) for arg in ('--param', f'{key}={value}')],
                   '--patches-dir', env.get('SANCTUARY_PATCHES_DIR', data / 'patches'),
                   '--patches-config', env.get('SANCTUARY_PATCHES_CONFIG', data / 'patches.json'),
                   *[arg for f in mod_patch_files for arg in ('--mod-patches', f)])
        if profile:
            # Only the patches found in this eboot.bin count: a frame rate patch that was skipped
            # leaves the engine at 60 FPS, and the notes' memory and VBlank needs follow the same list.
            status = patch_status(out) or {}
            dmem, vblank = patch_requirements(patch_xml, status.get('applied', []), profile[2], patch_values)
            # By the choices' names ("Resolution Patch - 1440p"), as before the values were parameters.
            applied = [chosen_as.get(n, n) for n in status.get('applied', [])]
            for key, value in (('SANCTUARY_WIDE_VIEWPORT', dw8_wide and f'1920:{dw8_wide}'),
                               ('SANCTUARY_TALL_VIEWPORT', dw8_tall and f'1080:{dw8_tall}')):
                if value and graphics_options.RESOLUTION_PATCH in status.get('applied', []) and key not in env:
                    env[key] = value
                    derived.append(key)
            engine_fps = graphics_options.applied_engine_fps(applied)
            for key, value in (('SANCTUARY_DMEM_MB', dmem), ('SANCTUARY_VBLANK_HZ', vblank)):
                if value and key not in env:
                    env[key] = str(value)
                    derived.append(key)
        if 'SANCTUARY_VBLANK_HZ' not in env:
            env['SANCTUARY_VBLANK_HZ'] = '60'
            derived.append('SANCTUARY_VBLANK_HZ')
        # Without the frame rate patch the engine steps 1/60 s per frame: the present thread must
        # not flip faster (sanctuary_graphics.h PresentLimit), or the game speeds up. A game whose
        # engine steps by the real time (its profile sets the rate) keeps the profile's.
        if 'SANCTUARY_ENGINE_FPS' not in env:
            env['SANCTUARY_ENGINE_FPS'] = str(engine_fps)
            derived.append('SANCTUARY_ENGINE_FPS')
        engine_fps = int(env['SANCTUARY_ENGINE_FPS'])
        print(f'Engine frame rate: {engine_fps} FPS'
              + ('' if engine_fps > 60 or graphics['engine_fps'] == '60' or not frame_rates else
                 ' (the frame rate patch was not found in this eboot.bin)'), flush=True)
        env['SANCTUARY_DERIVED'] = ','.join(derived)
        # The guest memory pool is committed in full at start: a resolution patch above 1080p
        # can need more than 16 GB of RAM, and the game then closes when the page file cannot grow.
        import guest_memory
        if warning := guest_memory.memory_warning(env.get('SANCTUARY_DMEM_MB'), guest_memory.physical_memory_mb(),
                                                  env.get('SANCTUARY_STREAM_MEMORY', 'cached')):
            print(warning, flush=True)

        # The in-game restart starts this script again once this process is gone.
        # GPU caches (shaders, pipelines) beside the saves; read before main(), so set here.
        user_dir = Path(env.get('SANCTUARY_USER_DIR', data / 'user')).resolve()
        user_dir.mkdir(parents=True, exist_ok=True)
        env.setdefault('SANCTUARY_GPU_USER_DIR', str(user_dir))
        from save_backup import backup
        try:
            if made := backup(user_dir):
                print(f'Saves backed up to {made}', flush=True)
        except OSError as error:
            print(f'Save backup failed, starting anyway: {error}', flush=True)
        this = ['--run'] if getattr(sys, 'frozen', False) else [str(Path(__file__).resolve())]
        # Windows: the probe starts the new launch and ends, so it waits for this process. Linux:
        # the probe replaces itself with the new launch while this process still waits for it.
        after = ['--after', str(os.getpid())] if WINDOWS else []
        restart = [sys.executable, *this, *after, *args]
        env['SANCTUARY_RESTART_COMMAND'] = subprocess.list2cmdline(restart) if WINDOWS else shlex.join(restart)
        command = [*launch_prefix(env), str(probe), str(out / 'boot-linked.bin'), '--content-profile', str(out / 'content.bin'),
                   '--patches', str(out / 'patches.bin'), '--app0', str(game),
                   '--user', str(user_dir),
                   '--timeout', env.get('SANCTUARY_TIMEOUT', '0'), *isa_args, *args]
        print(startup_summary(env, graphics, applied, enabled_mod_names,
                              graphics_options.read_ini(env['SANCTUARY_CONFIG'])), flush=True)
        # No stdin: an inherited pipe (shells such as Git Bash) cost the game its console output.
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, creationflags=no_console())
        presence = None
        try:
            try:
                presence = discord_presence.Presence(pid=process.pid) if discord_presence else None
            except (OSError, RuntimeError):
                print('Discord presence unavailable; the game will continue', flush=True)
            return process.wait()
        finally:
            if presence:
                presence.close()
    finally:
        if mod_view:
            shutil.rmtree(mod_view, ignore_errors=True)
        if update_view:
            game_update.remove_view(update_view)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
