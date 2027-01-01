# Troubleshooting

## 1. Check the Top Health Summary in `run.log`

Every launch prints three key lines at the top of `UserData/run.log`:

```text
DW8XL PC Port v0.3.1
Health: os=Windows-11 | res=native out=1920x1080 aa=fsr3 | update=on | mods=1 (soldier-crowd-spawn) | dlc=v10+dw8e(410)
...
Summary: os=Windows-11 | res=native out=1920x1080 aa=fsr3 fps=60 | patches=5 | mods=1 (soldier-crowd-spawn) | dlc=v10+dw8e(410)
```

When opening a GitHub issue, use **Advanced → Export diagnostics…** in the launcher to generate a redacted `.zip` (no game files, saves, or personal paths).

## 2. Common Issues

| Symptom | Cause & Fix |
| --- | --- |
| Banner says runtime is outdated | Run an incremental rebuild on the **Build runtime** tab after updating the launcher. |
| Banner says Steam DLC output is old / missing stage effects | Converter version changed or conversion ran without a PS4 `GameData` folder. Re-convert Steam DLC on the **Game** tab. |
| Replaced Lu Lingqi / Lu Bu / Daqiao / Wang Yi and nothing changed | On 1.04, `UpdateData/PATCH/DATA/` shadows `LINKDATA`. Check [SLOTS.md](SLOTS.md), or use the launcher **Import model wizard…** (auto-checks the `PATCH/DATA` copy). |
| Custom costume stretches arms to origin or crashes | DW8XL PS4's skinning CB holds at most **32 bones** per submesh palette. Re-import via `mod_tool.py import-dw8e` or the launcher wizard (auto-splits & updates `FM1G`). Use **Validate mod** to catch issues early. |
| Visual corruption after shader translator changes | Click **Clear shader cache** on the **Advanced** tab. |
| Game hangs without crashing | Press **`F10`** to dump thread stacks & audio status into `run.log`, then export diagnostics. |
| Mod conflicts | No manual load-order sorting needed; use **Resolve conflicts…** on the **Mods** tab to pick winners per colliding resource. |
| No `Insert` key on Steam Deck | Press **`LT + R3`** on the gamepad to toggle the in-game menu. |

## 3. Diagnostic Keys & Flags

- **`F10`**: dumps thread stacks and audio voices to `run.log`.
- **`F11`**: captures a frame into `UserData/user/captures` (enable diagnostic mode on **Advanced**, or set `SANCTUARY_DIAG_STATS=1` in `debug_env.txt`).
- **GPU crash checkpoints**: enable on **Advanced** (`SANCTUARY_GPU_CHECKPOINTS=1`) to log the last executed draw and shader hash on `device lost`.
