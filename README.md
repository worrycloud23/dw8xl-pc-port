<p align="center">
  <img src="launcher/dw8xl.png" width="96" alt="DW8XL PC Port icon">
</p>

<h1 align="center">DW8XL PC Port</h1>

<p align="center">
  An unofficial native PC runtime for the PS4 release of <i>Dynasty Warriors 8: Xtreme Legends</i>
</p>

<p align="center">
  <b>English</b> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img alt="License: GPL v2" src="https://img.shields.io/badge/license-GPL--2.0-blue">
  <img alt="Platform: Windows x64" src="https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-lightgrey">
  <img alt="Graphics: Vulkan 1.3" src="https://img.shields.io/badge/graphics-Vulkan%201.3-red">
</p>

---

> [!IMPORTANT]
> This repository contains **source code only**. It does not contain and will never distribute game
> files, system firmware, keys, or any data derived from them. You need a legitimate copy of the game
> and must dump the decrypted files from **your own** PS4 (see [docs/GAME_FILES.md](docs/GAME_FILES.md)).
> This project is not affiliated with or endorsed by KOEI TECMO, Omega Force or Sony Interactive
> Entertainment; the game's name is used only to describe compatibility.

## Overview

DW8XL PC Port runs the PS4 game's own executable natively on x86-64 Windows. PS4 system libraries
are reimplemented at a high level (HLE), and the game's GCN shaders are translated to Vulkan.
It builds on [SanctuaryPort](https://github.com/CaduGimenes/SanctuaryPort) (native runtime) and
[shadPS4](https://github.com/shadps4-emu/shadPS4) (GPU and shader recompiler core).

### Highlights

- **Native execution**: no CPU emulation; large battles run at the game's 60 FPS.
- **Launcher**: unpack your own PKG, pick display, keyboard and controller settings, build the runtime
  from source; ships as a single folder with no installation.
- **Keyboard and mouse** with the official PC release's default layout; remappable keys and controller buttons.
- **Temporal anti-aliasing** with AMD FSR 3.1 (most recent GPUs) or NVIDIA DLSS (RTX, optional),
  using motion vectors for the camera and for every character.
- **Frame generation** with FSR 3 (60 → ~120 FPS on high refresh rate displays).
- **In-game settings menu** (`Insert`), borderless / windowed / exclusive fullscreen, FXAA, RCAS sharpening.
- **DLC & mod system**: unpacked PS4 DLC and launcher Steam DLC conversion (costumes, weapons, mounts, base buildings, maps, music); non-destructive mod manager (`LINKDATA0..3` slot overrides, `textures/*.dds`, `patches/*.xml`, loose files, conflict checks). See [docs/MODDING.md](docs/MODDING.md) and the AI Agent Skill at [`skills/dw8xl-modding/SKILL.md`](skills/dw8xl-modding/SKILL.md).

## Status

| | |
| --- | --- |
| Tested release | Hong Kong / Chinese `CUSA00159`, base game 1.00 |
| Platform | Windows 10/11 x64, Vulkan 1.3 GPU (tested on an RTX 3060 Laptop GPU) |
| Working | Story, battles, saving and loading, movies, audio, controllers |
| Not implemented | Online features (PSN leaderboards, TUS), share / streaming, the built-in browser |

Other regions are untested and may need their own profile in [`scripts/game_profiles.py`](scripts/game_profiles.py).

## Getting started

The release is a self-contained folder; no Python, compiler or other dependency is needed.
The launcher follows the Windows display language (English or Chinese); switch it at the top right
(**语言 / Language**).

1. Run `DW8XL.exe` (the launcher).
2. **Game** tab: select your decrypted game folder, or use **Unpack game PKG…** with a fake PKG made from
   your own console. **DLC folder (optional)**: choose the `addcont` folder or the `<TITLE_ID>` folder inside
   it (e.g. `CUSA00159`), and the line below shows how many DLC it found. The DLC must already be
   unpacked — PKG files are encrypted — and each one is a subfolder named with its 16-character label.
3. If the release has no runtime (`Runtime\bin` is empty), open **Build runtime** and click
   **Build and install the runtime**. The launcher downloads a portable MSYS2 toolchain (~1.5 GB, kept in
   `UserData\toolchain`, nothing is installed system-wide) and compiles the bundled source.
4. Adjust settings on the **Display**, **Keyboard** and **Controller** tabs, then click **▶ Play**.

Settings are stored in `UserData\dw8xl.ini`; the in-game menu edits the same file.

### Default controls

| Action | Key |
| --- | --- |
| Move / camera | `W` `A` `S` `D` / `T` `F` `G` `H` |
| Normal / charge attack | `J` / `I` |
| Musou / awakening | `L` / `R` |
| Jump / guard | `M` / `Left Shift` |
| Switch weapon / call horse / map | `O` / `/` / `.` |
| Pause / info screen | `,` / `F1` |
| Bodyguard orders (D-pad) | Arrow keys |
| Confirm / back in menus | `Enter` / `Esc` |

| Shortcut | Function |
| --- | --- |
| `Alt+Enter` | Toggle windowed / borderless fullscreen |
| `Insert` or controller `LT` + right stick click | Settings menu (includes *Quit game*) |
| `Alt+F4` | Quit |

## Graphics enhancements

| Feature | Description |
| --- | --- |
| Temporal anti-aliasing | FSR 3.1 or DLSS at native 1080p, before the game's post-processing |
| Character motion vectors | Tell FSR 3 / DLSS how each character moves (less shimmering and ghosting in crowds) |
| Frame generation | FSR 3 inserts a frame between two real ones; needs temporal AA and a 120 Hz+ display |
| FXAA | Can be combined with FSR 3 / DLSS to further smooth thin glowing edges |

DLSS needs NVIDIA's files, which NVIDIA's license keeps out of this project's downloads: the
launcher's **Download and install DLSS** (Build runtime page) fetches them from NVIDIA's GitHub
repository and builds the bridge on your PC (a GitHub mirror can be chosen). The DLSS model (default,
K, J, M, L) is chosen in the launcher or the in-game menu. Technical details: [docs/UPSCALER.md](docs/UPSCALER.md).

### Performance and experimental options

| Option | Default | Description |
| --- | --- | --- |
| `split_submit` | on | Recorded work goes to the GPU every 500 draws, so it starts on the first part of a frame while the CPU records the rest. Set `split_submit=0` in `UserData\dw8xl.ini` (or turn off *Split GPU submissions (experimental)* in the in-game menu, or set `SANCTUARY_SPLIT_SUBMIT=0`) if a scene flickers or shows corrupted triangles. |
| `SANCTUARY_STREAMOUT=1` | off | Experimental: runs the geometry shader stream-out (the fire particles) as Vulkan transform feedback instead of skipping those draws. Costs about 10 FPS. Environment variable only. |
| `glyph_style` | auto | Button icons in the game: `auto` shows Xbox icons while an Xbox-style controller is connected, `xbox` always, `playstation` never (launcher: *Controller* page). The icons follow the controller's button map. HK release (CUSA00159) only. |
| `block_title_combo` | 0 | `1`: Start and Back pressed together no longer return the game to its title screen; only the one pressed first counts (launcher: *Controller* page; also in the in-game menu) |
| `pad_speaker` | 0 | Volume (0–100) of the game's controller-speaker sounds (voices, weapon hits) on a PS4 / PS5 controller connected by **USB**; 0 keeps them on the PC's speakers. Not over Bluetooth. Experimental (launcher: *Controller* page; in-game menu). |
| `depth_of_field`, `dof_strength` | 1, 100 | The game's depth of field (distant and near blur): `depth_of_field=0` turns it off, `dof_strength` 0–100 weakens it (100 = as the game ships). Launcher: *Display* page. Takes effect at the next game start. |
| `SANCTUARY_DUMP_TEXTURES=1` | off | Writes every texture the game uploads to `UserData\user\texture_dump` as DDS, named by a hash of its contents. A DDS of the same size and format put in `UserData\user\textures` under that name replaces the texture. Environment variable only. |
| `SANCTUARY_SHARED_PRESENT_QUEUE=1` | off | Presents normally use a second Vulkan queue of the graphics family (when the GPU has one, e.g. NVIDIA), so a slow `vkQueuePresentKHR` cannot stall the game's submissions. This variable puts presents back on the game's queue (the old behaviour) for A/B comparison. Environment variable only. |

## Building from source

Windows 10/11 x64 with MSYS2 CLANG64:

```bash
bash build.sh                  # runtime: out/dw8xl-runtime.exe
python tools/make_release.py   # release folder: dist/DW8XL
```

The full guide, including the optional DLSS bridge, is in [docs/BUILDING.md](docs/BUILDING.md).
The launcher also runs from source: `python launcher/dw8xl_launcher.pyw`.

## Repository layout

| Path | Contents |
| --- | --- |
| `src/` | Native runtime: HLE of PS4 system libraries, loader, threads, save data, input |
| `gpu/` | GPU library: shadPS4 video core and shader recompiler (`gpu/shadps4`), window and menu (`gpu/shim`), third-party code |
| `scripts/`, `run.py` | Boot flow: eboot analysis, linking the game's own modules, per-game profiles |
| `launcher/` | Launcher (Python / tkinter, packaged as `DW8XL.exe`) |
| `tools/` | Release packaging, toolchain helpers, ELF and NID tools |
| `docs/` | Building, game files, frame analysis and upscaler notes |
| `tests/` | Unit and regression tests |

## Credits

- [SanctuaryPort](https://github.com/CaduGimenes/SanctuaryPort) by Cadu Gimenes and contributors, and
  the projects it builds on (knack_pc, wipeout_pc, SpartanPort, bbport, LibOrbisPkg).
- [shadPS4](https://github.com/shadps4-emu/shadPS4) for the GPU and shader recompiler core.
- [AMD FidelityFX](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK) (FSR 3.1),
  [NVIDIA DLSS](https://github.com/NVIDIA/DLSS), [SDL](https://www.libsdl.org), [Dear ImGui](https://github.com/ocornut/imgui)
  and the other libraries listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

Licensed under the **GNU General Public License v2** ([LICENSE](LICENSE)), as is SanctuaryPort;
the shadPS4 code is GPL-2.0-or-later. Third-party components keep their own licenses
([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). Changes from upstream are listed in [NOTICE.md](NOTICE.md).
The license covers this project's code only; it grants nothing over *Dynasty Warriors 8: Xtreme Legends* or any
other game, which belong to their owners.

When distributing binaries you must also provide the complete corresponding source code
(GPL v2 section 3) and the license texts in `Runtime/licenses/` (copied by `tools/make_release.py`),
and you must not include any game files. FFmpeg from MSYS2 is declared GPL-3.0-or-later; read
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md#distributing-binaries-ffmpeg) before publishing binaries.

*Dynasty Warriors* and *Xtreme Legends* are trademarks of KOEI TECMO GAMES. PlayStation and PS4 are
trademarks of Sony Interactive Entertainment.
