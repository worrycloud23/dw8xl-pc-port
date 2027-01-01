# 使用指南 / User Guide

本文包含从《真三国无双7 猛将传》PC Port `README` 拆出的完整使用说明。

## 1. 快速开始（Windows 发布包）

发布包是一个独立文件夹，**不需要安装 Python、编译器或任何依赖**。启动器跟随系统语言（中/英文），可在右上角切换。

1. 运行 `DW8XL.exe` 打开启动器。
2. **「游戏」页**：
   - 选择已解密的游戏目录（含 `eboot.bin` 和 `sce_sys/param.sfo`），或点击「解包本体 PKG…」。
   - **更新补丁（可选）**：选择解包后的 1.04 补丁目录并勾选「启动时叠加更新补丁」。
   - **DLC 文件夹（可选）**：选择 `addcont` 或其中的 `<TITLE_ID>` 目录，或使用「转换 Steam DLC…」（支持同时选入 DW8E PS4 DLC 服装源自动替换为原生 2K PBR 模型）。
3. **「编译运行时」页**：如果发布包不含预编译运行时（`Runtime\bin` 为空），点击「编译并安装运行时」。启动器会自动下载便携版 MSYS2 工具链（约 1.5 GB，位于 `UserData\toolchain`，不安装到系统）并编译源码；后续更新支持增量编译。
4. 在「显示与画质」「键盘键位」「手柄」页调整设置，点击 **「▶ 开始游戏」**。

设置统一保存在 `UserData\dw8xl.ini`，游戏内菜单修改的也是同一个文件。

Linux / SteamOS（Steam Deck）说明请见 [LINUX.zh-CN.md](LINUX.zh-CN.md)。

## 2. 默认操作与快捷键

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
| `Insert` 或手柄 `LT` + 按下右摇杆 (`R3`) | 游戏内设置菜单（含 *Quit game* 退出游戏） |
| `F12` | 截图 |
| `F10` | 写入线程栈与音频状态到 `run.log`（卡死排查） |
| `F11` | 抓帧（需开启诊断模式或 `SANCTUARY_DIAG_STATS=1`） |
| `Alt+F4` | 退出 |

## 3. 画质增强

| 功能 | 说明 |
| --- | --- |
| 时间抗锯齿 | FSR 3.1（大多数近年显卡）或 DLSS（NVIDIA RTX，可选），在游戏后处理之前执行 |
| 人物运动矢量 | 为 FSR 3 / DLSS 提供镜头与每个人物的运动矢量，减少人群闪烁和拖影 |
| 帧生成 | FSR 3 插帧（60 → 约 120 FPS）；需要开启时间抗锯齿与 120 Hz+ 显示器 |
| FXAA / RCAS | FXAA 平滑细亮光边；RCAS 锐化在关闭 FSR 3 时可单独使用 |

DLSS 文件受 NVIDIA 许可限制无法随包分发。在启动器「编译运行时」页点击「下载并安装 DLSS」即可从 NVIDIA GitHub 仓库下载并在本机编译桥接库（支持镜像源）。技术细节见 [UPSCALER.md](UPSCALER.md) 与 [RESOLUTION.md](RESOLUTION.md)。

## 4. 性能与实验性选项

| 选项 | 默认 | 说明 |
| --- | --- | --- |
| `split_submit` | 开启 | 每 500 个绘制就把已录制工作提交给 GPU。若画面闪烁或花屏，在 `UserData\dw8xl.ini` 写 `split_submit=0` 或关闭游戏内菜单对应选项。 |
| `shadow_detail` | `0`（原样） | `1`（中）/ `2`（低）省去远处小物体阴影，缓解大规模战斗 CPU/GPU 瓶颈。 |
| `depth_of_field` / `dof_strength` | `1` / `100` | `0` 关闭景深，`dof_strength` `0–100` 调整模糊强度。 |
| `glyph_style` | `auto` | 按键图标：`auto`（连接 Xbox 手柄自动替换）、`xbox`、`playstation`（仅港版 `CUSA00159`）。 |
| `block_title_combo` | `0` | `1`：防止同时按 `Start` + `Back` 误回标题画面。 |
| `pad_speaker` | `0` | USB 连接的 PS4/PS5 手柄喇叭音量（`0–100`）；蓝牙不支持。 |
| `SANCTUARY_STREAMOUT=1` | 关闭 | 实验性：运行几何着色器流输出（火焰粒子），约降低 10 FPS。仅环境变量。 |
| `SANCTUARY_DUMP_TEXTURES=1` | 关闭 | 导出游戏上传的贴图（按哈希命名 DDS）到 `UserData\user\texture_dump`，便于制作贴图替换模组。 |
| `SANCTUARY_SHARED_PRESENT_QUEUE=1` | 关闭 | 对比测试用：让 present 回到游戏图形队列（默认使用独立第二队列）。 |
