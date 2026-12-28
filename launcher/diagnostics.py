"""The diagnostics package: one zip to attach to a GitHub issue. It holds the log of the last run,
the logs of the newest crashes, the build log, the settings and a summary of the PC and of the game
folders (names and sizes of the data packs only). No game files, saves or pictures.

Every text goes through a Redactor: folders become names such as <game>, any other absolute path
loses its folders, and the Windows user and computer names are replaced.

SPDX-License-Identifier: GPL-2.0-or-later
"""
import json
import os
import platform
import re
import time
import zipfile
from pathlib import Path

CRASH_LOGS = 3
HEAD_BYTES = 2 * 1024 * 1024      # of a longer log: the start (versions, settings) and the end
TAIL_BYTES = 6 * 1024 * 1024
PACKS = ('LINKDATA', 'LINKDATA1', 'LINKDATA2', 'LINKDATA3')
FOLDERS = (('game_dir', 'game'), ('update_dir', 'update'), ('addcont_dir', 'addcont'), ('voice_dir', 'voice'))
SEPARATOR = r'[\\/]+'
PART = r'[^\\/:*?"<>|;\r\n]+'


class Redactor:
    """folders: {path: name}. users: names to replace (the Windows user, the computer)."""

    def __init__(self, folders=(), users=()):
        self.folders = []
        for path, name in sorted(dict(folders).items(), key=lambda item: -len(str(item[0]))):
            parts = [re.escape(p) for p in re.split(SEPARATOR, str(path)) if p]
            # Not a bare drive: "D:" would match everything on it.
            if len(parts) > 1:
                lead = SEPARATOR if str(path)[:1] in '\\/' else r'(?<![A-Za-z0-9])'
                self.folders.append((re.compile(lead + SEPARATOR.join(parts) + r'(?![\w-])', re.I), f'<{name}>'))
        # A name of one or two letters would also hit ordinary words; in paths it is covered below.
        self.users = [(re.compile(r'(?<!\w)' + re.escape(u) + r'(?!\w)', re.I), label)
                      for u, label in users if u and len(u) > 2]
        self.home = re.compile(r'(?<![A-Za-z0-9])[A-Z]:' + SEPARATOR + r'(?:Users|Documents and Settings)'
                               + SEPARATOR + PART + r'(?=[\\/]|["\r\n;]|$)', re.I | re.M)
        self.path = re.compile(r'(?<![A-Za-z0-9])[A-Z]:' + SEPARATOR + r'(?:' + PART + SEPARATOR + r')*', re.I)
        self.unix_home = re.compile(r'(?<![\w<>/])/(?:home|(?:[a-z]/)?Users)/[^/\s"\':;]+', re.I)
        self.msys = re.compile(r'(?<![\w<>/.])/[a-z]/(?:[^/\s"\':;]+/)*', re.I)
        self.share = re.compile(r'(?<![\w\\:<>])\\\\[\w.$-]+(?:\\+' + PART + r')*\\+')

    def __call__(self, text):
        for pattern, name in self.folders:
            text = pattern.sub(lambda _m, name=name: name, text)
        text = self.home.sub('<home>', text)
        text = self.unix_home.sub('<home>', text)
        text = self.path.sub(lambda _m: '<path>/', text)
        text = self.msys.sub('<path>/', text)
        text = self.share.sub(lambda _m: '<share>/', text)
        for pattern, label in self.users:
            text = pattern.sub(label, text)
        return text


def decode(data):
    """UTF-8, or the system's code page for a line that is not (a tool's own messages)."""
    lines = []
    for line in data.splitlines(keepends=True):
        try:
            lines.append(line.decode('utf-8'))
        except UnicodeDecodeError:
            lines.append(line.decode('mbcs' if os.name == 'nt' else 'latin-1', 'replace'))
    return ''.join(lines).replace('\r\n', '\n')


def read_log(path):
    size = path.stat().st_size
    with path.open('rb') as f:
        if size <= HEAD_BYTES + TAIL_BYTES:
            return decode(f.read())
        head = f.read(HEAD_BYTES)
        f.seek(size - TAIL_BYTES)
        tail = f.read()
    # Whole lines only: a path cut in two would not be recognized.
    head = head[:head.rfind(b'\n') + 1]
    tail = tail[tail.find(b'\n') + 1:]
    return decode(head) + f'\n[... {size - len(head) - len(tail)} bytes left out ...]\n\n' + decode(tail)


def registry_values(path, names):
    """[{name: value}] of a key under HKEY_LOCAL_MACHINE and its numbered subkeys."""
    if os.name != 'nt':
        return []
    import winreg
    found = []

    def read(key):
        values = {}
        for name in names:
            try:
                values[name] = winreg.QueryValueEx(key, name)[0]
            except OSError:
                pass
        if values:
            found.append(values)
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            read(key)
            for i in range(32):
                try:
                    with winreg.OpenKey(key, f'{i:04d}') as sub:
                        read(sub)
                except OSError:
                    pass
    except OSError:
        pass
    return found


def memory_gb():
    if os.name != 'nt':
        return None
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ('total', 'free', 'page_total', 'page_free', 'virtual_total',
                                              'virtual_free', 'extended')]
    status = Status(length=ctypes.sizeof(Status))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return status.total / 2 ** 30, status.free / 2 ** 30


def pc_summary():
    lines = [f'Windows: {platform.platform()}']
    cpu = registry_values(r'HARDWARE\DESCRIPTION\System\CentralProcessor\0', ['ProcessorNameString'])
    lines.append(f"CPU: {cpu[0]['ProcessorNameString'].strip() if cpu else platform.processor()}"
                 f' ({os.cpu_count()} threads)')
    memory = memory_gb()
    if memory:
        lines.append(f'Memory: {memory[0]:.1f} GB, {memory[1]:.1f} GB free')
    for gpu in registry_values(r'SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}',
                               ['DriverDesc', 'DriverVersion', 'DriverDate', 'HardwareInformation.qwMemorySize']):
        if 'DriverDesc' not in gpu:
            continue
        size = gpu.get('HardwareInformation.qwMemorySize')
        lines.append(f"GPU: {gpu['DriverDesc']}, driver {gpu.get('DriverVersion', '?')} ({gpu.get('DriverDate', '?')})"
                     + (f', {size / 2 ** 30:.1f} GB' if isinstance(size, int) and size else ''))
    return lines


def folder_summary(name, folder):
    """The sizes of the data packs and of eboot.bin, and the number of movies (GitHub #50)."""
    if not folder:
        return [f'<{name}>: not set']
    folder = Path(folder)
    if not folder.is_dir():
        return [f'<{name}>: folder not found']
    lines = [f'<{name}>:']
    for file in ['eboot.bin', 'sce_sys/param.sfo'] + [p + e for p in PACKS for e in ('.IDX', '.BIN')]:
        try:
            lines.append(f'  {file}: {(folder / file).stat().st_size} bytes')
        except OSError:
            pass
    try:
        lines.append(f"  movie/*.mp4: {sum(1 for _ in (folder / 'movie').glob('*.mp4'))}")
    except OSError:
        pass
    return lines


def settings_text(config):
    """launcher.json without the folders."""
    known = dict(FOLDERS)
    return json.dumps({k: (f'<{known[k]}>' if v else '') if k in known else v for k, v in config.items()},
                      ensure_ascii=False, indent=2) + '\n'


def redactor(app, data, config):
    folders = {str(app): 'DW8XL', str(data): 'UserData'}
    for key, name in FOLDERS:
        if config.get(key):
            folders.setdefault(str(config[key]), name)
    users = [(os.environ.get('USERNAME') or os.environ.get('USER'), '<user>'),
             (Path.home().name, '<user>'), (platform.node(), '<computer>')]
    return Redactor(folders, users)


def create(app, data, config, runtime_exe=None, now=None):
    """Writes <data>/diagnostics/DW8XL-diagnostics-<time>.zip and returns its path. A file that is
    missing or cannot be read is named in summary.txt instead of stopping the package."""
    data = Path(data)
    redact = redactor(app, data, config)
    texts, notes = {}, []

    def add(name, read):
        try:
            texts[name] = redact(read())
        except FileNotFoundError:
            notes.append(f'{name}: none')
        except OSError as error:
            notes.append(f'{name}: cannot be read ({type(error).__name__})')

    add('run.log', lambda: read_log(data / 'run.log'))
    for log in sorted((data / 'crash-logs').glob('run-*.log'))[-CRASH_LOGS:]:
        add(f'crash-logs/{log.name}', lambda log=log: read_log(log))
    add('build.log', lambda: read_log(data / 'build.log'))
    for name in ('dw8xl.ini', 'debug_env.txt'):
        add(name, lambda name=name: decode((data / name).read_bytes()))
    add('patch_status.json', lambda: decode((data / 'out' / 'patch_status.json').read_bytes()))
    add('launcher.json', lambda: settings_text(config))

    now = now or time.localtime()
    first = texts.get('run.log', '').split('\n', 1)[0]
    summary = [f"DW8XL diagnostics, {time.strftime('%Y-%m-%d %H:%M:%S', now)}",
               f"Last run: {first or 'no log'}",
               f"Runtime: {'installed' if runtime_exe else 'not built yet'}", ''] + pc_summary() + ['']
    for key, name in FOLDERS:
        summary += folder_summary(name, config.get(key))
    if notes:
        summary += ['', 'Not in this package:'] + [f'  {n}' for n in notes]
    texts['summary.txt'] = redact('\n'.join(summary) + '\n')

    folder = data / 'diagnostics'
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / time.strftime('DW8XL-diagnostics-%Y%m%d-%H%M%S.zip', now)
    partial = target.with_suffix('.tmp')
    with zipfile.ZipFile(partial, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in sorted(texts, key=lambda n: (n != 'summary.txt', n)):
            z.writestr(name, texts[name])
    partial.replace(target)
    return target
