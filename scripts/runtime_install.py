"""Installs a built runtime into a Runtime folder: dw8xl-runtime.exe, the DLLs it loads from an MSYS2
CLANG64 bin folder, and the license files of the MSYS2 packages those DLLs come from.

Used by tools/make_release.py and by the launcher's Build page (with its own portable MSYS2).

SPDX-License-Identifier: GPL-2.0-or-later
"""
import json
import shutil
import subprocess
from pathlib import Path

SYSTEM_DLLS = {'vulkan-1.dll'}  # the graphics driver's
PRESERVE_DLLS = {'sanctuary_dlss.dll', 'nvngx_dlss.dll'}
PRESERVE_LICENSES = {'nvidia-dlss'}
NL = '\n'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _run(args):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, encoding='utf-8',
                          errors='replace', creationflags=NO_WINDOW)


def dll_names_batch(binaries, clang_bin):
    """Returns all `DLL Name:` entries imported by `binaries`, batching llvm-objdump calls."""
    objdump = Path(clang_bin) / 'llvm-objdump.exe'
    paths = [Path(b) for b in binaries]
    names = []
    for start in range(0, len(paths), 64):
        chunk = paths[start:start + 64]
        if not chunk:
            continue
        out = _run([objdump, '-p', *chunk]).stdout
        for line in out.splitlines():
            if 'DLL Name:' in line:
                names.append(line.split('DLL Name:')[1].strip())
    return names


def dll_names(binary, clang_bin):
    return dll_names_batch([binary], clang_bin)


def _collect_msys_dlls(exe, clang_bin):
    clang_bin = Path(clang_bin)
    wave, seen, found = [Path(exe)], set(), {}
    while wave:
        next_wave = []
        for name in dll_names_batch(wave, clang_bin):
            key = name.lower()
            if key in seen or key in SYSTEM_DLLS:
                continue
            seen.add(key)
            source = clang_bin / name
            if source.is_file():
                found[key] = source
                next_wave.append(source)
        wave = next_wave
    return found


def _sync_dlls(required, bin_dir):
    bin_dir = Path(bin_dir)
    bin_dir.mkdir(parents=True, exist_ok=True)
    for key, source in required.items():
        dest = bin_dir / source.name
        if dest.is_file():
            s_stat, d_stat = source.stat(), dest.stat()
            if s_stat.st_size == d_stat.st_size and int(s_stat.st_mtime) == int(d_stat.st_mtime):
                continue
        shutil.copy2(source, dest)
    for existing in list(bin_dir.glob('*.dll')):
        key = existing.name.lower()
        if key not in required and key not in PRESERVE_DLLS:
            existing.unlink(missing_ok=True)
    return len(required)


def copy_dlls(exe, bin_dir, clang_bin):
    """Copies every DLL `exe` loads (recursively) that `clang_bin` has; Windows' own DLLs stay out."""
    required = _collect_msys_dlls(exe, clang_bin)
    return _sync_dlls(required, bin_dir)


def _dll_stamp(required):
    items = []
    for key in sorted(required):
        st = required[key].stat()
        items.append(f'{required[key].name}:{st.st_size}:{st.st_mtime_ns}')
    return '\n'.join(items)


def copy_licenses(bin_dir, target, clang_bin, required=None):
    """The license folders of the packages owning the DLLs, and PACKAGES.txt (version and declared
    license of each; some packages ship no license file). Returns (package count, missing)."""
    msys_root = Path(clang_bin).parent.parent
    pacman = msys_root / 'usr' / 'bin' / 'pacman.exe'
    licenses = Path(clang_bin).parent / 'share' / 'licenses'
    available = {p.name.lower(): p for p in licenses.iterdir()} if licenses.is_dir() else {}
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    if required is not None:
        dll_names_list = sorted(src.name for src in required.values())
    else:
        dll_names_list = sorted(dll.name for dll in Path(bin_dir).glob('*.dll')
                                if dll.name.lower() not in PRESERVE_DLLS)
    # One pacman call for all DLLs and one for all packages: each call reads the whole package
    # database, and one per DLL took minutes on slow disks after the build had finished (GitHub #4).
    dlls = [f'/clang64/bin/{name}' for name in dll_names_list]
    packages = set(_run([pacman, '-Qqo', *dlls]).stdout.split()) if dlls else set()
    details = {}
    if packages:
        for block in _run([pacman, '-Qi', *sorted(packages)]).stdout.split('\n\n'):
            fields = {l.split(':', 1)[0].strip(): l.split(':', 1)[1].strip()
                      for l in block.splitlines() if ':' in l and not l.startswith(' ')}
            if fields.get('Name'):
                details[fields['Name']] = [fields.get('Version', ''), fields.get('Licenses', '')]
    missing, rows = [], []
    for package in sorted(packages):
        source = available.get(package.removeprefix('mingw-w64-clang-x86_64-').lower())
        if source:
            shutil.copytree(source, target / package, dirs_exist_ok=True)
        else:
            missing.append(package)
        rows.append(f'{package:48} {" | ".join(details.get(package, []))}')
    (target / 'PACKAGES.txt').write_text(
        'DLLs in bin/ come from these MSYS2 CLANG64 packages (name, version | declared license).' + NL
        + 'Sources: https://packages.msys2.org and https://github.com/msys2/MINGW-packages.' + NL
        + 'Packages without a folder here ship no license file; their license is the declared one.' + NL * 2
        + NL.join(rows) + NL, encoding='utf-8')
    return len(packages), missing


def install_runtime(built_exe, runtime_dir, clang_bin):
    """Syncs Runtime/bin and Runtime/licenses with the built runtime and its DLLs in place."""
    runtime_dir = Path(runtime_dir)
    bin_dir = runtime_dir / 'bin'
    bin_dir.mkdir(parents=True, exist_ok=True)
    target_exe = bin_dir / 'dw8xl-runtime.exe'
    built_exe = Path(built_exe)
    if not target_exe.is_file() or built_exe.stat().st_size != target_exe.stat().st_size \
            or built_exe.read_bytes() != target_exe.read_bytes():
        shutil.copy2(built_exe, target_exe)
    required = _collect_msys_dlls(target_exe, clang_bin)
    count = _sync_dlls(required, bin_dir)
    licenses_dir = runtime_dir / 'licenses'
    stamp_file = licenses_dir / '.dll-stamp'
    stamp = _dll_stamp(required)
    if (licenses_dir / 'PACKAGES.txt').is_file() and stamp_file.is_file():
        try:
            cached = json.loads(stamp_file.read_text(encoding='utf-8'))
            if cached.get('stamp') == stamp:
                return count, int(cached.get('packages', 0)), []
        except (OSError, ValueError, TypeError):
            pass
    if licenses_dir.exists():
        for entry in list(licenses_dir.iterdir()):
            if entry.name.lower() in PRESERVE_LICENSES:
                continue
            shutil.rmtree(entry) if entry.is_dir() else entry.unlink(missing_ok=True)
    packages, missing = copy_licenses(bin_dir, licenses_dir, clang_bin, required=required)
    stamp_file.write_text(json.dumps({'stamp': stamp, 'packages': packages}), encoding='utf-8')
    return count, packages, missing
