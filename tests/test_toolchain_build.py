"""Tests for incremental source sync, Ninja progress parsing, source hashing, and runtime_install caching."""
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(ROOT / 'scripts')

import runtime_install  # noqa: E402
import toolchain  # noqa: E402


def _make_zip(path, files, prefix='dw8xl-source/'):
    with zipfile.ZipFile(path, 'w') as zf:
        for rel, content in files.items():
            zf.writestr(prefix + rel, content)


def test_unpack_source_preserves_mtimes_and_out(tmp_path):
    archive = tmp_path / 'src.zip'
    target = tmp_path / 'build' / 'src'
    logs = []

    _make_zip(archive, {
        'src/a.c': b'int a = 1;\n',
        'src/b.c': b'int b = 2;\n',
        'old/remove_me.c': b'old\n',
    })
    assert toolchain.unpack_source(archive, target, logs.append) == (3, 0, 0, 0)

    # Simulate an incremental build directory that must never be touched.
    out_marker = target / 'out' / 'gpu' / 'build.ninja'
    out_marker.parent.mkdir(parents=True)
    out_marker.write_text('ninja\n', encoding='utf-8')

    a_file = target / 'src' / 'a.c'
    b_file = target / 'src' / 'b.c'
    old_time = 1_700_000_000
    os.utime(a_file, (old_time, old_time))
    os.utime(b_file, (old_time, old_time))
    a_mtime = a_file.stat().st_mtime_ns
    b_mtime = b_file.stat().st_mtime_ns

    # Exact same archive: 0 changed, mtimes preserved.
    assert toolchain.unpack_source(archive, target, logs.append) == (0, 0, 0, 3)
    assert a_file.stat().st_mtime_ns == a_mtime
    assert b_file.stat().st_mtime_ns == b_mtime
    assert out_marker.is_file()

    # One modified, one added, one removed, one unchanged.
    _make_zip(archive, {
        'src/a.c': b'int a = 1;\n',
        'src/b.c': b'int b = 99;\n',
        'src/c.c': b'int c = 3;\n',
    })
    assert toolchain.unpack_source(archive, target, logs.append) == (1, 1, 1, 1)
    assert a_file.stat().st_mtime_ns == a_mtime
    assert b_file.read_bytes() == b'int b = 99;\n'
    assert (target / 'src' / 'c.c').read_bytes() == b'int c = 3;\n'
    assert not (target / 'old' / 'remove_me.c').exists()
    assert not (target / 'old').exists()
    assert out_marker.read_text(encoding='utf-8') == 'ninja\n'


def test_source_hash_and_cache_helpers(tmp_path):
    archive = tmp_path / 'dw8xl-source.zip'
    runtime_dir = tmp_path / 'Runtime'
    source_dir = tmp_path / 'build' / 'src'

    assert toolchain.source_zip_hash(archive) == ''
    assert toolchain.runtime_source_hash(runtime_dir) == ''
    assert not toolchain.has_incremental_cache(source_dir)

    _make_zip(archive, {'CMakeLists.txt': b'cmake\n'})
    digest = toolchain.source_zip_hash(archive)
    assert len(digest) == 64
    with patch('builtins.open', side_effect=AssertionError('cache miss on unchanged zip')):
        assert toolchain.source_zip_hash(archive) == digest

    toolchain.write_runtime_source_hash(runtime_dir, digest)
    assert toolchain.runtime_source_hash(runtime_dir) == digest

    ninja_file = source_dir / 'out' / 'gpu' / 'build.ninja'
    ninja_file.parent.mkdir(parents=True)
    ninja_file.write_text('# ninja\n', encoding='utf-8')
    assert toolchain.has_incremental_cache(source_dir)


def test_parse_ninja_progress():
    assert toolchain.parse_ninja_progress('[12/300] Building CXX object foo.obj') == (12, 300)
    assert toolchain.parse_ninja_progress('[300/300] Linking CXX executable dw8xl-runtime.exe') == (300, 300)
    assert toolchain.parse_ninja_progress('ninja: no work to do.') is None
    assert toolchain.parse_ninja_progress('[0/0] invalid') is None
    assert toolchain.parse_ninja_progress('GPU library and loader: Release') is None


def test_runtime_install_batches_objdump_and_caches_licenses(tmp_path):
    clang_bin = tmp_path / 'msys64' / 'clang64' / 'bin'
    licenses_src = tmp_path / 'msys64' / 'clang64' / 'share' / 'licenses' / 'fmt'
    clang_bin.mkdir(parents=True)
    licenses_src.mkdir(parents=True)
    (licenses_src / 'LICENSE').write_text('MIT\n', encoding='utf-8')

    built_exe = tmp_path / 'dw8xl-runtime.exe'
    built_exe.write_bytes(b'EXE-V1')
    dll_a = clang_bin / 'liba.dll'
    dll_b = clang_bin / 'libb.dll'
    dll_a.write_bytes(b'DLL-A')
    dll_b.write_bytes(b'DLL-B')

    runtime_dir = tmp_path / 'Runtime'
    dlss_dir = runtime_dir / 'bin'
    dlss_dir.mkdir(parents=True)
    (dlss_dir / 'nvngx_dlss.dll').write_bytes(b'NVNGX')
    (dlss_dir / 'sanctuary_dlss.dll').write_bytes(b'BRIDGE')
    (dlss_dir / 'stale.dll').write_bytes(b'OLD')
    dlss_lic = runtime_dir / 'licenses' / 'nvidia-dlss'
    dlss_lic.mkdir(parents=True)
    (dlss_lic / 'LICENSE.txt').write_text('NVIDIA\n', encoding='utf-8')

    calls = []

    def fake_run(args):
        argv = [str(a) for a in args]
        calls.append(argv)
        name = Path(argv[0]).name.lower()
        if name == 'llvm-objdump.exe':
            targets = [Path(p).name.lower() for p in argv[2:]]
            out = []
            if 'dw8xl-runtime.exe' in targets:
                out.extend(['\tDLL Name: liba.dll', '\tDLL Name: libb.dll', '\tDLL Name: vulkan-1.dll'])
            return subprocess.CompletedProcess(argv, 0, '\n'.join(out) + '\n', '')
        if name == 'pacman.exe' and '-Qqo' in argv:
            return subprocess.CompletedProcess(argv, 0, 'mingw-w64-clang-x86_64-fmt\n', '')
        if name == 'pacman.exe' and '-Qi' in argv:
            return subprocess.CompletedProcess(
                argv, 0,
                'Name            : mingw-w64-clang-x86_64-fmt\n'
                'Version         : 11.0.0-1\n'
                'Licenses        : MIT\n\n', '')
        raise AssertionError(f'Unexpected command: {argv}')

    with patch.object(runtime_install, '_run', side_effect=fake_run):
        count, packages, missing = runtime_install.install_runtime(built_exe, runtime_dir, clang_bin)

    assert (count, packages, missing) == (2, 1, [])
    assert (runtime_dir / 'bin' / 'nvngx_dlss.dll').read_bytes() == b'NVNGX'
    assert (runtime_dir / 'bin' / 'sanctuary_dlss.dll').read_bytes() == b'BRIDGE'
    assert not (runtime_dir / 'bin' / 'stale.dll').exists()
    assert (dlss_lic / 'LICENSE.txt').read_text(encoding='utf-8') == 'NVIDIA\n'

    # Second wave batched liba.dll and libb.dll into a single llvm-objdump invocation.
    objdump_calls = [c for c in calls if Path(c[0]).name.lower() == 'llvm-objdump.exe']
    assert len(objdump_calls) == 2
    assert len(objdump_calls[1]) == 4  # [objdump, '-p', liba, libb]

    # Second install with unchanged DLLs skips pacman completely.
    calls.clear()
    built_exe.write_bytes(b'EXE-V2')
    with patch.object(runtime_install, '_run', side_effect=fake_run):
        count2, packages2, missing2 = runtime_install.install_runtime(built_exe, runtime_dir, clang_bin)

    assert (count2, packages2, missing2) == (2, 1, [])
    assert (runtime_dir / 'bin' / 'dw8xl-runtime.exe').read_bytes() == b'EXE-V2'
    assert not any(Path(c[0]).name.lower() == 'pacman.exe' for c in calls)
    assert (dlss_lic / 'LICENSE.txt').read_text(encoding='utf-8') == 'NVIDIA\n'
