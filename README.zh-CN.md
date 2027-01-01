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
  <img alt="Platform: Windows x64 | Linux/SteamOS (exp.)" src="https://img.shields.io/badge/platform-Windows%20x64%20%7C%20Linux%2FSteamOS%20(exp.)-lightgrey">
  <img alt="Graphics: Vulkan 1.3" src="https://img.shields.io/badge/graphics-Vulkan%201.3-red">
</p>

---

> [!IMPORTANT]
> 本仓库**只包含源代码**，不包含、也不会分发任何游戏文件、固件或密钥。你需要拥有正版游戏并从自己的 PS4 导出已解密文件（[GAME_FILES.md](docs/GAME_FILES.md)）。
> 本项目与 KOEI TECMO、Omega Force、Sony Interactive Entertainment 均无关联；游戏名称仅用于说明兼容对象。

## 简介

DW8XL PC Port 在 x86-64 PC 上原生执行 PS4 版游戏可执行文件：PS4 系统库通过高层模拟（HLE）实现，GCN 着色器转换为 Vulkan。

- **原生执行**：无需模拟 CPU，大规模战斗可达满帧 60 FPS（已测港版 `CUSA00159` 1.00 / 1.04）。
- **免安装启动器**：内含版本徽章、PKG 解包、键鼠与手柄映射、增量编译、一键诊断包导出。
- **画质增强**：AMD FSR 3.1（跨平台）/ NVIDIA DLSS（Windows RTX 可选）、人物运动矢量、FSR 3 帧生成、16:10 与超宽屏。
- **DLC 与模组生态**：支持 PS4 解包 DLC 与 Steam DLC 转换（可选替换 DW8E 原生 PS4 2K PBR 模型）；内置无排序模组管理、图形化「导入模型向导」、冲突解决、一键校验与打包分享。
- **跨平台试用**：Windows 10/11 x64（主平台）及实验性 Linux / SteamOS（Steam Deck，支持 `--play` 游戏模式直启）。

## 快速开始

- **Windows**：下载发布包，运行 `DW8XL.exe` → 选择游戏目录（或解包 PKG）→ 如无运行时则在「编译运行时」页编译 → 点击「▶ 开始游戏」。详细操作见 [使用指南](docs/GUIDE.zh-CN.md)。
- **Linux / SteamOS（实验性）**：详见 [Linux / SteamOS 指南](docs/LINUX.zh-CN.md)。
- **从源码运行 / 校验**：
  ```bash
  bash build.sh                 # 编译运行时
  python tools/check_repo.py    # 语法、i18n、内置模组与 pytest 一键检查
  ```

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [GUIDE.zh-CN.md](docs/GUIDE.zh-CN.md) · [EN](docs/GUIDE.md) | 安装配置、默认键位、画质增强与实验性选项 |
| [LINUX.zh-CN.md](docs/LINUX.zh-CN.md) · [EN](docs/LINUX.md) | Linux / SteamOS（Steam Deck）实验性使用与编译 |
| [MODDING.zh-CN.md](docs/MODDING.zh-CN.md) · [EN](docs/MODDING.md) | 模组开发、打包、`mod_tool` CLI 与规范 |
| [SLOTS.zh-CN.md](docs/SLOTS.zh-CN.md) · [EN](docs/SLOTS.md) | 全 82 名武将与 82 种武器 ↔ `LINKDATA` 槽位与 1.04 覆盖速查表 |
| [TROUBLESHOOTING.zh-CN.md](docs/TROUBLESHOOTING.zh-CN.md) · [EN](docs/TROUBLESHOOTING.md) | `run.log` 健康摘要、常见崩溃/特效/冲突排查 |
| [BUILDING.md](docs/BUILDING.md) | 从源码编译与打包发布包（含可选 DLSS） |
| [GAME_FILES.md](docs/GAME_FILES.md) | 游戏文件与目录说明 |
| [UPSCALER.md](docs/UPSCALER.md) · [RESOLUTION.md](docs/RESOLUTION.md) | 超分辨率与分辨率/宽屏技术说明 |
| [`skills/dw8xl-modding/`](skills/dw8xl-modding/SKILL.md) | 面向 AI 编程助手的 DW8XL 模组开发技能 |

## 引用与致谢

本项目基于并感谢以下开源项目与规范：

- [SanctuaryPort](https://github.com/CaduGimenes/SanctuaryPort)（Cadu Gimenes 及贡献者，以及其上游 knack_pc、wipeout_pc、SpartanPort、bbport、LibOrbisPkg）
- [shadPS4](https://github.com/shadps4-emu/shadPS4)（GPU 与着色器重编译核心）
- [FSR-Vulkan](https://github.com/FireBurn/FSR-Vulkan) / [AMD FidelityFX SDK](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK)（FSR 3.1 与帧生成）
- [NVIDIA DLSS](https://github.com/NVIDIA/DLSS)（可选，用户本机获取与编译）
- [SDL3](https://www.libsdl.org) · [Dear ImGui](https://github.com/ocornut/imgui) · [LibAtrac9](https://github.com/Thealexbarney/LibAtrac9) · [Zydis](https://github.com/zyantific/zydis) · [miniz](https://github.com/richgel999/miniz) · [Vulkan Memory Allocator](https://github.com/GPUOpen-LibrariesAndSDKs/VulkanMemoryAllocator)

完整变更记录与第三方许可请见 [NOTICE.md](NOTICE.md) 和 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 许可

本项目以 **GNU GPL v2**（[LICENSE](LICENSE)）发布（shadPS4 部分为 GPL-2.0-or-later），第三方组件保留各自许可。公开分发二进制前请阅读 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md#distributing-binaries-ffmpeg)（含 GPL v2 源码义务与 MSYS2 FFmpeg 说明）。

*Dynasty Warriors*、*Xtreme Legends* 是 KOEI TECMO GAMES 的商标；PlayStation、PS4 是 Sony Interactive Entertainment 的商标。
