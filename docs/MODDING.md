# DW8XL PC Port Modding Guide

[简体中文](MODDING.zh-CN.md) · **English**

Starting with **v0.3.0**, DW8XL PC Port includes a complete, non-destructive mod system. All overrides happen at launch and read time — **your original `GameData` and `UpdateData` files are never modified**, and mods can be toggled, reordered, or removed at any time in the launcher.

---

## 1. Using Mods (Launcher **Mods** Tab)

1. Open `DW8XL.exe` and go to the **Mods** tab.
2. Keep **Enable mods** checked (on by default).
3. Click **Import mod…** and pick a `.zip` archive or mod folder — or drop folders/`.zip` files straight into `UserData\mods\` and click **Refresh**.
4. Use **Enable / Disable** (or double-click) to toggle mods. **No manual sorting is required**: non-conflicting mods work together automatically, and author-declared dependencies (`requires` / `after` / `before` in `mod.json`) are ordered automatically.
   - Only when two mods touch the same `LINKDATA` slot, texture hash, or loose file does the **Conflicts** column show `⚠` — click **Resolve conflicts…** to pick the winner per asset.
5. State and per-asset conflict winners (`winners`) are saved in `UserData\mods.json`.

---

## 2. Mod Folder Layout

A mod can combine any of the four asset types (an optional single wrapper folder is also accepted):

```text
my-mod/
├── mod.json                           # Metadata (optional, recommended)
├── README.md                          # Description (optional)
├── preview.png                        # Thumbnail (preview / cover / screenshot)
├── linkdata/                          # Virtual LINKDATA0..3 slot overrides
│   ├── LINKDATA/123.bin
│   ├── LINKDATA1/7602_ryoreiki.bin    # Decimal slot prefix + optional _label / -label
│   ├── LINKDATA2/42.bin
│   └── LINKDATA3/10.bin
├── tables/                            # Declarative binary table patches (conflict-free field merge)
│   └── LINKDATA1_7602_stats.json      # pack/slot + typed writes with optional expect guard
├── addcont/                           # Standalone add-on DLC folders (coexists with base/Steam DLC)
│   └── MYMODDLC00000001/              # Must be 16 chars, containing USRDIR/DLC/INFO & DATA/
├── textures/                          # Runtime texture overrides (.dds or auto-encoded .png)
│   ├── 8735cec612345678.dds           # Name must start with 16 hex digits
│   └── 8735cec6abcdef01.png           # .png is auto-encoded to DX9 BC3 .dds & cached on launch
├── patches/                           # Executable XML patches (same format as patches/DW8XL.xml)
│   └── custom.xml
└── PATCH/DATA/                        # Optional loose-file override (e.g. 1.04 updated models)
    └── U081_Ryoreiki_00.bin.gz
```

> **Safety rules**: symlinks and Windows junctions are rejected, and direct loose-file replacement of `eboot.bin`, `sce_module`, or `sce_sys` is blocked (put executable changes in `patches/*.xml`).

### `mod.json`

```json
{
  "id": "example-mod",
  "name": "Example Mod",
  "author": "Your Name",
  "version": "1.0.0",
  "description": "Shown in the launcher details panel.",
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

> Optional `settings` (`int`, `float`, `bool`, `choice`) and `presets` arrays enable the launcher's **Mod settings…** dialog with one-click presets, passed to matching `{param:KEY:...}` declarations in `patches/*.xml` (see `mods/soldier-crowd-spawn`). Optional `conflicts` warns when incompatible mods are enabled together.

### Precedence

- **Automatic ordering**: `requires` / `after` / `before` in `mod.json` are resolved topologically — no manual sorting required.
- **Loose files / `linkdata/` / textures**: an explicit per-asset choice in `mods.json` `winners` (set via **Resolve conflicts…**) always wins; otherwise the later mod in the resolved order wins.
- **Textures (`textures/*.dds` / `.png`)**: button icons → enabled mod `textures/` (conflicts follow `winners`) → `UserData\user\textures\` (personal overrides always win).
- **Table patches (`tables/*.json`)**: non-overlapping byte-range edits on the same LINKDATA slot merge automatically with zero conflicts; overlapping writes resolve via `table/<PACK>/<slot>@0x<off>`.
- **Add-on DLC (`addcont/<16-char-label>/`)**: appended alongside player PS4 / Steam DLC folders at launch.

---

## 3. CLI Tool: `mod_tool` (Inspect, Convert, Pack & Validate)

No extra dependencies required. Run with Python from the repo, or via `DW8XL.exe --mod-tool` in a packaged release:

```bash
# Inspect a LINKDATA slot (pass --json for scripts/AI agents)
python scripts/modding/mod_tool.py inspect D:\DW8XL\GameData LINKDATA1 7602 --json
DW8XL.exe --mod-tool inspect D:\DW8XL\GameData LINKDATA1 7602 --json

# Extract a slot (uncompressed by default; --raw keeps the stored blob)
python scripts/modding/mod_tool.py extract D:\DW8XL\GameData LINKDATA1 7602 -o work\7602.bin

# Recompress into Koei chunked-zlib (level 9)
python scripts/modding/mod_tool.py pack-koei work\7602_edit.bin -o UserData\mods\my-mod\linkdata\LINKDATA1\7602.bin --chunk 0x40000

# Convert a single Steam/PC DW8XL asset to PS4 format
python scripts/modding/mod_tool.py convert-steam pc_mod.bin -o UserData\mods\my-mod\linkdata\LINKDATA1\7602.bin --kind officer

# Scaffold a new mod folder
python scripts/modding/mod_tool.py init UserData\mods\my-mod --name "My Mod" --author "You" --version "1.0"

# Validate a mod folder or .zip (structure, DDS, XML, settings/Params cross-check, PS4 32-bone limit; supports --json)
python scripts/modding/mod_tool.py validate UserData\mods\my-mod --game D:\DW8XL\GameData --json

# Validate and pack into a distributable .zip (skips .git, __pycache__, *.pyc, etc.)
python scripts/modding/mod_tool.py pack UserData\mods\my-mod -o dist\my-mod.zip --game D:\DW8XL\GameData

# Convert loose PC model files (_M1G/.g1m + BC1/BC3 .dds) into a PS4 model pack
python scripts/modding/mod_tool.py import-pc-model body.g1m tex0.dds tex1.dds -o UserData\mods\my-mod\linkdata\LINKDATA1\7602.bin --kind officer

# Encode a .png/.jpg/.bmp/.tga/.webp image into DX9 BC3 (DXT5) .dds (dimensions must be multiples of 4)
python scripts/modding/mod_tool.py encode-dds recolor.png -o UserData\mods\my-mod\textures\8735cec612345678.dds

# Convert .ogg (48 kHz stereo Vorbis) / KOVS / _L1G (or .wav/.mp3/.flac via ffmpeg) to a PS4 _L1G BGM slot
python scripts/modding/mod_tool.py convert-audio bgm.ogg -o UserData\mods\my-mod\linkdata\LINKDATA\123.bin --loop-sample 0

# List 1.04 UpdateData/PATCH/DATA files that shadow LINKDATA entries
python scripts/modding/mod_tool.py scan-update D:\DW8XL\UpdateData --filter Ryoreiki --json

# Fast header scan over LINKDATA slots
python scripts/modding/mod_tool.py scan-slots D:\DW8XL\GameData LINKDATA1 --start 7600 --limit 16 --magic _M1G --json

# Report enabled mods and all conflicts (supports --json)
python scripts/modding/mod_tool.py conflicts UserData\mods --config UserData\mods.json --game D:\DW8XL\GameData --json
```

---

## 4. Key DW8XL Gotchas

1. **1.04 `UpdateData/PATCH/DATA/` shadows `LINKDATA*.BIN`**: 211 files in the 1.04 update (for example Lu Lingqi's `U081_Ryoreiki_00.bin.gz`) take precedence over `LINKDATA1.BIN`. If a file exists there, override it via `PATCH/DATA/<filename>` in your mod.
2. **Fixed PS4 texture pools**: officers (6 textures), mounts (4), and weapons (4) load into preallocated GPU texture pools with no bounds checks. Always convert PC models with `convert-steam --kind officer|mount|weapon`.
3. **Rigid vs. skinned submesh flag (`G1M 0x10008`)**: bit 1 (`0x02`) of `submesh[0]` selects rigid (`55`/`63`) vs. skinned (`53`/`61`). Meshes without `BLENDWEIGHT` (1) or `BLENDINDICES` (2) must have `0x02` set or they collapse invisibly.
4. **Checking `UserData\run.log`**:
   - `Mods: N LINKDATA slot override(s)`
   - `Linkdata mods: LINKDATA1: N slot(s) overridden (...)`
   - `Linkdata mod read LINKDATA1 <slot>` (logged on first read)
   - `Texture replacements: N loaded`

---

## 5. AI-Assisted Modding (Built-In Agent Skill)

The repository ships a portable Agent Skill at [`skills/dw8xl-modding/`](../skills/dw8xl-modding/SKILL.md) (with [format reference](../skills/dw8xl-modding/references/formats.md) and [`mod.json` schema](../skills/dw8xl-modding/references/mod-json-schema.json)).

Copy `skills/dw8xl-modding` into your coding agent's skills directory (Claude Code, Antigravity, Cursor, Codex, etc.) so the AI can call `mod_tool.py --json` to inspect slots, port Steam/PC assets, validate mods, and diagnose `run.log`.
