# Linux / SteamOS (Steam Deck) Experimental Guide

> Linux and SteamOS support is currently **experimental / tryable**: PS4, Steam Deck, and desktop Linux PCs are all x86-64, so the game executes natively without CPU translation, using Vulkan + SDL3 for rendering and input. DLSS is Windows-only; use FSR 3 on Linux/SteamOS.

## 1. Prebuilt Portable Bundle (Recommended; no read-only rootfs changes on SteamOS)

Download `DW8XL-PC-Port-linux-x86_64.tar.gz` from the GitHub Actions CI artifacts (when available):

1. Extract to a writable folder (e.g. `/home/deck/Games/DW8XL` on Steam Deck).
2. Ensure Python 3 is installed (plus `tkinter` if you want the GUI launcher):
   - Ubuntu/Debian: `sudo apt install python3 python3-tk`
   - Fedora: `sudo dnf install python3 python3-tkinter`
   - Arch: `sudo pacman -S python tk`
3. Make the launcher executable and start it:
   ```bash
   chmod +x DW8XL.sh
   ./DW8XL.sh
   ```
4. Pick your game folder (`eboot.bin` and `sce_sys/param.sfo`), configure DLC / mods / graphics, and save.

## 2. Steam Deck Gaming Mode

1. In **Desktop Mode**, open Steam → **Add a Game** → **Add a Non-Steam Game** → pick `DW8XL.sh`.
2. Right-click the shortcut → **Properties** → set **Launch Options** to:
   ```
   --play
   ```
   This skips the Tk GUI and launches the game directly using the saved `UserData/launcher.json`.
3. Switch back to Gaming Mode and launch.
4. **In-game menu hotkey (gamepad)**: press **`LT + R3`** (left trigger + right stick click) to toggle the overlay menu (`Insert` on keyboard).

### Recommended Steam Deck Settings
- **Aspect / resolution**: `16:10 (1920×1200, beta)` or `16:9 (1920×1080)`.
- **Temporal AA**: **FSR 3** (Quality or Balanced).
- **GameMode / MangoHud**: toggleable on the launcher's **Advanced** tab.

## 3. Building from Source

Linux builds default to `Release`, `PCH=ON`, `LTO=OFF`, cached CMake configuration, and incremental builds.

### Arch Linux / SteamOS (use Distrobox to keep SteamOS read-only)
```bash
sudo pacman -S --needed base-devel cmake ninja pkgconf \
  vulkan-icd-loader vulkan-headers sdl3 fmt boost robin-map xxhash \
  ffmpeg zydis glslang zlib
bash build.sh
```
> On SteamOS, build inside an Arch Distrobox container, then run `python3 tools/make_linux_release.py --out ~/Games/DW8XL` so the host can run `./DW8XL.sh` directly.

### Ubuntu 24.04 / Debian
```bash
sudo apt install gcc g++ cmake ninja-build pkg-config patchelf glslang-tools \
  libvulkan-dev libfmt-dev libboost-dev robin-map-dev libxxhash-dev libzydis-dev \
  libavformat-dev libavcodec-dev libavutil-dev libswscale-dev libswresample-dev zlib1g-dev
# Ubuntu 24.04 does not ship SDL3 in apt; build SDL3 into ~/.local/sdl3 and set PKG_CONFIG_PATH.
SANCTUARY_BUILD_PROGRESS=1 bash build.sh
```

### Fedora
```bash
sudo dnf install gcc gcc-c++ cmake ninja-build pkgconf-pkg-config glslang \
  vulkan-headers vulkan-loader-devel fmt-devel boost-devel tsl-robin-map-devel \
  xxhash-devel zydis-devel ffmpeg-free-devel zlib-devel SDL3-devel
bash build.sh
```

### NixOS
`shell.nix` is provided at the repo root; running `bash build.sh` enters `nix-shell` automatically.

## 4. Packaging a Portable Bundle

```bash
python3 tools/make_linux_release.py --out dist/DW8XL-linux --archive dist/DW8XL-PC-Port-linux-x86_64.tar.gz
```
If you hit a crash or issue, attach `UserData/run.log` or export a diagnostics bundle from the launcher's **Advanced** tab.
