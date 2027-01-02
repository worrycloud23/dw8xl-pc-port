"""The launcher's Build page: a portable MSYS2 CLANG64 toolchain (downloaded on first use, nothing
is installed system-wide) and the runtime build (build.sh) from the bundled or local source.

Every step takes `log(line)` for its output; they run on a worker thread.

SPDX-License-Identifier: GPL-2.0-or-later
"""
import ctypes
import hashlib
import os
import re
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

try:
    from i18n import tr          # launcher/i18n.py: the launcher's UI language
except ImportError:              # run without the launcher
    def tr(text):
        return text

MSYS2_URL = 'https://repo.msys2.org/distrib/msys2-x86_64-latest.sfx.exe'
# Optional download mirrors (the official servers are slow from mainland China). pacman still
# falls back to the official servers listed after the mirror.
MIRRORS = {'tuna': 'https://mirrors.tuna.tsinghua.edu.cn/msys2',
           'ustc': 'https://mirrors.ustc.edu.cn/msys2'}
MIRROR_MARK = '## Download mirror chosen in the DW8XL launcher (next line)'
PACKAGES = ('git patch '
            'mingw-w64-clang-x86_64-toolchain mingw-w64-clang-x86_64-cmake mingw-w64-clang-x86_64-ninja '
            'mingw-w64-clang-x86_64-pkgconf mingw-w64-clang-x86_64-python '
            'mingw-w64-clang-x86_64-vulkan-headers mingw-w64-clang-x86_64-vulkan-loader '
            'mingw-w64-clang-x86_64-vulkan-memory-allocator mingw-w64-clang-x86_64-glslang '
            'mingw-w64-clang-x86_64-sdl3 mingw-w64-clang-x86_64-fmt mingw-w64-clang-x86_64-boost '
            'mingw-w64-clang-x86_64-robin-map mingw-w64-clang-x86_64-xxhash mingw-w64-clang-x86_64-ffmpeg '
            'mingw-w64-clang-x86_64-zlib '
            'mingw-w64-clang-x86_64-zydis mingw-w64-clang-x86_64-spirv-tools '
            'mingw-w64-clang-x86_64-spirv-headers mingw-w64-clang-x86_64-spirv-cross').split()
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class BuildError(Exception):
    pass


def posix(path):
    """C:\\a\\b -> /c/a/b for the MSYS2 shell."""
    path = Path(path).resolve()
    return '/' + path.drive[0].lower() + path.as_posix()[2:]


def stream(args, log, env=None, cwd=None):
    """Runs a command, passing each output line to log; raises BuildError on failure."""
    log('$ ' + ' '.join(str(a) for a in args))
    process = subprocess.Popen([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, env=env, cwd=cwd, creationflags=NO_WINDOW,
                               text=True, encoding='utf-8', errors='replace', bufsize=1)
    for line in process.stdout:
        log(line.rstrip())
    if process.wait():
        raise BuildError(f'{Path(str(args[0])).name} failed (exit code {process.returncode})')


NINJA_PROGRESS_RE = re.compile(r'^\[(\d+)/(\d+)\]\s*(.*)$')


def parse_ninja_progress(line):
    """Returns (done, total) if `line` is a Ninja progress line like `[12/300] ...`, else None."""
    match = NINJA_PROGRESS_RE.match(line.strip())
    if not match:
        return None
    done, total = int(match.group(1)), int(match.group(2))
    if total <= 0:
        return None
    return min(done, total), total


_SOURCE_HASH_CACHE = {}


def source_zip_hash(archive):
    """Returns the SHA-256 hex digest of `archive` (cached by path, mtime and size), or '' if missing."""
    path = Path(archive)
    try:
        st = path.stat()
    except OSError:
        return ''
    if not path.is_file():
        return ''
    key = (str(path.resolve()), st.st_mtime_ns, st.st_size)
    cached = _SOURCE_HASH_CACHE.get(key)
    if cached is not None:
        return cached
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    result = digest.hexdigest()
    _SOURCE_HASH_CACHE[key] = result
    return result


def runtime_source_hash(runtime_dir):
    """Reads the source archive SHA-256 recorded for the installed runtime, or ''."""
    stamp = Path(runtime_dir) / 'bin' / '.source-hash'
    try:
        return stamp.read_text(encoding='utf-8').strip()
    except OSError:
        return ''


def write_runtime_source_hash(runtime_dir, digest):
    """Records the source archive SHA-256 that produced Runtime/bin/dw8xl-runtime.exe."""
    if not digest:
        return
    stamp = Path(runtime_dir) / 'bin' / '.source-hash'
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(digest + '\n', encoding='utf-8', newline='\n')


def has_incremental_cache(source):
    """True when CMake/Ninja already configured out/gpu inside `source`."""
    return (Path(source) / 'out' / 'gpu' / 'build.ninja').is_file()


def _total_ram_gb():
    if os.name == 'nt':
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ('dwLength', ctypes.c_ulong),
                ('dwMemoryLoad', ctypes.c_ulong),
                ('ullTotalPhys', ctypes.c_ulonglong),
                ('ullAvailPhys', ctypes.c_ulonglong),
                ('ullTotalPageFile', ctypes.c_ulonglong),
                ('ullAvailPageFile', ctypes.c_ulonglong),
                ('ullTotalVirtual', ctypes.c_ulonglong),
                ('ullAvailVirtual', ctypes.c_ulonglong),
                ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
            ]
        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return status.ullTotalPhys / (1024 ** 3)
    return None


def recommended_jobs():
    """Returns a RAM-aware parallel compile count (~1.5 GB RAM per C++23 job on Windows)."""
    cpus = os.cpu_count() or 4
    try:
        ram_gb = _total_ram_gb()
    except Exception:
        ram_gb = None
    if ram_gb is None:
        return max(2, cpus)
    return max(2, min(cpus, int(ram_gb // 1.5)))


class Toolchain:
    def __init__(self, root, mirror=''):
        self.root = Path(root)            # .../msys64
        self.mirror = MIRRORS.get(mirror, '')

    @property
    def clang_bin(self):
        return self.root / 'clang64' / 'bin'

    def ready(self):
        return (self.clang_bin / 'clang.exe').is_file() and (self.clang_bin / 'cmake.exe').is_file()

    def bash(self, script, log, cwd=None, extra_env=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('MSYS', 'MINGW', 'SANCTUARY_'))}
        env.update(MSYSTEM='CLANG64', CHERE_INVOKING='1', MSYS2_PATH_TYPE='minimal', LANG='C.UTF-8')
        if extra_env:
            env.update({k: str(v) for k, v in extra_env.items()})
        stream([self.root / 'usr' / 'bin' / 'bash.exe', '-lc', script], log, env=env, cwd=cwd)

    def ensure_packages(self, log, progress=lambda text: None):
        """Installs any missing packages from PACKAGES without running -Syu (avoids invalidating PCH/headers)."""
        missing = []
        env = {k: v for k, v in os.environ.items() if not k.startswith(('MSYS', 'MINGW', 'SANCTUARY_'))}
        env.update(MSYSTEM='CLANG64', CHERE_INVOKING='1', MSYS2_PATH_TYPE='minimal', LANG='C.UTF-8')
        check = subprocess.run(
            [str(self.root / 'usr' / 'bin' / 'bash.exe'), '-lc', 'pacman -T ' + ' '.join(PACKAGES)],
            capture_output=True, text=True, encoding='utf-8', errors='replace', env=env, creationflags=NO_WINDOW)
        if check.returncode == 0:
            return
        for line in check.stdout.splitlines():
            pkg = line.strip().split('>', 1)[0].split('=', 1)[0].split('<', 1)[0].strip()
            if pkg in PACKAGES and pkg not in missing:
                missing.append(pkg)
        if not missing:
            return
        progress(tr('安装新增依赖库 …'))
        log('Installing missing packages: ' + ' '.join(missing))
        self.bash('pacman -S --needed --noconfirm --disable-download-timeout ' + ' '.join(missing), log)

    def install(self, log, progress=lambda text: None):
        """Downloads MSYS2 (if missing) and the CLANG64 packages the runtime needs."""
        if not (self.root / 'usr' / 'bin' / 'bash.exe').is_file():
            parent = self.root.parent
            parent.mkdir(parents=True, exist_ok=True)
            archive = parent / 'msys2-base.sfx.exe'
            progress(tr('下载 MSYS2 …'))
            url = f'{self.mirror}/distrib/msys2-x86_64-latest.sfx.exe' if self.mirror else MSYS2_URL
            log(f'Downloading {url}')
            with urllib.request.urlopen(url, timeout=60) as response, open(archive, 'wb') as out:
                total = int(response.headers.get('Content-Length') or 0)
                done = 0
                while chunk := response.read(1 << 20):
                    out.write(chunk)
                    done += len(chunk)
                    if total:
                        progress(tr('下载 MSYS2 … {}%').format(done * 100 // total))
            progress(tr('解压 MSYS2 …'))
            stream([archive, '-y', f'-o{parent}'], log)     # creates parent/msys64
            archive.unlink(missing_ok=True)
            progress(tr('初始化 MSYS2 …'))
            self.bash('true', log)                         # first start: keyring, home folder
        self.set_mirror(log)
        # pacman's signing keyring: the first interactive start makes it, a headless one does not.
        progress(tr('初始化软件包密钥 …'))
        self.bash('[ -d /etc/pacman.d/gnupg ] || { pacman-key --init && pacman-key --populate; }', log)
        progress(tr('更新软件包数据库 …'))
        self.bash('pacman -Syu --noconfirm --disable-download-timeout', log)
        self.bash('pacman -Syu --noconfirm --disable-download-timeout', log)  # after a core update
        progress(tr('安装编译工具与依赖库（约 1.5 GB）…'))
        self.bash('pacman -S --needed --noconfirm --disable-download-timeout ' + ' '.join(PACKAGES), log)
        if not self.ready():
            raise BuildError(tr('工具链安装不完整'))

    def set_mirror(self, log):
        """Puts the chosen mirror first in pacman's server lists (or removes it again). The line
        is marked by a comment line above it: pacman reads no comment after a Server URL."""
        for name, path in (('mirrorlist.mingw', '/mingw/$repo/'), ('mirrorlist.msys', '/msys/$arch/')):
            file = self.root / 'etc' / 'pacman.d' / name
            if not file.is_file():
                continue
            lines = file.read_text(encoding='utf-8').splitlines()
            while MIRROR_MARK in lines:
                del lines[lines.index(MIRROR_MARK):lines.index(MIRROR_MARK) + 2]
            if self.mirror:
                lines[0:0] = [MIRROR_MARK, f'Server = {self.mirror}{path}']
            file.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
        if self.mirror:
            log(f'pacman mirror: {self.mirror}')


def unpack_source(archive, target, log):
    """Syncs the bundled source archive into `target` in place, preserving unchanged files' mtimes
    and keeping `out/` untouched so Ninja only recompiles what actually changed."""
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    expected_files = set()
    added = changed = unchanged = removed = 0
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        top_levels = [n.split('/')[0] for n in names if n]
        prefix = top_levels[0] + '/' if top_levels and all(n.startswith(top_levels[0] + '/') for n in names if n) else ''
        for info in z.infolist():
            name = info.filename
            if info.is_dir() or name.endswith('/'):
                continue
            relative = name[len(prefix):] if prefix else name
            if not relative:
                continue
            rel_posix = Path(relative).as_posix()
            expected_files.add(rel_posix)
            path = target / relative
            data = z.read(name)
            existed = path.is_file()
            if existed and path.stat().st_size == len(data) and path.read_bytes() == data:
                unchanged += 1
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if existed:
                changed += 1
            else:
                added += 1
    out_dir = (target / 'out').resolve()
    for root, dirs, files in os.walk(target, topdown=False):
        root_path = Path(root)
        try:
            root_resolved = root_path.resolve()
        except OSError:
            continue
        if root_resolved == out_dir or out_dir in root_resolved.parents:
            continue
        for fname in files:
            fpath = root_path / fname
            rel_posix = fpath.relative_to(target).as_posix()
            if rel_posix not in expected_files:
                fpath.unlink(missing_ok=True)
                removed += 1
        if root_resolved != target.resolve():
            try:
                if not any(root_path.iterdir()):
                    root_path.rmdir()
            except OSError:
                pass
    log(f'Source: {added} added, {changed} changed, {removed} removed, {unchanged} unchanged in {target}')
    return added, changed, removed, unchanged


def forget_moved_build(source, log):
    """Removes out/gpu when CMake configured it for another folder: after the DW8XL folder was moved
    (G:\\PS4DW8XL to K:\\357\\PS4DW8XL), cmake refused the old cache ("does not match the source ...
    used to generate cache") and every build failed (GitHub #5). The cache also holds the old
    toolchain's compiler paths, so the whole folder goes; the next build configures it anew."""
    gpu = Path(source) / 'out' / 'gpu'
    try:
        cache = (gpu / 'CMakeCache.txt').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return
    home = next((line.split('=', 1)[1].strip() for line in cache.splitlines()
                 if line.startswith('CMAKE_HOME_DIRECTORY:')), '')
    here = (Path(source).resolve() / 'gpu').as_posix()
    if home and os.path.normcase(os.path.normpath(home)) != os.path.normcase(os.path.normpath(here)):
        log(f'Build folder was configured for {home}; the folder moved, configuring it again')
        shutil.rmtree(gpu, ignore_errors=True)


def build(toolchain, source, log, progress=lambda text: None, on_percent=None):
    """bash build.sh in `source`; returns the built dw8xl-runtime.exe."""
    incremental = has_incremental_cache(source)
    progress(tr('增量编译运行时 …') if incremental else tr('编译运行时（首次约 5–15 分钟）…'))
    forget_moved_build(source, log)
    jobs = recommended_jobs()
    log(f'Build mode: {"incremental" if incremental else "clean"}, jobs={jobs}')

    def handle_line(line):
        parsed = parse_ninja_progress(line)
        if parsed:
            done, total = parsed
            pct = done * 100 // total
            progress(tr('编译运行时 … {done}/{total} ({pct}%)').format(done=done, total=total, pct=pct))
            if on_percent:
                on_percent(done, total)
        elif 'ninja: no work to do.' in line:
            progress(tr('源代码无改动，无需重新编译'))
        log(line)

    toolchain.bash(f"cd '{posix(source)}' && bash build.sh", handle_line,
                   extra_env={'SANCTUARY_BUILD_PROGRESS': '1', 'SANCTUARY_JOBS': jobs})
    exe = Path(source) / 'out' / 'dw8xl-runtime.exe'
    if not exe.is_file():
        raise BuildError(tr('没有生成 dw8xl-runtime.exe'))
    return exe
