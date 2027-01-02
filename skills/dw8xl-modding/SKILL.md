---
name: dw8xl-modding
description: Create, inspect, convert, validate, and debug mods for DW8XL PC Port (Dynasty Warriors 8: Xtreme Legends PS4 runtime). Use whenever the user asks to make a mod, replace a LINKDATA slot, replace a DDS texture, port a Steam/PC DW8XL mod to PS4, write a patches/*.xml patch, or troubleshoot mod loading and conflicts.
---

# DW8XL PC Port Modding Skill

Use this skill to build and verify mods cleanly **without ever modifying the player's original `GameData/` or `UpdateData/`**.

## Tool Entry Point

Use either Python from the repository root or the packaged launcher executable:

- Source tree: `python scripts/modding/mod_tool.py <command> ...`
- Packaged release: `DW8XL.exe --mod-tool <command> ...`

Always prefer `--json` on `inspect`, `validate`, and `conflicts` so results are easy to parse reliably.

## Standard Mod Layout

```text
<mod-name>/
├── mod.json                           # Metadata (see references/mod-json-schema.json)
├── README.md                          # Optional description
├── preview.png                        # Optional thumbnail (preview/cover/screenshot)
├── linkdata/
│   ├── LINKDATA/<slot>[_label].bin    # Pack 0 slot override (compressed or uncompressed)
│   ├── LINKDATA1/<slot>[_label].bin   # Pack 1 slot override (officers, stages, effects)
│   ├── LINKDATA2/<slot>[_label].bin   # Pack 2 slot override
│   └── LINKDATA3/<slot>[_label].bin   # Pack 3 slot override
├── tables/
│   └── <PACK>_<slot>[_label].json     # Declarative byte/typed writes merged conflict-free on launch
├── addcont/
│   └── <16-char-label>/               # Standalone DLC pack (USRDIR/DLC/INFO + DATA/)
├── textures/
│   ├── <16-hex-hash>.dds              # Runtime DDS texture override (highest priority after user/textures)
│   └── <16-hex-hash>.png              # Auto-encoded to DX9 BC3 .dds & cached on launch (dimensions % 4 == 0)
├── patches/
│   └── *.xml                          # Executable XML patches (same format as patches/DW8XL.xml)
└── PATCH/DATA/<file>                  # Optional loose-file override (e.g. 1.04 updated models)
```

Load order is automatic: declare `requires` / `after` / `before` in `mod.json` when ordering matters, and resolve individual asset collisions via `winners` in `mods.json` (or the launcher's **Resolve conflicts…** dialog) — never ask users to manually sort the entire mod list.

## Core Workflows

### 1. Inspect and extract an existing game slot
```bash
python scripts/modding/mod_tool.py inspect <GameData> LINKDATA1 7602 --json
python scripts/modding/mod_tool.py extract <GameData> LINKDATA1 7602 -o work/7602.bin
```
Check `flags` (`1` = Koei chunked-zlib, `0` = uncompressed), `g1t.textures`, and `m1g.geometry[].submesh_flags`.

### 2. Scaffold a new mod
```bash
python scripts/modding/mod_tool.py init UserData/mods/my-mod --name "My Mod" --author "You" --version "1.0" --desc "Short description"
```

### 3. Convert a Steam/PC DW8XL asset or loose PC model to PS4 format
```bash
python scripts/modding/mod_tool.py convert-steam pc_asset.bin -o UserData/mods/my-mod/linkdata/LINKDATA1/7602.bin --kind officer
python scripts/modding/mod_tool.py import-pc-model body.g1m tex0.dds tex1.dds -o UserData/mods/my-mod/linkdata/LINKDATA1/7602.bin --kind officer
python scripts/modding/mod_tool.py encode-dds recolor.png -o UserData/mods/my-mod/textures/8735cec612345678.dds
python scripts/modding/mod_tool.py convert-audio bgm.ogg -o UserData/mods/my-mod/linkdata/LINKDATA/123.bin --loop-sample 0
```
Use `--kind officer` (6 fixed textures), `mount` (4 fixed textures), `weapon` (4 fixed textures), or `none` (arbitrary size / motions / UI / music / stage).
Pass `--gamedata <GameData>` when converting stages or stage effects.

### 3b. Scan 1.04 `PATCH/DATA` shadows and `LINKDATA` slots
```bash
python scripts/modding/mod_tool.py scan-update <UpdateData> --filter Ryoreiki --json
python scripts/modding/mod_tool.py scan-slots <GameData> LINKDATA1 --start 7600 --limit 16 --magic _M1G --json
```

### 4. Recompress a modified slot file (optional, matches PS4 layout)
```bash
python scripts/modding/mod_tool.py pack-koei work/7602_edited.bin -o UserData/mods/my-mod/linkdata/LINKDATA1/7602.bin --chunk 0x40000
```
`scripts/modding/mods.py` automatically detects Koei chunked-zlib (`flags=1`) and reads the unpacked size from the header.

### 5. Validate, check conflicts, and pack for distribution
```bash
python scripts/modding/mod_tool.py validate UserData/mods/my-mod --game <GameData> --json
python scripts/modding/mod_tool.py conflicts UserData/mods --config UserData/mods.json --game <GameData> --json
python scripts/modding/mod_tool.py pack UserData/mods/my-mod -o dist/my-mod.zip --game <GameData>
```
`validate` also verifies `mod.json` `settings`/`presets`/`requires`/`conflicts`/`preview`, validates `.png` texture dimensions (multiples of 4, `>= 4x4`), cross-checks `settings` keys against `patches/*.xml` `Params=`, and rejects `_M1G` bone palettes exceeding the PS4 32-bone limit. Fix every item in `errors` before asking the user to launch the game. The launcher's **Mods** tab also provides search/filtering, right-click actions, **New mod…**, **Validate**, and **Export .zip…**.

## Critical DW8XL Pitfalls

1. **1.04 `UpdateData/PATCH/DATA/` shadows `LINKDATA*.BIN`**: Some officers (e.g., Lu Lingqi `U081_Ryoreiki_00.bin.gz`) have updated copies in `UpdateData/PATCH/DATA/`. Check `UpdateData/PATCH/DATA/` first; if the file exists there, override it as a loose file (`PATCH/DATA/<filename>`) in addition to or instead of `linkdata/LINKDATA1/`.
2. **Fixed PS4 texture pools (`SLOTS`)**: Officers (6 textures), mounts (4), and weapons (4) load into preallocated GPU texture pools with **zero bounds checking**. Wrong texture count, dimensions, mip count, or platform layout causes delayed crashes or hangs.
3. **Rigid vs. skinned submesh flag (`G1M` `0x10008`)**: Bit 1 (`0x02`) on `submesh[0]` selects rigid (`55`/`63`) vs. skinned (`53`/`61`). Any submesh lacking `BLENDWEIGHT` (1) and `BLENDINDICES` (2) **must** set `submesh[0] |= 2` or the weapon/mesh collapses invisibly.
4. **Never touch `eboot.bin`, `sce_module`, or `sce_sys` via loose files**: Executable modifications go strictly in `patches/*.xml`.
5. **Verify in `run.log`**: Look for:
   - `Mods: N LINKDATA slot override(s)`
   - `Linkdata mods: LINKDATA1: N slot(s) overridden (...)`
   - `Linkdata mod read LINKDATA1 <slot>`
   - `Texture replacements: N loaded`

## References

- Binary format quick reference: `references/formats.md`
- `mod.json` JSON Schema: `references/mod-json-schema.json`
