# Linux / SteamOS（Steam Deck）实验性支持指南

> 当前 Linux / SteamOS 支持处于**实验性可试用阶段**：PS4 与 Steam Deck / 常见 PC Linux 同为 x86-64 架构，程序原生执行，无需 CPU 指令转译，渲染基于 Vulkan + SDL3。DLSS 仅支持 Windows，Linux/SteamOS 下请使用 FSR 3。

## 1. 使用预编译便携包（推荐，SteamOS 无需解锁只读系统）

如果仓库的 GitHub Actions CI 已产出 `DW8XL-PC-Port-linux-x86_64.tar.gz`：

1. 解压到一个可写目录（例如 Steam Deck 上的 `/home/deck/Games/DW8XL`）。
2. 确保系统已安装 Python 3（若要打开图形启动器，还需要 `tkinter`）：
   - Ubuntu/Debian：`sudo apt install python3 python3-tk`
   - Fedora：`sudo dnf install python3 python3-tkinter`
   - Arch：`sudo pacman -S python tk`
3. 赋予脚本执行权限并打开启动器：
   ```bash
   chmod +x DW8XL.sh
   ./DW8XL.sh
   ```
4. 在启动器里选择你的游戏目录（`eboot.bin` 和 `sce_sys/param.sfo`），按需配置 DLC / 模组 / 画质并保存。

## 2. Steam Deck 游戏模式（Gaming Mode）启动

1. 在**桌面模式**打开 Steam → 左下角「添加游戏」→「添加非 Steam 游戏」→ 选择 `DW8XL.sh`。
2. 右键该快捷方式 → **属性** → 启动选项填：
   ```
   --play
   ```
   这样在游戏模式下会跳过 Tk 图形界面，直接读取 `UserData/launcher.json` 启动游戏（无需每次点「开始游戏」）。
3. 切回游戏模式即可运行。
4. **手柄唤出游戏内菜单**：按 **`LT + R3`（左扳机 + 按下右摇杆）** 打开/关闭设置菜单（桌面键盘可用 `Insert`）。

### Steam Deck 推荐设置
- **分辨率 / 比例**：`16:10 (1920×1200, beta)` 或 `16:9 (1920×1080)`；输出在 Deck 屏幕（1280×800）上会等比缩放。
- **时间抗锯齿**：选择 **FSR 3**（质量或平衡档）。
- **GameMode / MangoHud**：可在启动器「高级」页勾选（或使用 Steam Deck 自带性能叠层）。

## 3. 从源码编译

默认采用 `Release` + `PCH=ON` + `LTO=OFF` + CMake 配置缓存，并支持增量编译。

### Arch Linux / SteamOS（建议使用 Distrobox，避免解锁只读根分区）
```bash
sudo pacman -S --needed base-devel cmake ninja pkgconf \
  vulkan-icd-loader vulkan-headers sdl3 fmt boost robin-map xxhash \
  ffmpeg zydis glslang zlib
bash build.sh
```
> 若在 SteamOS 桌面模式直接用 Distrobox：先创建 Arch 容器，在容器内运行 `bash build.sh`，然后用 `python3 tools/make_linux_release.py --out ~/Games/DW8XL` 打包到宿主机目录，宿主机即可直接通过 `./DW8XL.sh` 启动。

### Ubuntu 24.04 / Debian
```bash
sudo apt install gcc g++ cmake ninja-build pkg-config patchelf glslang-tools \
  libvulkan-dev libfmt-dev libboost-dev robin-map-dev libxxhash-dev libzydis-dev \
  libavformat-dev libavcodec-dev libavutil-dev libswscale-dev libswresample-dev zlib1g-dev
# Ubuntu 24.04 源暂未收录 SDL3，请从源码构建并安装到 ~/.local/sdl3 后设置 PKG_CONFIG_PATH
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
仓库根目录提供 `shell.nix`，直接运行 `bash build.sh` 会自动进入 `nix-shell`。

## 4. 打包便携包与反馈问题

```bash
python3 tools/make_linux_release.py --out dist/DW8XL-linux --archive dist/DW8XL-PC-Port-linux-x86_64.tar.gz
```
遇到崩溃或异常时，请在启动器「高级」页导出诊断包（或附上 `UserData/run.log`）。
