# Third-party notices

This repository contains, or links against, the components below. Each keeps its own license;
the license texts are in the listed folders (vendored sources) or are copied into
`Runtime/licenses/` by `tools/make_release.py` (DLLs of a release folder).

## Upstream projects (source of this program)

| Component | Origin | License | Where |
| --- | --- | --- | --- |
| SanctuaryPort v0.7.6 | <https://github.com/CaduGimenes/SanctuaryPort> (Cadu Gimenes and contributors) | GPL-2.0 | the whole tree; see `NOTICE.md` |
| shadPS4 (video core, shader recompiler, GnmDriver/VideoOut/AvPlayer/equeue HLE) | <https://github.com/shadps4-emu/shadPS4> (shadPS4 Emulator Project) | GPL-2.0-or-later | `gpu/shadps4/` (`LICENSE`), `tools/aerolib.inl`; details in `gpu/VENDOR.txt` |
| NID name database | SanctuaryPort `tools/re/niddb.json` | GPL-2.0 | `tools/re/niddb.json` |
| Public fake-PKG keysets (debug/homebrew PKG format, not retail keys) | shadPS4 `src/core/crypto/keys.h` | GPL-2.0-or-later | `scripts/pkg_keys.py` |

## Vendored libraries

| Component | Version | License | Where |
| --- | --- | --- | --- |
| Dear ImGui (Omar Cornut) | 1.92.9b | MIT | `gpu/third_party/imgui/LICENSE.txt` |
| magic_enum (Daniil Goncharov) | 0.9.x | MIT | `gpu/third_party/magic_enum/LICENSE` |
| miniz (Rich Geldreich, RAD Game Tools, Valve) | 11.3.2 | MIT | `gpu/third_party/miniz/LICENSE` |
| Xbyak (MITSUNARI Shigeo) | 7.43 | BSD-3-Clause | `gpu/third_party/xbyak/COPYRIGHT` |
| sirit | — | BSD-3-Clause | `gpu/third_party/sirit/LICENSE.txt` |
| SPIRV-Headers (The Khronos Group) | — | MIT-style (Khronos) | `gpu/third_party/sirit/externals/SPIRV-Headers/LICENSE` |
| half (Christian Rau) | 1.12.0 | MIT | `gpu/third_party/half/LICENSE.txt` |
| GCN ISA headers (AMD) | — | MIT | file headers in `gpu/third_party/gcn/` |
| FSR-Vulkan (Q2RTX FSR Vulkan contributors) with AMD FidelityFX SDK subsets | `c64f093` + `gpu/patches/fsr-vulkan` | MIT | `gpu/third_party/fsr-vulkan/LICENSE.txt`, `NOTICE.md`, `upstream/*/sdk/LICENSE.txt` |
| DejaVu Sans font | — | Bitstream Vera / DejaVu license (free) | `gpu/third_party/fonts/LICENSE-DejaVu.txt` |
| Vulkan Memory Allocator (AMD) | — | MIT | header of `third_party/vma/include/vk_mem_alloc.h` |
| LibAtrac9 (Alex Barney) | — | MIT | `third_party/LibAtrac9/LICENSE` |

The FSR-Vulkan tree does not include AMD's signed FSR 4 DLLs or model weights (see its `NOTICE.md`).
`gpu/dlss_bridge/` is only an interface; NVIDIA's DLSS SDK and `nvngx_dlss.dll` are not included
and are not used by default.

## Launcher executable (DW8XL.exe)

Built by PyInstaller (GPL-2.0 with the bootloader exception) and contains the CPython runtime
(PSF License), Tcl/Tk (Tcl/Tk license, BSD-style), `cryptography` (Apache-2.0 OR BSD-3-Clause, with
OpenSSL, Apache-2.0), Pillow (MIT-CMU / HPND) and iced-x86 (MIT, the ISA rewrite for older CPUs).
Their sources: <https://www.python.org>, <https://www.tcl.tk>, <https://github.com/pyca/cryptography>,
<https://github.com/python-pillow/Pillow>, <https://github.com/icedland/iced>,
<https://github.com/pyinstaller/pyinstaller>.

The launcher's "Build runtime" page downloads MSYS2 (<https://www.msys2.org>) and its packages
directly from the MSYS2 servers on the user's computer; they are not part of a release.

## Libraries linked at run time (MSYS2 CLANG64 packages, not in this repository)

SDL3 (zlib), FFmpeg (avcodec, avformat, avutil, swresample, swscale) and its codec libraries,
Zydis (MIT), xxHash (BSD-2-Clause), LLVM libc++ / libunwind (Apache-2.0 WITH LLVM-exception),
winpthreads (MIT / ZPL-2.1), Boost, fmt (MIT), robin-map (MIT), Vulkan loader (Apache-2.0, provided
by the graphics driver).

A release folder made by `tools/make_release.py` lists the exact packages in
`Runtime/licenses/PACKAGES.txt` and contains their license files. Their sources are available from
<https://packages.msys2.org> and <https://github.com/msys2/MINGW-packages>.

### Distributing binaries: FFmpeg

MSYS2's FFmpeg package is built with GPL-3.0 components and declares **GPL-3.0-or-later**. This
program is GPL v2 (SanctuaryPort's license). Building and running it yourself is not affected, and
the source repository contains no FFmpeg. Before you *distribute* a release folder, make sure the
licenses are compatible: either use an FFmpeg build without GPL-3.0 parts (LGPL or GPL-2.0
configuration), or confirm that all of this program's code may be used under GPL-3.0
("version 2 or later"). Every release must come with its complete corresponding source code.

## Optional: NVIDIA DLSS

DLSS Super Resolution is optional and lives outside the GPL program. `gpu/dlss_bridge` (MIT,
adapted from IFreemz/shadPS4-Bloodborne-DLSS-FSR) is built into `sanctuary_dlss.dll` with the
NVIDIA DLSS SDK (<https://github.com/NVIDIA/DLSS>, NVIDIA RTX SDKs license) by
the launcher on the player's PC (`scripts/dlss_setup.py`, which downloads the SDK files from NVIDIA's
repository after the player accepts NVIDIA's license) or `tools/build_dlss_bridge.py`, using a
Microsoft MSVC fetched by `scripts/portable_msvc.py` (Visual Studio Build Tools license). Releases do
not include NVIDIA's files. The runtime loads `sanctuary_dlss.dll` and NVIDIA's `nvngx_dlss.dll` from
`Runtime/bin` only if they are present; the launcher puts NVIDIA's license in
`Runtime/licenses/nvidia-dlss` with them.

## Game data

None. No file of Dynasty Warriors 8: Xtreme Legends or any other game, no PS4 system software and
no console or retail keys are part of this repository or of a release folder. The launcher only
unpacks fake PKGs the user made from their own console; it cannot decrypt retail PKGs.
