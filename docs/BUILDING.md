# 编译 / Building

Windows 10/11 x64 使用 MSYS2 CLANG64 环境编译；Linux / SteamOS（Steam Deck）实验性构建与使用说明请见 [LINUX.zh-CN.md](LINUX.zh-CN.md) / [LINUX.md](LINUX.md)。

## 1. 安装工具链

1. 安装 [MSYS2](https://www.msys2.org)（默认路径 `C:\msys64`；其他路径请设置环境变量 `MSYS2_ROOT`）。
2. 打开 **MSYS2 CLANG64** 终端，安装依赖：

   ~~~bash
   pacman -S --needed git patch \
     mingw-w64-clang-x86_64-{toolchain,cmake,ninja,pkgconf,python} \
     mingw-w64-clang-x86_64-{vulkan-headers,vulkan-loader,vulkan-memory-allocator,glslang} \
     mingw-w64-clang-x86_64-{sdl3,fmt,boost,robin-map,xxhash,ffmpeg,zydis} \
     mingw-w64-clang-x86_64-{spirv-tools,spirv-headers,spirv-cross}
   ~~~

3. 运行游戏还需要 Windows 版 [Python 3.10+](https://www.python.org)（启动器与 `run.py` 使用，需要 tkinter）。

## 2. 编译

在仓库根目录（MSYS2 CLANG64 终端或 Git Bash）：

~~~bash
bash build.sh
~~~

产物：`out/dw8xl-runtime.exe`（运行时，GPU 库已静态链接）、`out/dw8xl-gpu-caps.exe`。
完整日志在 `out/gpu-build.log`。之后修改代码只需增量编译：

~~~bash
source ./msys2-env.sh && ninja -C out/gpu dw8xl-runtime && cp out/gpu/dw8xl-runtime.exe out/
~~~

第三方库已随仓库提供（`gpu/third_party/`、`third_party/`），无需子模块；
FSR-Vulkan 中已应用 `gpu/patches/fsr-vulkan/` 的补丁。

## 3. 打包发布文件夹

~~~bash
python -m venv out/pyenv && out/pyenv/Scripts/pip install pyinstaller cryptography pillow iced-x86   # 一次
python tools/make_release.py --out dist/DW8XL            # 含已编译的运行时
python tools/make_release.py --out dist/DW8XL --no-runtime   # 不含运行时：玩家在启动器里编译
~~~

生成 `DW8XL.exe`（PyInstaller 打包的启动器，内含 Python，也负责运行 `run.py` 和 `scripts/`）、
`Runtime/`（运行时、依赖 DLL 及其许可）、`Source/dw8xl-source.zip`（`git archive HEAD`，供启动器编译，
也是 GPL 要求的对应源码；请先提交改动）和许可文件。

不使用 MSYS2 终端时，启动器的「编译运行时」页会把便携版 MSYS2 下载到 `UserData/toolchain`（源码运行时为仓库根目录下的 `toolchain/`）并调用同一个 `build.sh`。

修改着色器转换器（`gpu/shadps4/shader_recompiler`）后，需在启动器「高级」页清除着色器缓存。

## 4. 调试

启动器「高级」页：

| 选项 | 作用 |
| --- | --- |
| 性能统计 | 每 10 秒向 `run.log` 输出帧率、帧时间分布、GPU 各 pass 耗时（`SANCTUARY_FRAME_STATS`、`SANCTUARY_PERF_DIAG`、`SANCTUARY_GPU_PROFILE`） |
| 诊断模式 | F11 抓帧（`user/captures`）、各 pass 渲染目标转储（`SANCTUARY_DIAG_IMAGES`，很慢） |
| 显卡崩溃定位 | device lost 后在 `run.log` 写出显卡最后开始、完成的绘制和着色器哈希（`SANCTUARY_GPU_CHECKPOINTS=1`；`=2` 另外每 600 帧输出一次，用于检查） |

其他：

- `out/dw8xl-runtime.exe out/boot-linked.bin --content-profile out/content.bin --patches out/patches.bin --app0 <game> --user user --check-imports` 列出未实现的系统函数；`tools/re/niddb.json` 是 NID → 函数名对照表。
- 内部环境变量与源文件仍沿用上游的 `SANCTUARY_*` / `sanctuary_*` 命名，便于合并上游修复。

## Optional: DLSS

DLSS Super Resolution needs `sanctuary_dlss.dll` (the MIT bridge in `gpu/dlss_bridge`) and NVIDIA's
`nvngx_dlss.dll` next to `dw8xl-runtime.exe`. NVIDIA's license does not let releases include them, so
players get them from the launcher: **Build runtime** page, **Download and install DLSS**
(`scripts/build/dlss_setup.py`). It downloads the pinned DLSS SDK files from NVIDIA's GitHub repository
(SHA-256 checked, so a GitHub mirror can be used), a portable MSVC from Microsoft, builds the bridge
and keeps both DLLs in `UserData/dlss`; they are copied into `Runtime/bin` again after every runtime
build. The same from a shell:
`python scripts/build/dlss_setup.py --data <UserData> --install Runtime/bin --accept-licenses`.

For a development tree (the bridge links NVIDIA's MSVC-only static library, so it is built with MSVC):

1. `python scripts/build/portable_msvc.py --accept-license` downloads MSVC and the Windows SDK into
   `toolchain/msvc` (nothing is installed; this accepts the Visual Studio Build Tools license).
2. Put the DLSS SDK (<https://github.com/NVIDIA/DLSS>: `include/`, `lib/Windows_x86_64/x64/nvsdk_ngx_s.lib`,
   `lib/Windows_x86_64/rel/nvngx_dlss.dll`, `LICENSE.txt`) in `toolchain/dlss-sdk`, and the Vulkan
   headers (`vulkan/`, `vk_video/` only) in `toolchain/vk-include`.
3. `python tools/build_dlss_bridge.py` writes `out/dlss/sanctuary_dlss.dll`;
   `tools/make_release.py` then puts both DLLs and NVIDIA's license into `Runtime` (`--no-dlss` leaves them out).
