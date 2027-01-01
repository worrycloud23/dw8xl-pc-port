# NOTICE

DW8XL PC Port
Copyright (C) 2026 DW8XL PC Port contributors

This program is a modified version of **SanctuaryPort** by Cadu Gimenes and contributors
(<https://github.com/CaduGimenes/SanctuaryPort>, v0.7.6, commit `538d1beaa1f8d4e8a8f17c83f260dc5685f0cdf5`),
which is licensed under the GNU General Public License version 2. SanctuaryPort in turn builds on
knack_pc, wipeout_pc, SpartanPort, bbport, shadPS4 and LibOrbisPkg (see its README for credits).

The GPU core in `gpu/shadps4` is from **shadPS4** (<https://github.com/shadps4-emu/shadPS4>, commit
`b4e7ae776071ceb1dd35004577a8719481e1d258`, GPL-2.0-or-later); see `gpu/VENDOR.txt` for the vendored
directories and backported commits. Local changes in that tree are marked with `sanctuary:` comments.

`gpu/shadps4/video_core/renderer_vulkan/vk_checkpoints.{h,cpp}` (GPU crash details) is adapted from
**bloodborne_pc** / bbport (<https://github.com/Supermedo/bloodborne_pc>, commit `17b8264`,
Copyright 2026 bbport contributors, GPL-2.0-or-later). The merging of pending image barriers in
`vk_runtime.cpp` is from shadPS4 pull request #5652.

This program is distributed WITHOUT ANY WARRANTY; see `LICENSE` (GNU GPL v2).
It contains no game data. Dynasty Warriors and Xtreme Legends are trademarks of KOEI TECMO GAMES;
PlayStation and PS4 are trademarks of Sony Interactive Entertainment. This project is not affiliated
with or endorsed by them.

## Changes from SanctuaryPort v0.7.6

As required by section 2(a) of the GPL v2, the files changed from the upstream release are listed
here with the date of the change. Later changes are recorded in the git history of this repository
(which starts from the state described here).

### 2026-11-26 – 2026-11-27
- `scripts/game_profiles.py`: profile for Dynasty Warriors 8: Xtreme Legends (`CUSA00159`).
- `src/runtime_thread.c`: finished guest thread records are freed after join / detached exit
  (the game creates and joins thousands of threads per second).
- `gpu/shadps4/core/libraries/avplayer/avplayer_source.cpp`: looping playback no longer spins at
  end of file after a raw seek (menu video stall, story start hang).
- `gpu/shadps4/shader_recompiler/...` (GCN decoder format table): `S_SETVSKIP`.
- `gpu/shadps4/video_core/texture_cache/`: 1x1 textures are no longer shared between 1D and 2D views.
- `src/runtime_ult.c`: libSceUlt (ulthread create / join) implementation.

### 2026-11-28
- `gpu/shadps4/shader_recompiler/ir/passes/resource_patching_pass.cpp`: sampler `FORCE_DEGAMMA`
  only for 8-bit UNORM and BC1/2/3/7 formats, as on the hardware (dark picture, black/red models).
- `gpu/shadps4/video_core/texture_cache/texture_cache.cpp`: display buffers are not read back
  to guest memory on reuse; `gpu/shadps4/video_core/renderer_vulkan/vk_rasterizer.cpp`,
  `vk_pipeline_cache.cpp`, `vk_presenter.cpp`: diagnostics (`SANCTUARY_DIAG_IMAGES`,
  `SANCTUARY_CAPTURE_PS`, `SANCTUARY_CAPTURE_DISPLAY_PASSES`, `SANCTUARY_MANUAL_INTERP`) and output
  brightness (`SANCTUARY_GAMMA`).
- `src/runtime_ult.c`: ulthreads run on a pool of reused worker threads instead of one new host
  thread each (frame time in large battles).
- `src/runtime_kernel.c`, `src/runtime_rtc.c`, `src/runtime_mutex.c`, `src/import_names.inc`:
  `sceKernelSleep`, `sceRtcTickAddMinutes`, `scePthreadCondSignalto`.
- `src/runtime_savedata.c`: failed save data mounts are logged.
- `gpu/shim/window.cpp`, `gpu/shim/sdl_window.h`, `gpu/shim/sanctuary_settings.h`: the mouse is
  not captured by default, the cursor hides after 3 s without movement, Alt+Enter toggles
  windowed / borderless; `src/runtime_pad.c`: keys pressed with Alt held do not reach the game.
- `build.sh`: works with the vendored third-party libraries (no git submodules).
- New: `launcher/dw8xl_launcher.pyw` (settings launcher), `tools/make_release.py` (release folder
  with DLL licenses), `docs/`, `THIRD_PARTY_NOTICES.md`, this file.
- Removed: the Rust launcher (`launcher-rust/`), Linux / AppImage / Nix packaging, the Windows
  package script, and the Diablo III data files under `assets/` with the tests that used them.
- Renamed for this project: the executables (`dw8xl-runtime.exe`, `dw8xl-gpu-caps.exe`; the
  `sanctuary-play` stub removed), the settings file (`dw8xl.ini`; `sanctuary.ini` is taken over),
  window / menu / gamepad / Vulkan application names, and a new icon (`tools/make_icon.py`).
  Internal identifiers (`SANCTUARY_*` variables, `sanctuary_*` sources) keep upstream's names.
- `scripts/game_profiles.py`: keyboard defaults of the official PC release (`DW8XL_KEYS`).
- `launcher/button_icons/xbox/`: several Xbox button icons, the left stick prompts and the controller
  picture (`pad_picture.dds`) were contributed by dnfwan12 (GitHub #18): the button icons are an
  AI-assisted redraw of a Steam community PC icon mod
  (https://steamcommunity.com/sharedfiles/filedetails/?id=3324691800) based on Xelu's "Free
  Keyboard and Controllers Prompts Pack" (OpenGameArt, CC0); the controller picture was
  AI-generated. The rest
  are drawn by `tools/make_button_icons.py`.
- `launcher/dw8xl_launcher.pyw`: PKG unpacking, key and controller remapping, runtime build with
  a portable MSYS2 (`scripts/toolchain.py`, `scripts/runtime_install.py`), performance and
  diagnostic options (replacing `play.bat`, `perf.bat`, `debug.bat`); `msys2-env.sh` works inside
  that toolchain; `tools/make_release.py` packages the launcher with PyInstaller and the source.
- `gpu/shim/sanctuary_overlay.cpp`: a Windows CJK system font is merged into the in-game menu's
  font (the game's title showed as `?`); the system cursor shows over the menu (`gpu/shim/window.cpp`).

### 2026-11-29
- Temporal upscaling for this game's frame (`docs/UPSCALER.md`): `SANCTUARY_SCENE_LAYOUT=dw8xl`
  hooks in `gpu/shadps4/video_core/renderer_vulkan/vk_rasterizer.cpp`, `vk_camera_motion.cpp`
  (camera from the G-buffer draws' constants), `vk_temporal_upscaler.cpp` (FSR 3 / DLSS before
  the post chain, reversible tonemapped space, FXAA on the result: new shaders
  `host_shaders/upscale_tonemap.comp`, `fxaa.comp` variant), `vk_pipeline_cache.cpp`.
- Object motion vectors: identical draws matched by world position (`motion_history.h`,
  `vk_object_motion.cpp`; test in `tests/test_motion_history.cpp`).
- FSR 3 frame generation with this game's HUD (`vk_frame_generation.cpp`); windows smaller than
  the game's image keep image-size frames (`vk_presenter.cpp`).
- Optional NVIDIA DLSS: `gpu/dlss_bridge` built with a portable MSVC (`scripts/portable_msvc.py`)
  on the player's PC by the launcher (`scripts/dlss_setup.py`), or by `tools/build_dlss_bridge.py`;
  DLSS model choice (`dlss_preset`).
- Frame capture (`vk_frame_capture.cpp`, `core/libraries/videoout/driver.cpp`): more draws per
  pass, recording from one submitted flip to the next (`SANCTUARY_CAPTURE_BY_FLIP`).
- In-game menu and launcher: temporal anti-aliasing (off / FSR 3 / DLSS), sharpness, frame
  generation, object motion, FXAA with temporal AA (`gpu/shim/sanctuary_overlay.cpp`,
  `sanctuary_settings.cpp`, `launcher/dw8xl_launcher.pyw`).
- `src/ngs2/Render.cpp`, `Voice.cpp`: a drained sampler voice keeps reporting its last block's
  `user_data` (story dialogue never closed after opening the menu during speech).
- Hang diagnostics: F10 in the game (`gpu/shim/sanctuary_overlay.cpp`) writes thread stacks with
  names, event flag waiters (`src/runtime_extra.c`), the game's sound stream objects (`src/probe.c`)
  and NGS2 voice state (`src/ngs2/System.cpp`) to the log; `SANCTUARY_NGS2_STREAM_TRACE=1` logs
  the calls on stream voices.

### 2027-01-01
- Removed what this game does not use: the Knack and WipEout profiles and patch files
  (`scripts/game_profiles.py`, `scripts/patches.py`, `patches/`), MediEvil's `r.SetRes` code
  (`src/runtime_extra.c`), `scripts/steam_shortcut.py`, and shadPS4 files that were never compiled
  (listed in `gpu/VENDOR.txt`). `run.py` and `scripts/patches.py` look for `CUSA00159` by default.
