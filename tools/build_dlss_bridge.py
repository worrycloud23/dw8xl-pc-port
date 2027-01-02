"""Builds gpu/dlss_bridge into sanctuary_dlss.dll with a portable MSVC (scripts/portable_msvc.py)
and the NVIDIA DLSS SDK (github.com/NVIDIA/DLSS: include/ and lib/Windows_x86_64/x64/nvsdk_ngx_s.lib).

    python tools/build_dlss_bridge.py [--msvc toolchain/msvc] [--sdk toolchain/dlss-sdk]
                                      [--vulkan toolchain/vk-include] [--out out/dlss]

The port loads sanctuary_dlss.dll and NVIDIA's nvngx_dlss.dll at run time from next to
dw8xl-runtime.exe (gpu/shadps4/video_core/renderer_vulkan/vk_dlss.h); without them nothing changes.
Players get both from the launcher instead (scripts/dlss_setup.py: the same compile step).

SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(ROOT / 'scripts')
import dlss_setup  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--msvc', type=Path, default=ROOT / 'toolchain' / 'msvc')
    parser.add_argument('--sdk', type=Path, default=ROOT / 'toolchain' / 'dlss-sdk')
    parser.add_argument('--vulkan', type=Path, default=ROOT / 'toolchain' / 'vk-include',
                        help='a folder with only vulkan/ and vk_video/ (Vulkan-Headers)')
    parser.add_argument('--out', type=Path, default=ROOT / 'out' / 'dlss')
    args = parser.parse_args()
    built = dlss_setup.compile_bridge(args.msvc, args.sdk, args.vulkan, ROOT / 'gpu' / 'dlss_bridge', args.out)
    print(built)


if __name__ == '__main__':
    main()
