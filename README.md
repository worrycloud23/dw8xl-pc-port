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
  <img alt="Platform: Windows x64 | Linux/SteamOS (exp.)" src="https://img.shields.io/badge/platform-Windows%20x64%20%7C%20Linux%2FSteamOS%20(exp.)-lightgrey">
  <img alt="Graphics: Vulkan 1.3" src="https://img.shields.io/badge/graphics-Vulkan%201.3-red">
</p>

---

> [!IMPORTANT]
> This repository contains **source code only** and never distributes game files, firmware, or keys.
> You need a legitimate copy of the game dumped from your own PS4 (see [docs/GAME_FILES.md](docs/GAME_FILES.md)).
> Not affiliated with or endorsed by KOEI TECMO, Omega Force, or Sony Interactive Entertainment.

## Overview

DW8XL PC Port runs the PS4 executable natively on x86-64 PCs by reimplementing PS4 system libraries (HLE) and translating GCN shaders to Vulkan.

- **Native execution**: no CPU emulation; full 60 FPS in large battles (tested on HK `CUSA00159` 1.00 / 1.04).
- **Portable launcher**: version badge, PKG unpacking, keyboard/controller remapping, incremental builds, and redacted diagnostics export.
- **Graphics enhancements**: AMD FSR 3.1 (cross-platform), optional NVIDIA DLSS (Windows RTX), character motion vectors, FSR 3 frame generation, 16:10 & ultrawide.
- **DLC & modding**: PS4 add-ons and Steam DLC conversion (with optional native PS4 DW8E 2K PBR upgrades), order-free mod manager, graphical model import wizard, conflict resolver, validation, and `.zip` packing.
- **Cross-platform preview**: Windows 10/11 x64 (primary) plus experimental Linux / SteamOS (Steam Deck) with headless `--play` Gaming Mode support.

## Quick Start

- **Windows**: extract the release, launch `DW8XL.exe`, select your game folder (or unpack your PKG), build the runtime if needed, and click **▶ Play**. Full instructions: [User Guide](docs/GUIDE.md).
- **Linux / SteamOS (experimental)**: see [Linux / SteamOS Guide](docs/LINUX.md).
- **Build & verify from source**:
  ```bash
  bash build.sh                 # build runtime
  python tools/check_repo.py    # syntax, i18n, bundled mod validation & pytest
  ```

## Documentation

| Document | Contents |
| --- | --- |
| [GUIDE.md](docs/GUIDE.md) · [中文](docs/GUIDE.zh-CN.md) | Setup, default controls, upscaling, and experimental options |
| [LINUX.md](docs/LINUX.md) · [中文](docs/LINUX.zh-CN.md) | Experimental Linux / SteamOS (Steam Deck) setup & build |
| [MODDING.md](docs/MODDING.md) · [中文](docs/MODDING.zh-CN.md) | Mod authoring, packing, `mod_tool` CLI, and layout |
| [SLOTS.md](docs/SLOTS.md) · [中文](docs/SLOTS.zh-CN.md) | All 82 officers & 82 weapons ↔ `LINKDATA` slots & 1.04 shadows |
| [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) · [中文](docs/TROUBLESHOOTING.zh-CN.md) | `run.log` health summary, common crashes, mods & shader issues |
| [BUILDING.md](docs/BUILDING.md) | Building from source & packaging releases (incl. optional DLSS) |
| [GAME_FILES.md](docs/GAME_FILES.md) | Required game files and directory layout |
| [UPSCALER.md](docs/UPSCALER.md) · [RESOLUTION.md](docs/RESOLUTION.md) | Upscaler, resolution, and ultrawide technical notes |
| [`skills/dw8xl-modding/`](skills/dw8xl-modding/SKILL.md) | Portable AI Agent Skill for DW8XL modding |

## References & Credits

Built on and grateful to the following open-source projects:

- [SanctuaryPort](https://github.com/CaduGimenes/SanctuaryPort) (Cadu Gimenes & contributors, plus knack_pc, wipeout_pc, SpartanPort, bbport, LibOrbisPkg)
- [shadPS4](https://github.com/shadps4-emu/shadPS4) (GPU & shader recompiler core)
- [FSR-Vulkan](https://github.com/FireBurn/FSR-Vulkan) / [AMD FidelityFX SDK](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK) (FSR 3.1 & frame generation)
- [NVIDIA DLSS](https://github.com/NVIDIA/DLSS) (optional; fetched and built locally)
- [SDL3](https://www.libsdl.org) · [Dear ImGui](https://github.com/ocornut/imgui) · [LibAtrac9](https://github.com/Thealexbarney/LibAtrac9) · [Zydis](https://github.com/zyantific/zydis) · [miniz](https://github.com/richgel999/miniz) · [Vulkan Memory Allocator](https://github.com/GPUOpen-LibrariesAndSDKs/VulkanMemoryAllocator)

See [NOTICE.md](NOTICE.md) for changes from upstream and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for full license texts.

## License

Licensed under **GNU GPL v2** ([LICENSE](LICENSE)); shadPS4 portions are GPL-2.0-or-later. Third-party libraries keep their own licenses. Read [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md#distributing-binaries-ffmpeg) before distributing binaries.

*Dynasty Warriors* and *Xtreme Legends* are trademarks of KOEI TECMO GAMES. PlayStation and PS4 are trademarks of Sony Interactive Entertainment.
