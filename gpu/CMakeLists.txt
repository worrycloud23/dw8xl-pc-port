# sanctuary GPU library: shadPS4 video core + shader recompiler + Gnm/VideoOut
# drivers, adapted to the native_probe runtime through shims in shim/.
cmake_minimum_required(VERSION 3.24)
project(sanctuarygpu LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_SCAN_FOR_MODULES OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
if (NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE RelWithDebInfo)
endif()
# Frame pointers keep the loader's thread dumps (watchdog, SIGUSR2 sampling) walkable.
add_compile_options(-fno-omit-frame-pointer)

# sanctuary: link-time optimization (SANCTUARY_LTO, default on) and profile-guided optimization
# (SANCTUARY_PGO: off, generate = instrumented build writing into SANCTUARY_PGO_DIR, use = build with that
# profile). Covers sanctuarygpu and the static libraries linked into it. No -march: the same build
# runs on the Steam Deck.
option(SANCTUARY_LTO "Link-time optimization of sanctuarygpu" ON)
option(SANCTUARY_PCH "Use precompiled headers for faster C++ builds" ON)
set(SANCTUARY_PGO "off" CACHE STRING "Profile-guided optimization: off, generate, use")
set(SANCTUARY_PGO_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../pgo" CACHE PATH "Profile directory")
if (SANCTUARY_LTO)
    include(CheckIPOSupported)
    check_ipo_supported(RESULT sanctuary_ipo_ok OUTPUT sanctuary_ipo_error)
    if (sanctuary_ipo_ok)
        set(CMAKE_INTERPROCEDURAL_OPTIMIZATION ON)
    else()
        message(WARNING "LTO unavailable: ${sanctuary_ipo_error}")
    endif()
endif()
if (SANCTUARY_PGO STREQUAL "generate")
    # Atomic counters: the GPU, recording, preparation and copy threads run the same code.
    add_compile_options(-fprofile-generate=${SANCTUARY_PGO_DIR} -fprofile-update=atomic)
    add_link_options(-fprofile-generate=${SANCTUARY_PGO_DIR})
    add_compile_definitions(SANCTUARY_PGO_GENERATE)
elseif (SANCTUARY_PGO STREQUAL "use")
    # Partial training keeps unprofiled code optimized normally; counters from concurrent
    # threads can be slightly inconsistent (correction). Functions changed since the profile
    # (or built differently for it, sanctuarygpu_init) are compiled without it.
    add_compile_options(-fprofile-use=${SANCTUARY_PGO_DIR} -fprofile-partial-training
                        -fprofile-correction -Wno-missing-profile -Wno-coverage-mismatch)
endif()

find_package(Vulkan REQUIRED)
find_package(fmt REQUIRED)
find_package(Boost REQUIRED)
# sanctuary (Windows): MSYS2 has no magic_enum/miniz packages; the submodules are used instead.
find_package(magic_enum QUIET)
if (NOT magic_enum_FOUND)
    add_library(magic_enum INTERFACE)
    add_library(magic_enum::magic_enum ALIAS magic_enum)
    target_include_directories(magic_enum INTERFACE third_party/magic_enum/include
                                                    third_party/magic_enum/include/magic_enum)
endif()
find_package(tsl-robin-map REQUIRED)
find_package(VulkanMemoryAllocator CONFIG QUIET)
if (NOT VulkanMemoryAllocator_FOUND)
    # MSYS2 ships the header (include/vma/vk_mem_alloc.h) without a CMake package.
    find_path(VMA_INCLUDE_DIR vk_mem_alloc.h
        HINTS "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/vma/include"
        PATH_SUFFIXES vma REQUIRED)
    add_library(VulkanMemoryAllocator INTERFACE)
    add_library(GPUOpen::VulkanMemoryAllocator ALIAS VulkanMemoryAllocator)
    target_include_directories(VulkanMemoryAllocator INTERFACE ${VMA_INCLUDE_DIR})
endif()
find_package(PkgConfig REQUIRED)
pkg_check_modules(XXHASH REQUIRED IMPORTED_TARGET libxxhash)
pkg_check_modules(SDL3 REQUIRED IMPORTED_TARGET sdl3)
if (NOT WIN32)
    pkg_check_modules(X11 REQUIRED IMPORTED_TARGET x11)
endif()
find_package(miniz QUIET)
if (NOT miniz_FOUND)
    set(BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
    set(BUILD_TESTS OFF CACHE BOOL "" FORCE)
    set(BUILD_FUZZERS OFF CACHE BOOL "" FORCE)
    set(BUILD_SHARED_LIBS OFF)
    set(CMAKE_POLICY_VERSION_MINIMUM 3.5)
    add_subdirectory(third_party/miniz EXCLUDE_FROM_ALL)
    unset(CMAKE_POLICY_VERSION_MINIMUM)
    add_library(miniz::miniz ALIAS miniz)
endif()
find_package(Zydis REQUIRED)
find_program(GLSLANG_COMPILER NAMES glslang glslangValidator REQUIRED)

set(SIRIT_USE_SYSTEM_SPIRV_HEADERS OFF CACHE BOOL "" FORCE)
add_subdirectory(third_party/sirit EXCLUDE_FROM_ALL)

# sanctuary: FSR 3.1 temporal upscaling / frame generation, native Vulkan (MIT, FireBurn/FSR-Vulkan).
set(FFX_VK_PORTABLE_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(FFX_VK_PORTABLE_BUILD_PROBE OFF CACHE BOOL "" FORCE)
add_subdirectory(third_party/fsr-vulkan EXCLUDE_FROM_ALL)

# Host shaders -> headers (same scheme as shadPS4's host_shaders/CMakeLists.txt).
set(SHADER_SRC ${CMAKE_CURRENT_SOURCE_DIR}/shadps4/video_core/host_shaders)
set(SHADER_INCLUDE ${CMAKE_CURRENT_BINARY_DIR}/include)
set(SHADER_DIR ${SHADER_INCLUDE}/video_core/host_shaders)
set(SHADER_HEADERS "")
function(add_host_shader FILENAME SHADER_NAME)
    set(OUT ${SHADER_DIR}/${SHADER_NAME}.h)
    string(TOUPPER ${SHADER_NAME} SYMBOL)
    set(DEFINES ${ARGN})
    list(TRANSFORM DEFINES PREPEND "-D")
    add_custom_command(OUTPUT ${OUT}
        COMMAND ${CMAKE_COMMAND} -E make_directory ${SHADER_DIR}
        COMMAND ${GLSLANG_COMPILER} --target-env vulkan1.3 -o ${OUT} --vn ${SYMBOL} ${DEFINES} ${SHADER_SRC}/${FILENAME}
        COMMAND ${CMAKE_COMMAND} "-DHEADER_FILE=${OUT}" -P ${SHADER_SRC}/AddShaderHeaderInclude.cmake
        DEPENDS ${SHADER_SRC}/${FILENAME} VERBATIM)
    set(SHADER_HEADERS ${SHADER_HEADERS} ${OUT} PARENT_SCOPE)
endfunction()
add_host_shader(color_to_ms_depth.frag color_to_ms_depth_frag)
add_host_shader(color_to_ms_depth.frag color_to_ms_depth_fallback_frag SAMPLE_FALLBACK=1)
add_host_shader(ms_image_blit.frag ms_image_blit_frag)
add_host_shader(ms_image_blit.frag ms_image_blit_msaa_frag SRC_MSAA=1)
add_host_shader(ms_image_blit.frag ms_image_blit_average_frag SRC_MSAA=1 AVERAGE=1)
add_host_shader(fault_buffer_process.comp fault_buffer_process_comp)
add_host_shader(fs_tri.vert fs_tri_vert)
add_host_shader(fsr.comp fsr_easu_comp SAMPLE_EASU=1)
add_host_shader(fsr.comp fsr_rcas_comp SAMPLE_RCAS=1)
add_host_shader(post_process.frag post_process_frag)
add_host_shader(present.comp present_comp)
add_host_shader(camera_motion.comp camera_motion_comp)
add_host_shader(upscale_merge.comp upscale_merge_comp)
add_host_shader(upscale_merge.comp upscale_merge_rgb10a2_comp SCENE_RGB10A2=1)
add_host_shader(upscale_reactive.comp upscale_reactive_comp)
add_host_shader(upscale_tonemap.comp upscale_tonemap_comp)
add_host_shader(sanitize_scene.comp sanitize_scene_comp)
add_host_shader(reactive_msaa.comp reactive_msaa_comp)
add_host_shader(depth_copy.comp depth_copy_comp)
add_host_shader(taa.comp taa_comp)
add_host_shader(taa_sharpen.comp taa_sharpen_comp)
add_host_shader(taa_sharpen.comp taa_sharpen_ldr_comp LDR_OUTPUT=1)
add_host_shader(fxaa.comp fxaa_comp)
add_host_shader(fxaa.comp fxaa_store_comp FXAA_STORE=1)
add_host_shader(fxaa.comp fxaa_rgba16f_comp FRAME_RGBA16F=1)
add_host_shader(gtao_prefilter.comp gtao_prefilter_comp)
add_host_shader(gtao_prefilter.comp gtao_prefilter_msaa_comp GTAO_MSAA=1)
add_host_shader(gtao_evaluate.comp gtao_evaluate_comp)
add_host_shader(gtao_denoise.comp gtao_denoise_comp)
add_host_shader(gtao_store.comp gtao_store_comp)
add_host_shader(buffer_multi_copy.comp buffer_multi_copy_comp)
add_host_shader(streamout_filled.comp streamout_filled_comp)
add_host_shader(depth_resample.frag depth_resample_frag)
add_host_shader(depth_resample.frag depth_stencil_resample_frag HAS_STENCIL=1)
add_host_shader(depth_resample.frag depth_stencil_bits_frag STENCIL_BITS=1)
add_host_shader(camera_motion.comp camera_motion_debug_comp DEBUG_OVERLAY=1)
add_host_shader(camera_motion.comp camera_motion_debug_rgb10a2_comp DEBUG_OVERLAY=1 COLOR_RGB10A2=1)
foreach(BPP IN ITEMS 8 16 32 64 96 128)
    add_host_shader(tiling.comp tiling_micro_${BPP}_comp BITS_PER_PIXEL=${BPP} IS_MACRO_TILED=0)
    add_host_shader(tiling.comp tiling_macro_${BPP}_comp BITS_PER_PIXEL=${BPP} IS_MACRO_TILED=1)
endforeach()
add_custom_target(host_shaders DEPENDS ${SHADER_HEADERS})

file(GLOB_RECURSE VIDEO_CORE CONFIGURE_DEPENDS shadps4/video_core/*.cpp)
file(GLOB_RECURSE RECOMPILER CONFIGURE_DEPENDS shadps4/shader_recompiler/*.cpp)
set(COMMON
    shadps4/common/decoder.cpp shadps4/common/error.cpp
    shadps4/common/io_file.cpp shadps4/common/native_clock.cpp shadps4/common/number_utils.cpp
    shadps4/common/path_util.cpp shadps4/common/rdtsc.cpp shadps4/common/spin_lock.cpp shadps4/common/recursive_lock.cpp
    shadps4/common/string_util.cpp shadps4/common/thread.cpp shadps4/common/signal_context.cpp
    shim/common/logging/log.cpp)
file(GLOB AVPLAYER CONFIGURE_DEPENDS shadps4/core/libraries/avplayer/*.cpp)
pkg_check_modules(FFMPEG REQUIRED IMPORTED_TARGET libavformat libavcodec libavutil libswscale libswresample)
file(GLOB SHIM_SOURCES CONFIGURE_DEPENDS shim/*.cpp shim/*/*.cpp)
# Windows: a DLL cannot leave the runtime_* symbols for dw8xl-runtime.exe to resolve, so the
# library is static there and linked into the executable.
if (WIN32)
    set(SANCTUARYGPU_KIND STATIC)
else()
    set(SANCTUARYGPU_KIND SHARED)
endif()
add_library(sanctuarygpu ${SANCTUARYGPU_KIND} ${VIDEO_CORE} ${RECOMPILER} ${COMMON} ${SHIM_SOURCES}
    shadps4/core/libraries/gnmdriver/gnmdriver.cpp
    shadps4/core/libraries/videoout/driver.cpp shadps4/core/libraries/videoout/video_out.cpp
    shadps4/core/libraries/kernel/equeue.cpp ${AVPLAYER}
    shadps4/core/libraries/videodec/video_utils.cpp)
add_dependencies(sanctuarygpu host_shaders)
# The shader cache version follows the shader translator's sources (cmake/shader_sources_hash.cmake).
file(GLOB_RECURSE SHADER_HASH_INPUTS CONFIGURE_DEPENDS shadps4/shader_recompiler/*.cpp
    shadps4/shader_recompiler/*.h shadps4/video_core/renderer_vulkan/vk_pipeline_cache.*
    shadps4/video_core/renderer_vulkan/vk_pipeline_serialization.*
    shadps4/video_core/renderer_vulkan/vk_graphics_pipeline.* shadps4/video_core/renderer_vulkan/vk_compute_pipeline.*)
list(SORT SHADER_HASH_INPUTS)
string(REPLACE ";" "\n" SHADER_HASH_LIST_TEXT "${SHADER_HASH_INPUTS}")
file(WRITE ${SHADER_INCLUDE}/shader_hash_inputs.txt "${SHADER_HASH_LIST_TEXT}")
add_custom_command(OUTPUT ${SHADER_INCLUDE}/sanctuary_shader_hash.h
    COMMAND ${CMAKE_COMMAND} -DLIST=${SHADER_INCLUDE}/shader_hash_inputs.txt
            -DOUT=${SHADER_INCLUDE}/sanctuary_shader_hash.h
            -P ${CMAKE_CURRENT_SOURCE_DIR}/cmake/shader_sources_hash.cmake
    DEPENDS ${SHADER_HASH_INPUTS} ${CMAKE_CURRENT_SOURCE_DIR}/cmake/shader_sources_hash.cmake
    COMMENT "Hashing the shader translator's sources")
add_custom_target(shader_sources_hash DEPENDS ${SHADER_INCLUDE}/sanctuary_shader_hash.h)
add_dependencies(sanctuarygpu shader_sources_hash)
# In-game settings menu: Dear ImGui (third_party/imgui, MIT) with its Vulkan backend, and an
# embedded Cyrillic font (third_party/fonts).
target_sources(sanctuarygpu PRIVATE third_party/imgui/imgui.cpp third_party/imgui/imgui_draw.cpp
    third_party/imgui/imgui_tables.cpp third_party/imgui/imgui_widgets.cpp
    third_party/imgui/backends/imgui_impl_vulkan.cpp)
target_include_directories(sanctuarygpu PRIVATE third_party/imgui third_party/imgui/backends)
target_compile_definitions(sanctuarygpu PRIVATE IMGUI_IMPL_VULKAN_NO_PROTOTYPES
    SANCTUARY_FONT_PATH="${CMAKE_CURRENT_SOURCE_DIR}/third_party/fonts/DejaVuSans.ttf")
set_source_files_properties(shim/sanctuary_overlay.cpp PROPERTIES
    OBJECT_DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/third_party/fonts/DejaVuSans.ttf)
target_include_directories(sanctuarygpu PRIVATE shim shadps4 ${SHADER_INCLUDE} third_party/gcn/include third_party/half/include)
target_compile_definitions(sanctuarygpu PRIVATE BOOST_ASIO_STANDALONE NDEBUG)
target_compile_options(sanctuarygpu PRIVATE -Wno-deprecated-declarations -Wno-missing-field-initializers)
if (SANCTUARY_PCH)
    set_source_files_properties(
        third_party/imgui/imgui.cpp
        third_party/imgui/imgui_draw.cpp
        third_party/imgui/imgui_tables.cpp
        third_party/imgui/imgui_widgets.cpp
        third_party/imgui/backends/imgui_impl_vulkan.cpp
        shadps4/common/stb.cpp
        shadps4/video_core/renderer_vulkan/vk_common.cpp
        shadps4/video_core/renderer_vulkan/vk_platform.cpp
        shadps4/video_core/renderer_vulkan/fsr411/fsr411.cpp
        PROPERTIES SKIP_PRECOMPILE_HEADERS ON)
    target_precompile_headers(sanctuarygpu PRIVATE
        <algorithm> <array> <atomic> <chrono> <cstdint> <cstdio> <cstdlib> <cstring>
        <memory> <mutex> <optional> <span> <string> <string_view> <unordered_map>
        <utility> <vector>
        <fmt/format.h>
        <boost/container/small_vector.hpp>
        <tsl/robin_map.h>
        <common/types.h>
        <common/assert.h>
        <video_core/renderer_vulkan/vk_common.h>)
endif()
# Runtime symbols (runtime_memory_*, runtime_process_*) resolve against dw8xl-runtime.
if (NOT WIN32)
    target_link_options(sanctuarygpu PRIVATE -Wl,--allow-shlib-undefined)
    set_target_properties(sanctuarygpu PROPERTIES BUILD_RPATH "$ORIGIN" INSTALL_RPATH "$ORIGIN")
endif()
target_link_libraries(sanctuarygpu PRIVATE ffx-vulkan::portable ffx-vulkan::fsr4-v07-vulkan)
target_link_libraries(sanctuarygpu PUBLIC Vulkan::Headers fmt::fmt Boost::headers magic_enum::magic_enum
    tsl::robin_map GPUOpen::VulkanMemoryAllocator PkgConfig::XXHASH PkgConfig::SDL3 PkgConfig::FFMPEG miniz::miniz Zydis::Zydis sirit)
target_include_directories(sanctuarygpu PRIVATE third_party/xbyak)
if (WIN32)
    # Guest code is entered with the System V ABI; NOMINMAX/WIN32_LEAN_AND_MEAN keep
    # <windows.h> out of the way of std::min/max and the Vulkan/SDL headers.
    target_compile_definitions(sanctuarygpu PUBLIC NOMINMAX WIN32_LEAN_AND_MEAN)
    target_compile_options(sanctuarygpu PRIVATE -include ${CMAKE_CURRENT_SOURCE_DIR}/shim/sanctuary_win_compat.h)
    target_link_libraries(sanctuarygpu PUBLIC Vulkan::Vulkan ws2_32 bcrypt ntdll synchronization winmm pdh)
else()
    target_link_libraries(sanctuarygpu PUBLIC PkgConfig::X11)
endif()

# sanctuary (Windows): sanctuarygpu is a static library there, so the loader and the HLE runtime are
# linked here, where CMake knows its dependencies (build.sh builds them with ninja).
if (WIN32)
    enable_language(RC)
    pkg_check_modules(ZLIB REQUIRED IMPORTED_TARGET zlib)   # runtime_model.c; FFmpeg brings it along
    file(GLOB SANCTUARY_RUNTIME CONFIGURE_DEPENDS ../src/runtime*.c)
    file(GLOB SANCTUARY_ATRAC9 CONFIGURE_DEPENDS ../third_party/LibAtrac9/C/src/*.c)
    file(GLOB SANCTUARY_NGS2 CONFIGURE_DEPENDS ../src/ngs2/*.cpp)
    add_library(atrac9 STATIC ${SANCTUARY_ATRAC9})
    target_compile_options(atrac9 PRIVATE -w)
    set_target_properties(atrac9 PROPERTIES C_STANDARD 99 INTERPROCEDURAL_OPTIMIZATION OFF)
    add_executable(dw8xl-runtime ../src/probe.c ${SANCTUARY_RUNTIME} ../src/compat_win.c ../src/cpu_check.c ../src/vulkan_smoke.c
        ../src/isa_rewrite.c ../src/isa_emulate.c ../src/redzone.cpp ${SANCTUARY_NGS2}
        ../packaging/windows/dw8xl-runtime.rc)
    # redzone.cpp: Zydis decodes the game's functions, xbyak writes the trampolines.
    set_source_files_properties(../src/redzone.cpp ${SANCTUARY_NGS2} PROPERTIES COMPILE_OPTIONS "-std=c++20")
    set_source_files_properties(${SANCTUARY_NGS2} PROPERTIES INCLUDE_DIRECTORIES
        "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/LibAtrac9/C/src")
    set_target_properties(dw8xl-runtime PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(dw8xl-runtime PRIVATE $<$<COMPILE_LANGUAGE:C>:-Wall -Wextra -Werror>)
    target_include_directories(dw8xl-runtime PRIVATE .. ../src third_party/xbyak)
    target_link_libraries(dw8xl-runtime PRIVATE sanctuarygpu atrac9 Zydis::Zydis PkgConfig::ZLIB onecore bcrypt ws2_32 -pthread)
    # The PS4 range (64 GiB - 1 TiB) must stay free: no high-entropy ASLR for heaps and stacks.
    # The guest main thread runs on the process stack: 16 MiB, committed (no stack probes).
    target_link_options(dw8xl-runtime PRIVATE -Wl,--disable-high-entropy-va "SHELL:-Xlinker --stack -Xlinker 16777216,16777216")
    # sanctuary: runtime unit tests (ninja -C out/gpu mp3-test videodec-test services-test).
    add_executable(mp3-test EXCLUDE_FROM_ALL ../tests/test_mp3.c ../src/runtime_mp3.c ../src/compat_win.c)
    add_executable(videodec-test EXCLUDE_FROM_ALL ../tests/test_videodec.c ../src/compat_win.c)
    add_executable(services-test EXCLUDE_FROM_ALL ../tests/test_services.c ../src/compat_win.c)
    foreach(test mp3-test videodec-test services-test)
        set_target_properties(${test} PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
        target_compile_options(${test} PRIVATE -Wall -Wextra -Werror)
        target_include_directories(${test} PRIVATE .. ../src)
        target_link_libraries(${test} PRIVATE atrac9 PkgConfig::FFMPEG bcrypt -pthread)
    endforeach()
    add_executable(json-test EXCLUDE_FROM_ALL ../tests/test_json.c ../src/runtime_json.c)
    set_target_properties(json-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(json-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(json-test PRIVATE .. ../src)
    add_executable(pad-map-test EXCLUDE_FROM_ALL ../tests/test_pad_map.c ../src/compat_win.c)
    set_target_properties(pad-map-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(pad-map-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(pad-map-test PRIVATE .. ../src)
    target_link_libraries(pad-map-test PRIVATE PkgConfig::SDL3 bcrypt -pthread)
    # Steam DLC music (runtime_vorbis.c) as the game reads it; see the arguments in the test.
    add_executable(vorbis-music-test EXCLUDE_FROM_ALL ../tests/test_vorbis_music.c ../src/runtime_vorbis.c ../src/compat_win.c)
    set_target_properties(vorbis-music-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(vorbis-music-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(vorbis-music-test PRIVATE .. ../src)
    target_link_libraries(vorbis-music-test PRIVATE atrac9 PkgConfig::SDL3 PkgConfig::FFMPEG bcrypt -pthread)
    add_executable(audio-downmix-test EXCLUDE_FROM_ALL ../tests/test_audio_downmix.c ../src/runtime_vorbis.c ../src/compat_win.c)
    set_target_properties(audio-downmix-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(audio-downmix-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(audio-downmix-test PRIVATE .. ../src)
    target_link_libraries(audio-downmix-test PRIVATE atrac9 PkgConfig::SDL3 PkgConfig::FFMPEG bcrypt -pthread)
    add_executable(cpu-check-test EXCLUDE_FROM_ALL ../tests/test_cpu_check.c)
    set_target_properties(cpu-check-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(cpu-check-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(cpu-check-test PRIVATE .. ../src)
    # isa_emulate runs inside guest code: no XMM/YMM. The test runs the real instructions as its oracle.
    add_executable(isa-emulate-test EXCLUDE_FROM_ALL ../tests/test_isa_emulate.c ../src/isa_emulate.c)
    set_source_files_properties(../src/isa_emulate.c PROPERTIES COMPILE_OPTIONS "-mgeneral-regs-only")
    set_source_files_properties(../tests/test_isa_emulate.c PROPERTIES COMPILE_OPTIONS "-mbmi;-mlzcnt;-mmovbe")
    set_target_properties(isa-emulate-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(isa-emulate-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(isa-emulate-test PRIVATE .. ../src)
    # Stubs and patched sites run for real in an RWX region; the fixture path is the first argument.
    add_executable(isa-stub-test EXCLUDE_FROM_ALL ../tests/test_isa_stub.c ../src/isa_rewrite.c ../src/isa_emulate.c)
    set_source_files_properties(../tests/test_isa_stub.c PROPERTIES COMPILE_OPTIONS "-mbmi;-mlzcnt")
    set_target_properties(isa-stub-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(isa-stub-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(isa-stub-test PRIVATE .. ../src)
    target_link_libraries(isa-stub-test PRIVATE bcrypt -pthread)
    # Add-on folders as the game reads them (GitHub #54).
    add_executable(addons-test EXCLUDE_FROM_ALL ../tests/test_addons.c ../src/runtime_content.c ../src/compat_win.c)
    set_target_properties(addons-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(addons-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(addons-test PRIVATE .. ../src)
    target_link_libraries(addons-test PRIVATE bcrypt -pthread)
    # Generic LINKDATA slot overrides (v0.3.0 mod system).
    add_executable(linkdata-mods-test EXCLUDE_FROM_ALL ../tests/test_linkdata_mods.c ../src/runtime_voice.c ../src/compat_win.c)
    set_target_properties(linkdata-mods-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(linkdata-mods-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(linkdata-mods-test PRIVATE .. ../src)
    target_link_libraries(linkdata-mods-test PRIVATE miniz::miniz bcrypt -pthread)
    # A model corrected as it is read (GitHub #32); see the arguments in the test.
    add_executable(model-fix-test EXCLUDE_FROM_ALL ../tests/test_model_fix.c ../src/runtime_model.c ../src/compat_win.c)
    set_target_properties(model-fix-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(model-fix-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(model-fix-test PRIVATE .. ../src)
    target_link_libraries(model-fix-test PRIVATE PkgConfig::ZLIB bcrypt -pthread)
    # Windows refusing the guest memory at first (GitHub #57); it includes src/runtime_memory.c.
    add_executable(guest-pool-test EXCLUDE_FROM_ALL ../tests/test_guest_pool.c ../src/compat_win.c)
    set_target_properties(guest-pool-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(guest-pool-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(guest-pool-test PRIVATE .. ../src)
    target_link_libraries(guest-pool-test PRIVATE onecore bcrypt -pthread)
    target_link_options(guest-pool-test PRIVATE -Wl,--disable-high-entropy-va)
    add_executable(tsc-clock-test EXCLUDE_FROM_ALL ../tests/test_tsc_clock.c ../src/compat_win.c)
    set_target_properties(tsc-clock-test PROPERTIES C_STANDARD 11 C_EXTENSIONS OFF)
    target_compile_options(tsc-clock-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
    target_include_directories(tsc-clock-test PRIVATE .. ../src)
    target_link_libraries(tsc-clock-test PRIVATE bcrypt -pthread)
    add_executable(dw8xl-gpu-caps ../tools/gpu_capabilities.c ../packaging/windows/dw8xl-gpu-caps.rc)
    target_include_directories(dw8xl-gpu-caps PRIVATE shadps4)
    target_link_libraries(dw8xl-gpu-caps PRIVATE Vulkan::Vulkan)
endif()

# Explicit test targets; neither launches the game nor needs a Vulkan device.
add_executable(pipeline-binary-cache-test EXCLUDE_FROM_ALL ../tests/test_pipeline_binary_cache.cpp
    ../tests/test_gpu_runtime_stubs.cpp)
target_compile_definitions(pipeline-binary-cache-test PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
target_include_directories(pipeline-binary-cache-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(pipeline-binary-cache-test PRIVATE sanctuarygpu)
target_compile_options(pipeline-binary-cache-test PRIVATE -fPIC)
if (WIN32)
    target_sources(pipeline-binary-cache-test PRIVATE ../src/compat_win.c)
    target_compile_definitions(pipeline-binary-cache-test PRIVATE sigjmp_buf=sanctuary_jmp_buf)
    target_compile_options(pipeline-binary-cache-test PRIVATE
        -include ${CMAKE_CURRENT_SOURCE_DIR}/../src/compat_win.h)
    target_link_libraries(pipeline-binary-cache-test PRIVATE onecore)
endif()
add_executable(pipeline-binary-initialization-test EXCLUDE_FROM_ALL
    ../tests/test_pipeline_binary_initialization.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_compile_definitions(pipeline-binary-initialization-test PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
target_include_directories(pipeline-binary-initialization-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(pipeline-binary-initialization-test PRIVATE sanctuarygpu)
target_compile_options(pipeline-binary-initialization-test PRIVATE -fPIC)
if (WIN32)
    target_sources(pipeline-binary-initialization-test PRIVATE ../src/compat_win.c)
    target_compile_definitions(pipeline-binary-initialization-test PRIVATE sigjmp_buf=sanctuary_jmp_buf)
    target_compile_options(pipeline-binary-initialization-test PRIVATE
        -include ${CMAKE_CURRENT_SOURCE_DIR}/../src/compat_win.h)
    target_link_libraries(pipeline-binary-initialization-test PRIVATE onecore)
endif()
set_source_files_properties(../tests/test_pipeline_binary_cache.cpp PROPERTIES
    COMPILE_OPTIONS "-fvisibility=hidden;-fvisibility-inlines-hidden")
add_executable(motion-history-test EXCLUDE_FROM_ALL ../tests/test_motion_history.cpp)
target_compile_options(motion-history-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(motion-history-test PRIVATE ..)
add_executable(motion-shader-test EXCLUDE_FROM_ALL ../tests/test_motion_shaders.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(motion-shader-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(motion-shader-test PRIVATE sanctuarygpu)
# sanctuary: lists a raw GCN shader binary with the runtime's decoder (tools/gcn_disasm.cpp).
add_executable(gcn-disasm EXCLUDE_FROM_ALL ../tools/gcn_disasm.cpp)
target_include_directories(gcn-disasm PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(gcn-disasm PRIVATE sanctuarygpu)
add_executable(png-decode-test EXCLUDE_FROM_ALL ../tests/test_png_decode.cpp shim/sanctuary_png.cpp)
target_compile_options(png-decode-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_link_libraries(png-decode-test PRIVATE PkgConfig::FFMPEG)
add_executable(aliasing-test EXCLUDE_FROM_ALL ../tests/test_aliasing.cpp
    shadps4/video_core/texture_cache/aliasing.cpp shadps4/video_core/texture_cache/host_compatibility.cpp)
target_compile_options(aliasing-test PRIVATE -UNDEBUG)
target_include_directories(aliasing-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(aliasing-test PRIVATE Vulkan::Headers fmt::fmt Boost::headers magic_enum::magic_enum)
add_executable(blend-rewrite-test EXCLUDE_FROM_ALL ../tests/test_blend_rewrite.cpp)
target_compile_options(blend-rewrite-test PRIVATE -UNDEBUG)
target_include_directories(blend-rewrite-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(blend-rewrite-test PRIVATE Vulkan::Headers fmt::fmt Boost::headers magic_enum::magic_enum)
add_executable(depth-stencil-state-test EXCLUDE_FROM_ALL ../tests/test_depth_stencil_state.cpp)
add_executable(async-compiler-test EXCLUDE_FROM_ALL ../tests/test_async_compiler.cpp)
target_compile_options(async-compiler-test PRIVATE -UNDEBUG)
target_include_directories(async-compiler-test PRIVATE shadps4)
add_executable(warmup-inbox-test EXCLUDE_FROM_ALL ../tests/test_warmup_inbox.cpp)
target_compile_options(warmup-inbox-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(warmup-inbox-test PRIVATE shadps4)
add_executable(wave-stats-test EXCLUDE_FROM_ALL ../tests/test_wave_stats.cpp)
target_compile_options(wave-stats-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(wave-stats-test PRIVATE shadps4)
add_executable(pass-census-test EXCLUDE_FROM_ALL ../tests/test_pass_census.cpp)
target_compile_options(pass-census-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(pass-census-test PRIVATE shadps4)
add_executable(frame-capture-test EXCLUDE_FROM_ALL ../tests/test_frame_capture.cpp
    shadps4/video_core/renderer_vulkan/vk_frame_capture.cpp)
target_compile_options(frame-capture-test PRIVATE -UNDEBUG)
target_include_directories(frame-capture-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(frame-capture-test PRIVATE Vulkan::Headers fmt::fmt Boost::headers magic_enum::magic_enum)
add_executable(lighting-test-knob-test EXCLUDE_FROM_ALL ../tests/test_lighting_test.cpp)
target_compile_options(lighting-test-knob-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(lighting-test-knob-test PRIVATE shadps4)
add_executable(movie-bars-test EXCLUDE_FROM_ALL ../tests/test_movie_bars.cpp)
target_compile_options(movie-bars-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(movie-bars-test PRIVATE shadps4)
add_executable(gc-marks-test EXCLUDE_FROM_ALL ../tests/test_gc_marks.cpp)
target_compile_options(gc-marks-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(gc-marks-test PRIVATE shadps4)
add_executable(amd-paths-test EXCLUDE_FROM_ALL ../tests/test_amd_paths.cpp)
target_compile_options(amd-paths-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(amd-paths-test PRIVATE shadps4)
add_executable(no-msaa-test EXCLUDE_FROM_ALL ../tests/test_no_msaa.cpp
    shadps4/video_core/amdgpu/pixel_format.cpp)
target_compile_options(no-msaa-test PRIVATE -UNDEBUG)
target_include_directories(no-msaa-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(no-msaa-test PRIVATE Vulkan::Headers fmt::fmt Boost::headers magic_enum::magic_enum)
add_executable(async-pipeline-cache-test EXCLUDE_FROM_ALL ../tests/test_async_pipeline_cache.cpp)
target_compile_options(async-pipeline-cache-test PRIVATE -UNDEBUG)
target_include_directories(async-pipeline-cache-test PRIVATE shadps4)
target_link_libraries(async-pipeline-cache-test PRIVATE Vulkan::Vulkan)
add_executable(async-fetch-snapshot-test EXCLUDE_FROM_ALL ../tests/test_async_fetch_snapshot.cpp
    shadps4/shader_recompiler/frontend/fetch_shader.cpp
    shadps4/shader_recompiler/frontend/decode.cpp
    shadps4/shader_recompiler/frontend/format.cpp)
target_compile_options(async-fetch-snapshot-test PRIVATE -UNDEBUG)
target_include_directories(async-fetch-snapshot-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(async-fetch-snapshot-test PRIVATE Vulkan::Headers fmt::fmt Boost::headers magic_enum::magic_enum)
target_compile_options(depth-stencil-state-test PRIVATE -UNDEBUG)
target_include_directories(depth-stencil-state-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(depth-stencil-state-test PRIVATE Vulkan::Headers fmt::fmt Boost::headers magic_enum::magic_enum)
add_executable(ui-composition-test EXCLUDE_FROM_ALL ../tests/test_ui_composition.cpp)
target_compile_options(ui-composition-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(ui-composition-test PRIVATE ..)
add_executable(scene-geometry-test EXCLUDE_FROM_ALL ../tests/test_scene_geometry.cpp)
target_compile_options(scene-geometry-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(scene-geometry-test PRIVATE ..)

add_executable(scene-resolution-test EXCLUDE_FROM_ALL ../tests/test_scene_resolution.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(scene-resolution-test PRIVATE shim shadps4 third_party/gcn/include)
# The test's Vulkan-Hpp inline methods have a different set of platform extensions
# from vk_platform.cpp. Keep them local and use an explicit dispatcher in the test.
target_compile_options(scene-resolution-test PRIVATE -UNDEBUG -fPIC)
set_source_files_properties(../tests/test_scene_resolution.cpp PROPERTIES
    COMPILE_OPTIONS "-fvisibility=hidden;-fvisibility-inlines-hidden")
target_link_libraries(scene-resolution-test PRIVATE sanctuarygpu)
add_executable(taa-shader-test EXCLUDE_FROM_ALL ../tests/test_taa_shader.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(taa-shader-test PRIVATE shim shadps4 ${SHADER_INCLUDE} third_party/gcn/include)
target_compile_options(taa-shader-test PRIVATE -UNDEBUG -fPIC)
set_source_files_properties(../tests/test_taa_shader.cpp PROPERTIES
    COMPILE_OPTIONS "-fvisibility=hidden;-fvisibility-inlines-hidden")
target_link_libraries(taa-shader-test PRIVATE sanctuarygpu)
add_dependencies(taa-shader-test host_shaders)

add_executable(camera-motion-test EXCLUDE_FROM_ALL ../tests/test_camera_motion.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(camera-motion-test PRIVATE shim shadps4 ${SHADER_INCLUDE} third_party/gcn/include)
target_compile_options(camera-motion-test PRIVATE -UNDEBUG -fPIC)
target_link_libraries(camera-motion-test PRIVATE sanctuarygpu)
add_dependencies(camera-motion-test host_shaders)

# sanctuary: FSR 4 benchmark outside the game (tools/fsr4_bench.cpp): ninja -C out/gpu fsr4-bench.
add_executable(upscaler-support-test EXCLUDE_FROM_ALL ../tests/test_upscaler_support.cpp
    shim/sanctuary_settings.cpp)
target_include_directories(upscaler-support-test PRIVATE shim)
target_compile_options(upscaler-support-test PRIVATE -UNDEBUG)
add_executable(perf-overlay-test EXCLUDE_FROM_ALL ../tests/test_perf_overlay.cpp
    shim/sanctuary_settings.cpp)
target_include_directories(perf-overlay-test PRIVATE shim)
target_compile_options(perf-overlay-test PRIVATE -UNDEBUG)
add_executable(cache-robustness-test EXCLUDE_FROM_ALL ../tests/test_cache_robustness.cpp
    shadps4/video_core/amdgpu/pixel_format.cpp shim/common/logging/log.cpp shim/common/assert.cpp)
target_include_directories(cache-robustness-test PRIVATE shim shadps4)
target_link_libraries(cache-robustness-test PRIVATE fmt::fmt)
target_compile_options(cache-robustness-test PRIVATE -UNDEBUG)
add_executable(signatures-test EXCLUDE_FROM_ALL ../tests/test_signatures.cpp)
target_compile_options(signatures-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
add_executable(readback-queue-test EXCLUDE_FROM_ALL ../tests/test_readback_queue.cpp)
target_include_directories(readback-queue-test PRIVATE shadps4)
target_compile_options(readback-queue-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
add_executable(shared-writes-test EXCLUDE_FROM_ALL ../tests/test_shared_writes.cpp)
target_include_directories(shared-writes-test PRIVATE shadps4)
target_compile_options(shared-writes-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
add_executable(wait-diagnostics-test EXCLUDE_FROM_ALL ../tests/test_wait_diagnostics.cpp)
target_include_directories(wait-diagnostics-test PRIVATE shadps4)
target_compile_options(wait-diagnostics-test PRIVATE -UNDEBUG)
add_executable(graphics-settings-test EXCLUDE_FROM_ALL ../tests/test_graphics_settings.cpp
    shim/sanctuary_settings.cpp)
target_include_directories(graphics-settings-test PRIVATE shim)
target_compile_options(graphics-settings-test PRIVATE -UNDEBUG)
add_executable(settings-keep-test EXCLUDE_FROM_ALL ../tests/test_settings_keep.cpp shim/sanctuary_settings.cpp)
target_include_directories(settings-keep-test PRIVATE shim)
target_compile_options(settings-keep-test PRIVATE -UNDEBUG)
add_executable(readback-sources-test EXCLUDE_FROM_ALL ../tests/test_readback_sources.cpp)
target_include_directories(readback-sources-test PRIVATE shadps4)
target_compile_options(readback-sources-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
add_executable(page-state-test EXCLUDE_FROM_ALL ../tests/test_page_state.cpp)
target_include_directories(page-state-test PRIVATE ../tests/stubs shim shadps4)
target_link_libraries(page-state-test PRIVATE Boost::headers)
target_compile_options(page-state-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)

add_executable(fsr4-bench EXCLUDE_FROM_ALL tools/fsr4_bench.cpp
    shadps4/video_core/renderer_vulkan/fsr411/fsr411.cpp)
target_include_directories(fsr4-bench PRIVATE shadps4/video_core/renderer_vulkan/fsr411)
target_link_libraries(fsr4-bench PRIVATE ffx-vulkan::fsr4-v07-vulkan ffx-vulkan::fsr4-v07-assets Vulkan::Vulkan)

