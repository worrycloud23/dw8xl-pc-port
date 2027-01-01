#!/usr/bin/env python3
"""Builds a portable Linux x86-64 release bundle (no game files; players use their own dump or PKG):

    python3 tools/make_linux_release.py --out dist/DW8XL-linux \
        [--archive dist/DW8XL-PC-Port-linux-x86_64.tar.gz] [--with-source] [--no-runtime]

  DW8XL.sh                  launcher entry script (GUI, or `./DW8XL.sh --play` for SteamOS Gaming Mode)
  Runtime/                  run.py, scripts/, patches/, launcher/, mods/, bin/dw8xl-runtime, bin/gpu/*.so
  Source/dw8xl-source.zip   optional corresponding source archive (git archive HEAD; --with-source)
  UserData/                 saves, settings, logs (created empty; never overwritten)
  LICENSE.txt, NOTICE.md, THIRD_PARTY_NOTICES.md, README.md, README.zh-CN.md, docs/LINUX*.md

SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = {
    'LICENSE': 'LICENSE.txt',
    'NOTICE.md': 'NOTICE.md',
    'THIRD_PARTY_NOTICES.md': 'THIRD_PARTY_NOTICES.md',
    'README.md': 'README.md',
    'README.zh-CN.md': 'README.zh-CN.md',
}
EXTRA_DOCS = ('docs/LINUX.md', 'docs/LINUX.zh-CN.md')

# Host/driver/core runtime libraries that must come from the target Linux / SteamOS system.
SYSTEM_LIB_EXACT = {
    'linux-vdso.so.1',
    'ld-linux-x86-64.so.2',
}
SYSTEM_LIB_PREFIXES = (
    'libc.so',
    'libm.so',
    'libpthread.so',
    'libdl.so',
    'librt.so',
    'libresolv.so',
    'libutil.so',
    'libgcc_s.so',
    'libstdc++.so',
    'libvulkan.so',
    'libx11.so',
    'libx11-xcb.so',
    'libxcb',
    'libxext.so',
    'libxau.so',
    'libxdmcp.so',
    'libxcursor.so',
    'libxfixes.so',
    'libxi.so',
    'libxrandr.so',
    'libxrender.so',
    'libxss.so',
    'libxtst.so',
    'libdrm',
    'libgl.so',
    'libglx.so',
    'libgldispatch.so',
    'libegl.so',
    'libgbm.so',
    'libwayland-',
    'libxkbcommon',
    'libdbus-',
    'libsystemd.so',
    'libpulse',
    'libpipewire-',
    'libasound.so',
    'libudev.so',
    'libz.so',
    'libglib-2.0.so',
    'libgobject-2.0.so',
    'libgio-2.0.so',
    'libgmodule-2.0.so',
    'libffi.so',
    'libmount.so',
    'libblkid.so',
    'libselinux.so',
    'libpcre2-',
    'libexpat.so',
    'libfontconfig.so',
    'libfreetype.so',
    'libcap.so',
    'libgcrypt.so',
    'libgpg-error.so',
    'liblz4.so',
    'liblzma.so',
    'libzstd.so',
)


def is_system_lib(name):
    """Returns True for host/driver/core libraries that should not be bundled."""
    lower = Path(name).name.lower()
    if lower in SYSTEM_LIB_EXACT:
        return True
    return any(lower.startswith(prefix) for prefix in SYSTEM_LIB_PREFIXES)


def _ldd_deps(binary):
    """Returns [(soname, resolved_path)] reported by `ldd` for `binary`."""
    try:
        out = subprocess.run(['ldd', str(binary)], capture_output=True, text=True, check=False).stdout
    except OSError:
        return []
    deps = []
    for line in out.splitlines():
        match = re.search(r'^\s*(\S+)\s+=>\s+(\S+)\s+\(', line)
        if match:
            name, resolved = match.group(1), match.group(2)
            if resolved.startswith('/') and Path(resolved).is_file():
                deps.append((name, Path(resolved)))
    return deps


def bundle_shared_libs(binaries, gpu_dir):
    """Recursively copies non-system shared libraries into `gpu_dir` and patches RUNPATH=$ORIGIN."""
    gpu_dir = Path(gpu_dir)
    gpu_dir.mkdir(parents=True, exist_ok=True)
    wave = [Path(b) for b in binaries if Path(b).is_file()]
    seen = {p.name for p in wave}
    bundled = []
    while wave:
        next_wave = []
        for binary in wave:
            for name, resolved in _ldd_deps(binary):
                if name in seen or is_system_lib(name):
                    continue
                seen.add(name)
                dest = gpu_dir / name
                if not dest.exists():
                    shutil.copy2(resolved.resolve(), dest)
                    dest.chmod(0o755)
                bundled.append(dest)
                next_wave.append(dest)
        wave = next_wave
    patchelf = shutil.which('patchelf')
    if patchelf:
        for lib in bundled:
            subprocess.run([patchelf, '--set-rpath', '$ORIGIN', str(lib)], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return bundled


def source_archive(target):
    dirty = subprocess.run(['git', '-C', str(ROOT), 'status', '--porcelain', '--untracked-files=no'],
                           capture_output=True, text=True).stdout.strip()
    if dirty:
        print('Note: uncommitted changes are not in the source archive (git archive HEAD).')
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', '-C', str(ROOT), 'archive', '--format=zip', '--prefix=dw8xl-source/',
                    '-o', str(target), 'HEAD'], check=True)


def create_archive(folder, archive_path):
    archive_path = Path(archive_path)
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, 'w:gz') as tf:
        tf.add(folder, arcname=folder.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist' / 'DW8XL-linux')
    parser.add_argument('--archive', type=Path, default=None, help='optional output .tar.gz path')
    parser.add_argument('--with-source', action='store_true', help='include Source/dw8xl-source.zip')
    parser.add_argument('--no-runtime', action='store_true', help='leave Runtime/bin out')
    args = parser.parse_args()

    out = args.out
    runtime = out / 'Runtime'
    if runtime.exists():
        shutil.rmtree(runtime)
    runtime.mkdir(parents=True)

    entry = out / 'DW8XL.sh'
    shutil.copy2(ROOT / 'packaging' / 'linux' / 'DW8XL.sh', entry)
    entry.chmod(0o755)

    ignore = shutil.ignore_patterns('__pycache__', '*.pyc')
    shutil.copy2(ROOT / 'run.py', runtime / 'run.py')
    version = subprocess.run(['git', 'describe', '--tags', '--always', '--dirty'], cwd=ROOT,
                             capture_output=True, text=True).stdout.strip()
    (runtime / 'VERSION').write_text((version or 'unknown') + '\n', encoding='utf-8')
    for folder in ('scripts', 'patches', 'launcher', 'mods'):
        if (ROOT / folder).is_dir():
            shutil.copytree(ROOT / folder, runtime / folder, ignore=ignore)

    if not args.no_runtime:
        exe = ROOT / 'out' / 'dw8xl-runtime'
        caps = ROOT / 'out' / 'dw8xl-gpu-caps'
        gpu_so = ROOT / 'out' / 'gpu' / 'libsanctuarygpu.so'
        if not exe.is_file() or not gpu_so.is_file():
            sys.exit(f'{exe} or {gpu_so} is missing: build first (bash build.sh), or use --no-runtime')
        bin_dir = runtime / 'bin'
        gpu_dir = bin_dir / 'gpu'
        bin_dir.mkdir(parents=True, exist_ok=True)
        gpu_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exe, bin_dir / 'dw8xl-runtime')
        (bin_dir / 'dw8xl-runtime').chmod(0o755)
        if caps.is_file():
            shutil.copy2(caps, bin_dir / 'dw8xl-gpu-caps')
            (bin_dir / 'dw8xl-gpu-caps').chmod(0o755)
        target_so = gpu_dir / 'libsanctuarygpu.so'
        shutil.copy2(gpu_so, target_so)
        target_so.chmod(0o755)
        bundled = bundle_shared_libs([bin_dir / 'dw8xl-runtime', target_so], gpu_dir)
        print(f'Runtime: dw8xl-runtime, libsanctuarygpu.so, {len(bundled)} bundled shared lib(s)')

    for name, target in DOCS.items():
        if (ROOT / name).is_file():
            shutil.copy2(ROOT / name, out / target)
    for rel in EXTRA_DOCS:
        src = ROOT / rel
        if src.is_file():
            dst = out / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    if args.with_source:
        source_archive(out / 'Source' / 'dw8xl-source.zip')
    (out / 'UserData').mkdir(exist_ok=True)

    if args.archive:
        create_archive(out, args.archive)
        print(f'Archive: {args.archive}')
    print(f'{out}: start ./DW8XL.sh (or ./DW8XL.sh --play)')


if __name__ == '__main__':
    main()
