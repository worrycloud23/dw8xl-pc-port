# DW8XL PC Port 模组（Mod）制作与使用指南

**简体中文** · [English](MODDING.md)

从 **v0.3.0** 起，DW8XL PC Port 提供完整的非破坏性模组系统：所有替换都在启动与读取阶段完成，**永远不会修改你的原始 `GameData` 或 `UpdateData` 文件**，随时可以在启动器里启用、禁用、排序或删除。

---

## 一、玩家使用（启动器「模组」页）

1. 打开 `DW8XL.exe`，切换到 **「模组」** 标签页。
2. 勾选 **「启用模组」**（默认开启）。
3. 点击 **「导入模组…」**，选择 `.zip` 压缩包或模组文件夹；也可以直接把模组文件夹或 `.zip` 放进 `UserData\mods\` 后点 **「刷新」**。
4. 用 **「启用 / 禁用」**（或双击条目）开关模组。**无需手动排序**：不冲突的模组会自动协同生效；作者在 `mod.json` 里声明的依赖（`requires` / `after` / `before`）会自动排好顺序。
   - 只有当两个模组真的改了同一个 `LINKDATA` 槽位、贴图哈希或散文件时，**「冲突」** 列才会提示 `⚠`，点 **「解决冲突…」** 即可按单个资源直接选哪个模组生效。
5. 开关状态、自动排序结果与冲突选择保存在 `UserData\mods.json`（`winners` 字段）。

---

## 二、模组目录结构

一个模组支持四种内容（可任意组合，也支持外面再包一层同名文件夹）：

```text
my-mod/
├── mod.json                           # 模组信息（可选，推荐）
├── README.md                          # 说明文字（可选）
├── preview.png                        # 预览图（preview / cover / screenshot）
├── linkdata/                          # LINKDATA0..3 槽位热替换（不改原版 BIN/IDX）
│   ├── LINKDATA/123.bin
│   ├── LINKDATA1/7602_ryoreiki.bin    # 文件名以十进制槽位号开头，后可加 _标签 或 -标签
│   ├── LINKDATA2/42.bin
│   └── LINKDATA3/10.bin
├── tables/                            # 声明式二进制表补丁（改不同偏移自动无冲突合并）
│   └── LINKDATA1_7602_stats.json      # 指定 pack/slot 与 writes 偏移/类型/值（可选 expect）
├── addcont/                           # 模组独立 DLC 包（与原生/Steam DLC 无缝共存）
│   └── MYMODDLC00000001/              # 必须是 16 字符目录名，内含 USRDIR/DLC/INFO 与 DATA/
├── textures/                          # 运行时贴图替换（支持 .dds 或免转换 .png）
│   ├── 8735cec612345678.dds           # 文件名以 16 位十六进制贴图哈希开头
│   └── 8735cec6abcdef01.png           # .png 启动时自动编码为 DX9 BC3 .dds 并缓存
├── patches/                           # 可执行文件 XML 补丁（与 patches/DW8XL.xml 同格式）
│   └── custom.xml
└── PATCH/DATA/                        # 可选：散文件覆盖（如 1.04 更新包中的模型）
    └── U081_Ryoreiki_00.bin.gz
```

> **安全限制**：模组内不允许包含符号链接（symlink）或联接（junction），也不允许直接替换 `eboot.bin`、`sce_module`、`sce_sys`（代码修改请放在 `patches/*.xml`）。

### `mod.json` 字段

```json
{
  "id": "example-mod",
  "name": "示例模组",
  "author": "作者名",
  "version": "1.0.0",
  "description": "简短介绍，会显示在启动器详情栏。",
  "url": "https://example.com",
  "requires": [],
  "conflicts": [],
  "after": [],
  "before": [],
  "settings": [
    {
      "key": "soldier_budget",
      "label": "同屏活跃上限（人）",
      "label_en": "Active soldier budget",
      "type": "int",
      "min": 60,
      "max": 200,
      "step": 10,
      "default": 200
    }
  ],
  "presets": [
    {
      "id": "light",
      "label": "轻量省配置（120人）",
      "label_en": "Light (120)",
      "values": { "soldier_budget": 120 }
    }
  ]
}
```

> 可选的 `settings` 数组（支持 `int`、`float`、`bool`、`choice`）与 `presets` 快速预设数组会在启动器「模组」页选中该模组后通过 **「模组设置…」** 按钮弹出图形化配置窗；保存后的值存储在 `UserData\mods.json` 的 `settings` 字段，并在启动时自动传给该模组 `patches/*.xml` 中声明的同名 `{param:KEY:...}` 参数（参见随附的 `soldier-crowd-spawn` 示例模组）。
> 可选的 `conflicts` 数组用于声明不兼容模组 ID 或文件夹名；同时启用时启动器与 `mod_tool.py conflicts` 会给出醒目警告。

### 覆盖优先级

- **无需手动排序**：默认按 `mod.json` 中的 `requires` / `after` / `before` 自动拓扑排序。
- **散文件 / `linkdata/` / 贴图**：如果 `UserData\mods.json` 的 `winners` 字段（启动器「解决冲突…」对话框）为该资源指定了胜出模组，**以指定项为准**；未指定时按自动顺序（后者优先）。
- **贴图（`textures/*.dds` / `.png`）**：手柄按键图标 → 已启用模组的 `textures/`（冲突按 `winners`） → `UserData\user\textures\`（玩家个人覆盖优先级最高）。
- **表补丁（`tables/*.json`）**：不同模组修改同一槽位的**不同字节偏移**时自动无冲突合并；仅在字节区间重叠时按 `table/<PACK>/<slot>@0x<off>` 在启动器中解决冲突。
- **独立 DLC 包（`addcont/<16字符标签>/`）**：自动追加到运行时 DLC 列表，与玩家原生/Converted Steam DLC 共存。

---

## 三、命令行工具 `mod_tool`（制作、转换与校验）

无需额外依赖。源码仓库直接用 Python，发布包直接用 `DW8XL.exe --mod-tool`：

```bash
# 查看某个槽位的信息（支持 --json 给脚本/AI 使用）
python scripts/modding/mod_tool.py inspect D:\DW8XL\GameData LINKDATA1 7602 --json
DW8XL.exe --mod-tool inspect D:\DW8XL\GameData LINKDATA1 7602 --json

# 提取槽位（默认自动解压 Koei 分块 zlib；加 --raw 保留原压缩块）
python scripts/modding/mod_tool.py extract D:\DW8XL\GameData LINKDATA1 7602 -o work\7602.bin

# 按 Koei 分块 zlib（最高压缩级别）重新打包
python scripts/modding/mod_tool.py pack-koei work\7602_edit.bin -o UserData\mods\my-mod\linkdata\LINKDATA1\7602.bin --chunk 0x40000

# 把单个 Steam/PC 版素材转成 PS4 格式（模型 / _A2G 动作 / 界面 GT1G / 音乐 / 关卡等）
python scripts/modding/mod_tool.py convert-steam pc_mod.bin -o UserData\mods\my-mod\linkdata\LINKDATA1\7602.bin --kind officer

# 新建标准模组骨架
python scripts/modding/mod_tool.py init UserData\mods\my-mod --name "我的模组" --author "你" --version "1.0"

# 校验模组目录或 .zip（检查结构、DDS、XML、settings 与 Params 交叉引用、PS4 32 骨骼上限、槽位范围与压缩流，支持 --json）
python scripts/modding/mod_tool.py validate UserData\mods\my-mod --game D:\DW8XL\GameData --json

# 校验并打包为可分发的 .zip（自动跳过 .git / __pycache__ / *.pyc 等杂项）
python scripts/modding/mod_tool.py pack UserData\mods\my-mod -o dist\my-mod.zip --game D:\DW8XL\GameData

# 把散装 PC 模型（_M1G/.g1m + BC1/BC3 .dds）直接转成 PS4 模型包
python scripts/modding/mod_tool.py import-pc-model body.g1m tex0.dds tex1.dds -o UserData\mods\my-mod\linkdata\LINKDATA1\7602.bin --kind officer

# 把 .png/.jpg/.bmp/.tga/.webp 转成 DX9 BC3 (DXT5) .dds 贴图（尺寸须为 4 的倍数）
python scripts/modding/mod_tool.py encode-dds recolor.png -o UserData\mods\my-mod\textures\8735cec612345678.dds

# 把 .ogg（48 kHz 立体声 Vorbis）/ KOVS / _L1G（或经 ffmpeg 转换 .wav/.mp3/.flac）转成 PS4 _L1G BGM 槽位
python scripts/modding/mod_tool.py convert-audio bgm.ogg -o UserData\mods\my-mod\linkdata\LINKDATA\123.bin --loop-sample 0

# 快速扫描 1.04 更新包（检查哪些武将/文件会覆盖 LINKDATA）
python scripts/modding/mod_tool.py scan-update D:\DW8XL\UpdateData --filter Ryoreiki --json

# 快速扫描 LINKDATA 槽位文件头（按魔数筛选）
python scripts/modding/mod_tool.py scan-slots D:\DW8XL\GameData LINKDATA1 --start 7600 --limit 16 --magic _M1G --json

# 查看当前启用模组与全部冲突（支持 --json）
python scripts/modding/mod_tool.py conflicts UserData\mods --config UserData\mods.json --game D:\DW8XL\GameData --json
```

---

## 四、制作 DW8XL 模组的关键注意事项

1. **1.04 更新包覆盖坑（`UpdateData/PATCH/DATA/`）**
   - 1.04 更新里包含 211 个文件（例如吕玲绮 `U081_Ryoreiki_00.bin.gz`），会**优先于** `LINKDATA1.BIN` 同名内容被游戏读取。
   - 修改这些武将/数据时，如果只覆盖 `linkdata/LINKDATA1/<槽位>.bin` 不会生效——需要同时（或改为）在模组里放 `PATCH/DATA/<文件名>`。
2. **PS4 固定贴图池限制**
   - 武将（6 张）、坐骑（4 张）、武器（4 张）会被加载进游戏预分配的固定尺寸贴图池，且游戏不做越界检查。用 `convert-steam --kind officer|mount|weapon` 转换时会自动对齐 PS4 平台 11 的 8×8 Morton 排块与层数。
3. **刚体/蒙皮子网格标志（`G1M 0x10008`）**
   - 子网格 `submesh[0]` 的 bit 1（`0x02`）区分刚体（`55`/`63`）和蒙皮（`53`/`61`）。如果顶点布局没有骨骼权重/索引（语义 `1`/`2`），必须置 `0x02`，否则模型会被着色器塌缩成不可见。
4. **验证生效（`UserData\run.log`）**
   - `Mods: N LINKDATA slot override(s)`
   - `Linkdata mods: LINKDATA1: N slot(s) overridden (...)`
   - `Linkdata mod read LINKDATA1 <slot>`（游戏首次读取该槽位时打印）
   - `Texture replacements: N loaded`

---

## 五、AI 辅助制作（自带 Agent Skill）

仓库内置了符合通用 Agent Skills 规范的技能包：[`skills/dw8xl-modding/`](../skills/dw8xl-modding/SKILL.md)（含 [格式速查](../skills/dw8xl-modding/references/formats.md) 与 [`mod.json` Schema](../skills/dw8xl-modding/references/mod-json-schema.json)）。

你可以直接把 `skills/dw8xl-modding` 复制到 Claude Code、Antigravity、Cursor、Codex 等 AI 助手的 skills 目录，让 AI 自动调用 `mod_tool.py --json` 完成**查槽位 → 提取/转换 PC Mod → 校验打包 → 按 `run.log` 排查**全流程。
