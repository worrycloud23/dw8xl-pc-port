"""Why the game ended with an error, in plain words: the exit code and the end of run.log are
matched against the failures players have reported, and the launcher shows the reason, what to
try and the log lines it went by, instead of a bare exit code.

diagnose(code, log_text) -> Diagnosis. The rules are in order; the first that matches wins.
The patterns look at the end of the log only (the failure is written last; with the asynchronous
log, a STOP line written to stderr may come a few lines before the last GPU lines).

python launcher/exit_diagnosis.py <exit code> <run.log> prints the result (for testing).

SPDX-License-Identifier: GPL-2.0-or-later
"""
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from i18n import tr

TAIL_BYTES = 256 * 1024
TAIL_LINES = 400

# Advice shared by several rules.
ISSUE = ('仍然出现的话，到 GitHub 提 issue：把 run.log 文件（「打开日志所在文件夹」）直接拖进评论框，'
         '不用复制里面的文字，并说明当时在做什么。')
DRIVER = '把显卡驱动更新到最新版（NVIDIA / AMD / Intel 官网下载）。'
GAME_FILES = '确认游戏文件完整（CUSA00159 本体；叠加了更新补丁的话，补丁也要完整），必要时重新导出一次。'


@dataclass
class Diagnosis:
    reason: str                                   # one sentence, already translated
    advice: list = field(default_factory=list)    # translated
    evidence: list = field(default_factory=list)  # log lines the rule matched (as they are)
    code: str = ''                                # the exit code as shown, e.g. "23" or "0xC0000005"

    def text(self):
        """All of it as plain text, for the clipboard (an issue report)."""
        lines = [self.reason, '', tr('退出代码：{code}').format(code=self.code)]
        if self.advice:
            lines += ['', tr('可以试试：')] + [f'{i}. {a}' for i, a in enumerate(self.advice, 1)]
        if self.evidence:
            lines += ['', tr('日志里的关键信息：')] + self.evidence
        return '\n'.join(lines)


def is_chinese():
    """Whether the launcher shows Chinese (i18n.LANG)."""
    import i18n
    return i18n.LANG == 'zh'


def format_code(code):
    """Windows status codes (crashes the runtime did not catch) in hex, the rest in decimal."""
    value = code & 0xFFFFFFFF
    return f'0x{value:08X}' if value >= 0xC0000000 else str(code)


def read_tail(path):
    """The last TAIL_BYTES of the log as text ('' if it cannot be read)."""
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            return f.read().decode('utf-8', errors='replace')
    except OSError:
        return ''


# (pattern on the log tail, exit codes that also match without the pattern, reason, advice)
RULES = [
    (r'STOP: this CPU lacks', {20},
     '这台电脑的 CPU 缺少游戏需要的指令，运行时目前无法模拟。',
     ['请到 GitHub 提 issue，附上 run.log，并写明 CPU 型号。']),
    (r'initialization is incomplete', set(),
     '游戏在启动阶段用到了运行时还不支持的功能，没能进入游戏。',
     [GAME_FILES, ISSUE]),
    (r'Device lost|ErrorDeviceLost|DEVICE_LOST', set(),
     '显卡驱动出错（Vulkan device lost），游戏无法继续。常见原因是驱动版本旧、显卡超频不稳定或显存吃紧。',
     [DRIVER,
      '关闭显卡超频，以及录屏、性能监控等其他程序的游戏内叠加层。',
      '在「显示与画质」页降低渲染分辨率，或把「时间抗锯齿」改成「关」、关闭「帧生成」后再试。',
      ISSUE]),
    (r'OutOfDeviceMemory|OUT_OF_DEVICE_MEMORY', set(),
     '显存不足，游戏无法继续。',
     ['在「显示与画质」页降低渲染分辨率；放了替换贴图的话，先移走再试。',
      '关闭其他占用显卡的程序（浏览器、视频、其他游戏）。',
      ISSUE]),
    (r'OutOfHostMemory|OUT_OF_HOST_MEMORY|std::bad_alloc|Cannot allocate|[Oo]ut of memory|'
     r'STOP: cannot create \d+ MiB of guest memory', set(),
     '内存不足，游戏无法继续。',
     ['关闭其他占内存的程序后再试。',
      '确认 Windows 的虚拟内存（页面文件）没有被关闭。',
      ISSUE]),
    (r'Failed to create (instance|device)|Failed to initialize Win32 surface|ErrorIncompatibleDriver|'
     r'ErrorInitializationFailed', set(),
     '无法初始化显卡（Vulkan）。',
     [DRIVER,
      '笔记本请在 NVIDIA / AMD 控制面板里让 DW8XL 使用独立显卡。',
      '显卡需要支持 Vulkan 1.3（大约 2016 年以后的独立显卡）。',
      ISSUE]),
    (r'No space left|ENOSPC|There is not enough space on the disk', set(),
     '磁盘空间不足（存档、着色器缓存或日志写不进去）。',
     ['清理游戏所在磁盘后再试。']),
    (None, {0xC0000135, 0xC0000142},
     '运行时缺少文件或文件损坏，程序没能启动。',
     ['重新完整解压发布包，不要只复制 DW8XL.exe。',
      '杀毒软件可能隔离了 Runtime\\bin 里的文件：把游戏目录加入白名单后重新解压。']),
    (r'^Fault: exception 0xc000001d', {0xC000001D},
     '程序用到了这台电脑的 CPU 不支持的指令。',
     ['请到 GitHub 提 issue，附上 run.log，并写明 CPU 型号。']),
    (r'STOP: watchdog timeout', {124},
     '游戏长时间没有响应，被自动结束。',
     ['如果每次都卡在同一个地方，到 GitHub 提 issue，附上 run.log（「打开日志」），并说明卡在哪里。']),
    (r'STOP: GPU library assertion failed', set(),
     '图形部分遇到了意外情况，游戏停止。',
     [DRIVER, ISSUE]),
    (r'STOP: guest (raised debug exception|stack protector)|STOP: guest C\+\+ exception', set(),
     '游戏自身报错停止。常见原因是游戏文件不完整或版本不对。',
     [GAME_FILES, ISSUE]),
    # GitHub #28: ReShade's Vulkan layer crashed in the NVIDIA driver. Programs that inject into
    # every game show in the crash's call stack.
    (r'^\s+(u\d+|#\d+) (ReShade(64)?|RTSSHooks(64)?|GameOverlayRenderer(64)?|DiscordHook(64)?|'
     r'overlay64|nvspcap64|OWClient|graphics-hook\S*)\.dll\+', set(),
     '崩溃发生在注入到游戏里的第三方程序中（ReShade、小飞机 RivaTuner、Steam / Discord 叠加层、录屏软件等），'
     '日志的调用栈里有它的文件名。',
     ['关掉这个程序，或在它的设置里把 DW8XL 排除；ReShade 请卸载，或取消它对所有 Vulkan 程序的全局安装。',
      DRIVER, ISSUE]),
    # GitHub #29: the game's own code read memory that is not there.
    (r'^Fault: .* at guest offset', set(),
     '游戏自身的代码崩溃了（读写了无效的内存）。多半是运行时的某个功能和游戏配合得不对，需要我们修。',
     ['重新启动游戏再试一次；如果总在同一个地方崩，记下当时在做什么。',
      '这次的日志已另存一份（见下方），之后再启动游戏也不会被覆盖。',
      ISSUE]),
    (r'^Fault: ', {3},
     '运行时崩溃了（程序内部错误）。',
     ['重新启动游戏再试一次。', ISSUE]),
    (r'^STOP: ', set(),
     '游戏用到了运行时还不支持的功能，停止运行。',
     [ISSUE]),
    (None, {0xC0000005, 0xC0000409, 0xC00000FD, 0xC0000374},
     '运行时崩溃了（程序内部错误）。',
     ['重新启动游戏再试一次。', ISSUE]),
]

# Lines worth showing with a match: the failure itself and the GPU log's critical lines.
KEY_LINE = re.compile(r'^(STOP: |Fault: |.*<Critical>|.*Assertion Failed|.*Device lost)')


def diagnose(code, log_text):
    value = code & 0xFFFFFFFF
    lines = [line.rstrip() for line in log_text.splitlines()[-TAIL_LINES:]]
    for pattern, codes, reason, advice in RULES:
        regex = re.compile(pattern) if pattern else None
        hits = [i for i, line in enumerate(lines) if regex and regex.search(line)]
        if not hits and value not in codes:
            continue
        # The matched lines and the failure lines near the end (an assertion's message is on
        # the line after it), in log order.
        shown = set(hits)
        for i, line in enumerate(lines):
            if KEY_LINE.match(line):
                shown.add(i)
                if 'Assertion Failed' in line and i + 1 < len(lines):
                    shown.add(i + 1)
        evidence = unique(lines[i] for i in sorted(shown))[-6:]
        return Diagnosis(tr(reason), [tr(a) for a in advice], evidence, format_code(code))
    tail = [line for line in lines if line.strip()][-3:]
    return Diagnosis(tr('游戏异常退出，没有识别出具体原因。'), [tr(ISSUE)], tail, format_code(code))


def unique(lines):
    seen = set()
    return [line[:300] for line in lines if not (line in seen or seen.add(line))]


if __name__ == '__main__':
    result = diagnose(int(sys.argv[1], 0), read_tail(Path(sys.argv[2])))
    sys.stdout.reconfigure(encoding='utf-8')
    print(result.text())
