# 常见问题与排查 / Troubleshooting

## 1. 先看 `run.log` 顶部健康摘要

每次启动游戏，`UserData/run.log` 开头都会打印三行关键状态：

```text
DW8XL PC Port v0.3.1
Health: os=Windows-11 | res=native out=1920x1080 aa=fsr3 | update=on | mods=1 (soldier-crowd-spawn) | dlc=v10+dw8e(410)
...
Summary: os=Windows-11 | res=native out=1920x1080 aa=fsr3 fps=60 | patches=5 | mods=1 (soldier-crowd-spawn) | dlc=v10+dw8e(410)
```

报告问题时，请在启动器 **「高级」页 →「导出诊断包…」** 生成 `.zip`（会自动隐去用户名和绝对路径，不含游戏文件和存档），直接拖入 GitHub Issue。

## 2. 常见现象速查

| 现象 | 原因与解决方法 |
| --- | --- |
| 启动器顶部提示「运行时仍为旧版」 | 升级启动器后尚未重编运行时。点击提示条右侧按钮去「编译运行时」页执行增量编译。 |
| 提示「旧版 Steam DLC 转换结果」或地图特效缺失 | 转换器版本已升级，或当时未关联 PS4 游戏目录。回到「游戏」页先删除旧结果或直接重新转换 Steam DLC。 |
| 替换了吕玲绮/吕布/大乔/王异等武将却没生效 | 这些武将（以及部分武器）在 1.04 更新里位于 `UpdateData/PATCH/DATA/`，会覆盖 `LINKDATA`。查看 [SLOTS.zh-CN.md](SLOTS.zh-CN.md)，或使用启动器「导入模型向导…」（会自动勾选同步写入 `PATCH/DATA`）。 |
| 自制或导入的服装手臂拉长 / 进入战斗崩溃 | DW8XL PS4 蒙皮常量缓冲区最多 **32 根骨骼**。请使用 `mod_tool.py import-dw8e` 或启动器向导重新导入（自动分块并更新 `FM1G` 计数）；可用「校验模组」提前拦截超限模型。 |
| 修改着色器代码后画面异常或闪退 | 在启动器「高级」页点击 **「清除着色器缓存」**。 |
| 游戏卡死不退出 | 按 **`F10`** 把线程栈与音频状态写入 `run.log`，再导出诊断包反馈。 |
| 模组冲突 | 「模组」页无需手动排序；点「解决冲突…」直接为冲突资源指定生效模组。 |
| Steam Deck 找不到 `Insert` 键 | 游戏内菜单可使用手柄 **`LT + R3`** 打开/关闭。 |

## 3. 诊断快捷键与环境变量

- **`F10`**：转储线程栈与音频通道状态到 `run.log`。
- **`F11`**：抓帧到 `UserData/user/captures`（需在「高级」页开启诊断模式，或在 `debug_env.txt` 写 `SANCTUARY_DIAG_STATS=1`）。
- **显卡驱动崩溃定位**：在「高级」页勾选「记录显卡崩溃位置」（`SANCTUARY_GPU_CHECKPOINTS=1`），`device lost` 后会在 `run.log` 列出最后执行到的绘制与着色器哈希。
