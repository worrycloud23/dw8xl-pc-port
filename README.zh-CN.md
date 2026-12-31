<p align="center">
  <img src="launcher/dw8xl.png" width="96" alt="DW8XL PC Port 图标">
</p>

<h1 align="center">DW8XL PC Port</h1>

<p align="center">
  《真三国无双7 猛将传》(Dynasty Warriors 8: Xtreme Legends) PS4 版的非官方 PC 原生运行时
</p>

<p align="center">
  <a href="README.md">English</a> · <b>简体中文</b>
</p>

<p align="center">
  <img alt="License: GPL v2" src="https://img.shields.io/badge/license-GPL--2.0-blue">
  <img alt="Platform: Windows x64" src="https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-lightgrey">
  <img alt="Graphics: Vulkan 1.3" src="https://img.shields.io/badge/graphics-Vulkan%201.3-red">
</p>

---

> [!IMPORTANT]
> 本仓库**只包含源代码**，不包含、也不会提供任何游戏文件、系统固件、密钥或由它们生成的数据。
> 你需要拥有正版游戏，并从**自己的** PS4 导出已解密的游戏文件（见 [docs/GAME_FILES.md](docs/GAME_FILES.md)）。
> 本项目与 KOEI TECMO、Omega Force、Sony Interactive Entertainment 均无关联，也未获其认可；游戏名称仅用于说明兼容对象。

## 简介

DW8XL PC Port 在 x86-64 Windows 上原生运行 PS4 版游戏自身的可执行文件：PS4 系统库以高层模拟（HLE）
重新实现，游戏的 GCN 着色器转换为 Vulkan。本项目基于
[SanctuaryPort](https://github.com/CaduGimenes/SanctuaryPort)（原生运行时）与
[shadPS4](https://github.com/shadps4-emu/shadPS4)（GPU 与着色器转换核心）。

### 特性

- **原生执行**：不模拟 CPU，大规模战斗也能跑满游戏原本的 60 FPS。
- **启动器**：解包自己的 PKG，设置显示、键盘和手柄，从源码编译运行时；发布包是一个文件夹，免安装。
- **键鼠操作**：默认采用官方 PC 版键位，键盘按键和手柄按钮都可重新映射。
- **时间抗锯齿**：AMD FSR 3.1（大多数近年显卡）或 NVIDIA DLSS（RTX，可选），同时提供镜头和每个人物的运动矢量。
- **帧生成**：FSR 3 插帧（高刷新率显示器上 60 → 约 120 FPS）。
- **游戏内设置菜单**（`Insert`），支持无边框 / 窗口 / 独占全屏、FXAA、RCAS 锐化。
- **DLC 与模组系统**：支持 PS4 解包 DLC 与启动器一键转换 Steam 版 DLC（服装、武器、坐骑、建筑、地图、音乐）；内置非破坏性模组管理器（`LINKDATA0..3` 槽位热替换、`textures/*.dds` 贴图、`patches/*.xml` 补丁、散文件、冲突检测），详见 [docs/MODDING.zh-CN.md](docs/MODDING.zh-CN.md) 与 AI 辅助技能 [`skills/dw8xl-modding/SKILL.md`](skills/dw8xl-modding/SKILL.md)。

## 状态

| | |
| --- | --- |
| 测试版本 | 港版中文 `CUSA00159`，本体 1.00 |
| 平台 | Windows 10/11 x64，支持 Vulkan 1.3 的显卡（在 RTX 3060 Laptop 上测试） |
| 可用 | 剧情、战斗、存档与读档、过场动画、音频、手柄 |
| 未实现 | 联网功能（PSN 排行榜、TUS）、分享 / 直播、内置浏览器 |

其他地区版本未测试，可能需要在 [`scripts/game_profiles.py`](scripts/game_profiles.py) 中单独配置。

## 快速开始

发布包是一个独立文件夹，**不需要安装 Python、编译器或任何依赖**。
启动器界面跟随 Windows 显示语言（中文或英文），可在右上角「语言 / Language」切换。

1. 运行 `DW8XL.exe`（启动器）。
2. 「游戏」页：选择已解密的游戏目录；或使用「解包本体 PKG…」，处理从自己主机制作的 fake PKG。
   「DLC 文件夹」可选：选 `addcont` 文件夹，或其中 `<TITLE_ID>`（如 `CUSA00159`）这一级，下方会显示识别到的
   DLC 数量。DLC 必须是已经解包的文件夹（PKG 是加密的，需要先解包），每个 DLC 是一个以 16 位编号命名的子文件夹。
3. 如果发布包不含运行时（`Runtime\bin` 为空），在「编译运行时」页点击「编译并安装运行时」。
   启动器会下载便携版 MSYS2 工具链（约 1.5 GB，放在 `UserData\toolchain`，不安装到系统）并编译随附的源码。
4. 在「显示与画质」「键盘键位」「手柄」页调整设置，点击「▶ 开始游戏」。

设置保存在 `UserData\dw8xl.ini`，游戏内菜单修改的也是同一个文件。

### 默认操作

| 动作 | 按键 |
| --- | --- |
| 移动 / 镜头 | `W` `A` `S` `D` / `T` `F` `G` `H` |
| 普通攻击 / 蓄力攻击 | `J` / `I` |
| 无双 / 觉醒 | `L` / `R` |
| 跳跃 / 防御 | `M` / `左 Shift` |
| 切换武器 / 呼唤战马 / 地图 | `O` / `/` / `.` |
| 暂停 / 信息画面 | `,` / `F1` |
| 护卫指令（十字键） | 方向键 |
| 菜单确认 / 返回 | `Enter` / `Esc` |

| 快捷键 | 作用 |
| --- | --- |
| `Alt+Enter` | 窗口 / 无边框全屏切换 |
| `Insert` 或手柄 `LT` + 按下右摇杆 | 设置菜单（含「Quit game」退出游戏） |
| `Alt+F4` | 退出 |

## 画质增强

| 功能 | 说明 |
| --- | --- |
| 时间抗锯齿 | FSR 3.1 或 DLSS，在 1080p 原生分辨率下、游戏后处理之前进行 |
| 人物运动矢量 | 告诉 FSR 3 / DLSS 每个人物怎么移动，减少人群中的闪烁和拖影 |
| 帧生成 | FSR 3 在两帧之间插入一帧；需要开启时间抗锯齿和 120Hz 以上显示器 |
| FXAA | 可与 FSR 3 / DLSS 叠加，进一步平滑人物身上细亮的光边 |

DLSS 需要 NVIDIA 的文件，NVIDIA 的许可不允许本项目的下载包附带。启动器「编译运行时」页的
「下载并安装 DLSS」会从 NVIDIA 的 GitHub 仓库下载并在你的电脑上编译（可选 GitHub 加速镜像）。
DLSS 模型（默认、K、J、M、L）可在启动器或游戏内菜单里选。
技术细节见 [docs/UPSCALER.md](docs/UPSCALER.md)。

### 性能与实验性选项

| 选项 | 默认 | 说明 |
| --- | --- | --- |
| `split_submit` | 开启 | 每 500 个绘制就把已录制的工作提交给 GPU，让 GPU 在 CPU 继续录制时先做前半帧。若出现闪烁或花屏，在 `UserData\dw8xl.ini` 里写 `split_submit=0`（或关掉游戏内菜单的「Split GPU submissions (experimental)」，或设置 `SANCTUARY_SPLIT_SUBMIT=0`）。 |
| `SANCTUARY_STREAMOUT=1` | 关闭 | 实验性：把几何着色器的流输出（火焰粒子）按 Vulkan transform feedback 运行，而不是跳过这些绘制。会掉约 10 FPS。只能通过环境变量开启。 |
| `glyph_style` | auto | 游戏里的按键图标：`auto` 在连接 Xbox 类手柄时显示 Xbox 图标，`xbox` 总是显示，`playstation` 不替换（启动器「手柄」页）。图标跟随手柄的按键映射。仅港版（CUSA00159）。 |
| `block_title_combo` | 0 | `1`：同时按 Start 和 Back 不再回到标题画面，只有先按下的键有效（启动器「手柄」页，游戏内菜单也能改） |
| `pad_speaker` | 0 | 游戏送往手柄喇叭的声音（人声、兵器碰撞）在用 **USB** 连接的 PS4 / PS5 手柄上播放的音量（0–100）；0 = 留在电脑音箱里。蓝牙不支持。实验性（启动器「手柄」页、游戏内菜单）。 |
| `depth_of_field`、`dof_strength` | 1、100 | 游戏的景深（远景、近景模糊）：`depth_of_field=0` 关闭，`dof_strength` 0–100 减弱（100 = 原版效果）。启动器「显示与画质」页。下次开始游戏时生效。 |
| `SANCTUARY_DUMP_TEXTURES=1` | 关闭 | 把游戏上传的每张贴图按内容哈希命名、以 DDS 导出到 `UserData\user\texture_dump`。同名、同尺寸同格式的 DDS 放进 `UserData\user\textures` 即可替换这张贴图。只能通过环境变量开启。 |
| `SANCTUARY_SHARED_PRESENT_QUEUE=1` | 关闭 | 显示（present）默认用图形队列族的第二个队列（GPU 有的话，例如 NVIDIA），这样一次慢的 `vkQueuePresentKHR` 不会卡住游戏的提交。这个变量把显示放回游戏用的那条队列（旧行为），用于对比。只能通过环境变量开启。 |

## 从源码编译

Windows 10/11 x64，使用 MSYS2 CLANG64：

```bash
bash build.sh                  # 运行时：out/dw8xl-runtime.exe
python tools/make_release.py   # 发布包：dist/DW8XL
```

完整说明（包括可选的 DLSS 桥接库）见 [docs/BUILDING.md](docs/BUILDING.md)。
启动器也可以直接从源码运行：`python launcher/dw8xl_launcher.pyw`。

## 目录结构

| 路径 | 内容 |
| --- | --- |
| `src/` | 原生运行时：PS4 系统库的 HLE 实现、加载器、线程、存档、输入 |
| `gpu/` | GPU 库：shadPS4 视频核心与着色器转换（`gpu/shadps4`）、窗口与菜单（`gpu/shim`）、第三方代码 |
| `scripts/`, `run.py` | 启动流程：分析 eboot、链接游戏自带模块、各游戏配置 |
| `launcher/` | 启动器（Python / tkinter，打包为 `DW8XL.exe`） |
| `tools/` | 发布打包、工具链辅助、ELF 与 NID 工具 |
| `docs/` | 编译、游戏文件、画面分析与超分辨率说明 |
| `tests/` | 单元测试与回归测试 |

## 致谢

- Cadu Gimenes 及贡献者的 [SanctuaryPort](https://github.com/CaduGimenes/SanctuaryPort)，以及它所基于的项目
  （knack_pc、wipeout_pc、SpartanPort、bbport、LibOrbisPkg）。
- [shadPS4](https://github.com/shadps4-emu/shadPS4) 提供 GPU 与着色器转换核心。
- [AMD FidelityFX](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK)（FSR 3.1）、
  [NVIDIA DLSS](https://github.com/NVIDIA/DLSS)、[SDL](https://www.libsdl.org)、[Dear ImGui](https://github.com/ocornut/imgui)
  以及 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 中列出的其他库。

## 许可

本项目以 **GNU GPL v2** 发布（[LICENSE](LICENSE)），沿用 SanctuaryPort 的许可；shadPS4 部分为 GPL-2.0-or-later。
第三方组件保留各自的许可（[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)），相对上游的修改见 [NOTICE.md](NOTICE.md)。
本许可只适用于本项目的代码，不授予对《真三国无双7 猛将传》或任何游戏的任何权利，游戏归其权利人所有。

分发编译好的程序时，必须同时提供完整的对应源代码（GPL v2 第 3 节）以及 `Runtime/licenses/` 中的许可文本
（`tools/make_release.py` 会自动复制），并且不得附带任何游戏文件。MSYS2 提供的 FFmpeg 声明为 GPL-3.0-or-later，
公开分发二进制前请先阅读 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md#distributing-binaries-ffmpeg)。

*Dynasty Warriors*、*Xtreme Legends* 是 KOEI TECMO GAMES 的商标；PlayStation、PS4 是 Sony Interactive Entertainment 的商标。
