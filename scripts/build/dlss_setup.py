"""DLSS on the player's PC: the launcher's Build page downloads and builds what DLSS needs.

NVIDIA's DLSS SDK license does not let this open-source project ship NVIDIA's files, so nothing
of NVIDIA's is in a release. Instead, on the player's request (after accepting NVIDIA's and
Microsoft's licenses):

1. NVIDIA's files come from NVIDIA's own GitHub repository (SDK_REPO at SDK_TAG): the headers,
   the static library and nvngx_dlss.dll; the Vulkan headers from Khronos (VULKAN_REPO). Each
   file is checked against its SHA-256 below, so a download mirror cannot change it.
2. A portable MSVC (scripts/portable_msvc.py) from Microsoft's servers, NVIDIA's library being
   MSVC only.
3. gpu/dlss_bridge (the bundled source) is compiled into sanctuary_dlss.dll.

Everything stays in <data>/dlss, the two DLLs at its top; install() copies the DLLs next to
dw8xl-runtime.exe, also after every runtime build (which replaces Runtime/bin).

    python scripts/dlss_setup.py --data <UserData> --source <source tree or zip> [--mirror ghfast]
                                 --accept-licenses

SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

_SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if (_SCRIPTS_ROOT / 'script_paths.py').is_file() and str(_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_ROOT))
import script_paths  # noqa: E402
script_paths.add_script_paths()
import portable_msvc  # noqa: E402

try:
    from i18n import tr          # launcher/i18n.py: the launcher's UI language
except ImportError:              # run without the launcher
    def tr(text):
        return text

NVIDIA_LICENSE_URL = 'https://github.com/NVIDIA/DLSS/blob/main/LICENSE.txt'
MSVC_LICENSE_URL = portable_msvc.LICENSE_URL

SDK_REPO, SDK_TAG = 'NVIDIA/DLSS', 'v310.9.16'
# The files the bridge needs, by path in the repository (SHA-256, checked against the
# repository's git blobs when pinned).
SDK_FILES = {
    'LICENSE.txt': 'd4216e39ebef5f9b50a6712ebb37beeb5379862a67733a9999c651f21592aaf0',
    'include/nvsdk_ngx.h': 'dc38e7467cf415379c9d12ae1b6e4a494c453ed92720fb53e92aecb523e7b848',
    'include/nvsdk_ngx_defs.h': 'ea23f33497cd274860d1c25a97644fce807dcb0037c594547203343103fad03e',
    'include/nvsdk_ngx_defs_dlssd.h': '2e97fe1595b1334f71b51724f2cb67496e8c296a7a2eec5606da53055882e716',
    'include/nvsdk_ngx_defs_dlssg.h': 'c29765ab9e0125f9d724ae9811cc2abe03738d17486ec8eee80d78a1504549e1',
    'include/nvsdk_ngx_defs_vk.h': '0a24d0861ace7d6b9362a67b7f08bea1b33ea123c5ce730b19133de8a891d031',
    'include/nvsdk_ngx_helpers.h': '5bcbadfe7478b802cf6d3aca4dc5ddd7d0889b99726e69c63f9e9bd555f44471',
    'include/nvsdk_ngx_helpers_cuda.h': 'f2851a76107bdf4fbcb7b261f3c35573c312d8ecb4bc18fb02d9e2cec7705042',
    'include/nvsdk_ngx_helpers_d3d.h': 'ec75224f36ed6580baaf250fa83620405ad81a1d98c2c436654a0c9cf6a6b8ba',
    'include/nvsdk_ngx_helpers_dlssd.h': 'a25fdda925b479dfe869593aeba311ef08793da54e0391f2fe2fe756cbef5532',
    'include/nvsdk_ngx_helpers_dlssd_cuda.h': '7e35cde214d905346a487b9a28c05d35e1c55b480e237fe3de69580a7e332730',
    'include/nvsdk_ngx_helpers_dlssd_d3d.h': '6df9d02c6f47feee3afc8d12340a9f554a7ddce4ddacb1b6a13a42b26c2c6293',
    'include/nvsdk_ngx_helpers_dlssd_vk.h': '11df8fbda532a97fe867c8ef2b40058b49b7898183710f3468e55b1eedb8f40b',
    'include/nvsdk_ngx_helpers_dlssg.h': '6881d21419c40c78ec948b326902ece09fc112b0223144d51c4905f3fced7a1f',
    'include/nvsdk_ngx_helpers_dlssg_d3d.h': '6335ebcb95de39a361e87fe0257d6ce0723e5d8deaa15db3b35afacf2b3f4220',
    'include/nvsdk_ngx_helpers_dlssg_vk.h': 'b371d90b9f4372b9a415e68a0afbdc2f31b7b552e219a9637d848749bc965316',
    'include/nvsdk_ngx_helpers_vk.h': 'c192bff72138f12f770db48e12c1d8f712dfc81ea0e8e055ebb27d8dd1b31623',
    'include/nvsdk_ngx_loader.h': 'abdf5f66a692620538357d29fdf78e3e2a677ee8140b7a638962ecb766585e75',
    'include/nvsdk_ngx_params.h': '943bc8cc5cdae03b6303016fbad3183636f2335ae27a2d18776798c3b4efabbc',
    'include/nvsdk_ngx_params_dlssd.h': 'd41e3ba8f1d72583b55273092c99bf426dc4a0d46de827229e25d5b1325a370e',
    'include/nvsdk_ngx_params_dlssg.h': 'c24fa5aa68ffa2808c828b75cfa32843f1606f80a145f84055ac450d7e6c74ad',
    'include/nvsdk_ngx_standalone_common.h': '38413c3338b0aea0202c07da95d426bfee7080a42913823fa2d9dd585b087b53',
    'include/nvsdk_ngx_standalone_cuda.h': 'b23436ed5040051ac8e81554c9af080f2463c941435bbc3b82222e5431a09499',
    'include/nvsdk_ngx_vk.h': '2d364ce7132881eb669e9498fd570d74cba563b1fbebc82c235f8e1ad2dd8b6d',
    'lib/Windows_x86_64/rel/nvngx_dlss.dll': 'd00b5b0ab29c3ca101b70c3a5ecb3a01b7ef33766a3383a28a18623083e6123e',
    'lib/Windows_x86_64/x64/nvsdk_ngx_s.lib': '7b9a5239c1145af5f645ab472aa066f9ea79db36ac819562312aae69d65f3765',
}
VULKAN_REPO, VULKAN_TAG = 'KhronosGroup/Vulkan-Headers', 'vulkan-sdk-1.4.363.0'
VULKAN_FILES = {  # under include/: vulkan.h and what it includes without platform defines
    'vk_video/vulkan_video_codec_av1std.h': 'c75c1d324b97d247aef0008024bc7f3adb98c741ab7f66c882ec38fdacc7ee33',
    'vk_video/vulkan_video_codec_av1std_decode.h': '7e3a1ce177c12546d410f3179ce1b81f2da7a8eba4f525b29cd563ab4099c0e5',
    'vk_video/vulkan_video_codec_av1std_encode.h': '8d166b4543260a38347860443b1a59c7a5e86cdb0d0facaf4c704f667de030e3',
    'vk_video/vulkan_video_codec_h264std.h': 'fded484cef9f90fbbd089e0647268f36e5f4292179fbc5428a2c9e8d7709bbe9',
    'vk_video/vulkan_video_codec_h264std_decode.h': '37b970c3d80536ad1ac074cfe19b58ee03c3075378e02179e1dc5e4351266821',
    'vk_video/vulkan_video_codec_h264std_encode.h': '227e092b53c4e7ca1a948ed021704511c1ed16040cd6188ff6703e5ae66db64d',
    'vk_video/vulkan_video_codec_h265std.h': '0b81f8986ada015ef2e127449eff9d9634899bb59a0a9277a4054e9ec4416c12',
    'vk_video/vulkan_video_codec_h265std_decode.h': '879a0dd370a1b1ad184638906c52bdfe7d80d639fbc5a5baa8b02d7c5b60b147',
    'vk_video/vulkan_video_codec_h265std_encode.h': 'abb3e72af22e4e0a3dbe5dff7be1b275949388809fb3987830341e8f495ea1c7',
    'vk_video/vulkan_video_codec_vp9std.h': '0a47125865376a3fe7014b69ff6db9d04e30ebf8c4d15664f1d894649ad5c09d',
    'vk_video/vulkan_video_codec_vp9std_decode.h': '1ceb1a8d0e3370e508cf688a6e57dc314cd82186b60f3cef420ea4b1b483865d',
    'vk_video/vulkan_video_codecs_common.h': 'd2e7caa396c521d03d491a269572b1d31b925b5127d22fda14199951ebae89f8',
    'vulkan/vk_platform.h': 'a2cd9085c66776845d2524c3b0e73ccf4827ba046aa6f676c4b8ddbed47d6552',
    'vulkan/vulkan.h': '096f50152d0b298d8df84a561a37d8190c8a60af34dff0e2cc8328b24491a640',
    'vulkan/vulkan_core.h': '2f64fd6c7c3f342b0e44f039f1c359b7f0e6cfcb71a7dca1cc5156282faa3b51',
}

# Where raw GitHub files are fetched from: GitHub itself, or a proxy for where it is slow or
# blocked. Any of them is safe (SHA-256 above); the chosen one is tried first, then the others.
MIRRORS = {
    'github': 'https://raw.githubusercontent.com/',
    'ghfast': 'https://ghfast.top/https://raw.githubusercontent.com/',
    'ghproxy': 'https://gh-proxy.com/https://raw.githubusercontent.com/',
}
MIRROR_NAMES = [('github', tr('GitHub 官方')), ('ghfast', tr('ghfast.top 加速')),
                ('ghproxy', tr('gh-proxy.com 加速'))]

DLLS = ('sanctuary_dlss.dll', 'nvngx_dlss.dll')
BRIDGE_FILES = ('sanctuary_dlss_bridge.cpp', 'sanctuary_dlss_bridge.h')


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def fetch(repo, tag, path, expected, target, mirror, log):
    """One pinned file into `target` (kept when it is already there and intact)."""
    target = Path(target)
    if target.is_file() and sha256(target) == expected:
        return
    order = [mirror] + [m for m in MIRRORS if m != mirror] if mirror in MIRRORS else list(MIRRORS)
    errors = []
    for name in order:
        url = f'{MIRRORS[name]}{repo}/{tag}/{path}'
        partial = target.with_name(target.name + '.part')
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with urllib.request.urlopen(url, timeout=60) as response, open(partial, 'wb') as out:
                total = int(response.headers.get('Content-Length') or 0)
                done, shown = 0, 0
                for block in iter(lambda: response.read(1 << 16), b''):
                    out.write(block)
                    done += len(block)
                    if total > 8 << 20 and done - shown >= 4 << 20:
                        shown = done
                        log(f'  {path}: {done >> 20} / {total >> 20} MB')
            if sha256(partial) != expected:
                raise OSError('checksum mismatch')
            partial.replace(target)
            log(f'  {path} ({name})')
            return
        except OSError as error:
            errors.append(f'{name}: {error}')
            partial.unlink(missing_ok=True)
            log(f'  {path}: {name} failed ({error}), trying the next source')
    raise OSError(tr('下载失败：{path}（{errors}）').format(path=path, errors='; '.join(errors)))


class Setup:
    def __init__(self, data_dir, mirror='ghfast'):
        self.root = Path(data_dir) / 'dlss'
        self.mirror = mirror
        self.sdk = self.root / 'sdk'
        self.vulkan = self.root / 'vk-include'
        self.msvc = self.root / 'msvc'
        self.bridge = self.root / 'bridge'
        self.build_dir = self.root / 'build'

    def ready(self):
        """Both DLLs are built (install() can copy them)."""
        return all((self.root / name).is_file() for name in DLLS)

    def run(self, source, log, progress=lambda text: None):
        """Downloads, builds and keeps the DLLs in self.root. `source`: the source tree or the
        release's source zip (for gpu/dlss_bridge)."""
        progress(tr('下载 NVIDIA DLSS SDK …'))
        log(f'DLSS SDK {SDK_REPO} {SDK_TAG}')
        for path, expected in SDK_FILES.items():
            fetch(SDK_REPO, SDK_TAG, path, expected, self.sdk / path, self.mirror, log)
        log(f'Vulkan headers {VULKAN_REPO} {VULKAN_TAG}')
        for path, expected in VULKAN_FILES.items():
            fetch(VULKAN_REPO, VULKAN_TAG, f'include/{path}', expected, self.vulkan / path, self.mirror, log)
        if not portable_msvc.ready(self.msvc):
            progress(tr('下载便携版 MSVC …'))
            portable_msvc.install(self.msvc, log)
        progress(tr('编译 DLSS 桥接库 …'))
        self.copy_bridge(source)
        built = self.compile(log)
        shutil.copy2(built, self.root / 'sanctuary_dlss.dll')
        shutil.copy2(self.sdk / 'lib' / 'Windows_x86_64' / 'rel' / 'nvngx_dlss.dll', self.root / 'nvngx_dlss.dll')
        shutil.copy2(self.sdk / 'LICENSE.txt', self.root / 'NVIDIA-DLSS-LICENSE.txt')
        log(f'DLSS ready: {self.root}')

    def copy_bridge(self, source):
        source = Path(source)
        self.bridge.mkdir(parents=True, exist_ok=True)
        if source.is_file():
            with zipfile.ZipFile(source) as z:
                for name in z.namelist():
                    if '/gpu/dlss_bridge/' in '/' + name and name.rsplit('/', 1)[-1] in BRIDGE_FILES:
                        (self.bridge / name.rsplit('/', 1)[-1]).write_bytes(z.read(name))
        else:
            for name in BRIDGE_FILES:
                shutil.copy2(source / 'gpu' / 'dlss_bridge' / name, self.bridge / name)
        missing = [name for name in BRIDGE_FILES if not (self.bridge / name).is_file()]
        if missing:
            raise FileNotFoundError(tr('源代码里没有 {files}').format(files=', '.join(missing)))

    def compile(self, log):
        return compile_bridge(self.msvc, self.sdk, self.vulkan, self.bridge, self.build_dir, log)

    def install(self, bin_dir, licenses_dir=None):
        """Copies the DLLs next to dw8xl-runtime.exe (and NVIDIA's license); False if not built."""
        if not self.ready():
            return False
        for name in DLLS:
            shutil.copy2(self.root / name, Path(bin_dir) / name)
        if licenses_dir and (self.root / 'NVIDIA-DLSS-LICENSE.txt').is_file():
            target = Path(licenses_dir) / 'nvidia-dlss'
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.root / 'NVIDIA-DLSS-LICENSE.txt', target / 'LICENSE.txt')
        return True

    def remove_downloads(self):
        """Frees the space of the SDK, MSVC and build files; the built DLLs stay."""
        for folder in (self.sdk, self.vulkan, self.msvc, self.bridge, self.build_dir):
            shutil.rmtree(folder, ignore_errors=True)


def compile_bridge(msvc, sdk, vulkan, bridge, out, log=print):
    """cl.exe: gpu/dlss_bridge into <out>/sanctuary_dlss.dll, statically linked (/MT)."""
    msvc, sdk, vulkan, bridge, out = (Path(p).resolve() for p in (msvc, sdk, vulkan, bridge, out))
    paths = portable_msvc.environment(msvc)
    env = {'PATH': ';'.join(paths['PATH']), 'INCLUDE': ';'.join(paths['INCLUDE']),
           'LIB': ';'.join(paths['LIB']), 'TEMP': str(out), 'TMP': str(out),
           'SystemRoot': os.environ.get('SystemRoot', r'C:\Windows')}
    out.mkdir(parents=True, exist_ok=True)
    source = bridge / 'sanctuary_dlss_bridge.cpp'
    lib = sdk / 'lib' / 'Windows_x86_64' / 'x64' / 'nvsdk_ngx_s.lib'
    command = [str(Path(paths['PATH'][0]) / 'cl.exe'), '/nologo', '/LD', '/MT', '/O2', '/std:c++20', '/EHsc',
               '/utf-8', '/DNOMINMAX', '/DWIN32_LEAN_AND_MEAN', f'/I{sdk / "include"}', f'/I{vulkan}',
               f'/I{source.parent}', str(source), f'/Fo{out}\\', f'/Fe{out / "sanctuary_dlss.dll"}',
               '/link', str(lib), 'advapi32.lib', 'user32.lib', 'shell32.lib', 'ole32.lib', 'version.lib']
    process = subprocess.run(command, env=env, cwd=out, capture_output=True, text=True, errors='replace',
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    for line in (process.stdout + process.stderr).splitlines():
        if line.strip():
            log(line)
    if process.returncode:
        raise RuntimeError(tr('DLSS 桥接库编译失败（cl.exe 返回 {code}）').format(code=process.returncode))
    return out / 'sanctuary_dlss.dll'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', type=Path, required=True, help='the data folder (UserData)')
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[2],
                        help='the source tree or the release source zip')
    parser.add_argument('--mirror', choices=sorted(MIRRORS), default='ghfast')
    parser.add_argument('--install', type=Path, help='copy the DLLs into this folder (Runtime/bin)')
    parser.add_argument('--accept-licenses', action='store_true')
    args = parser.parse_args()
    if not args.accept_licenses:
        raise SystemExit(f'Pass --accept-licenses to accept the NVIDIA DLSS SDK license ({NVIDIA_LICENSE_URL}) '
                         f'and the Visual Studio Build Tools license ({MSVC_LICENSE_URL}).')
    setup = Setup(args.data, args.mirror)
    setup.run(args.source, print, print)
    if args.install:
        setup.install(args.install)


if __name__ == '__main__':
    main()
