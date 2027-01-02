# DW8XL PS4 Binary Formats Quick Reference

## 1. `LINKDATA*.IDX` / `LINKDATA*.BIN`
Four archive pairs in `GameData/`: `LINKDATA` (0), `LINKDATA1` (1), `LINKDATA2` (2), `LINKDATA3` (3).
- Each `.IDX` record is **32 bytes** (`<4Q`, little-endian):
  - `offset` (`u64`): byte offset in `.BIN`
  - `unpacked_size` (`u64`): uncompressed payload size
  - `stored_size` (`u64`): stored byte length in `.BIN`
  - `flags` (`u64`): `0` = raw/uncompressed, `1` = Koei chunked-zlib
- Virtual overrides (`SANCTUARY_LINKDATA_MODS`) append mod files after the end of `.BIN` aligned to `0x100`, update the `.IDX` record in memory, and never modify the original files.

## 2. Koei Chunked-zlib (`flags = 1`, also `UpdateData/PATCH/DATA/*.bin.gz`)
Header:
- `u32 chunk_size` (`0x10000` or `0x40000`)
- `u32 chunk_count`
- `u32 unpacked_size`
- `u32 stored_sizes[chunk_count]` (padded to next `0x80` boundary)
Each chunk starts at an `0x80`-aligned offset:
- `u32 stream_len`
- `stream_len` bytes of zlib stream (use level 9 / `zlib.Z_BEST_COMPRESSION` to match game files).

## 3. Containers & Models (`_M1G` + `GT1G`)
Standard outer container (`split()`/`join()`):
- `u32 count`, then `count` pairs of `(u32 offset, u32 size)`.
Model package: `[part0: _M1G, part1: GT1G]`.
- PS4 shaders (`GM1G` `0x10009`): `PBB-AN`, `PBB-ANSss`, `PBB-ANbSss`, `PBB-ACN`, `PBB-Lm`, `PBB-LmN`, `PBB-EmLm`, `PBB-EmLmN`.
- `GM1G` `0x10008` submesh records (`56` bytes = `<14I`):
  - `submesh[0]` bit 1 (`0x02`) selects rigid (`55`/`63`) vs. skinned (`53`/`61`).
  - If a vertex layout lacks semantics `1` (`BLENDWEIGHT`) and `2` (`BLENDINDICES`), `submesh[0]` **must** have bit 1 set (`submesh[0] |= 2`).

## 4. Textures (`GT1G`, Platform `11`)
- PS4 models use `platform = 11` with 8×8-block Morton-tiled layout (`steam_dlc.tile_order`).
- Formats: `0x60` (BC1), `0x62` (BC3).
- Fixed pool sizes (`SLOTS` in `scripts/dlc/steam_dlc.py`):
  - `officer`: 6 textures — `(2048² m10, 2048² m10, 1024² m9, 2048² m10, 1024×512 m1, 1024² m9)`
  - `mount`: 4 textures — `4 × 2048² m10`
  - `weapon`: 4 textures — `4 × 512² m8`

## 5. Runtime Texture Overrides (`textures/<hash>.dds`)
- File name must start with 16 hex digits matching the GPU texture hash dumped by `SANCTUARY_DUMP_TEXTURES=1`.
- Format: standard DDS (`DDS ` magic).
- Precedence (last wins): Button icons → enabled mod `textures/` in load order → `UserData/user/textures/`.

## 6. Executable XML Patches (`patches/*.xml`)
- Same signature-based XML format as `patches/DW8XL.xml`.
- Enabled mods' XML files are merged after built-in patches; patches with `isEnabled="true"` activate automatically when the mod is enabled.

## 7. `UpdateData/PATCH/DATA/` Precedence
On DW8XL 1.04, files inside `UpdateData/PATCH/DATA/` (e.g., `U081_Ryoreiki_00.bin.gz`) override the matching archive copy in `LINKDATA*.BIN`. Check there before assuming a `LINKDATA1` override is ignored.
