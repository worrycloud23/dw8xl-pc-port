# User Guide

This guide holds the full usage documentation moved out of `README.md`.

## 1. Quick Start (Windows Release)

The release package is self-contained; no Python, compiler, or external dependency is required.
The launcher follows your OS display language (English or Chinese) and can be switched at the top right.

1. Run `DW8XL.exe`.
2. **Game** tab:
   - Choose your decrypted game folder (containing `eboot.bin` and `sce_sys/param.sfo`), or use **Unpack game PKG…**.
   - **Update (optional)**: select your unpacked 1.04 update folder and enable **Apply update on launch**.
   - **DLC folder (optional)**: select `addcont` or `<TITLE_ID>`, or run **Convert Steam DLC…** (optionally picking a DW8E PS4 DLC extraction folder/`.zip` to upgrade matching costumes and mounts to native PS4 2K PBR models).
3. **Build runtime** tab: if `Runtime\bin` is empty, click **Build and install the runtime**. The launcher fetches a portable MSYS2 toolchain (~1.5 GB inside `UserData\toolchain`) and builds the bundled source; later updates are incremental.
4. Configure **Display**, **Keyboard**, and **Controller**, then click **▶ Play**.

Settings are saved in `UserData\dw8xl.ini` and shared with the in-game menu.
For Linux / SteamOS (Steam Deck), see [LINUX.md](LINUX.md).

## 2. Default Controls & Hotkeys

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
| `Insert` or controller `LT` + `R3` | In-game settings menu (includes *Quit game*) |
| `F12` | Screenshot |
| `F10` | Write thread stacks & audio status to `run.log` (hang diagnosis) |
| `F11` | Frame capture (requires diagnostic mode or `SANCTUARY_DIAG_STATS=1`) |
| `Alt+F4` | Quit |

## 3. Graphics Enhancements

| Feature | Description |
| --- | --- |
| Temporal AA | FSR 3.1 (most modern GPUs) or DLSS (NVIDIA RTX, optional), run before post-processing |
| Character motion vectors | Per-character + camera motion vectors to reduce shimmering and ghosting |
| Frame generation | FSR 3 frame interpolation (60 → ~120 FPS); requires temporal AA and a 120 Hz+ display |
| FXAA / RCAS | FXAA smooths bright thin edges; RCAS sharpening is available when FSR 3 is off |

DLSS binaries cannot be bundled under NVIDIA's license. Use **Download and install DLSS** on the **Build runtime** tab (mirrors available). Technical details: [UPSCALER.md](UPSCALER.md) and [RESOLUTION.md](RESOLUTION.md).

## 4. Performance & Experimental Options

| Option | Default | Description |
| --- | --- | --- |
| `split_submit` | on | Submits recorded GPU work every 500 draws. Set `split_submit=0` in `UserData\dw8xl.ini` if flicker/corruption occurs. |
| `shadow_detail` | `0` (vanilla) | `1` (medium) / `2` (low) skips distant small-object shadows to reduce CPU/GPU load in large battles. |
| `depth_of_field` / `dof_strength` | `1` / `100` | `0` disables DoF; `dof_strength` `0–100` scales blur strength. |
| `glyph_style` | `auto` | Button icons: `auto`, `xbox`, or `playstation` (HK `CUSA00159`). |
| `block_title_combo` | `0` | `1` prevents accidental `Start` + `Back` return to title screen. |
| `pad_speaker` | `0` | Controller speaker volume (`0–100`) on USB-connected PS4/PS5 controllers (no Bluetooth). |
| `SANCTUARY_STREAMOUT=1` | off | Experimental geometry shader stream-out (fire particles) via transform feedback (~10 FPS cost). |
| `SANCTUARY_DUMP_TEXTURES=1` | off | Dumps uploaded textures as hash-named DDS files to `UserData\user\texture_dump`. |
| `SANCTUARY_SHARED_PRESENT_QUEUE=1` | off | A/B comparison: presents on the game's graphics queue instead of a dedicated second queue. |
