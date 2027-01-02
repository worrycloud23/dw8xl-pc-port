"""Builds the release folder (no game files; players use their own dump or PKG):

    python tools/make_release.py [--out dist/DW8XL] [--python out/pyenv/Scripts/python.exe] [--no-runtime]

  DW8XL.exe                 the launcher (PyInstaller, Python inside: run.py and the scripts need nothing installed)
  Runtime/                  run.py, scripts/, patches/, launcher/ (icon), bin/dw8xl-runtime.exe + DLLs, licenses/
  Source/dw8xl-source.zip   the complete source of this release (git archive HEAD): the launcher's
                            "Build runtime" page compiles it, and it is the GPL's corresponding source
  UserData/                 saves, settings, logs, toolchain (created on first start; never overwritten)
  LICENSE.txt, NOTICE.md, THIRD_PARTY_NOTICES.md, README.md, README.zh-CN.md

--python: a Python with PyInstaller, cryptography and Pillow (default: out/pyenv, made with
  python -m venv out/pyenv && out/pyenv/Scripts/pip install pyinstaller cryptography pillow iced-x86).
--no-runtime: leave Runtime/bin out (players build it on the launcher's Build page).

SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
import ast
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(ROOT / 'scripts')
import runtime_install  # noqa: E402
import toolchain  # noqa: E402

CLANG = Path(os.environ.get('MSYS2_ROOT', r'C:\msys64')) / 'clang64' / 'bin'
DOCS = {'LICENSE': 'LICENSE.txt', 'NOTICE.md': 'NOTICE.md', 'THIRD_PARTY_NOTICES.md': 'THIRD_PARTY_NOTICES.md',
        'README.md': 'README.md', 'README.zh-CN.md': 'README.zh-CN.md'}
# Packages the game scripts use that PyInstaller cannot see (they run from Runtime/, outside the exe).
# iced_x86: the ISA rewrite (scripts/isa_rewrite.py) for CPUs without MOVBE/BMI1/LZCNT (GitHub #5).
EXTRA_PACKAGES = ['cryptography', 'PIL', 'iced_x86']


def script_imports():
    """Top-level modules imported by run.py and scripts/**/*.py that are not scripts themselves."""
    script_files = sorted(p for p in (ROOT / 'scripts').rglob('*.py') if '__pycache__' not in p.parts)
    own = {p.stem for p in script_files} | set(script_paths.SCRIPT_SUBDIRS) | {'run'}
    names = set()
    for path in [ROOT / 'run.py', *script_files]:
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names.add(node.module)
    return sorted(n for n in names if n.split('.')[0] not in own)


def build_launcher(python, out):
    work = ROOT / 'out' / 'pyinstaller'
    hidden = []
    for name in script_imports():
        probe = subprocess.run([python, '-c', f'import {name}'], capture_output=True)
        if probe.returncode == 0:          # optional modules (iced_x86, ...) that are absent stay out
            hidden += ['--hidden-import', name]
    collect = [arg for pkg in EXTRA_PACKAGES for arg in ('--collect-submodules', pkg)]
    # Conda-based Pythons keep the DLLs of _tkinter, _ctypes, pyexpat... in Library/bin, which
    # PyInstaller only finds on PATH; a launcher without them would not open its window.
    base = subprocess.run([python, '-c', 'import sys; print(sys.base_prefix)'], capture_output=True,
                          text=True).stdout.strip()
    env = dict(os.environ)
    if base and (Path(base) / 'Library' / 'bin').is_dir():
        env['PATH'] = str(Path(base) / 'Library' / 'bin') + os.pathsep + env.get('PATH', '')
    script_path_args = [arg for d in script_paths.script_dirs(ROOT / 'scripts') for arg in ('--paths', str(d))]
    subprocess.run([python, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
                    '--name', 'DW8XL', '--icon', str(ROOT / 'launcher' / 'dw8xl.ico'),
                    *script_path_args, '--paths', str(ROOT / 'launcher'), '--distpath', str(out), '--workpath', str(work / 'build'),
                    '--specpath', str(work), *hidden, *collect,
                    str(ROOT / 'launcher' / 'dw8xl_launcher.pyw')], check=True, env=env)


def source_archive(target):
    dirty = subprocess.run(['git', '-C', str(ROOT), 'status', '--porcelain', '--untracked-files=no'],
                           capture_output=True, text=True).stdout.strip()
    if dirty:
        print('Note: uncommitted changes are not in the source archive (git archive HEAD).')
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', '-C', str(ROOT), 'archive', '--format=zip', '--prefix=dw8xl-source/',
                    '-o', str(target), 'HEAD'], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist' / 'DW8XL')
    parser.add_argument('--python', default=str(ROOT / 'out' / 'pyenv' / 'Scripts' / 'python.exe'))
    parser.add_argument('--no-runtime', action='store_true')
    parser.add_argument('--no-dlss', action='store_true', help='leave the optional DLSS DLLs out')
    args = parser.parse_args()
    out = args.out
    runtime = out / 'Runtime'
    if runtime.exists():
        shutil.rmtree(runtime)  # the program only; UserData is never touched
    runtime.mkdir(parents=True)
    ignore = shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyw')
    shutil.copy2(ROOT / 'run.py', runtime / 'run.py')
    # The release's version (its tag), the first line of every run.log (run.py).
    version = subprocess.run(['git', 'describe', '--tags', '--always', '--dirty'], cwd=ROOT,
                             capture_output=True, text=True).stdout.strip()
    (runtime / 'VERSION').write_text((version or 'unknown') + '\n', encoding='utf-8')
    for folder in ('scripts', 'patches', 'launcher', 'mods'):
        if (ROOT / folder).is_dir():
            shutil.copytree(ROOT / folder, runtime / folder, ignore=ignore)
    if not args.no_runtime:
        exe = ROOT / 'out' / 'dw8xl-runtime.exe'
        if not exe.is_file():
            sys.exit(f'{exe} is missing: build first (bash build.sh), or use --no-runtime')
        count, packages, missing = runtime_install.install_runtime(exe, runtime, CLANG)
        print(f'Runtime: dw8xl-runtime.exe, {count} DLLs from {packages} MSYS2 packages')
        if missing:
            print('No license folder (declared license in PACKAGES.txt): ' + ', '.join(missing))
    # Optional DLSS (tools/build_dlss_bridge.py): the bridge and NVIDIA's runtime, loaded at run
    # time from next to dw8xl-runtime.exe; NVIDIA's license allows shipping the runtime with it.
    bridge = ROOT / 'out' / 'dlss' / 'sanctuary_dlss.dll'
    ngx = ROOT / 'toolchain' / 'dlss-sdk' / 'lib' / 'Windows_x86_64' / 'rel' / 'nvngx_dlss.dll'
    if not args.no_runtime and not args.no_dlss and bridge.is_file() and ngx.is_file():
        shutil.copy2(bridge, runtime / 'bin' / bridge.name)
        shutil.copy2(ngx, runtime / 'bin' / ngx.name)
        licenses = runtime / 'licenses' / 'nvidia-dlss'
        licenses.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ngx.parents[3] / 'LICENSE.txt', licenses / 'LICENSE.txt')
        print('DLSS: sanctuary_dlss.dll and nvngx_dlss.dll included')
    for name, target in DOCS.items():
        shutil.copy2(ROOT / name, out / target)
    source_archive(out / 'Source' / 'dw8xl-source.zip')
    if not args.no_runtime:
        toolchain.write_runtime_source_hash(
            runtime, toolchain.source_zip_hash(out / 'Source' / 'dw8xl-source.zip'))
    (out / 'UserData').mkdir(exist_ok=True)
    for old in ('DW8XL Launcher.bat',):           # the earlier Python-based starter
        (out / old).unlink(missing_ok=True)
    build_launcher(args.python, out)
    print(f'{out}: start DW8XL.exe')


if __name__ == '__main__':
    main()
