"""The launcher's UI language: the Chinese text in the code is the key, EN its English.

LANG is chosen once at import: launcher.json "language" ('zh', 'en' or 'auto', the default);
'auto' is Chinese when the Windows UI language is Chinese, else English. DW8XL_LANG=zh/en
overrides it (for testing). A change in the launcher applies after restarting it.

SPDX-License-Identifier: GPL-2.0-or-later
"""
import json
import os
import sys
from pathlib import Path

LANGUAGES = ('auto', 'zh', 'en')


def config_path():
    """launcher.json, found the way dw8xl_launcher.pyw finds its data folder."""
    if getattr(sys, 'frozen', False):
        default = Path(sys.executable).resolve().parent / 'UserData'
    else:
        default = Path(__file__).resolve().parent.parent
    return Path(os.environ.get('SANCTUARY_DATA_DIR') or default) / 'launcher.json'


def configured_language():
    """The launcher.json setting: 'auto', 'zh' or 'en'."""
    try:
        value = json.loads(config_path().read_text(encoding='utf-8')).get('language', 'auto')
    except (OSError, ValueError, AttributeError):
        value = 'auto'
    return value if value in LANGUAGES else 'auto'


def system_language():
    """'zh' for Chinese system UI language / locale, else 'en'."""
    if os.name == 'nt':
        try:
            import ctypes
            return 'zh' if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x04 else 'en'
        except (AttributeError, OSError):
            return 'en'
    for var in ('LC_ALL', 'LC_MESSAGES', 'LANG'):
        value = os.environ.get(var, '').strip().lower()
        if value:
            return 'zh' if value.startswith('zh') else 'en'
    return 'en'


def choose_language():
    value = os.environ.get('DW8XL_LANG', '').strip().lower() or configured_language()
    return value if value in ('zh', 'en') else system_language()


def tr(text):
    """The text in the UI language (the Chinese text itself when that is Chinese or has no entry)."""
    return EN.get(text, text) if LANG == 'en' else text


EN = {
    # ---- option lists
    '关': 'Off',
    '自动（按连接的手柄）': 'Automatic (the connected controller)',
    '按键图标': 'Button icons',
    'DLSS（NVIDIA RTX）': 'DLSS (NVIDIA RTX)',
    '官方源': 'Official servers',
    '清华 TUNA 镜像': 'Tsinghua TUNA mirror',
    '中科大 USTC 镜像': 'USTC mirror',
    '窗口': 'Windowed',
    '无边框全屏': 'Borderless fullscreen',
    '独占全屏': 'Exclusive fullscreen',
    '16:9（1920×1080）': '16:9 (1920×1080)',
    '21:9 超宽（2560×1080）': '21:9 ultrawide (2560×1080)',
    '32:9 超宽（3840×1080）': '32:9 ultrawide (3840×1080)',
    '1920×1080（原生）': '1920×1080 (native)',
    '2560×1440（实验性）': '2560×1440 (experimental)',
    '3840×2160（实验性）': '3840×2160 (experimental)',
    '2560×1080（原生）': '2560×1080 (native)',
    '3440×1440（实验性）': '3440×1440 (experimental)',
    '5120×2160（实验性）': '5120×2160 (experimental)',
    '3840×1080（原生）': '3840×1080 (native)',
    '16:10（1920×1200，测试中）': '16:10 (1920×1200, beta)',
    '1920×1200（原生）': '1920×1200 (native)',
    '5120×1440（实验性）': '5120×1440 (experimental)',
    '默认': 'Default',
    # ---- keyboard rows (PS4 button, action)
    '□ 普通攻击': '□ Normal attack',
    '△ 蓄力攻击': '△ Charge attack',
    '○ 无双乱舞 / 确认': '○ Musou attack / Confirm',
    '✕ 跳跃 / 返回': '✕ Jump / Back',
    'L1 防御 / 视角': 'L1 Guard / Camera',
    'R1 切换武器': 'R1 Switch weapon',
    'L2 呼唤战马': 'L2 Call horse',
    'R2 切换地图': 'R2 Toggle map',
    'R3 觉醒 (Rage)': 'R3 Rage',
    'OPTIONS 信息 / 跳过': 'OPTIONS Info / Skip',
    '触摸板 暂停菜单': 'Touchpad Pause menu',
    '触摸板(右)': 'Touchpad (right)',
    '移动 前': 'Move forward',
    '移动 后': 'Move back',
    '移动 左': 'Move left',
    '移动 右': 'Move right',
    '镜头 上': 'Camera up',
    '镜头 下': 'Camera down',
    '镜头 左': 'Camera left',
    '镜头 右': 'Camera right',
    '十字键 上 (护卫指令)': 'D-pad up (bodyguard orders)',
    '十字键 下': 'D-pad down',
    '十字键 左': 'D-pad left',
    '十字键 右': 'D-pad right',
    # ---- controller rows and pad buttons
    '○ 无双 / 确认': '○ Musou / Confirm',
    'L1 防御': 'L1 Guard',
    'R3 觉醒': 'R3 Rage',
    '按下左摇杆 LS': 'Left stick press LS',
    '按下右摇杆 RS': 'Right stick press RS',
    '触摸板': 'Touchpad',
    '（不使用）': '(unused)',
    # ---- game folder and update checks
    '该文件夹里没有 eboot.bin': 'this folder has no eboot.bin',
    '该文件夹里没有 sce_sys/param.sfo': 'this folder has no sce_sys/param.sfo',
    '找不到这个文件夹。': 'Folder not found.',
    '补丁在子文件夹「{name}」里，请选到那一层。':
        'The update is in the subfolder "{name}"; choose that folder instead.',
    '这里没有 eboot.bin。请选补丁解包后的那一层文件夹（里面有 eboot.bin 和 sce_sys）。':
        'No eboot.bin here. Choose the folder of the unpacked update (the one with eboot.bin and sce_sys).',
    '这里没有 sce_sys/param.sfo，补丁可能没有完整解包。':
        'No sce_sys/param.sfo here; the update may not be fully unpacked.',
    '这是游戏本体（{title_id} {version}），不是更新补丁。本体请填在上面的「游戏目录」。':
        'This is the base game ({title_id} {version}), not an update. Put the base game in "Game folder" above.',
    '补丁目录不能和游戏目录相同或互相包含，请把补丁解包到单独的文件夹。':
        'The update folder cannot be the game folder or be inside it (or contain it). '
        'Unpack the update to a separate folder.',
    '这个补丁属于 {title_id}，和游戏目录的 {game_id} 不是同一个版本的游戏。':
        'This update is for {title_id}, but the game folder holds {game_id}: not the same version of the game.',
    '已识别：{title_id} 更新补丁 v{version}': 'Found: {title_id} update v{version}',
    # ---- main window
    '游戏': 'Game',
    '显示与画质': 'Display',
    '键盘键位': 'Keyboard',
    '手柄': 'Controller',
    '编译运行时': 'Build runtime',
    '高级': 'Advanced',
    '就绪': 'Ready',
    '保存设置': 'Save settings',
    '▶ 开始游戏': '▶ Play',
    # ---- Game page
    '游戏目录（已解包的游戏，含 eboot.bin）': 'Game folder (the unpacked game, with eboot.bin)',
    '浏览…': 'Browse…',
    '更新补丁目录（可选）': 'Update folder (optional)',
    'DLC 文件夹（可选）': 'DLC folder (optional)',
    '语音数据（可选）': 'Voice data (optional)',
    'Xbox 图标样式': 'Xbox icon style',
    '重绘版': 'Redrawn',
    'PC 版 mod 原图': 'PC mod originals',
    '自定义': 'Custom',
    '导入…': 'Import…',
    '打开文件夹': 'Open folder',
    '选择一个 .zip 或文件夹，里面是 icon_A.dds 这类图标文件（文件名和格式与 launcher\\button_icons\\xbox 里的相同）。导入后样式切换为「自定义」，缺少的图标仍用重绘版。':
        'Pick a .zip or a folder with icon files such as icon_A.dds (same names and formats as in launcher\\button_icons\\xbox). The style switches to Custom; any icon missing from it stays the redrawn one.',
    '自定义图标的文件夹：也可以手动把 .dds 文件放进去，再把样式选为「自定义」。':
        'The folder of the custom icons: you can also put .dds files there by hand and choose Custom.',
    '选择图标 .zip（取消则选择文件夹）': 'Choose an icon .zip (cancel to choose a folder)',
    '选择图标文件夹': 'Choose the icon folder',
    '没有找到 .dds 图标文件。': 'No .dds icon files found.',
    '已导入 {n} 个图标文件到 {path}，样式已切换为「自定义」，下次启动游戏生效。':
        'Imported {n} icon files into {path}. The style is now Custom; it takes effect at the next start.',
    '另一个版本（如亚洲版、日版）的游戏目录，里面要有 LINKDATA.IDX 和 LINKDATA.BIN（LINKDATA1、LINKDATA2 和 movie 文件夹也会用上）。对话、战斗语音和过场动画会改用其中的，你自己的游戏文件不会被改动。':
        'The game folder of another release (e.g. the Asian or Japanese one) with LINKDATA.IDX and '
        'LINKDATA.BIN (LINKDATA1, LINKDATA2 and the movie folder are used too). Dialogue, battle '
        'voices and cutscenes come from there; your own game files are not changed.',
    '未设置：使用游戏自带的语音。': 'Not set: the game\'s own voices.',
    '这个文件夹里没有 LINKDATA.IDX 和 LINKDATA.BIN。': 'This folder has no LINKDATA.IDX and LINKDATA.BIN.',
    '启动时比较两份索引，只换语音；结果写在 run.log 的「Voice:」一行。':
        'At start the two indexes are compared and only the voices are swapped; run.log tells the '
        'result on its "Voice:" line.',
    'DLC 必须是已经解包的文件夹（加密的 PKG 不能直接用）。':
        'DLC must be unpacked folders (an encrypted PKG cannot be used directly).',
    '未设置：按游戏目录旁的 addcont 自动查找。有 DLC 时，点「浏览…」选择 addcont 文件夹，'
    '或其中 {title_id} 那一级。':
        'Not set: addcont beside the game folder is searched automatically. If you have DLC, click '
        '"Browse…" and choose the addcont folder, or the {title_id} folder inside it.',
    '没有找到 DLC。请选 addcont 或其中 {title_id} 这一级；每个 DLC 是一个以 16 位编号命名的'
    '子文件夹，而且要先解包。':
        'No DLC found. Choose the addcont folder or the {title_id} folder inside it; each DLC is a '
        'subfolder named with a 16-character id, and must be unpacked first.',
    '找到 {count} 个 DLC：{names}': 'Found {count} DLC folders: {names}',
    '找到 {count} 个 DLC（在 {folder} 里）：{names}': 'Found {count} DLC folders (in {folder}): {names}',
    '启动时叠加更新补丁（不勾选则只运行本体）':
        'Apply the update when starting (unchecked: run the base game only)',
    '从自己的 PKG 解包（首次使用）': 'Unpack from your own PKG (first-time setup)',
    '解包本体 PKG…': 'Unpack game PKG…',
    '解包更新补丁 PKG…': 'Unpack update PKG…',
    '只支持从你自己的主机导出的 fake PKG（fPKG）；零售加密 PKG 需要主机密钥，不支持。'
    '本项目不提供任何游戏文件。解包可中断，再次运行会继续。':
        'Only fake PKGs (fPKG) dumped from your own console are supported; encrypted retail PKGs need '
        'console keys and are not. This project provides no game files. Unpacking can be interrupted '
        'and continues when run again.',
    '打开存档文件夹': 'Open save folder',
    '查看日志': 'View log',
    # ---- Display page
    '显示模式': 'Display mode',
    '垂直同步': 'V-Sync',
    '防止画面撕裂（略增输入延迟）': 'Prevents tearing (adds a little input lag)',
    '帧率显示': 'FPS counter',
    '在画面角落显示 FPS': 'Show FPS in a corner of the screen',
    '重置': 'Reset',
    '亮度（1.00 = 原样）': 'Brightness (1.00 = original)',
    '各向异性过滤': 'Anisotropic filtering',
    '时间抗锯齿': 'Temporal AA',
    'FXAA': 'FXAA',
    '配合 FSR 3 / DLSS 可再平滑光效边缘，略微变软。':
        'With FSR 3 / DLSS it smooths the edges of effects further, slightly softer.',
    '抗锯齿': 'Anti-aliasing',
    'RCAS 锐化': 'RCAS sharpening',
    '强度 0–100：数值越大，边缘越锐利，也越容易出现白边。选 FSR 3 时不用它：FSR 3 自己锐化（游戏内「FSR sharpness」），画面只锐化一次。':
        'Strength 0–100: higher values sharpen edges more, and white fringes show up sooner. Not used with '
        'FSR 3: FSR 3 sharpens its own picture (FSR sharpness in the game menu), so edges are sharpened once.',
    '锐化': 'Sharpening',
    '帧生成': 'Frame generation',
    'FSR 3 帧生成（实验性）': 'FSR 3 frame generation (experimental)',
    '超分档位': 'Upscaling',
    '原生（只抗锯齿）': 'Native (anti-aliasing only)',
    '超级质量（77%）': 'Ultra quality (77%)',
    '质量（67%）': 'Quality (67%)',
    '平衡（59%）': 'Balanced (59%)',
    '性能（50%）': 'Performance (50%)',
    '超高性能（33%）': 'Ultra performance (33%)',
    'FSR 3 / DLSS 时 3D 场景先按这个比例缩小渲染，再放大到「渲染分辨率」，界面保持清晰：'
    '更流畅，画面略软。原生 = 不缩小，只做抗锯齿（DLSS 下即 DLAA）。游戏里也能改。':
        'With FSR 3 / DLSS the 3D scene is drawn smaller by this ratio and enlarged to the render '
        'resolution; the HUD stays sharp. Faster, a little softer. Native = not reduced, anti-aliasing '
        'only (DLAA with DLSS). Also in the in-game menu.',
    '在两帧之间插入一帧，需要开启时间抗锯齿、120Hz 以上显示器，并使用全屏或无边框全屏。2K/4K 输出下会多占一些显存；显卡已经跑满时，原本的帧率会下降。':
        'Inserts a frame between two frames; needs temporal AA, a 120 Hz or faster display, and '
        'fullscreen or borderless fullscreen. It takes more video memory at 2K/4K, and lowers the real frame rate when the GPU is already at its limit.',
    '运动矢量': 'Motion vectors',
    '人物运动矢量': 'Character motion',
    '告诉 FSR 3 / DLSS 每个人物怎么移动（减少人群中的闪烁和拖影）；画面异常时可关闭':
        'Tells FSR 3 / DLSS how each character moves (less flicker and ghosting in crowds); '
        'turn off if the picture looks wrong',
    '画面比例': 'Aspect ratio',
    '渲染分辨率': 'Render resolution',
    '镜头距离': 'Camera distance',
    '士兵细节距离': 'Soldier detail distance',
    '小兵离镜头多远时还显示完整模型（带护甲和头盔）；更远的换成游戏自带的简化模型。调大后人多的战斗更吃 CPU 和显卡。':
        'How far from the camera common soldiers keep their full model (with armour and helmet); farther ones use '
        "the game's own simple model. Larger values cost more CPU and GPU time in crowded battles.",
    '士兵影子距离': 'Soldier shadow distance',
    '小兵离镜头多远时还有影子。再远就超出游戏阴影贴图的范围了，所以最多 150%。':
        "How far from the camera common soldiers still cast shadows. 150% at most: the game's shadow map ends "
        'there.',
    '景深': 'Depth of field',
    '远景 / 近景模糊': 'Distance / near blur',
    '战斗中远处背景（和贴近镜头的物体）的模糊。强度 0–100：100 为游戏原样，'
    '数值越小越清晰；关闭等于 0。':
        'The blur of the distant background (and of things right in front of the camera) in battle. '
        'Strength 0–100: 100 is the game as it is, lower is sharper; off is the same as 0.',
    '超宽画面：3D 场景铺满全宽，界面和过场影片保持 16:9 居中；16:9 屏幕上会上下留黑边。':
        'Ultrawide: the 3D scene fills the full width; the HUD, menus and cutscenes stay 16:9 and centered. '
        'On a 16:9 screen it is letterboxed.',
    '3D 场景和界面按这个尺寸绘制（界面素材仍是 1080p 的）；高于原生的尺寸是实验性的，'
    '对显卡要求高。可选的尺寸随「画面比例」变化。':
        'The 3D scene and the HUD are drawn at this size (the HUD artwork is still 1080p); sizes above '
        'native are experimental and demanding on the GPU. The sizes offered follow the aspect ratio.',
    '战斗中镜头离人物的远近。': 'How far the battle camera is from your character.',
    '以上设置都在下次启动游戏时生效；把鼠标停在选项上会显示详细说明。':
        'All of these take effect the next time the game starts; hover an option to see what it does.',
    '游戏中 Alt+Enter 切换窗口 / 无边框全屏；Insert 或手柄 LT + 按下右摇杆打开设置菜单（可退出游戏）；'
    'Alt+F4 直接退出。':
        'In game: Alt+Enter switches between windowed and borderless fullscreen; Insert or LT + right stick '
        'press on the controller opens the settings menu (with Quit game); Alt+F4 quits at once.',
    # ---- Keyboard page
    '恢复官方 PC 版键位': 'Restore official PC keys',
    '点击按钮后按下新按键（或鼠标键、滚轮）即替换；Ctrl+点击：追加一个备用键（如 L|Return）；右键：清空。'
    '默认值参考 KOEI TECMO 官方 PC 版（DW8XL Complete Edition）说明书的键盘设置。'
    'Insert、Alt、F11、F12 为保留键。':
        'Click a button, then press the new key (or a mouse button, or turn the wheel) to replace it; Ctrl+click: add an alternative key '
        '(e.g. L|Return); right-click: clear. The defaults follow the keyboard settings in the manual of '
        'the official KOEI TECMO PC version (DW8XL Complete Edition). Insert, Alt, F11 and F12 are reserved.',
    '追加的备用键': 'alternative key',
    '新按键': 'new key',
    '请按下「{key}」的{what}…': 'Press the {what} for "{key}"…',
    '{key} 是保留键，请换一个': '{key} is reserved, choose another key',
    # ---- Controller page
    '预设：': 'Presets:',
    'Xbox 习惯（A 确认 / B 返回）': 'Xbox style (A confirm / B back)',
    'PS4 港版原样（B=○ 确认 / A=✕ 返回）': 'As on the Asian PS4 (B=○ confirm / A=✕ back)',
    '震动强度': 'Vibration',
    '手柄喇叭': 'Controller speaker',
    '把游戏送往手柄喇叭的声音（人声、兵器碰撞）放到用 USB 连接的 PS4 / PS5 手柄上，数值是音量；0 = 关闭（不输出到电脑音箱，避免语音重复叠加）。蓝牙连接的手柄不支持，也不会回退到电脑音箱。':
        "Plays the game's controller-speaker sounds (voices, weapon hits) on a PS4 / PS5 controller "
        "connected by USB; the value is the volume. 0 (or Bluetooth / no USB controller) mutes this "
        "port instead of playing on the PC's speakers so voices do not double.",
    '关（静音）': 'Off (muted)',
    '鼠标': 'Mouse',
    '把鼠标锁在游戏窗口内': 'Keep the mouse inside the game window',
    '防止误回标题画面': 'Block return to title',
    '游戏里同时按 Start 和 Back 会直接回到标题画面。打开后只有先按下的那个键有效。':
        'Start and Back pressed together return the game to its title screen. On: only the one pressed first counts.',
    '移动鼠标转动视角': 'Mouse turns the camera',
    '鼠标视角速度': 'Mouse camera speed',
    '鼠标移动当作右摇杆（转动镜头），同时把鼠标锁在窗口内；暂停键或切到别的窗口会放开鼠标。'
    '游戏的镜头有最高转速，甩得太快会被限住。':
        'Moving the mouse works the right stick (the camera) and keeps the mouse in the window; the '
        "pause key or another window lets it go. The game's camera has a top speed: a fast flick is "
        'held to it.',
    '摇杆、十字键以及模拟扳机 LT/RT（= L2 呼唤战马 / R2 地图）保持原位。':
        'The sticks, the D-pad and the analog triggers LT/RT (= L2 call horse / R2 map) stay as they are.',
    # ---- Build page
    '编译并安装运行时': 'Build and install the runtime',
    '删除工具链（释放空间）': 'Delete toolchain (free space)',
    '下载源': 'Download from',
    '首次编译会自动下载便携版 MSYS2 编译工具链（约 1.5 GB，放在 UserData\\toolchain，'
    '不会安装到系统），然后用随附的源代码编译 dw8xl-runtime.exe 并安装到 Runtime\\bin。'
    '后续更新只编译有改动的文件（增量编译），会快很多。'
    '在中国大陆下载很慢时，可把「下载源」改为清华或中科大镜像。':
        'The first build downloads a portable MSYS2 build toolchain (about 1.5 GB, kept in UserData\\toolchain, '
        'nothing is installed on the system), then builds dw8xl-runtime.exe from the included source and '
        'installs it to Runtime\\bin. Later updates use incremental builds and only recompile changed files. '
        'If downloads are slow in mainland China, set "Download from" to the Tsinghua or USTC mirror.',
    '运行时：{}': 'Runtime: {}',
    '运行时：{}（与当前源代码一致，无需重新编译）':
        'Runtime: {} (matches the current source, no rebuild needed)',
    '运行时：{}（源代码已更新，可增量编译）':
        'Runtime: {} (source updated, incremental rebuild available)',
    '未安装': 'not installed',
    '工具链：{}': 'Toolchain: {}',
    '已就绪 {}': 'ready, {}',
    '未下载（编译时自动下载）': 'not downloaded (downloaded when building)',
    '源代码：{}': 'Source: {}',
    '未找到': 'not found',
    '找不到源代码（Source\\dw8xl-source.zip）。': 'The source code (Source\\dw8xl-source.zip) was not found.',
    '当前已安装的运行时与源代码一致，通常无需重新编译。仍要重新检查并编译？':
        'The installed runtime already matches the current source, so rebuilding is usually unnecessary. '
        'Check and rebuild anyway?',
    '将增量编译运行时（仅编译有改动的文件，通常只需几十秒至几分钟）。继续？':
        'This runs an incremental build (only changed files are recompiled, usually seconds to a few minutes). Continue?',
    '将下载编译工具链（首次约 1.5 GB）并从源代码编译运行时，首次约需 5–15 分钟，之后更新仅需增量编译。继续？':
        'This downloads the build toolchain (about 1.5 GB the first time) and builds the runtime from source; '
        'the first build takes about 5–15 minutes, and later updates are incremental. Continue?',
    '解压源代码 …': 'Extracting source …',
    '安装运行时 …': 'Installing runtime …',
    '编译失败，见下方日志': 'Build failed, see the log below',
    '\n\n提示：文件夹路径含有空格或非英文字符，编译工具可能无法处理，'
    '请把整个文件夹移到例如 D:\\Games\\DW8XL 后重试。':
        '\n\nHint: the folder path contains spaces or non-English characters, which the build tools may not '
        'handle. Move the whole folder to e.g. D:\\Games\\DW8XL and try again.',
    '编译失败：{error}\n\n最后的输出：\n{tail}{hint}\n\n完整日志：{log}\n反馈问题时请附上这个文件。':
        'Build failed: {error}\n\nLast output:\n{tail}{hint}\n\nFull log: {log}\n'
        'Please attach this file when reporting a problem.',
    '运行时已编译并安装': 'Runtime built and installed',
    '运行时已编译并安装。': 'The runtime was built and installed.',
    '没有已下载的工具链。': 'No toolchain has been downloaded.',
    '删除工具链 {toolchain} 和编译临时目录 {build}？\n\n'
    '已安装的运行时（{runtime}）不受影响，游戏照常可以启动；只是以后重新编译时需要再下载工具链。':
        'Delete the toolchain {toolchain} and the build folder {build}?\n\n'
        'The installed runtime ({runtime}) is kept and the game still starts; '
        'only a new build will download the toolchain again.',
    # ---- Advanced page
    '性能统计': 'Performance stats',
    '每 10 秒写入日志': 'Write to the log every 10 seconds',
    '每 10 秒把帧率、帧时间和 GPU 耗时写入日志': 'Write FPS, frame times and GPU times to the log every 10 seconds',
    '诊断模式': 'Diagnostics',
    'F11 抓帧（很慢）': 'F11 frame capture (very slow)',
    '显卡崩溃定位': 'GPU crash details',
    '记录显卡崩溃位置': 'Log what the GPU was doing',
    '显卡驱动出错（device lost）时，在日志里写明显卡当时在画什么；会降低一点帧率，只在排查崩溃时打开':
        'After a GPU driver error (device lost), the log names what the GPU was drawing; costs a little frame rate, for tracking down crashes only',
    'F11 抓帧到 UserData\\user\\captures，并转储渲染目标（很慢）':
        'F11 captures a frame to UserData\\user\\captures and dumps render targets (very slow)',
    '导出诊断包…': 'Export diagnostics…',
    '反馈问题': 'Report a problem',
    '反馈问题时用：把日志、设置和电脑配置打包成一个 zip，拖进 GitHub 的评论框即可。用户名和文件夹路径会隐去，不含游戏文件和存档。':
        'For reporting a problem: packs the logs, the settings and your PC specs into one zip to drag into a GitHub comment. '
        'Your user name and folder paths are hidden; no game files or saves are included.',
    '诊断包没有做成：{error}': 'The diagnostics package could not be made: {error}',
    '诊断包已保存：\n{path}\n\n把这个 zip 拖进 GitHub 的评论框即可。用户名和文件夹路径已隐去；发送前可以打开看看里面的内容。':
        'Diagnostics saved:\n{path}\n\nDrag this zip into a GitHub comment. Your user name and folder paths are hidden; '
        'you can open it and check the contents before sending.',
    '共享内存': 'Shared memory',
    'CPU 与 GPU 共用（实验性）': 'Shared with the GPU (experimental)',
    'CPU 与 GPU 共用特效粒子内存（实验性；解决火计等特效掉帧，画面异常时可关闭）':
        'CPU and GPU share the particle effect memory (experimental; fixes slowdowns with fire attacks and '
        'other effects; turn off if the picture looks wrong)',
    '打开数据文件夹': 'Open data folder',
    '清除着色器缓存': 'Clear shader cache',
    '导入 shadPS4 存档…': 'Import shadPS4 saves…',
    '{title}：非官方的 PS4 版《真三国无双7 猛将传》PC 运行时，GNU GPL v2。'
    '不包含任何游戏文件。基于 SanctuaryPort 与 shadPS4（见 NOTICE.md）。':
        '{title}: an unofficial PC runtime for the PS4 version of Dynasty Warriors 8: Xtreme Legends, GNU GPL v2. '
        'Contains no game files. Based on SanctuaryPort and shadPS4 (see NOTICE.md).',
    '语言更改将在重新启动启动器后生效。': 'The language changes after restarting the launcher.',
    # ---- status and messages
    '请选择游戏目录，或在下方用自己的 PKG 准备游戏。':
        'Choose the game folder, or prepare the game from your own PKG below.',
    '无效：{error}': 'Invalid: {error}',
    '  （未测试的版本，可能无法运行）': '  (untested version, may not work)',
    '未设置，只运行游戏本体。有更新补丁时，点「浏览…」选择补丁解包后的文件夹'
    '（里面有 eboot.bin 和 sce_sys），或用下面的「解包更新补丁 PKG…」。':
        'Not set: only the base game runs. If you have an update, click "Browse…" and choose the unpacked '
        'update folder (with eboot.bin and sce_sys), or use "Unpack update PKG…" below.',
    '无法读取：{error}': 'Cannot read: {error}',
    '，开始游戏时会叠加在本体上使用。': '; it is applied over the base game when the game starts.',
    '。勾选下面的选项后才会使用，现在只运行本体。':
        '. It is used only when the option below is checked; now only the base game runs.',
    '勾选了「叠加更新补丁」，但还没有选择补丁目录。':
        '"Apply the update" is checked, but no update folder is chosen.',
    '另一个任务正在进行。': 'Another task is running.',
    '选择你自己的 PKG': 'Choose your own PKG',
    '所有文件': 'All files',
    '无法读取 PKG：{error}': 'Cannot read the PKG: {error}',
    '选择解包到的文件夹（建议空文件夹）': 'Choose the folder to unpack to (an empty folder is best)',
    '把\n{pkg}\n解包到\n{target}\n？{title_id}': 'Unpack\n{pkg}\nto\n{target}\n?{title_id}',
    '解包中 {done:.1f} / {total:.1f} GB，{rate:.0f} MB/s': 'Unpacking {done:.1f} / {total:.1f} GB, {rate:.0f} MB/s',
    '解包失败：{error}': 'Unpacking failed: {error}',
    '解包失败': 'Unpacking failed',
    '解包完成（{minutes:.1f} 分钟）': 'Unpacked ({minutes:.1f} minutes)',
    '设置已保存': 'Settings saved',
    '请先选择有效的游戏目录（含 eboot.bin 和 sce_sys/param.sfo）。':
        'Choose a valid game folder first (with eboot.bin and sce_sys/param.sfo).',
    '更新补丁：{problem}\n\n请改正补丁目录，或取消勾选「启动时叠加更新补丁」只运行本体。':
        'Update: {problem}\n\nFix the update folder, or uncheck "Apply the update when starting" '
        'to run the base game only.',
    '还没有运行时程序（dw8xl-runtime.exe），请先在「编译运行时」页编译。':
        'There is no runtime (dw8xl-runtime.exe) yet. Build it on the "Build runtime" page first.',
    # ---- exit_diagnosis.py (the window after the game ends with an error)
    '游戏异常退出': 'The game ended with an error',
    '可以试试：': 'What to try:',
    '日志里的关键信息（退出代码 {code}）：': 'From the log (exit code {code}):',
    '退出代码：{code}': 'Exit code: {code}',
    '日志里的关键信息：': 'From the log:',
    '打开日志': 'Open log',
    '复制错误信息': 'Copy details',
    '已复制': 'Copied',
    '关闭': 'Close',
    '仍然出现的话，到 GitHub 提 issue：把 run.log 文件（「打开日志所在文件夹」）直接拖进评论框，不用复制里面的文字，并说明当时在做什么。':
        'If it happens again, open an issue on GitHub: drag the run.log file ("Open log folder") into the comment box '
        'instead of copying its text, and say what you were doing.',
    '打开日志所在文件夹': 'Open log folder',
    '这次的日志已另存为：{path}': "This run's log was also saved as: {path}",
    '崩溃发生在注入到游戏里的第三方程序中（ReShade、小飞机 RivaTuner、Steam / Discord 叠加层、录屏软件等），日志的调用栈里有它的文件名。':
        'The crash happened inside another program injected into the game (ReShade, RivaTuner, the Steam / '
        'Discord overlay, a screen recorder, ...); its file name is in the call stack of the log.',
    '关掉这个程序，或在它的设置里把 DW8XL 排除；ReShade 请卸载，或取消它对所有 Vulkan 程序的全局安装。':
        "Close that program or exclude DW8XL in its settings; uninstall ReShade, or undo its global install for "
        "all Vulkan programs.",
    '游戏自身的代码崩溃了（读写了无效的内存）。多半是运行时的某个功能和游戏配合得不对，需要我们修。':
        "The game's own code crashed (it used invalid memory). Most likely something in the runtime does not "
        "match what the game expects, which we need to fix.",
    '重新启动游戏再试一次；如果总在同一个地方崩，记下当时在做什么。':
        'Start the game again; if it always crashes at the same point, note what you were doing.',
    '这次的日志已另存一份（见下方），之后再启动游戏也不会被覆盖。':
        "This run's log was saved separately (see below), so starting the game again does not overwrite it.",
    '把显卡驱动更新到最新版（NVIDIA / AMD / Intel 官网下载）。':
        'Update the graphics driver to the latest version (from the NVIDIA / AMD / Intel website).',
    '确认游戏文件完整（CUSA00159 本体；叠加了更新补丁的话，补丁也要完整），必要时重新导出一次。':
        'Check that the game files are complete (CUSA00159, and the update if you apply one); dump them again if needed.',
    '这台电脑的 CPU 缺少游戏需要的指令，运行时目前无法模拟。':
        "This computer's CPU lacks instructions the game needs, and the runtime cannot emulate them yet.",
    '请到 GitHub 提 issue，附上 run.log，并写明 CPU 型号。':
        'Please open an issue on GitHub with run.log attached and your CPU model.',
    '游戏在启动阶段用到了运行时还不支持的功能，没能进入游戏。':
        'While starting, the game used something the runtime does not support yet, so it did not get in.',
    '显卡驱动出错（Vulkan device lost），游戏无法继续。常见原因是驱动版本旧、显卡超频不稳定或显存吃紧。':
        'The graphics driver failed (Vulkan device lost) and the game could not go on. Common causes: an old '
        'driver, an unstable GPU overclock or running short of video memory.',
    '关闭显卡超频，以及录屏、性能监控等其他程序的游戏内叠加层。':
        'Turn off GPU overclocking and the in-game overlays of other programs (recording, performance monitors).',
    '在「显示与画质」页降低渲染分辨率，或把「时间抗锯齿」改成「关」、关闭「帧生成」后再试。':
        'Lower the render resolution on the Display page, or set Temporal AA to Off and turn off Frame generation, then try again.',
    '显存不足，游戏无法继续。': 'The graphics card ran out of video memory and the game could not go on.',
    '在「显示与画质」页降低渲染分辨率；放了替换贴图的话，先移走再试。':
        'Lower the render resolution on the Display page; if you added replacement textures, move them out and try again.',
    '关闭其他占用显卡的程序（浏览器、视频、其他游戏）。':
        'Close other programs that use the graphics card (browsers, videos, other games).',
    '内存不足，游戏无法继续。': 'The computer ran out of memory and the game could not go on.',
    '关闭其他占内存的程序后再试。': 'Close other programs that use a lot of memory and try again.',
    '确认 Windows 的虚拟内存（页面文件）没有被关闭。': 'Make sure the Windows page file (virtual memory) is not turned off.',
    '无法初始化显卡（Vulkan）。': 'The graphics card could not be set up (Vulkan).',
    '笔记本请在 NVIDIA / AMD 控制面板里让 DW8XL 使用独立显卡。':
        'On a laptop, set DW8XL to use the dedicated GPU in the NVIDIA / AMD control panel.',
    '显卡需要支持 Vulkan 1.3（大约 2016 年以后的独立显卡）。':
        'The graphics card must support Vulkan 1.3 (roughly dedicated cards from 2016 on).',
    '磁盘空间不足（存档、着色器缓存或日志写不进去）。':
        'The disk is full (saves, the shader cache or the log could not be written).',
    '清理游戏所在磁盘后再试。': "Free up space on the game's disk and try again.",
    '运行时缺少文件或文件损坏，程序没能启动。': 'Files of the runtime are missing or damaged, so it did not start.',
    '重新完整解压发布包，不要只复制 DW8XL.exe。': 'Extract the whole release package again; do not copy DW8XL.exe alone.',
    '杀毒软件可能隔离了 Runtime\\bin 里的文件：把游戏目录加入白名单后重新解压。':
        'An antivirus may have quarantined files in Runtime\\bin: allow the game folder and extract again.',
    '程序用到了这台电脑的 CPU 不支持的指令。': "The program used an instruction this computer's CPU does not support.",
    '游戏长时间没有响应，被自动结束。': 'The game stopped responding for a long time and was ended.',
    '如果每次都卡在同一个地方，到 GitHub 提 issue，附上 run.log（「打开日志」），并说明卡在哪里。':
        'If it always hangs at the same place, open an issue on GitHub with run.log attached ("Open log") and say where.',
    '图形部分遇到了意外情况，游戏停止。': 'The graphics code ran into something unexpected and the game stopped.',
    '游戏自身报错停止。常见原因是游戏文件不完整或版本不对。':
        'The game stopped with its own error. Common causes: incomplete game files or the wrong version.',
    '运行时崩溃了（程序内部错误）。': 'The runtime crashed (an internal error).',
    '重新启动游戏再试一次。': 'Start the game again.',
    '游戏用到了运行时还不支持的功能，停止运行。': 'The game used something the runtime does not support yet and stopped.',
    '游戏异常退出，没有识别出具体原因。': 'The game ended with an error; the cause was not recognised.',
    '还没有日志。': 'There is no log yet.',
    '选择 shadPS4 的存档文件夹（…\\savedata\\1\\CUSA00159，或其中的 SAVEDATA00）':
        'Choose the shadPS4 save folder (…\\savedata\\1\\CUSA00159, or a SAVEDATA00 inside it)',
    '这个文件夹里没有找到存档。\n\n请选 shadPS4 的 user\\savedata\\1\\CUSA00159 文件夹，'
    '或其中的存档文件夹（里面有 APP.BIN）。':
        'No saves found in this folder.\n\nChoose the shadPS4 folder user\\savedata\\1\\CUSA00159, '
        'or a save folder inside it (with APP.BIN).',
    '、': ', ',
    '\n\n这些存档会被替换：{same}（替换前会自动备份到 UserData\\user\\savedata_backups）。':
        '\n\nThese saves will be replaced: {same} (backed up first to UserData\\user\\savedata_backups).',
    '把 shadPS4 存档 {names} 导入 {title_id}？{warning}': 'Import the shadPS4 saves {names} into {title_id}?{warning}',
    '导入失败：{error}': 'Import failed: {error}',
    '\n原有存档已备份到 {backup}': '\nThe previous saves were backed up to {backup}',
    '已导入：': 'Imported: ',
    'shadPS4 存档已导入': 'shadPS4 saves imported',
    '清除着色器缓存？下次进入游戏会重新编译着色器（短暂卡顿）。':
        'Clear the shader cache? The shaders are compiled again the next time you play (brief stutters).',
    '着色器缓存已清除': 'Shader cache cleared',
    # ---- scripts/toolchain.py (Build page progress)
    '下载 MSYS2 …': 'Downloading MSYS2 …',
    '下载 MSYS2 … {}%': 'Downloading MSYS2 … {}%',
    '解压 MSYS2 …': 'Extracting MSYS2 …',
    '初始化 MSYS2 …': 'Setting up MSYS2 …',
    '初始化软件包密钥 …': 'Setting up package keys …',
    '更新软件包数据库 …': 'Updating package database …',
    '安装编译工具与依赖库（约 1.5 GB）…': 'Installing build tools and libraries (about 1.5 GB) …',
    '工具链安装不完整': 'the toolchain installation is incomplete',
    '安装新增依赖库 …': 'Installing newly required libraries …',
    '增量编译运行时 …': 'Incrementally building the runtime …',
    '编译运行时（首次约 5–15 分钟）…': 'Building the runtime (first build about 5–15 minutes) …',
    '编译运行时 … {done}/{total} ({pct}%)': 'Building the runtime … {done}/{total} ({pct}%)',
    '源代码无改动，无需重新编译': 'Source unchanged, nothing to rebuild',
    '没有生成 dw8xl-runtime.exe': 'dw8xl-runtime.exe was not built',
    # DLSS model and setup (launcher, scripts/dlss_setup.py)
    'DLSS 模型': 'DLSS model',
    '默认（按超分档位自动选）': 'Default (by upscaling mode)',
    'K（Transformer，最清晰）': 'K (transformer, sharpest)',
    'J（与 K 相近，拖影略少）': 'J (like K, a little less ghosting)',
    'M（适合「性能」档，很吃显卡）': 'M (for Performance, heavy on the GPU)',
    'L（适合「超高性能」档，很吃显卡）': 'L (for Ultra performance, heavy on the GPU)',
    'DLSS 用哪个模型画画面。默认：NVIDIA 按超分档位自动选（原生、超级质量、质量、平衡用 K，'
    '性能用 M，超高性能用 L）。M 和 L 画质更好，但很吃显卡：2K 下比 K 每帧多约 5 ms'
    '（RTX 3060 笔记本），中端显卡和笔记本选「性能」档时反而可能比「质量」档更慢，'
    '这时建议手动选 K。游戏里也能改。':
        'Which DLSS model draws the picture. Default: NVIDIA picks by the upscaling mode (K for native, '
        'Ultra quality, Quality and Balanced, M for Performance, L for Ultra performance). M and L look better '
        'but cost much more GPU time: about 5 ms more per frame than K at 2560x1440 (RTX 3060 Laptop), so on '
        'mid-range and laptop GPUs Performance can end up slower than Quality; choose K there. Also in the game menu.',
    'DLSS（NVIDIA RTX 显卡）': 'DLSS (NVIDIA RTX graphics cards)',
    '下载并安装 DLSS': 'Download and install DLSS',
    '删除 DLSS 编译工具（释放约 1.7 GB）': 'Delete the DLSS build tools (frees about 1.7 GB)',
    'GitHub 下载源': 'GitHub source',
    'GitHub 官方': 'GitHub (official)',
    'ghfast.top 加速': 'ghfast.top mirror',
    'gh-proxy.com 加速': 'gh-proxy.com mirror',
    '状态：已安装（DLSS {version}）': 'Status: installed (DLSS {version})',
    '已安装': 'installed',
    '安装 DLSS 时下载的 NVIDIA SDK 和微软编译器只在安装时用到。删除后 DLSS 照常能用，只是以后重新安装 DLSS 时要再下载。':
        "The NVIDIA SDK and the Microsoft compiler downloaded for DLSS are only needed while installing it. "
        "DLSS keeps working without them; installing DLSS again downloads them again.",
    'NVIDIA 的许可不允许下载包附带 DLSS，所以要在你的电脑上安装：「下载并安装 DLSS」从 NVIDIA 的 GitHub '
    '下载 DLSS SDK（约 63 MB，逐个校验，用加速镜像也安全），从微软下载编译器（不安装到系统），'
    '编译后装进 Runtime\\bin。装好后在「时间抗锯齿」里选 DLSS，模型在这里或「显示与画质」页选。'
    '以后重新编译运行时会自动带上 DLSS。':
        "NVIDIA's license keeps DLSS out of the download, so it is installed on your PC: Download and install "
        "DLSS gets the DLSS SDK from NVIDIA's GitHub (about 63 MB; every file is checked, so a mirror is safe) "
        "and a compiler from Microsoft (nothing is installed on the system), builds the bridge and puts it into "
        "Runtime\\bin. Then choose DLSS as Temporal AA; the model is chosen here or on the Display page. "
        "Runtime builds keep DLSS.",
    'DLSS 还没有安装，暂时不能选。\n\n'
    '在「编译运行时」页点「下载并安装 DLSS」即可安装（需要 NVIDIA RTX 显卡）。现在去安装吗？':
        'DLSS is not installed yet, so it cannot be chosen.\n\n'
        'Install it with Download and install DLSS on the Build runtime page (needs an NVIDIA RTX card). '
        'Go there now?',
    '未安装（见「编译运行时」页）': 'not installed (see Build runtime)',
    '状态：已编译好，编译运行时后自动装上': 'Status: built; added with the next runtime build',
    '状态：未安装，点下面的「下载并安装 DLSS」': 'Status: not installed; use Download and install DLSS below',
    '将在你的电脑上下载并编译 DLSS 所需的文件：\n\n'
    '1. NVIDIA DLSS SDK {version}（约 63 MB），来自 NVIDIA 的 GitHub 仓库。\n'
    '   使用即表示同意 NVIDIA DLSS SDK 许可：\n   {nvidia}\n'
    '2. 便携版 MSVC 编译器和 Windows SDK，来自微软服务器，不安装到系统（解压后约 1.6 GB，配置好后可删除）。\n'
    '   使用即表示同意 Visual Studio 生成工具许可：\n   {msvc}\n\n'
    'DLSS 文件只供你自己使用，请不要再分发。同意并继续？':
        'This downloads and builds the files DLSS needs, on your PC:\n\n'
        "1. NVIDIA DLSS SDK {version} (about 63 MB) from NVIDIA's GitHub repository.\n"
        '   Using it means accepting the NVIDIA DLSS SDK license:\n   {nvidia}\n'
        "2. A portable MSVC compiler and Windows SDK from Microsoft's servers, not installed (1.6 GB unpacked, can be deleted afterwards).\n"
        '   Using it means accepting the Visual Studio Build Tools license:\n   {msvc}\n\n'
        'The DLSS files are for your own use; please do not share them. Accept and continue?',
    'DLSS 安装失败，见下方日志': 'DLSS installation failed, see the log below',
    'DLSS 安装失败：{error}\n\n最后的输出：\n{tail}\n\n下载失败时可以换一个「GitHub 下载源」再试。':
        'DLSS installation failed: {error}\n\nLast output:\n{tail}\n\nIf a download failed, try another GitHub source.',
    'DLSS 安装完成': 'DLSS installed',
    'DLSS 已安装。在「显示与画质」页的「时间抗锯齿」里选 DLSS 即可使用（需要 NVIDIA RTX 显卡）。':
        'DLSS is installed. Choose DLSS as Temporal AA on the Display page (needs an NVIDIA RTX card).',
    '没有可删除的 DLSS 编译工具。': 'There are no DLSS build tools to delete.',
    '删除 {folder} 里为安装 DLSS 下载的 NVIDIA SDK 和微软编译器（约 1.7 GB）？\n\n'
    '已安装的 DLSS 不受影响，游戏照常可以用 DLSS；只是以后重新安装 DLSS 时需要再下载。':
        'Delete the NVIDIA SDK and the Microsoft compiler downloaded for installing DLSS (about 1.7 GB) in {folder}?\n\n'
        'The installed DLSS is not affected and the game keeps using it; installing DLSS again downloads them again.',
    '下载 NVIDIA DLSS SDK …': 'Downloading the NVIDIA DLSS SDK …',
    '下载便携版 MSVC …': 'Downloading a portable MSVC …',
    '编译 DLSS 桥接库 …': 'Building the DLSS bridge …',
    '下载失败：{path}（{errors}）': 'Download failed: {path} ({errors})',
    '源代码里没有 {files}': 'The source has no {files}',
    'DLSS 桥接库编译失败（cl.exe 返回 {code}）': 'Building the DLSS bridge failed (cl.exe returned {code})',
    '支持解包好的 PS4 DLC 文件夹（16 位编号子目录），也支持 Steam 版游戏的 RES 目录或游戏根目录（识别后点下方按钮转换）。加密的 PKG 不能直接用。':
        'Unpacked PS4 DLC folders (16-character subfolder names) or a Steam game RES folder (or its game folder, which can be '
        'converted below) are supported. Encrypted PKG files cannot be used directly.',
    '转换 Steam DLC…': 'Convert Steam DLC…',
    '把 Steam 版的原始 DLC（RES 下的数字编号文件）转换成 PS4 版能读的文件夹，输出到 UserData\\steam-dlc 并自动设为当前 DLC 目录。不会改动原文件。':
        'Convert Steam DLC (numbered files in RES) into folders the PS4 game can read, written to UserData\\steam-dlc and set '
        'as the DLC folder automatically. Original files are not changed.',
    '识别到 Steam 版原始 DLC（{count} 个数据包，语言 {lang}），尚未转换。点下方「转换 Steam DLC…」，转换完成后会自动使用。':
        'Steam DLC found ({count} packs, language {lang}), not converted yet. Use "Convert Steam DLC…" below; it will be used automatically afterwards.',
    '没有找到 DLC。请选 PS4 解包 DLC 的 addcont（或其中 {title_id} 一级），也可以直接选 Steam 版的 RES 文件夹进行转换。':
        'No DLC found. Choose an unpacked PS4 addcont folder (or its {title_id} folder), or a Steam RES folder to convert.',
    '繁体中文': 'Traditional Chinese',
    '英文': 'English',
    '日文': 'Japanese',
    '选择 Steam 版游戏的 RES 文件夹（或游戏根目录）': 'Choose the Steam game RES folder (or the game folder above it)',
    '这个文件夹里没有找到 Steam 版 DLC 的 INFO 文件（形如 316440T.bin）。':
        'No Steam DLC INFO files (like 316440T.bin) were found in this folder.',
    '把 Steam 版 DLC 转换成 PS4 版目录？\n\n来源：{src}\n语言：{lang}（{count} 个数据包）\n输出：{out}\n\n'
    '不会修改 Steam 原文件。支持服装、坐骑、武器、基地建筑、地图和音乐；少数格式不明的模型不能转换，对应道具不会放进游戏列表。转换完成后会自动设为当前 DLC 目录并保存。':
        'Convert Steam DLC into PS4 add-on folders?\n\nSource: {src}\nLanguage: {lang} ({count} packs)\nOutput: {out}\n\n'
        'Original Steam files are not changed. Costumes, mounts, weapons, base buildings, stages and music are '
        'supported; a few models of an unknown format are not, and their items are left out. When finished the output folder is set and saved as the DLC folder.',
    '正在准备转换 Steam DLC…': 'Preparing Steam DLC conversion…',
    '正在转换 Steam DLC：{done} / {total} 个文件…': 'Converting Steam DLC: {done} / {total} files…',
    'Steam DLC 转换失败（退出代码 {code}），详情见 {log}': 'Steam DLC conversion failed (exit code {code}); see {log}',
    '转换程序没有写出结果汇总，详情见 {log}': 'The converter wrote no summary; see {log}',
    'Steam DLC 转换完成': 'Steam DLC conversion finished',
    'Steam DLC 转换完成：{kept} / {total} 个道具可用（共 {packs} 个数据包）。\n\n'
    '已设为当前 DLC 目录并保存。不能转换的道具未放入列表，原因见 steam-dlc-convert.log。':
        'Steam DLC conversion finished: {kept} / {total} items usable ({packs} packs).\n\n'
        'The folder has been set and saved as the DLC folder. Items that could not be converted are not listed; steam-dlc-convert.log has the reasons.',
    '模组': 'Mods',
    '无需手动排序：无冲突自动生效；仅在多个模组改同一资源时点「解决冲突…」选择生效项。':
        'No manual sorting needed: non-conflicting mods work together automatically. Use "Resolve conflicts…" only when two mods touch the same asset.',
    '解决冲突…': 'Resolve conflicts…',
    '解决模组冲突': 'Resolve mod conflicts',
    '只需为发生冲突的资源选择哪个模组生效，不用调整整个列表顺序：':
        'Pick which mod wins for each conflicting asset—no need to sort the whole list:',
    '冲突资源（当前生效）：': 'Conflicting assets (active winner):',
    '缺少前置模组：{pairs}': 'Missing required mod(s): {pairs}',
    '取消': 'Cancel',
    '保存': 'Save',
    '启用模组': 'Enable mods',
    '排在下面的模组优先级更高（支持 linkdata/、textures/、patches/、散文件及 .zip）':
        'Later mods override earlier ones (supports linkdata/, textures/, patches/, loose files and .zip)',
    '导入模组…': 'Import mod…',
    '启用 / 禁用': 'Enable / Disable',
    '上移': 'Move up',
    '下移': 'Move down',
    '刷新': 'Refresh',
    '打开模组目录': 'Open mods folder',
    '删除': 'Delete',
    '启用': 'On',
    '名称': 'Name',
    '版本': 'Version',
    '内容': 'Contents',
    '冲突': 'Conflicts',
    '模组详情': 'Mod details',
    '未选择模组': 'No mod selected',
    '槽位 {n}': 'Slots {n}',
    '贴图 {n}': 'Textures {n}',
    '补丁 {n}': 'Patches {n}',
    '文件 {n}': 'Files {n}',
    '共 {total} 个模组（已启用 {enabled} 个，{conflicts} 处冲突）· 目录：{path}':
        '{total} mod(s) ({enabled} enabled, {conflicts} conflict(s)) · Folder: {path}',
    '文件夹：{name}': 'Folder: {name}',
    '作者：{author}': 'Author: {author}',
    '版本：{version}': 'Version: {version}',
    '冲突（后者优先）：': 'Conflicts (later wins):',
    '  … 还有 {n} 处': '  … and {n} more',
    '（预览失败）': '(preview failed)',
    '选择模组 .zip（取消则选择文件夹）': 'Choose a mod .zip (Cancel to choose a folder)',
    '选择模组文件夹': 'Choose a mod folder',
    '已导入模组：{name}': 'Imported mod: {name}',
    '删除模组「{name}」及其目录？此操作无法撤销。': 'Delete mod "{name}" and its folder? This cannot be undone.',
    '去编译运行时': 'Go to Build runtime',
    '去处理 Steam DLC': 'Go to Steam DLC',
    '检测到新版本：运行时仍为旧版，请到「编译运行时」页重新编译（支持增量编译）。':
        'New version detected: the runtime is still from an older build. Rebuild it on the Build runtime tab (incremental build supported).',
    '检测到旧版 Steam DLC 转换结果，可能缺少最新修复或地图特效，请重新转换或先删除旧结果。':
        'Outdated Steam DLC conversion detected; it may be missing recent fixes or stage effects. Re-convert or delete the old output first.',
    '当前 Steam DLC 转换时未关联 PS4 游戏目录，可能缺少地图特效，请重新转换。':
        'The current Steam DLC was converted without a PS4 game folder and may be missing stage effects. Please re-convert it.',
    '删除旧转换结果': 'Delete old output',
    '删除 UserData\\steam-dlc 中已转换的旧 DLC 文件，方便干净重新转换（不会改动 Steam 原版游戏文件）。':
        'Delete the previously converted Steam DLC files in UserData\\steam-dlc for a clean re-conversion (never modifies original Steam files).',
    '⚠ 由旧版本转换，可能缺少最新修复或地图特效，建议点下方重新转换（或先删除旧转换结果）。':
        '⚠ Converted by an older version; may miss recent fixes or stage effects. Re-convert below (or delete old output first).',
    '⚠ 转换时未关联 PS4 游戏目录，可能缺少地图特效，建议重新转换。':
        '⚠ Converted without a PS4 game folder; may miss stage effects. Please re-convert.',
    '没有可删除的旧 Steam DLC 转换结果。': 'No previous Steam DLC conversion output to delete.',
    '删除已转换的 Steam DLC 文件夹？\n\n{path}\n\n不会删除或修改你的 Steam 原版游戏文件，之后可以重新点击「转换 Steam DLC…」干净重转。':
        'Delete the converted Steam DLC folder?\n\n{path}\n\nYour original Steam game files are not touched. You can click "Convert Steam DLC…" afterwards for a clean conversion.',
    '已删除旧的 Steam DLC 转换结果': 'Deleted old Steam DLC conversion output',
    '清理编译缓存': 'Clear build cache',
    '只删除 UserData\\build 中的旧编译产物与源码缓存，保留已下载的工具链；怀疑编译异常或需要完全重编时使用。':
        'Delete only the old build artifacts and source cache in UserData\\build while keeping the downloaded toolchain. Use when a clean rebuild is needed.',
    '没有可清理的编译缓存。': 'No build cache to clear.',
    '清理旧编译缓存 {build}？\n\n已下载的编译工具链会保留，下次点击「编译并安装运行时」将从头干净编译。':
        'Clear the old build cache {build}?\n\nThe downloaded toolchain is kept; the next "Build and install the runtime" will run a clean build.',
    '编译缓存已清理': 'Build cache cleared',
    '- 运行时仍为旧版本编译产物，可能缺少最新修复。':
        '- The runtime is still from an older build and may be missing recent fixes.',
    '- Steam DLC 为旧版本转换结果，可能缺少最新修复或地图特效。':
        '- The Steam DLC was converted by an older version and may be missing recent fixes or stage effects.',
    '- Steam DLC 转换时未关联 PS4 游戏目录，可能缺少地图特效。':
        '- The Steam DLC was converted without a PS4 game folder and may be missing stage effects.',
    '检测到以下内容尚未随更新重新处理：\n\n{items}\n\n仍要直接启动游戏吗？（选「否」将跳转到对应页面更新）':
        'The following items have not been updated for this release:\n\n{items}\n\nLaunch the game anyway? (Choose No to jump to the corresponding tab.)',
    '模组设置…': 'Settings…',
    '参数 {n}': 'Settings {n}',
    '模组设置 — {name}': 'Mod settings — {name}',
    '当前参数：': 'Current settings: ',
    '以下参数将在下次启动游戏且该模组启用时生效：':
        'These settings take effect on next launch when this mod is enabled:',
    '恢复默认': 'Reset defaults',
    '已保存模组设置：{name}': 'Saved mod settings: {name}',
    'DW8E 原生 PS4 服装源（可选）：': 'DW8E native PS4 costume source (optional):',
    '浏览文件夹…': 'Browse folder…',
    '选 .zip…': 'Pick .zip…',
    '可选：填写 PS4 版《真三国无双7 帝国》DLC 提取目录或 .zip 压缩包（无需解压、支持多层子目录）。'
    '选好后再点上方「转换 Steam DLC…」，会自动把匹配的服装和支援兽无损替换为原生 PS4 2K PBR 模型'
    '（支援兽数量取决于 Steam RES 目录里已有的坐骑 DLC）；不兼容的文件会自动回退到 Steam 转换。':
        'Optional: choose the PS4 DW8E DLC extraction folder or .zip archive (no extraction needed; nested folders supported). '
        'Then click "Convert Steam DLC…" above to replace matching costumes and mounts directly with native PS4 2K PBR models '
        '(mount count depends on the mount DLCs present in your Steam RES folder); incompatible files fall back safely to the Steam converter.',
    '选择 DW8E 原生 PS4 服装 .zip': 'Choose DW8E native PS4 costume .zip',
    '未设置：可选填 PS4《真三国无双7 帝国》DLC 提取目录或 .zip（无需解压、支持子目录）；'
    '填好后再点上方「转换 Steam DLC…」即可无损替换 2K 服装与对应支援兽。':
        'Not set: optionally pick a PS4 DW8E DLC folder or .zip (no extraction needed, nested folders supported), '
        'then click "Convert Steam DLC…" above to replace matching costumes and mounts with native 2K PBR models.',
    '1.04 更新补丁包含官方修复以及游戏内「显示设定」的额外选项（例如仅关闭战斗景深的开关）。必须勾选此项才会生效。':
        'The 1.04 update includes official fixes and extra in-game Display Settings options (such as the battle-only Depth of Field toggle). Check this box to enable it.',
    '全局远景/近景模糊（0–100%，100 为原样，也可在游戏内按 Insert / LT+R3 实时调节）。'
    '如果想仅关闭战斗景深并保留过场/击破特写景深，请保持勾选并在游戏自身「显示设定」里切换景深（需启用 1.04 更新补丁）。':
        'Global far/near blur (0–100%; 100 is vanilla; also live in-game via Insert / LT+R3). '
        'To turn off battle blur only while keeping cutscenes and KO close-ups, keep this checked and toggle Depth of Field in the game\'s own Display Settings (requires 1.04 update).',
    '火光阴影': 'Fire light shadows',
    '平滑·省杂兵（推荐）': 'Smooth · Fast (recommended)',
    '平滑（全投影）': 'Smooth (Full)',
    '原版': 'Original',
    '关（仅保留火光照明）': 'Off (Keep fire light)',
    '火盆、灯笼等点光源的阴影。「平滑·省杂兵」去掉人物网点并跳过火盆中的小兵投影，大幅提升室内/火攻关卡帧率；'
    '「关（仅保留火光照明）」跳过全部火盆阴影计算，仅保留火焰与火光照明。游戏内菜单也可实时切换。':
        'Shadows from braziers and lamps. Smooth · Fast removes dot patterns and skips small soldier shadows in fires for much higher FPS in indoor/fire battles; '
        'Off skips all fire shadow passes while keeping flames and fire lighting. Also changeable live in-game.',
    '找不到这个文件夹或压缩包。': 'Folder or archive not found.',
    '未识别到 DW8E 模型文件（需包含 e*.bin、.zip 或 .g1m/.g1t）。':
        'No DW8E model files detected (expected e*.bin, .zip, or .g1m/.g1t).',
    '已识别 {costumes} 套原生 PS4 服装、{mounts} 只支援兽（转换 Steam DLC 时自动替换匹配模型）。':
        'Detected {costumes} native PS4 costume(s) and {mounts} mount(s) (automatically used during Steam DLC conversion).',
    '\nDW8E 原生源：{dw8e}（已识别 {n} 个原生 PS4 模型）':
        '\nDW8E native source: {dw8e} ({n} native PS4 models detected)',
    '把 Steam 版 DLC 转换成 PS4 版目录？\n\n来源：{src}\n语言：{lang}（{count} 个数据包）\n输出：{out}{dw8e_line}\n\n'
    '不会修改 Steam 原文件。支持服装、坐骑、武器、基地建筑、地图和音乐；少数格式不明的模型不能转换，'
    '对应道具不会放进游戏列表。转换完成后会自动设为当前 DLC 目录并保存。':
        'Convert the Steam DLC into PS4 folders?\n\nSource: {src}\nLanguage: {lang} ({count} packs)\nOutput: {out}{dw8e_line}\n\n'
        'The original Steam files are not modified. Costumes, mounts, weapons, camp buildings, stages and music are '
        'supported; a few models of unknown format cannot be converted and their items are not listed. '
        'The output folder is then set and saved as the DLC folder.',
    '\n其中 {dw8e} 个服装/坐骑已直接替换为 DW8E 原生 PS4 2K 模型。':
        '\n{dw8e} costume(s)/mount(s) were replaced directly with native PS4 DW8E 2K models.',
    'Steam DLC 转换完成：{kept} / {total} 个道具可用（共 {packs} 个数据包）。{dw8e_done}\n\n'
    '已设为当前 DLC 目录并保存。不能转换的道具未放入列表，原因见 steam-dlc-convert.log。':
        'Steam DLC conversion finished: {kept} / {total} items usable ({packs} packs).{dw8e_done}\n\n'
        'The folder has been set and saved as the DLC folder. Items that could not be converted are not listed; steam-dlc-convert.log has the reasons.',
    '⚠ 已选择 DW8E 原生源，但当前转换结果尚未包含原生模型，请重新点击下方「转换 Steam DLC…」。':
        '⚠ A DW8E native source is selected, but the current conversion does not include it yet. Click "Convert Steam DLC…" below to apply it.',
    '已选择 DW8E 原生 PS4 服装源，但当前 Steam DLC 尚未重新转换，请点「转换 Steam DLC…」使其生效。':
        'A DW8E native PS4 costume source is selected, but the current Steam DLC has not been re-converted yet. Click "Convert Steam DLC…" to apply it.',
    '- 已选择 DW8E 原生源，但当前 Steam DLC 尚未重新转换（未生效）。':
        '- A DW8E native source is selected, but the current Steam DLC has not been re-converted yet (not active).',
    '阴影细节': 'Shadow detail',
    '游戏原样': 'Game default',
    '中（省去小物体阴影）': 'Medium (skip small-object shadows)',
    '低（省去更多）': 'Low (skip more)',
    '大规模战斗里，远处士兵和小物件的影子占了不少 CPU 和显卡时间。「中」「低」会同时在太阳阴影和火盆阴影中跳过这些小物体，老 CPU / 低端显卡掉帧时可以试试；近处人物的影子不受影响。游戏里也能实时改。':
        'In large battles, shadows from distant soldiers and small props take significant CPU and GPU time. Medium and Low skip these small objects in both sun and fire shadows, which can help on older CPUs or lower-end GPUs without affecting nearby characters. Can also be changed live in-game.',
    '运行时：未安装': 'Runtime: not installed',
    '工具链：已就绪（{}）': 'Toolchain: ready ({})',
    '工具链：缺少 {}（见 docs/LINUX.md）': 'Toolchain: missing {} (see docs/LINUX.md)',
    '将使用系统编译工具（bash build.sh）从源代码编译运行时。首次约需 5–15 分钟，之后更新仅需增量编译。继续？':
        'This will build the runtime from source using system build tools (bash build.sh). The first build takes about 5–15 minutes; updates are incremental. Continue?',
    'Linux / SteamOS 下直接调用系统编译工具链（cmake、ninja、pkg-config、gcc/clang、vulkan、sdl3、ffmpeg、zlib 等，详见 docs/LINUX.md）执行 bash build.sh 编译 dw8xl-runtime，并安装到 Runtime/bin 与 Runtime/bin/gpu。FSR 3 可原生使用；DLSS 仅支持 Windows。':
        'On Linux / SteamOS, this runs bash build.sh with the system toolchain (cmake, ninja, pkg-config, gcc/clang, vulkan, sdl3, ffmpeg, zlib, etc.; see docs/LINUX.md) and installs dw8xl-runtime into Runtime/bin and Runtime/bin/gpu. FSR 3 works natively; DLSS is Windows-only.',
    '还没有运行时程序（{exe}），请先在「编译运行时」页编译。':
        'No runtime executable yet ({exe}). Build it on the "Build runtime" page first.',
    '通过 gamemoderun 启动游戏（需系统安装 GameMode）':
        'Launch the game via gamemoderun (requires GameMode installed)',
    '启用 MangoHud 性能叠层（MANGOHUD=1）':
        'Enable MangoHud performance overlay (MANGOHUD=1)',
    '找不到系统编译工具：{tools}。请参考 docs/LINUX.md 安装依赖后重试。':
        'Missing system build tools: {tools}. See docs/LINUX.md to install dependencies and try again.',
    '未找到 编译产物 {path}':
        'Build output not found: {path}',
    '全部': 'All',
    '已启用': 'Enabled',
    '有冲突': 'Conflicts',
    '可调参数': 'Configurable',
    '搜索：': 'Search:',
    '导出 .zip…': 'Export .zip…',
    '校验': 'Validate',
    '新建模组…': 'New mod…',
    '打开此模组目录': 'Open mod folder',
    '校验模组': 'Validate mod',
    '导出为 .zip…': 'Export as .zip…',
    '新建模组': 'New Mod',
    '文件夹名（英文/数字）：': 'Folder name (slug):',
    '显示名称：': 'Display name:',
    '作者：': 'Author:',
    '版本：': 'Version:',
    '简介：': 'Description:',
    '请输入有效的文件夹名（不含路径符号）。': 'Enter a valid folder name (without path separators).',
    '已创建模组模板：{path}\n\n现在打开该模组文件夹吗？':
        'Mod scaffold created at {path}\n\nOpen the mod folder now?',
    '取消': 'Cancel',
    '创建': 'Create',
    '错误（{n}）：': 'Errors ({n}):',
    '警告（{n}）：': 'Warnings ({n}):',
    '模组「{name}」校验通过，未发现错误或警告。':
        'Mod "{name}" passed validation with no errors or warnings.',
    '模组「{name}」校验通过，但有以下警告：\n\n{details}':
        'Mod "{name}" passed validation with warnings:\n\n{details}',
    '模组「{name}」校验未通过：\n\n{details}':
        'Mod "{name}" failed validation:\n\n{details}',
    '导出模组为 .zip': 'Export mod as .zip',
    '已导出模组：{path}（{count} 个文件，{kb:.1f} KB）':
        'Exported mod: {path} ({count} file(s), {kb:.1f} KB)',
    '{title} {version}：非官方的 PS4 版《真三国无双7 猛将传》PC 运行时，GNU GPL v2。不包含任何游戏文件。基于 SanctuaryPort 与 shadPS4（见 NOTICE.md）。':
        '{title} {version}: unofficial PC runtime for PS4 Dynasty Warriors 8: Xtreme Legends, GNU GPL v2. Contains no game files. Based on SanctuaryPort and shadPS4 (see NOTICE.md).',
    '导入模型向导…': 'Import model wizard…',
    '打包分享 .zip…': 'Pack & share .zip…',
    '导入服装 / 转换模型向导': 'Import Costume / Convert Model Wizard',
    'DW8E 原生 PS4 模型（e*.bin / .zip / 文件夹）': 'DW8E native PS4 model (e*.bin / .zip / folder)',
    'Steam/PC 版 DW8XL 资源（.bin）': 'Steam/PC DW8XL asset (.bin)',
    '散装 PC 模型（.g1m + .dds）': 'Loose PC model (.g1m + .dds)',
    '未选择 .dds 贴图': 'No .dds textures selected',
    '来源类型：': 'Source type:',
    '源文件/目录：': 'Source file/folder:',
    '文件…': 'File…',
    '目录…': 'Folder…',
    '压缩包条目：': 'Archive entry:',
    '如 e39860.bin（仅 .zip/多文件时需填）': 'e.g. e39860.bin (only for .zip / multi-file folders)',
    'PC DDS 贴图：': 'PC DDS textures:',
    '已选 {n} 个 .dds': '{n} .dds selected',
    '选择 .dds…': 'Pick .dds…',
    '检索武将/武器：': 'Search officer/weapon:',
    '支持中/英文、U081、W081、槽位号': 'Supports Chinese/English, U081, W081, or slot number',
    '检测到 1.04 覆盖文件：{name}（已自动勾选同时写入 PATCH/DATA）':
        '1.04 shadow file detected: {name} (auto-checked to write PATCH/DATA copy)',
    '包：': 'Pack:',
    '槽位：': 'Slot:',
    '类型：': 'Kind:',
    'Koei 压缩打包': 'Koei chunked-zlib compress',
    '同时写入 1.04 PATCH/DATA 覆盖文件': 'Also write 1.04 PATCH/DATA override file',
    '目标模组：': 'Target mod:',
    '可选择已有或输入新文件夹名': 'Pick existing or enter a new folder slug',
    '新模组显示名：': 'New mod display name:',
    '请选择源文件或目录。': 'Please select a source file or folder.',
    '请输入有效的目标模组文件夹名。': 'Please enter a valid target mod folder name.',
    '槽位号必须是整数。': 'Slot number must be an integer.',
    '模型转换/导入失败：{error}': 'Model conversion/import failed: {error}',
    '校验通过': 'Validation passed',
    '校验有错误：': 'Validation errors: ',
    '已导入模型到 {path}（{kb:.1f} KB）{extra}\n{note}':
        'Imported model to {path} ({kb:.1f} KB){extra}\n{note}',
    '转换并导入': 'Convert & Import',
    '一键画质预设': 'Quality presets',
    '高画质（原版）': 'High (Vanilla)',
    '全火光阴影投影、16× 各向异性过滤与原版景深，适合独显富余的电脑。':
        'Full fire-light shadow casting, 16x anisotropic filtering, and vanilla depth of field. Best for capable dedicated GPUs.',
    '均衡推荐': 'Balanced (Recommended)',
    '保留全部主阴影并启用平滑·省杂兵火光阴影、8× 各向异性过滤，大幅改善室内与火攻关卡帧率。':
        'Keeps full sun shadows with smooth fast fire-light shadows and 8x anisotropic filtering for much better indoor and fire-stage FPS.',
    '老硬件 / 掌机性能档': 'Low-end / Handheld',
    '降低小物体太阳阴影、关闭火盆阴影计算、4× 各向异性过滤、关闭景深与人物运动矢量，并启用 FSR 3 质量档。':
        'Reduces small sun-shadow casters, disables fire-brazier shadow passes, sets 4x anisotropy, disables DOF and object motion vectors, and enables FSR 3 Quality.',
    '已应用画质预设：{name}': 'Applied quality preset: {name}',
    '快速预设：': 'Quick presets:',
    '检测到不兼容模组：{pairs}': 'Incompatible mods detected: {pairs}',
    '自动（≤4GB 显存自动启用）': 'Auto (enabled on ≤4GB VRAM)',
    '开（省显存防爆显存）': 'On (save VRAM)',
    '默认（0.0）': 'Default (0.0)',
    '轻度省显存（+0.5）': 'Light (+0.5)',
    '中度省显存（+1.0）': 'Medium (+1.0)',
    '强力省显存（+1.5）': 'Strong (+1.5)',
    '面向 4GB 显存显卡：更积极回收闲置贴图、启动时将流缓冲精简为 64 MB，并在贴图 LOD 为默认时轻度上调 3D 场景 LOD（+0.5），防止爆显存与卡顿。':
        'For 4GB GPUs: evicts idle textures earlier, shrinks the stream buffer to 64 MB on launch, and applies a mild +0.5 3D scene texture LOD bias when LOD is Default.',
    '贴图 LOD': 'Texture LOD',
    '仅调整 3D 场景贴图的多级渐远等级以降低显存与带宽占用，不影响界面、文字和阴影。':
        'Shifts 3D scene texture mip levels only to save VRAM and bandwidth; UI, text, and shadows are unaffected.',
    '低显存模式': 'Low-VRAM mode',
    '表补丁 {n}': 'Table {n}',
}

LANG = choose_language()
