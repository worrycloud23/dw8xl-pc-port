#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-command repository health check (used locally and in GitHub Actions CI).

Checks:
  1. py_compile on core Python scripts, launcher, and packaging tools.
  2. AST scan verifying 0 missing English translations in launcher/i18n.py.
  3. mod_tool validation on every bundled mod under mods/*.
  4. pytest (unless --skip-pytest).
"""
import argparse
import ast
import py_compile
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def check_syntax():
    scripts_py = sorted(p for p in (ROOT / 'scripts').rglob('*.py') if '__pycache__' not in p.parts)
    launcher_py = sorted(p for p in (ROOT / 'launcher').rglob('*.py') if '__pycache__' not in p.parts)
    files = [
        ROOT / 'run.py',
        ROOT / 'tools' / 'make_release.py',
        ROOT / 'tools' / 'make_linux_release.py',
        ROOT / 'tools' / 'check_repo.py',
        *scripts_py,
        *launcher_py,
        ROOT / 'launcher' / 'dw8xl_launcher.pyw',
    ]
    for path in files:
        if path.is_file():
            py_compile.compile(str(path), doraise=True)
    print(f'[ok] py_compile ({len(files)} files)')
    return True


def check_i18n():
    launcher_dir = ROOT / 'launcher'
    if str(launcher_dir) not in sys.path:
        sys.path.insert(0, str(launcher_dir))
    import i18n
    missing = {}
    targets = [*sorted(p for p in launcher_dir.rglob('*.py') if '__pycache__' not in p.parts),
               launcher_dir / 'dw8xl_launcher.pyw']
    for path in targets:
        if not path.is_file() or path.name == 'i18n.py':
            continue
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'tr'
                    and node.args and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                key = node.args[0].value
                if key not in i18n.EN:
                    missing.setdefault(key, path.name)
    if missing:
        print(f'[fail] i18n: {len(missing)} missing EN key(s):', file=sys.stderr)
        for key, fname in sorted(missing.items()):
            print(f'  [{fname}] {key!r}', file=sys.stderr)
        return False
    print(f'[ok] launcher i18n ({len(targets) - 1} files, 0 missing EN keys)')
    return True


def check_bundled_mods():
    mods_root = ROOT / 'mods'
    if not mods_root.is_dir():
        print('[ok] bundled mods (none)')
        return True
    scripts_dir = str(ROOT / 'scripts')
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import script_paths
    script_paths.add_script_paths(ROOT / 'scripts')
    import mod_tool
    ok = True
    checked = 0
    for entry in sorted(mods_root.iterdir()):
        if not entry.is_dir():
            continue
        checked += 1
        report = mod_tool._validate_folder(entry)
        if not report['ok'] or report['warnings']:
            ok = False if not report['ok'] else ok
            print(f'[warn/fail] mods/{entry.name}: {report}', file=sys.stderr)
    if ok:
        print(f'[ok] bundled mods ({checked} valid)')
    return ok


def run_pytest():
    proc = subprocess.run([sys.executable, '-m', 'pytest', '-q'], cwd=ROOT)
    return proc.returncode == 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--skip-pytest', action='store_true', help='Run only static checks and mod validation')
    args = parser.parse_args(argv)
    ok = True
    ok = check_syntax() and ok
    ok = check_i18n() and ok
    ok = check_bundled_mods() and ok
    if not args.skip_pytest:
        ok = run_pytest() and ok
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
