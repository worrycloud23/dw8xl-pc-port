#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
mkdir -p out
# Windows: MSYS2 CLANG64 (packages in packaging/windows/README.md). The GPU library is static
# there and CMake links dw8xl-runtime.exe as well; no PGO (GCC-only flags), LTO off by default.
case $(uname -s) in
MINGW*|MSYS*)
    # shellcheck source=msys2-env.sh
    source ./msys2-env.sh
    for tool in clang cmake ninja pkg-config; do
        command -v "$tool" >/dev/null || { echo "Need $tool from MSYS2 CLANG64 (packaging/windows/README.md)." >&2; exit 1; }
    done
    # The third-party libraries are vendored in this repository (FSR-Vulkan with
    # gpu/patches/fsr-vulkan already applied); the patches are applied only to a git checkout.
    if [[ -e gpu/third_party/fsr-vulkan/.git ]]; then
        for patch in gpu/patches/fsr-vulkan/*.patch; do
            if ! git -C gpu/third_party/fsr-vulkan apply --reverse --check "$PWD/$patch" 2>/dev/null; then
                git -C gpu/third_party/fsr-vulkan apply "$PWD/$patch"
            fi
        done
    fi
    debug_info=${SANCTUARY_DEBUG_INFO:-OFF}
    lto=${SANCTUARY_LTO:-OFF}
    pch=${SANCTUARY_PCH:-ON}
    case "${debug_info,,}" in
        on|1|true)
            cmake_build_args=(-DCMAKE_BUILD_TYPE=RelWithDebInfo)
            build_type=RelWithDebInfo
            ;;
        *)
            cmake_build_args=(-DCMAKE_BUILD_TYPE=Release "-DCMAKE_C_FLAGS_RELEASE=-O2 -DNDEBUG" "-DCMAKE_CXX_FLAGS_RELEASE=-O2 -DNDEBUG")
            build_type=Release
            ;;
    esac
    clang_ver=$(clang --version 2>/dev/null | head -n1 || true)
    cfg_sig="type=${build_type};debug=${debug_info};lto=${lto};pch=${pch};cc=${clang_ver}"
    cfg_file=out/gpu/.sanctuary-cmake-config
    if [[ ${SANCTUARY_RECONFIGURE:-0} == 1 || ! -f out/gpu/build.ninja || ! -f "$cfg_file" || "$(cat "$cfg_file" 2>/dev/null || true)" != "$cfg_sig" ]]; then
        cmake -S gpu -B out/gpu -G Ninja "${cmake_build_args[@]}" -DSANCTUARY_PGO=off \
            -DSANCTUARY_LTO="$lto" -DSANCTUARY_PCH="$pch" -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ >/dev/null
        printf '%s\n' "$cfg_sig" > "$cfg_file"
        echo "GPU library and loader: ${build_type}, LTO ${lto}, PCH ${pch} (configured)"
    else
        echo "GPU library and loader: ${build_type}, LTO ${lto}, PCH ${pch} (incremental)"
    fi
    ninja_args=()
    if [[ -n ${SANCTUARY_JOBS:-} && ${SANCTUARY_JOBS} =~ ^[0-9]+$ && ${SANCTUARY_JOBS} -gt 0 ]]; then
        ninja_args+=(-j "$SANCTUARY_JOBS")
    fi
    if [[ ${SANCTUARY_BUILD_PROGRESS:-0} == 1 ]]; then
        if ! NINJA_STATUS="[%f/%t] " ninja -C out/gpu "${ninja_args[@]}" dw8xl-runtime dw8xl-gpu-caps 2>&1 | tee out/gpu-build.log; then
            echo 'Build failed (full log: out/gpu-build.log)' >&2; exit 1
        fi
    else
        if ! ninja -C out/gpu "${ninja_args[@]}" dw8xl-runtime dw8xl-gpu-caps > out/gpu-build.log 2>&1; then
            grep -v '^\[' out/gpu-build.log | tail -40 >&2
            echo 'Build failed (full log: out/gpu-build.log)' >&2; exit 1
        fi
    fi
    for bin in dw8xl-runtime.exe dw8xl-gpu-caps.exe; do
        if [[ ! -f "out/$bin" ]] || ! cmp -s "out/gpu/$bin" "out/$bin"; then
            cp -f "out/gpu/$bin" "out/$bin"
        fi
    done
    echo "Built $PWD/out/dw8xl-runtime.exe"
    exit 0
    ;;
esac
if [[ -z ${CC:-} ]]; then
    CC=$(command -v cc || command -v gcc || true)
    if [[ -z $CC ]]; then
        for candidate in /nix/store/*-gcc-wrapper-*/bin/gcc; do
            if [[ -x $candidate ]]; then CC=$candidate; break; fi
        done
    fi
fi
if [[ -z ${CC:-} ]]; then echo 'Install GCC/Clang or set CC.' >&2; exit 1; fi
# Dependencies come from pkg-config (Vulkan loader/headers, SDL3). On NixOS the
# environment is provided by shell.nix; re-enter it automatically if needed.
if ! { command -v pkg-config >/dev/null && pkg-config --exists vulkan sdl3 zlib && command -v cmake >/dev/null && command -v ninja >/dev/null; }; then
    if [[ -z ${SANCTUARY_IN_NIX_SHELL:-} ]] && command -v nix-shell >/dev/null; then
        exec env SANCTUARY_IN_NIX_SHELL=1 nix-shell shell.nix --run "bash build.sh $*"
    fi
    echo 'Need pkg-config with vulkan, sdl3 and zlib, cmake and ninja (see docs/LINUX.md or shell.nix).' >&2
    echo '  SteamOS/Arch: pacman -S cmake ninja pkgconf vulkan-icd-loader vulkan-headers sdl3 fmt boost robin-map xxhash ffmpeg zydis glslang zlib' >&2
    echo '  Ubuntu/Debian: apt install gcc g++ cmake ninja-build pkg-config glslang-tools libvulkan-dev libfmt-dev libboost-dev robin-map-dev libxxhash-dev libzydis-dev libavformat-dev libavcodec-dev libavutil-dev libswscale-dev libswresample-dev zlib1g-dev (+ SDL3)' >&2
    echo '  Fedora: dnf install gcc gcc-c++ cmake ninja-build pkgconf-pkg-config glslang vulkan-headers vulkan-loader-devel fmt-devel boost-devel tsl-robin-map-devel xxhash-devel zydis-devel ffmpeg-free-devel zlib-devel SDL3-devel' >&2
    exit 1
fi
read -r -a includes <<< "$(pkg-config --cflags vulkan sdl3 libavcodec libavutil libswscale zlib)"
read -r -a libraries <<< "$(pkg-config --libs vulkan sdl3 libavcodec libavutil libswscale zlib)"
# GPU library (shadPS4 video core + drivers), built by CMake into out/gpu/libsanctuarygpu.so.
# SANCTUARY_PGO: generate (instrumented build that writes pgo/ while the game runs), use, off.
# Default: use the profile in pgo/ when there is one. SANCTUARY_LTO=OFF disables link-time optimization.
pgo=${SANCTUARY_PGO:-}
if [[ -z $pgo ]]; then
    if [[ -n $(find pgo -name '*.gcda' -print -quit 2>/dev/null) ]]; then pgo=use; else pgo=off; fi
fi
mkdir -p pgo
# Submodules (git clone --recursive, or: git submodule update --init) and this port's changes
# to FSR-Vulkan (gpu/patches/fsr-vulkan), applied to its working tree once.
if [[ -e gpu/third_party/fsr-vulkan/.git ]]; then
    for patch in gpu/patches/fsr-vulkan/*.patch; do
        if ! git -C gpu/third_party/fsr-vulkan apply --reverse --check "$PWD/$patch" 2>/dev/null; then
            git -C gpu/third_party/fsr-vulkan apply "$PWD/$patch"
        fi
    done
fi
debug_info=${SANCTUARY_DEBUG_INFO:-OFF}
lto=${SANCTUARY_LTO:-OFF}
pch=${SANCTUARY_PCH:-ON}
case "${debug_info,,}" in
    on|1|true)
        cmake_build_args=(-DCMAKE_BUILD_TYPE=RelWithDebInfo)
        build_type=RelWithDebInfo
        ;;
    *)
        cmake_build_args=(-DCMAKE_BUILD_TYPE=Release "-DCMAKE_C_FLAGS_RELEASE=-O2 -DNDEBUG" "-DCMAKE_CXX_FLAGS_RELEASE=-O2 -DNDEBUG")
        build_type=Release
        ;;
esac
CXX=${CXX:-$(command -v c++ || command -v g++ || true)}
if [[ -z $CXX ]]; then echo 'Install G++/Clang++ or set CXX.' >&2; exit 1; fi
cc_ver=$("$CC" --version 2>/dev/null | head -n1 || true)
cfg_sig="type=${build_type};debug=${debug_info};pgo=${pgo};lto=${lto};pch=${pch};cc=${cc_ver}"
cfg_file=out/gpu/.sanctuary-cmake-config
if [[ ${SANCTUARY_RECONFIGURE:-0} == 1 || ! -f out/gpu/build.ninja || ! -f "$cfg_file" || "$(cat "$cfg_file" 2>/dev/null || true)" != "$cfg_sig" ]]; then
    cmake -S gpu -B out/gpu -G Ninja "${cmake_build_args[@]}" -DSANCTUARY_PGO="$pgo" \
        -DSANCTUARY_LTO="$lto" -DSANCTUARY_PCH="$pch" -DSANCTUARY_PGO_DIR="$PWD/pgo" >/dev/null
    printf '%s\n' "$cfg_sig" > "$cfg_file"
    echo "GPU library: ${build_type}, PGO ${pgo}, LTO ${lto}, PCH ${pch} (configured)"
else
    echo "GPU library: ${build_type}, PGO ${pgo}, LTO ${lto}, PCH ${pch} (incremental)"
fi
ninja_args=()
if [[ -n ${SANCTUARY_JOBS:-} && ${SANCTUARY_JOBS} =~ ^[0-9]+$ && ${SANCTUARY_JOBS} -gt 0 ]]; then
    ninja_args+=(-j "$SANCTUARY_JOBS")
fi
# A failed GPU build must stop here: an older libsanctuarygpu.so would otherwise be used silently.
if [[ ${SANCTUARY_BUILD_PROGRESS:-0} == 1 ]]; then
    if ! NINJA_STATUS="[%f/%t] " ninja -C out/gpu "${ninja_args[@]}" sanctuarygpu 2>&1 | tee out/gpu-build.log; then
        echo 'GPU library build failed (full log: out/gpu-build.log)' >&2; exit 1
    fi
else
    if ! ninja -C out/gpu "${ninja_args[@]}" sanctuarygpu > out/gpu-build.log 2>&1; then
        grep -v '^\[' out/gpu-build.log | tail -40 >&2
        echo 'GPU library build failed (full log: out/gpu-build.log)' >&2; exit 1
    fi
fi
# $ORIGIN/gpu: packaged copies keep the library next to the binary without patching it.
gpu=(-Lout/gpu -lsanctuarygpu -Wl,-rpath,'$ORIGIN/gpu' -Wl,-rpath,"$PWD/out/gpu" -rdynamic)
# miniz (runtime_voice.c): reuse the static archive built with sanctuarygpu when present.
miniz_inc=()
miniz_lib=()
if [[ -f out/gpu/third_party/miniz/libminiz.a ]]; then
    miniz_inc=(-Igpu/third_party/miniz -Iout/gpu/third_party/miniz -DMINIZ_STATIC_DEFINE)
    miniz_lib=(out/gpu/third_party/miniz/libminiz.a)
elif pkg-config --exists miniz 2>/dev/null; then
    read -r -a miniz_inc <<< "$(pkg-config --cflags miniz)"
    read -r -a miniz_lib <<< "$(pkg-config --libs miniz)"
else
    miniz_lib=(-lminiz)
fi
runtime=(src/runtime*.c)
# Third-party decoders: compiled once, without this project's -Werror policy.
atrac9=(third_party/LibAtrac9/C/src/*.c)
if [[ ! -f out/libatrac9.a || -n $(find third_party/LibAtrac9/C/src -newer out/libatrac9.a -name '*.c') ]]; then
    rm -rf out/atrac9 && mkdir -p out/atrac9
    for source in "${atrac9[@]}"; do "$CC" -std=c99 -O2 -g -w -c "$source" -o "out/atrac9/$(basename "${source%.c}").o"; done
    ar rcs out/libatrac9.a out/atrac9/*.o
fi
# NGS2 (C++, src/ngs2; CMake builds it on Windows): the probe links libstdc++ for it.
mkdir -p out/ngs2
ngs2=()
for source in src/ngs2/*.cpp; do
    obj="out/ngs2/$(basename "${source%.cpp}").o"
    ngs2+=("$obj")
    if [[ ! -f "$obj" || "$source" -nt "$obj" ]]; then
        "$CXX" -std=c++20 -O2 -g -Ithird_party/LibAtrac9/C/src -c "$source" -o "$obj"
    fi
done
# isa_emulate runs inside guest code: no XMM/YMM.
if [[ ! -f out/isa_emulate.o || src/isa_emulate.c -nt out/isa_emulate.o ]]; then
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -mgeneral-regs-only -c src/isa_emulate.c -o out/isa_emulate.o
fi
"$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread -no-pie "${includes[@]}" "${miniz_inc[@]}" -I. -Isrc src/probe.c "${runtime[@]}" src/cpu_check.c src/vulkan_smoke.c out/isa_emulate.o src/isa_rewrite.c "${ngs2[@]}" out/libatrac9.a "${miniz_lib[@]}" -lstdc++ -lm "${gpu[@]}" "${libraries[@]}" -o out/dw8xl-runtime
echo "Built $PWD/out/dw8xl-runtime"
# GPU check for run.sh (live_resolution=auto): links only the Vulkan loader.
"$CC" -std=c11 -O2 -Wall -Wextra -Werror -Igpu/shadps4 tools/gpu_capabilities.c "${libraries[@]}" -o out/dw8xl-gpu-caps
if [[ ${1:-} == --test ]]; then
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread "${includes[@]}" -I. -Isrc tests/test_pad.c "${libraries[@]}" -o out/pad-test
    out/pad-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread "${includes[@]}" -I. -Isrc tests/test_pad_coop.c "${libraries[@]}" -o out/pad-coop-test
    out/pad-coop-test
    "$CC" -std=c11 -O2 -g -UNDEBUG -Wall -Wextra -Werror -pthread "${includes[@]}" -I. -Isrc tests/test_pad_map.c "${libraries[@]}" -lm -o out/pad-map-test
    out/pad-map-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread "${includes[@]}" "${miniz_inc[@]}" -I. -Isrc tests/test_runtime.c "${runtime[@]}" "${ngs2[@]}" out/libatrac9.a "${miniz_lib[@]}" -lstdc++ -lm "${gpu[@]}" "${libraries[@]}" -o out/runtime-test
    out/runtime-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread -Isrc tests/test_file_mods.c -o out/file-mods-test
    out/file-mods-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread -Isrc tests/test_app0_layers.c -o out/app0-layers-test
    out/app0-layers-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread "${includes[@]}" "${miniz_inc[@]}" -I. -Isrc tests/test_sema.c "${runtime[@]}" "${ngs2[@]}" out/libatrac9.a "${miniz_lib[@]}" -lstdc++ -lm "${gpu[@]}" "${libraries[@]}" -o out/sema-test
    out/sema-test
    "$CC" -std=c11 -D_GNU_SOURCE -O2 -g -Wall -Wextra -Werror -I. -Isrc tests/test_content.c src/runtime_content.c -o out/content-test
    out/content-test
    "$CC" -std=c11 -D_GNU_SOURCE -O2 -g -Wall -Wextra -Werror -pthread -I. -Isrc tests/test_addons.c src/runtime_content.c -o out/addons-test
    rm -rf out/addons-work && out/addons-test out/addons-work
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread "${includes[@]}" -I. -Isrc tests/test_mp3.c src/runtime_mp3.c out/libatrac9.a -lm "${libraries[@]}" -o out/mp3-test
    out/mp3-test tests/data/sine.mp3
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread "${includes[@]}" -I. -Isrc tests/test_videodec.c "${libraries[@]}" -o out/videodec-test
    out/videodec-test tests/data/tiny.h264
    "$CC" -std=c11 -D_GNU_SOURCE -O2 -g -Wall -Wextra -Werror -I. -Isrc tests/test_json.c src/runtime_json.c -o out/json-test
    out/json-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -I. -Isrc tests/test_rtc_filetime.c -o out/rtc-filetime-test
    out/rtc-filetime-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread -I. -Isrc tests/test_services.c -o out/services-test
    out/services-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread -I. -Isrc tests/test_net.c -o out/net-test
    out/net-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -pthread -I. -Isrc tests/test_profiles.c -o out/profiles-test
    out/profiles-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -mbmi -mlzcnt -mmovbe -I. -Isrc tests/test_isa_emulate.c out/isa_emulate.o -o out/isa-emulate-test
    out/isa-emulate-test
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -c src/isa_rewrite.c -I. -Isrc -o out/isa_rewrite.o
    "$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -mbmi -mlzcnt -I. -Isrc tests/test_isa_stub.c out/isa_rewrite.o out/isa_emulate.o -o out/isa-stub-test
    out/isa-stub-test tests/data/isa_fixture.bin
    ninja -C out/gpu settings-keep-test >> out/gpu-build.log 2>&1 && (cd out && gpu/settings-keep-test)
    ninja -C out/gpu no-msaa-test >> out/gpu-build.log 2>&1 && out/gpu/no-msaa-test
    ninja -C out/gpu gc-marks-test >> out/gpu-build.log 2>&1 && out/gpu/gc-marks-test
fi
