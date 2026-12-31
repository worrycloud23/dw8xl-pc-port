// SPDX-FileCopyrightText: Copyright 2024-2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <filesystem>
#include <cstring>
#include <unordered_map>
#include <xxhash.h>
#include "video_core/renderer_vulkan/ui_composition.h"
#include "video_core/renderer_vulkan/vk_amd_paths.h"
#include "video_core/renderer_vulkan/vk_checkpoints.h"
#include "sanctuary_toggles.h"
#include "video_core/renderer_vulkan/vk_frame_capture.h"
#include "video_core/renderer_vulkan/vk_lighting_test.h"
#include "video_core/renderer_vulkan/vk_pass_census.h"
#include "common/debug.h"
#include "common/scope_exit.h"
#include "core/debug_state.h"
#include "core/emulator_settings.h"
#include "core/memory.h"
#include "shader_recompiler/ir/passes/ir_passes.h"
#include "shader_recompiler/runtime_info.h"
#include "video_core/amdgpu/liverpool.h"
#include "video_core/amdgpu/pm4_cmds.h"
#include "video_core/buffer_cache/buffer.h"
#include "video_core/buffer_cache/buffer_cache.h"
#include "video_core/renderer_vulkan/liverpool_to_vk.h"
#include "video_core/renderer_vulkan/vk_depth_stencil_state.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_pipeline_cache.h"
#include "video_core/renderer_vulkan/vk_guest_clock.h"
#include "video_core/renderer_vulkan/vk_occlusion_query.h"
#include "video_core/renderer_vulkan/vk_rasterizer.h"
#include "video_core/renderer_vulkan/vk_fxaa.h"
#include "video_core/renderer_vulkan/vk_gtao.h"
#include "video_core/renderer_vulkan/vk_gpu_profiler.h"
#include "sanctuary_threads.h"
#include "video_core/renderer_vulkan/vk_runtime.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "video_core/renderer_vulkan/vk_shader_hle.h"
#include "video_core/renderer_vulkan/vk_slow_laps.h"
#include "video_core/texture_cache/image_view.h"
#include "video_core/texture_cache/texture_cache.h"

namespace Vulkan {

static Shader::PushData MakeUserData(const AmdGpu::Regs& regs) {
    // TODO(roamic): Add support for multiple viewports and geometry shaders when ViewportIndex
    // is encountered and implemented in the recompiler.
    Shader::PushData push_data{};
    push_data.xoffset = regs.viewport_control.xoffset_enable ? regs.viewports[0].xoffset : 0.f;
    push_data.xscale = regs.viewport_control.xscale_enable ? regs.viewports[0].xscale : 1.f;
    push_data.yoffset = regs.viewport_control.yoffset_enable ? regs.viewports[0].yoffset : 0.f;
    push_data.yscale = regs.viewport_control.yscale_enable ? regs.viewports[0].yscale : 1.f;
    return push_data;
}

Rasterizer::Rasterizer(const Instance& instance_, Scheduler& scheduler_, Runtime& runtime_,
                       AmdGpu::Liverpool* liverpool_)
    : instance{instance_}, scheduler{scheduler_}, runtime{runtime_}, page_manager{this},
      buffer_cache{instance, scheduler, runtime, liverpool_, texture_cache, page_manager},
      texture_cache{instance, scheduler, runtime, liverpool_, buffer_cache, page_manager},
      liverpool{liverpool_}, memory{Core::Memory::Instance()},
      pipeline_cache{instance, scheduler, liverpool, buffer_cache.GetSparsePageShift()},
      host_markers_enabled{EmulatorSettings.IsVkHostMarkersEnabled()},
      guest_markers_enabled{EmulatorSettings.IsVkGuestMarkersEnabled()} {
    // Before the rasterizer is bound: Liverpool enqueues buffers only once it sees it.
    draw_prep = std::make_unique<DrawPreparation>(pipeline_cache);
    scene_targets = std::make_unique<SceneTargets>(instance, scheduler, runtime, texture_cache);
    // Object motion first: it fixes the buffer addresses the motion shader variants embed.
    object_motion = std::make_unique<ObjectMotion>(instance, scheduler);
    camera_motion = std::make_unique<CameraMotion>(instance, scheduler, texture_cache, runtime);
    stream_out = std::make_unique<StreamOut>(instance, scheduler, runtime, buffer_cache);
    camera_motion->SetObjectMotion(object_motion.get());
    upscaler = std::make_unique<TemporalUpscaler>(instance, scheduler, texture_cache, runtime,
                                                  *camera_motion, *scene_targets);
    camera_motion->TrackForSanitize(upscaler->SanitizeOn());
    frame_generation =
        std::make_unique<FrameGeneration>(instance, scheduler, texture_cache, runtime);
    fxaa = std::make_unique<Fxaa>(instance, scheduler, texture_cache, runtime);
    gtao = std::make_unique<Gtao>(instance, scheduler, texture_cache, runtime);
    if (!EmulatorSettings.IsNullGPU()) {
        liverpool->BindRasterizer(this);
    }
    memory->SetRasterizer(this);

    GpuProfiler::Init(instance, scheduler);
    if (DrawPipeWanted()) {
        constant_ring = std::make_unique<ConstantRing>(instance, scheduler);
        draw_pipe = std::make_unique<DrawPipe>(&RunDrawPacket, this);
        if (Scheduler::check_threads) {
            // Stage B while draws are in flight, stage A once they ran; no other thread.
            scheduler.SetRecordGuard(
                [](void* context) {
                    const auto& self = *static_cast<const Rasterizer*>(context);
                    return DrawPipe::OnStageB() || (self.OnStageA() && self.DrawPipeIdle());
                },
                this);
        }
    }
    // sanctuary: this thread joins the texture binding helper before it changes image state.
    runtime.SetImageAccessHook(&JoinBindHelper, this);
    // sanctuary: SANCTUARY_OCCLUSION=0 keeps the fixed "always visible" counters.
    if (const char* env = std::getenv("SANCTUARY_OCCLUSION"); !env || env[0] != '0') {
        occlusion_queries = std::make_unique<OcclusionQueries>(instance, scheduler);
    }
    if (!GuestGpuClock::Disabled()) {
        guest_clock = std::make_unique<GuestGpuClock>(instance, scheduler);
    }
    scheduler.SetSubmitCallback([this](Vulkan::SubmitInfo& info) {
        runtime.FlushBarriers();
        buffer_cache.SubmitPendingArenaBinds(info);
    });
}

Rasterizer::~Rasterizer() = default;

inline const AmdGpu::Regs& Rasterizer::Regs() const {
    return stage_regs ? *stage_regs : liverpool->regs;
}

inline AmdGpu::CbDbExtent Rasterizer::CbExtent(u32 index) const {
    return stage_regs ? pipe_cb_extent[index] : liverpool->last_cb_extent[index];
}

inline const AmdGpu::ComputeProgram& Rasterizer::CsRegs() const {
    return stage_cs ? *stage_cs : liverpool->GetCsRegs();
}

inline AmdGpu::CbDbExtent Rasterizer::DbExtent() const {
    return stage_regs ? pipe_db_extent : liverpool->last_db_extent;
}

namespace {
/// The ultrawide patch's widths (SceneResolution::GuestFromEnvironment): `from` the canvas
/// (the game's 16:9 viewports), `to` the guest frame; both zero without the patch.
struct WideViewportSizes {
    float from = 0.0f, to = 0.0f;
};
const WideViewportSizes& WideViewport() {
    static const WideViewportSizes sizes = [] {
        const auto guest = SceneResolution::GuestFromEnvironment();
        const auto canvas = SceneResolution::Canvas;
        return guest.width > canvas.width ? WideViewportSizes{float(canvas.width), float(guest.width)}
                                          : WideViewportSizes{};
    }();
    return sizes;
}

/// The 16:10 patch's heights (run.py: SANCTUARY_TALL_VIEWPORT=1080:<height>): the game draws its
/// scene into targets of the patched height but keeps its 2D (HUD, menus) in 1080 lines, which
/// the rasterizer centers vertically like the ultrawide 2D. Both zero without the patch.
const WideViewportSizes& TallViewport() {
    static const WideViewportSizes sizes = [] {
        const auto guest = SceneResolution::GuestFromEnvironment();
        const auto canvas = SceneResolution::Canvas;
        if (guest.height <= canvas.height) {
            return WideViewportSizes{};
        }
        std::printf("Scene resolution: 2D centered in %u of %u lines\n", canvas.height,
                    guest.height);
        return WideViewportSizes{float(canvas.height), float(guest.height)};
    }();
    return sizes;
}

/// 16:10 battle HUD at the screen edges (SANCTUARY_TALL_EDGES=0: centered like the menus): each
/// HUD draw entirely in the upper half of the 1080-line canvas keeps to the top of the screen,
/// one entirely in the lower half to the bottom, one across the middle stays centered (as a
/// whole: an element is never split).
bool TallEdges() {
    static const bool on = [] {
        const char* value = std::getenv("SANCTUARY_TALL_EDGES");
        const bool enabled = !(value && (value[0] == '0' || !std::strcmp(value, "off")));
        if (TallViewport().from) {
            std::printf("Scene resolution: battle HUD %s\n",
                        enabled ? "at the top and bottom edges" : "centered");
        }
        return enabled;
    }();
    return on;
}

/// magic_enum::enum_contains, from a table: it scans every enumerator (per texture per draw).
bool IsKnownFormat(AmdGpu::DataFormat data_fmt, AmdGpu::NumberFormat num_fmt) {
    static const auto tables = [] {
        std::pair<std::array<bool, 256>, std::array<bool, 256>> t{};
        for (const auto value : magic_enum::enum_values<AmdGpu::DataFormat>()) {
            if (static_cast<u32>(value) < 256) {
                t.first[static_cast<u32>(value)] = true;
            }
        }
        for (const auto value : magic_enum::enum_values<AmdGpu::NumberFormat>()) {
            if (static_cast<u32>(value) < 256) {
                t.second[static_cast<u32>(value)] = true;
            }
        }
        return t;
    }();
    const u32 d = static_cast<u32>(data_fmt), n = static_cast<u32>(num_fmt);
    return d < 256 && n < 256 && tables.first[d] && tables.second[n];
}
} // namespace

// A draw without color output copies depth (stencil) from the read base to a different write
// base either with force dirty+valid (DB_RENDER_OVERRIDE) or as a decompress-to-copy
// (DB_RENDER_CONTROL depth/stencil compress disable), which Gnm uses to copy a depth target.
static bool IsDepthCopy(const AmdGpu::Regs& regs) {
    const bool forced =
        regs.depth_render_override.force_z_dirty && regs.depth_render_override.force_z_valid;
    const bool decompress = regs.depth_render_control.depth_compress_disable;
    return (forced || decompress) && regs.depth_buffer.DepthValid() &&
           regs.depth_buffer.DepthWriteValid() &&
           regs.depth_buffer.DepthAddress() != regs.depth_buffer.DepthWriteAddress();
}

static bool IsStencilCopy(const AmdGpu::Regs& regs) {
    const bool forced = regs.depth_render_override.force_stencil_dirty &&
                        regs.depth_render_override.force_stencil_valid;
    const bool decompress = regs.depth_render_control.stencil_compress_disable;
    return (forced || decompress) && regs.depth_buffer.StencilValid() &&
           regs.depth_buffer.StencilWriteValid() &&
           regs.depth_buffer.StencilAddress() != regs.depth_buffer.StencilWriteAddress();
}

static void LogDecompressDraw(const AmdGpu::Regs& regs) {
    if (regs.depth_buffer.DepthValid() &&
        regs.depth_buffer.DepthAddress() != regs.depth_buffer.DepthWriteAddress()) {
        static int split = 0;
        if (split < 16) {
            ++split;
            std::printf("DB split read/write: z %#llx -> %#llx, cb mode %d, db_render %#x, "
                        "override %#x, z en %d wr %d\n",
                        (unsigned long long)regs.depth_buffer.DepthAddress(),
                        (unsigned long long)regs.depth_buffer.DepthWriteAddress(),
                        (int)regs.color_control.mode,
                        *reinterpret_cast<const u32*>(&regs.depth_render_control),
                        *reinterpret_cast<const u32*>(&regs.depth_render_override),
                        (int)regs.depth_control.depth_enable,
                        (int)regs.depth_control.depth_write_enable);
        }
    }
    if (regs.depth_render_control.depth_compress_disable ||
        regs.depth_render_control.stencil_compress_disable) {
        static int seen = 0;
        if (seen < 16) {
            ++seen;
            std::printf("DB decompress draw: cb mode %d, z fmt %d s fmt %d, z %#llx -> %#llx, "
                        "s %#llx -> %#llx, override %#x\n",
                        (int)regs.color_control.mode, (int)regs.depth_buffer.z_info.format,
                        (int)regs.depth_buffer.stencil_info.format,
                        (unsigned long long)regs.depth_buffer.DepthAddress(),
                        (unsigned long long)regs.depth_buffer.DepthWriteAddress(),
                        (unsigned long long)regs.depth_buffer.StencilAddress(),
                        (unsigned long long)regs.depth_buffer.StencilWriteAddress(),
                        *reinterpret_cast<const u32*>(&regs.depth_render_override));
        }
    }
}

bool Rasterizer::FilterDraw() {
    const auto& regs = Regs();
    if (regs.color_control.mode == AmdGpu::ColorControl::OperationMode::EliminateFastClear) {
        // Clears the render target if FCE is launched before any draws
        EliminateFastClear();
        return false;
    }
    if (regs.color_control.mode == AmdGpu::ColorControl::OperationMode::FmaskDecompress) {
        // TODO: check for a valid MRT1 to promote the draw to the resolve pass.
        LOG_TRACE(Render_Vulkan, "FMask decompression pass skipped");
        ScopedMarkerInsert("FmaskDecompress");
        EliminateFastClear();
        return false;
    }
    if (regs.color_control.mode == AmdGpu::ColorControl::OperationMode::Resolve) {
        LOG_TRACE(Render_Vulkan, "Resolve pass");
        Resolve();
        return false;
    }
    if (regs.primitive_type == AmdGpu::PrimitiveType::None) {
        LOG_TRACE(Render_Vulkan, "Primitive type 'None' skipped");
        ScopedMarkerInsert("PrimitiveTypeNone");
        return false;
    }

    const bool cb_disabled =
        regs.color_control.mode == AmdGpu::ColorControl::OperationMode::Disable;
    const auto depth_copy = IsDepthCopy(regs);
    const auto stencil_copy = IsStencilCopy(regs);
    LogDecompressDraw(regs);
    if (cb_disabled && (depth_copy || stencil_copy)) {
        static int logged = 0;
        if (logged < 8) {
            ++logged;
            std::printf("DepthStencilCopy: depth %d stencil %d, z %#llx -> %#llx, s %#llx -> %#llx, "
                        "db_render %#x\n",
                        depth_copy, stencil_copy,
                        (unsigned long long)regs.depth_buffer.DepthAddress(),
                        (unsigned long long)regs.depth_buffer.DepthWriteAddress(),
                        (unsigned long long)regs.depth_buffer.StencilAddress(),
                        (unsigned long long)regs.depth_buffer.StencilWriteAddress(),
                        *reinterpret_cast<const u32*>(&regs.depth_render_control));
        }
        // Games may disable color buffer and enable force depth/stencil dirty and valid to
        // do a copy from one depth-stencil surface to another, without a pixel shader.
        // We need to detect this case and perform the copy, otherwise it will have no effect.
        LOG_TRACE(Render_Vulkan, "Performing depth-stencil override copy");
        DepthStencilCopy(depth_copy, stencil_copy);
        return false;
    }

    return true;
}

template <typename... Parts>
VideoCore::ImageId Rasterizer::FindTargetMemoized(VideoCore::TextureCache::ImageDesc& desc,
                                                  LastTarget& last, auto&& make_desc,
                                                  const Parts&... parts) {
    static_assert((sizeof(Parts) + ...) <= 256, "target memo key too large");
    std::array<u8, 256> key{};
    u32 key_size = 0;
    const auto append = [&](const auto& part) {
        std::memcpy(key.data() + key_size, &part, sizeof(part));
        key_size += sizeof(part);
    };
    (append(parts), ...);
    const u64 generation = texture_cache.RegistryGeneration();
    const bool memo_enabled = !SanctuaryToggle::Disabled(SanctuaryToggle::TextureBindingMemo);
    if (memo_enabled && last.generation == generation && last.key_size == key_size &&
        std::memcmp(last.key.data(), key.data(), key_size) == 0) {
        texture_cache.MarkFound(last.image_id);
        return last.image_id;
    }
    const auto remember = [&](VideoCore::ImageId image_id) {
        last.key = key;
        last.key_size = key_size;
        last.generation = generation;
        last.image_id = image_id;
    };
    u64 hash = 0xCBF29CE484222325ull;
    for (u32 i = 0; i < key_size; i += 8) {
        u64 word;
        std::memcpy(&word, key.data() + i, 8);
        hash = (hash ^ word) * 0x100000001B3ull;
        hash ^= hash >> 29;
    }
    auto& memo = target_memo[hash % target_memo.size()];
    if (memo.generation == generation && memo.key_size == key_size &&
        std::memcmp(memo.key.data(), key.data(), key_size) == 0 && memo_enabled) {
        desc = memo.desc;
        texture_cache.MarkFound(memo.image_id);
        remember(memo.image_id);
        return memo.image_id;
    }
    make_desc();
    const VideoCore::ImageId image_id = texture_cache.FindImage(desc);
    if (generation == texture_cache.RegistryGeneration()) {
        memo.key = key;
        memo.key_size = key_size;
        memo.generation = generation;
        memo.image_id = image_id;
        memo.desc = desc;
        remember(image_id);
    } else {
        last.generation = ~0ULL;
    }
    return image_id;
}

float Rasterizer::Dw8DepthScale() {
    const auto& regs = Regs();
    return regs.viewport_control.zscale_enable ? regs.viewports[0].zscale : 1.0f;
}

float Rasterizer::Dw8DepthOffset() {
    const auto& regs = Regs();
    return regs.viewport_control.zoffset_enable ? regs.viewports[0].zoffset : 0.0f;
}

/// sanctuary (#21 bisect): a comma separated list of 16-digit shader hashes in `variable`.
static std::vector<u64> HashList(const char* variable) {
    std::vector<u64> out;
    if (const char* v = std::getenv(variable)) {
        for (const char* p = v; *p;) {
            char* end = nullptr;
            const u64 hash = std::strtoull(p, &end, 16);
            if (end == p) {
                break; // not a number: stop rather than loop
            }
            if (hash != 0) {
                out.push_back(hash);
            }
            p = *end == ',' ? end + 1 : end;
        }
        if (!out.empty()) {
            std::printf("DW8XL (#21): %s keeps %zu shader(s) off the jitter\n", variable,
                        out.size());
        }
    }
    return out;
}

static const std::vector<u64>& NoJitterPs() {
    static const std::vector<u64> list = HashList("SANCTUARY_NO_JITTER_PS");
    return list;
}

static const std::vector<u64>& NoJitterVs() {
    static const std::vector<u64> list = HashList("SANCTUARY_NO_JITTER_VS");
    return list;
}

// sanctuary (GitHub #41): DW8XL's own screen-space AO. One full-screen draw samples the lighting
// (RGBA16F), the linear depth (R32F), the normals (RGBA8) and a 4x4 RGBA8 rotation texture over
// the whole screen, and writes lighting x AO to an RGBA16F target; the next draw copies that
// target back into the lighting. The rotation texture is stretched over the screen (no tiling by
// screen size) and decoded as 0.5n-1, so every pixel offsets its depth samples the same way and
// a faint copy of each character's outline shows beside it; Dw8AoNoisePass gives each
// pixel of a 2x2 quad its own rotation and averages the quad instead. With the menu's "Game ambient occlusion" off both draws are skipped:
// the lighting keeps its value without the AO.
bool Rasterizer::Dw8GameAoDraw(const GraphicsPipeline* pipeline) {
    if (!Dw8Layout() || Regs().num_indices != 4) {
        return false;
    }
    const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
    if (!ps) {
        return false;
    }
    const VAddr target = Regs().color_buffers[0] ? Regs().color_buffers[0].Address() : 0;
    const bool enabled = SanctuarySettings::Get().game_ao.load(std::memory_order_relaxed);
    if (ps->images.size() == 1) {
        // The copy back into the lighting, right after a skipped AO draw.
        const VAddr skipped = dw8_ao_skipped_target;
        dw8_ao_skipped_target = 0;
        return skipped && ps->images[0].GetSharp(*ps).Address() == skipped;
    }
    dw8_ao_skipped_target = 0;
    if (enabled || ps->images.size() != 4 || !target) {
        return false;
    }
    bool rotation = false, depth = false, half_float = false, rgba8_full = false;
    u32 width = 0, height = 0;
    for (const auto& image : ps->images) {
        const auto sharp = image.GetSharp(*ps);
        const u32 w = u32(sharp.width) + 1, h = u32(sharp.height) + 1;
        const auto fmt = sharp.GetDataFmt();
        if (w == 4 && h == 4 && fmt == AmdGpu::DataFormat::Format8_8_8_8) {
            rotation = true;
            continue;
        }
        if (width == 0) {
            width = w;
            height = h;
        } else if (w != width || h != height) {
            return false;
        }
        depth |= fmt == AmdGpu::DataFormat::Format32;
        half_float |= fmt == AmdGpu::DataFormat::Format16_16_16_16;
        rgba8_full |= fmt == AmdGpu::DataFormat::Format8_8_8_8;
    }
    if (!rotation || !depth || !half_float || !rgba8_full || width < 64 || height < 64) {
        return false;
    }
    dw8_ao_skipped_target = target;
    return true;
}

// sanctuary (GitHub #42): DW8XL draws its shadow casters into one 2048x4096 depth target without
// colour targets, about 400 draws in a battle, most of them small (distant soldiers' low-detail
// models, props). Medium/low shadow detail leaves casters under 500/1500 indices out: both draw
// threads skip them and the GPU draws less. The full-screen clears of that target (3-4 indices)
// stay. Checked before the pipeline lookup, so a skipped draw costs almost nothing.
bool Rasterizer::Dw8ShadowSkip() const {
    const int level = SanctuarySettings::Get().shadow_detail.load(std::memory_order_relaxed);
    if (level <= 0 || !Dw8Layout()) {
        return false;
    }
    const auto& regs = Regs();
    const u32 indices = regs.num_indices;
    if (indices <= 6 || indices >= (level == 1 ? 500u : 1500u) || regs.color_buffers[0] ||
        !regs.depth_control.depth_write_enable) {
        return false;
    }
    const auto& db = regs.depth_buffer;
    return db.DepthValid() && db.Pitch() == 2048 && db.Height() >= 4096;
}

// sanctuary (GitHub #51): SANCTUARY_CAMERA_LOG=<file> writes the camera the game gives its sun light
// pass (ps 19e86724f4b34677: right/up/back axes and the position, floats 84..98), one line per
// frame with the flip number and the time, to tell a moving game camera from uneven frames.
static constexpr u64 Dw8SunShader = 0x19e86724f4b34677ULL;
static const char* const camera_log_path = std::getenv("SANCTUARY_CAMERA_LOG");

static void LogDw8Camera(const float* data) {
    static std::FILE* const file = std::fopen(camera_log_path, "w");
    static u64 last_flip = ~u64(0);
    const u64 flip = FrameCapture::Flips();
    if (!file || flip == last_flip) {
        return;
    }
    last_flip = flip;
    const double ms = std::chrono::duration<double, std::milli>(
                          std::chrono::steady_clock::now().time_since_epoch())
                          .count();
    std::fprintf(file, "%llu,%.3f", static_cast<unsigned long long>(flip), ms);
    for (int i = 84; i < 99; ++i) {
        std::fprintf(file, ",%.9g", data[i]);
    }
    std::fputc('\n', file);
    static u32 lines = 0;
    if (++lines % 60 == 0) {
        std::fflush(file);
    }
}

bool Rasterizer::Dw8Jittered(const GraphicsPipeline* pipeline) {
    // sanctuary (#21 bisect): SANCTUARY_NO_JITTER_PS=<ps,...> / SANCTUARY_NO_JITTER_VS=<vs,...>
    // exclude a shader from the sub-pixel jitter without a rebuild, to find the pass whose jitter
    // makes the ground shadow edge flicker: bisect by pass (each pass has its own vertex shader),
    // then by draw. Checked first: it has to override even the G-buffer rule.
    if (pipeline && (!NoJitterPs().empty() || !NoJitterVs().empty())) {
        const auto stages = pipeline->GetStages();
        const Shader::Info* ps = stages[u32(Shader::SwStage::Fragment)];
        const Shader::Info* vs = stages[u32(Shader::SwStage::Vertex)];
        const auto listed = [](const std::vector<u64>& list, const Shader::Info* stage) {
            return stage && std::find(list.begin(), list.end(), stage->pgm_hash) != list.end();
        };
        const bool ps_off = listed(NoJitterPs(), ps);
        if (ps_off || listed(NoJitterVs(), vs)) {
            const std::pair<u64, u64> pair{ps ? ps->pgm_hash : 0, vs ? vs->pgm_hash : 0};
            if (no_jitter_logged.size() < 24 &&
                std::find(no_jitter_logged.begin(), no_jitter_logged.end(), pair) ==
                    no_jitter_logged.end()) {
                no_jitter_logged.push_back(pair);
                std::printf("DW8XL (#21): no jitter for ps %016llx vs %016llx%s\n",
                            static_cast<unsigned long long>(pair.first),
                            static_cast<unsigned long long>(pair.second),
                            ps_off ? " (pixel shader listed)" : " (vertex shader listed)");
            }
            return false;
        }
    }
    // DW8XL: geometry that writes the scene depth or is opaque (G-buffer, material pass, the
    // second geometry layer) is jittered; blended effects without depth writes are not: they
    // have no motion of their own and their edges crawled when jittered.
    if (!Dw8Layout() || gbuffer_draw) {
        return true;
    }
    const auto& regs = Regs();
    const bool blended = regs.blend_control[0].enable && !regs.color_buffers[0].info.blend_bypass;
    if (blended && !regs.depth_control.depth_write_enable) {
        // sanctuary (#21): the light volume. Blended geometry drawn with the scene depth into the
        // lighting targets (2 RGBA16F, not the scene color), one pass per light: its silhouette is
        // depth tested against the jittered scene depth. Left unjittered it puts the edge between
        // lit and shadowed ground on a different sub-pixel than the geometry that casts it, and
        // the upscaler cannot accumulate that edge: it flickered on the ground. The scene color
        // (blended effects drawn on the finished frame) keeps the old rule.
        // Off by default: SANCTUARY_JITTER_LIGHTS=1 turns it on.
        if (SanctuarySettings::Get().jitter_lights.load(std::memory_order_relaxed) &&
            (regs.num_indices > 6 || regs.num_instances.NumInstances() > 1) &&
            cb_descs[0].first && cb_descs[0].first != upscaler->SceneColor()) {
            return true;
        }
    }
    return regs.depth_control.depth_write_enable || !blended ||
           SanctuarySettings::Get().jitter_effects.load(std::memory_order_relaxed);
}

void Rasterizer::NoteDisplayDraw(u64 vs_hash) {
    const auto& regs = Regs();
    if (!regs.color_buffers[0] || regs.color_buffers[0].Address() != last_display_buffer) {
        return;
    }
    // DW8XL: the display buffer is cleared, then the tonemap draws the frame into it, then the
    // HUD (vertex shader 0c2125dfca8dd184): the HUD-less frame is the buffer before that.
    if (Dw8Layout()) {
        ++display_draws;
        if (!display_image) {
            display_image = cb_descs[0].first;
        }
        if (vs_hash != 0x0c2125dfca8dd184ULL || dw8_hudless_taken || !display_image) {
            return;
        }
        dw8_hudless_taken = true;
        display_draws = 1; // below: the capture of display_image
    }
    // Diablo III: the display copy, then the HUD (its first draw only clears the HUD depth).
    if (++display_draws == 1) {
        display_image = cb_descs[0].first;
        return;
    }
    if (display_draws != 2) {
        return;
    }
    TemporalUpscaler::Display host{};
    if (upscaler->DisplayHostImage(last_display_buffer, host)) {
        frame_generation->CaptureHudless(last_display_buffer, host.image, vk::ImageLayout::eGeneral,
                                         host.format, host.width, host.height);
    } else if (display_image) {
        auto& image = texture_cache.GetImage(display_image);
        // An output above the guest frame (2K/4K): the frame is in the display buffer's proxy,
        // which the presenter shows (SceneTargets::DisplayProxy); the HUD draws over it next.
        if (scene_targets->ProxyCurrent(image) &&
            scene_targets->ProxySize(image).width > image.info.size.width) {
            const auto proxy = scene_targets->Read(display_image, cb_descs[0].second.view_info,
                                                   vk::PipelineStageFlagBits2::eTransfer,
                                                   vk::AccessFlagBits2::eTransferRead);
            frame_generation->CaptureHudless(last_display_buffer, proxy.image, proxy.layout,
                                             image.info.pixel_format, proxy.extent.width,
                                             proxy.extent.height);
            return;
        }
        scheduler.EndRendering();
        runtime.Transit(&image, vk::ImageLayout::eTransferSrcOptimal,
                        vk::PipelineStageFlagBits2::eTransfer, vk::AccessFlagBits2::eTransferRead);
        runtime.FlushBarriers();
        frame_generation->CaptureHudless(last_display_buffer, image.GetImage(),
                                         vk::ImageLayout::eTransferSrcOptimal,
                                         image.info.pixel_format, image.info.size.width,
                                         image.info.size.height);
    }
}

static const std::vector<u64>& WatchedTargets() {
    static const std::vector<u64> watched = [] {
        std::vector<u64> list;
        if (const char* v = std::getenv("SANCTUARY_LOG_TARGETS")) {
            for (const char* c = v; *c;) {
                char* end = nullptr;
                const u64 a = std::strtoull(c, &end, 16);
                if (end == c) {
                    ++c;
                    continue;
                }
                list.push_back(a);
                c = end;
            }
            std::printf("DW8XL (#20): logging draws into %zu target(s)\n", list.size());
        }
        return list;
    }();
    return watched;
}

// sanctuary (GitHub #20): with SANCTUARY_LOG_TARGETS, the images a draw into a watched target
// samples (one line per target/image pair, capped).
static void LogWatchedSample(const AmdGpu::Regs& regs, const VideoCore::ImageInfo& info,
                             vk::Format view_format) {
    const auto& watched = WatchedTargets();
    if (watched.empty() || !regs.color_buffers[0] ||
        std::find(watched.begin(), watched.end(), regs.color_buffers[0].Address()) ==
            watched.end()) {
        return;
    }
    static std::vector<std::pair<u64, u64>> seen;
    const std::pair<u64, u64> key{regs.color_buffers[0].Address(), info.guest_address};
    if (seen.size() >= 64 || std::find(seen.begin(), seen.end(), key) != seen.end()) {
        return;
    }
    seen.push_back(key);
    std::printf("DW8XL (#20): target %llx samples %llx %s (view %s) %ux%u mips %u\n",
                (unsigned long long)key.first, (unsigned long long)key.second,
                vk::to_string(info.pixel_format).c_str(), vk::to_string(view_format).c_str(),
                info.size.width, info.size.height, info.resources.levels);
}

void Rasterizer::PrepareRenderState(const GraphicsPipeline* pipeline) {
    // Prefetch render targets to handle overlaps with bound textures (e.g. mipgen)
    const auto& key = pipeline->GetGraphicsKey();
    const auto& regs = Regs();
    if (regs.color_control.degamma_enable) {
        LOG_WARNING(Render_Vulkan, "Color buffers require gamma correction");
    }

    const bool skip_cb_binding =
        regs.color_control.mode == AmdGpu::ColorControl::OperationMode::Disable;
    for (s32 cb = 0; cb < std::bit_width(key.mrt_mask); ++cb) {
        auto& [image_id, desc] = cb_descs[cb];
        const auto& col_buf = regs.color_buffers[cb];
        const u32 target_mask = regs.color_target_mask.GetMask(cb);
        if (skip_cb_binding || !col_buf || !target_mask || (key.mrt_mask & (1 << cb)) == 0) {
            image_id = {};
            continue;
        }
        const auto& hint = CbExtent(cb);
        const u32 tag = 1;
        image_id = bound_images.emplace_back(FindTargetMemoized(
            desc, last_targets[cb], [&] { std::construct_at(&desc, col_buf, hint); }, tag,
            col_buf, hint));
        auto& image = texture_cache.GetImage(image_id);
        image.binding.is_target = 1u;
    }

    // sanctuary (GitHub #20): SANCTUARY_LOG_TARGETS=<hex addr,...> logs every distinct draw
    // (shaders, blend, format) into those colour targets, with the time since start, to find the
    // pass that renders the dark loading portrait. Capped at 200 lines.
    {
        const std::vector<u64>& watched = WatchedTargets();
        static std::vector<std::array<u64, 4>> seen;
        static const auto start = std::chrono::steady_clock::now();
        if (!watched.empty() && seen.size() < 200) {
            for (u32 cb = 0; cb < u32(std::size(regs.color_buffers)); ++cb) {
                const auto& col = regs.color_buffers[cb];
                if (!col || std::find(watched.begin(), watched.end(), col.Address()) ==
                                watched.end()) {
                    continue;
                }
                const auto* vs = pipeline->GetStages()[u32(Shader::SwStage::Vertex)];
                const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
                const u64 vh = vs ? vs->pgm_hash : 0;
                const u64 ph = ps ? ps->pgm_hash : 0;
                u32 blend = 0;
                std::memcpy(&blend, &regs.blend_control[cb], sizeof(blend));
                const std::array<u64, 4> key{col.Address() ^ cb, vh, ph,
                                             blend | (u64(regs.color_target_mask.raw) << 32)};
                if (std::find(seen.begin(), seen.end(), key) != seen.end()) {
                    break;
                }
                seen.push_back(key);
                const double t = std::chrono::duration<double>(
                                     std::chrono::steady_clock::now() - start).count();
                std::printf("DW8XL (#20): t=%.2f target %llx mrt%u fmt %u/%u vs %016llx ps "
                            "%016llx blend %08x (en %u src %u dst %u func %u) mask %08x "
                            "bypass %u indices %u zwrite %u exp %u alpha %u %u/%u/%u\n",
                            t, (unsigned long long)col.Address(), cb,
                            u32(col.GetDataFmt()), u32(col.GetNumberFmt()),
                            (unsigned long long)vh, (unsigned long long)ph, blend,
                            u32(regs.blend_control[cb].enable),
                            u32(regs.blend_control[cb].color_src_factor),
                            u32(regs.blend_control[cb].color_dst_factor),
                            u32(regs.blend_control[cb].color_func), regs.color_target_mask.raw,
                            u32(col.info.blend_bypass), regs.num_indices,
                            u32(regs.depth_control.depth_write_enable),
                            u32(pipeline->GetGraphicsKey().color_buffers[cb].export_format),
                            u32(regs.blend_control[cb].separate_alpha_blend),
                            u32(regs.blend_control[cb].alpha_src_factor),
                            u32(regs.blend_control[cb].alpha_dst_factor),
                            u32(regs.blend_control[cb].alpha_func));
                break;
            }
        }
    }

    if (frame_generation->Enabled()) {
        const auto* vs = pipeline->GetStages()[u32(Shader::SwStage::Vertex)];
        NoteDisplayDraw(vs ? vs->pgm_hash : 0);
    }

    if (GetEffectiveDepthStencilState(regs).needs_attachment) {
        const auto htile_address = regs.depth_htile_data_base.GetAddress();
        const auto& hint = DbExtent();
        auto& [image_id, desc] = db_desc;
        const u32 tag = 2;
        image_id = bound_images.emplace_back(FindTargetMemoized(
            desc, last_targets[AmdGpu::NUM_COLOR_BUFFERS],
            [&] {
                std::construct_at(&desc, regs.depth_buffer, regs.depth_view, regs.depth_control,
                                  htile_address, hint);
            },
            tag, regs.depth_buffer, regs.depth_view, regs.depth_control, htile_address, hint));
        auto& image = texture_cache.GetImage(image_id);
        image.binding.is_target = 1u;
    } else {
        db_desc.first = {};
    }
    // sanctuary: the G-buffer pass (5+ color targets) holds the scene depth, and its constants the
    // main camera (shadow passes bind the same layout with the light's camera).
    gbuffer_draw = camera_motion->Enabled() && std::popcount(key.mrt_mask) >= 5 && db_desc.first;
    // DW8XL: its G-buffer has three targets, with the active scene depth.
    if (Dw8Layout()) {
        gbuffer_draw = false;
        if (std::popcount(key.mrt_mask & ~(1u << Shader::MotionVectors::Output)) == 3 &&
            db_desc.first) {
            const auto& depth = texture_cache.GetImage(db_desc.first);
            const bool scene = SceneResolution::Size{depth.info.size.width, depth.info.size.height} ==
                                   scene_targets->Geometry().guest &&
                               depth.info.guest_samples == 1;
            gbuffer_draw = scene && camera_motion->Enabled();
            if (scene) {
                last_gbuffer_flip = FrameCapture::Flips();
            }
        }
    }
    if (gbuffer_draw) {
        camera_motion->OnGBufferPass(db_desc.first);
    }
    // sanctuary: Diablo III copies its 2-sample scene depth to a single-sample target of the
    // render size (a depth-only full-screen draw writing depth) after the opaque pass.
    if (camera_motion->Enabled() && db_desc.first && key.mrt_mask == 0 &&
        Regs().depth_control.depth_write_enable && Regs().num_indices <= 6) {
        const auto& depth = texture_cache.GetImage(db_desc.first);
        if (depth.info.guest_samples == 1) {
            camera_motion->OnSceneDepthCopy(db_desc.first, depth.info.size.width,
                                            depth.info.size.height);
            upscaler->OnD3SceneDepthCopy();
        }
    }
    if (upscaler->Enabled() && cb_descs[0].first) {
        upscaler->OnColorTarget(cb_descs[0].first);
    }
    if (upscaler->Enabled()) {
        upscaler->OnD3Target(cb_descs[0].first);
    }
    // sanctuary: Diablo III draws its lit scene into a 10-bit target with the scene depth: a
    // frame with a 3D scene (the upscaler then runs at its display copy).
    if (upscaler->Enabled() && cb_descs[0].first && db_desc.first &&
        db_desc.first == camera_motion->GeometryDepth() && std::popcount(key.mrt_mask) == 1 &&
        texture_cache.GetImage(cb_descs[0].first).info.pixel_format ==
            vk::Format::eA2B10G10R10UnormPack32) {
        upscaler->OnGeometryColor(cb_descs[0].first);
        // Diablo III's dynamic resolution draws the scene in the top-left part of its targets.
        if (const auto& vp = regs.viewports[0];
            std::abs(vp.xoffset - std::abs(vp.xscale)) < 0.5f &&
            std::abs(vp.yoffset - std::abs(vp.yscale)) < 0.5f) {
            camera_motion->SetSceneViewport(u32(std::abs(vp.xscale) * 2.0f + 0.5f),
                                            u32(std::abs(vp.yscale) * 2.0f + 0.5f));
        }
        // Additive blending (one as destination factor): fire, glows, spells. The first one
        // after the depth copy keeps the scene for the reactive mask.
        const auto& blend = regs.blend_control[0];
        if (blend.enable && !regs.color_buffers[0].info.blend_bypass &&
            blend.color_dst_factor == AmdGpu::BlendControl::BlendFactor::One &&
            !regs.depth_control.depth_write_enable) {
            upscaler->OnD3AdditiveDraw();
        }
    }
    // sanctuary: scene color: a full-size RGBA16F target drawn with the scene depth.
    // GitHub #15: followed without an upscaler as well when the scene-color clean-up is on (its
    // calls that need a running upscaler check Active() themselves).
    if ((upscaler->Enabled() || upscaler->SanitizeOn()) && db_desc.first &&
        db_desc.first == camera_motion->Depth() && cb_descs[0].first &&
        std::popcount(key.mrt_mask) <= 2) {
        const auto& color = texture_cache.GetImage(cb_descs[0].first);
        const auto& depth = texture_cache.GetImage(db_desc.first);
        // DW8XL: the material pass (one target); not its 2-target pass with the same depth
        // nor a quad into another RGBA16F target.
        const bool dw8_scene = !Dw8Layout() ||
                               (std::popcount(key.mrt_mask) == 1 &&
                                (regs.num_indices > 6 || regs.num_instances.NumInstances() > 1));
        if (dw8_scene && color.info.pixel_format == vk::Format::eR16G16B16A16Sfloat &&
            color.info.size.width == depth.info.size.width &&
            color.info.size.height == depth.info.size.height) {
            upscaler->OnSceneColor(cb_descs[0].first);
            scene_targets->SetSceneColor(cb_descs[0].first);
            // Blended geometry without depth writes (not full-screen passes): transparents and
            // effects start. Blended layers writing depth (decals, wet/blood ground) are
            // surfaces and stay in the history.
            if (regs.blend_control[0].enable && !regs.color_buffers[0].info.blend_bypass &&
                !regs.depth_control.depth_write_enable &&
                (regs.num_indices > 6 || regs.num_instances.NumInstances() > 1)) {
                upscaler->OnBlendedSceneDraw();
            } else if (regs.num_indices <= 6 && regs.num_instances.NumInstances() <= 1) {
                // A full-screen pass over the scene (the fog composite): the transparents are in.
                upscaler->OnSceneComposite();
            }
        }
    }
}

static std::pair<u32, u32> GetDrawOffsets(
    const AmdGpu::Regs& regs, const Shader::Info& info,
    const std::optional<Shader::Gcn::FetchShaderData>& fetch_shader) {
    u32 vertex_offset = regs.index_offset;
    u32 instance_offset = 0;
    if (fetch_shader) {
        if (vertex_offset == 0 && fetch_shader->vertex_offset_sgpr != -1) {
            vertex_offset = info.UserData()[fetch_shader->vertex_offset_sgpr];
        }
        if (fetch_shader->instance_offset_sgpr != -1) {
            instance_offset = info.UserData()[fetch_shader->instance_offset_sgpr];
        }
    }
    return {vertex_offset, instance_offset};
}

void Rasterizer::EliminateFastClear() {
    auto& col_buf = Regs().color_buffers[0];
    if (!col_buf || !col_buf.info.fast_clear) {
        return;
    }
    VideoCore::TextureCache::ImageDesc desc(col_buf, CbExtent(0));
    const auto image_id = texture_cache.FindImage(desc);
    const auto& image_view = texture_cache.FindRenderTarget(image_id, desc);
    if (!texture_cache.IsMetaCleared(col_buf.CmaskAddress(), col_buf.view.slice_start)) {
        return;
    }
    for (u32 slice = col_buf.view.slice_start; slice <= col_buf.view.slice_max; ++slice) {
        texture_cache.TouchMeta(col_buf.CmaskAddress(), slice, false);
    }
    auto& image = texture_cache.GetImage(image_id);
    const auto clear_value = LiverpoolToVK::ColorBufferClearValue(col_buf);

    ScopeMarkerBegin(fmt::format("EliminateFastClear:MRT={:#x}:M={:#x}", col_buf.Address(),
                                 col_buf.CmaskAddress()));
    runtime.ClearImage(&image, desc.view_info.range, clear_value);
    ScopeMarkerEnd();
}

// sanctuary: two-stage draw pipeline (vk_draw_pipe.h). Packet layout, 8-byte aligned parts:
// DrawPacket, u16 block indices, u32 block words (RegDirty::BlockWords each), then per stage a
// PacketStage with its user data and flattened user data, then (verification) the full file.
namespace {
enum class PacketKind : u32 { Draw, Task, Dispatch, Special, Indirect, IndirectDispatch };
struct TaskPacket {
    PacketKind kind;
    u32 size;
    Rasterizer::OrderedTask task;
};
struct DrawPacket {
    PacketKind kind;
    const Pipeline* pipeline;
    const PreparedDraw* prepared;
    u32 index_offset;
    u8 is_indexed;
    u8 regs_reset;
    u16 num_blocks;
    u32 num_stages;
    u32 verify;
    std::array<AmdGpu::CbDbExtent, AmdGpu::NUM_COLOR_BUFFERS> cb_extent;
    AmdGpu::CbDbExtent db_extent;
    u64 ring_end; ///< constant ring position after this packet's copies
};
struct PacketStage {
    const Shader::Info* info;
    VAddr pgm_base;
    u32 ud_size;
    u32 flat_size;
    u32 num_ring;
    u32 pad;
};
constexpr u32 AlignPacket(u32 size) {
    return (size + 7) & ~7u;
}
u32 VerifyInterval() {
    static const u32 interval = [] {
        const char* env = std::getenv("SANCTUARY_PIPE_VERIFY");
        return env ? static_cast<u32>(std::strtoul(env, nullptr, 10)) : 0u;
    }();
    return interval;
}
} // namespace

bool Rasterizer::DrawPipeWanted() {
    const char* env = std::getenv("SANCTUARY_DRAW_PIPE");
    if (env && env[0]) {
        return env[0] == '1';
    }
    // Stage B spins while draws flow. Measured ahead with 16 threads (+19%), with 4 cores /
    // 8 threads (taskset, Steam Deck-like: +18%) and with 4 cores / 4 threads (DW8XL, crowded
    // battle, SANCTUARY_CPU_AFFINITY=55: 45 -> 50 FPS at 2700 draws, even at 4000).
    return SanctuaryThreads::Available() >= 4;
}

bool Rasterizer::UseDrawPipe() const {
    return draw_pipe && !host_markers_enabled && !SanctuaryToggle::Disabled(SanctuaryToggle::DrawPipeline);
}

bool Rasterizer::OnStageA() const {
#ifdef _WIN32
    // sanctuary (Windows): libc++ compares std::thread::id through winpthreads' pthread_equal,
    // which asks the kernel (GetThreadId) for both threads: two system calls per check, many
    // per draw. The numeric thread id comes from the TEB.
    return static_cast<u32>(gettid()) == liverpool->GetGpuCommandProcessorThreadId();
#else
    return std::this_thread::get_id() == liverpool->GetGpuCommandProcessorThread();
#endif
}

namespace {
/// Stage A: cycles waited per drain site (SANCTUARY_FRAME_STATS), keyed by function name and line.
std::unordered_map<const char*, std::unordered_map<u32, u64>> drain_sites;
} // namespace

void Rasterizer::DrainDrawPipe(u32 reason, u32 line, const char* function) {
    if (!draw_pipe || !OnStageA()) {
        return;
    }
    static const bool stats = std::getenv("SANCTUARY_FRAME_STATS") != nullptr;
    if (!stats) {
        draw_pipe->Drain(reason);
        return;
    }
    const u64 before = draw_pipe->drain_cycles;
    draw_pipe->Drain(reason);
    if (const u64 waited = draw_pipe->drain_cycles - before) {
        drain_sites[function][line] += waited;
        CpuProfile::Add(CpuProfile::DrainWait, waited);
        if (std::strcmp(function, "OnSubmit") == 0) {
            CpuProfile::Add(CpuProfile::DrainWaitSubmit, waited);
        }
    }
}

bool Rasterizer::IsGpuSideThread() const {
    return OnStageA() || DrawPipe::OnStageB();
}

bool Rasterizer::IsGpuSideThreadId(u32 tid) const {
    // The userfaultfd thread handles the fault while the faulting thread waits: without locks
    // only if that thread owns the caches. The GPU command thread does not while the draw
    // recording thread may be running, so its faults take the locked path of guest threads.
    if (draw_pipe) {
        return tid == draw_pipe->StageBThreadId();
    }
    return tid == liverpool->GetGpuCommandProcessorThreadId();
}

void Rasterizer::NotePendingGpuWrite(VAddr address, u64 size) {
    if (!draw_pipe || !size) {
        return;
    }
    // Draws write the same buffers over and over: an entry for the range only moves on.
    const u64 position = draw_pipe->Head();
    const VAddr end = address + size;
    for (auto& write : pending_writes) {
        if (address <= write.end && write.begin <= end) {
            write.begin = std::min(write.begin, address);
            write.end = std::max(write.end, end);
            write.position = position;
            pending_min = std::min(pending_min, address);
            pending_max = std::max(pending_max, end);
            return;
        }
    }
    pending_writes.push_back({address, end, position});
    pending_min = std::min(pending_min, address);
    pending_max = std::max(pending_max, end);
}

bool Rasterizer::PendingWriteOverlaps(VAddr address, u64 size) {
    if (pending_writes.empty() || address >= pending_max || address + size <= pending_min) {
        return false;
    }
    // Now and then drop entries whose writes the recording thread has done: the bounds shrink.
    if ((++pending_checks & 63) == 0) {
        std::erase_if(pending_writes, [&](const PendingWrite& write) {
            return draw_pipe->Reached(write.position);
        });
        pending_min = ~VAddr{0};
        pending_max = 0;
        for (const auto& write : pending_writes) {
            pending_min = std::min(pending_min, write.begin);
            pending_max = std::max(pending_max, write.end);
        }
    }
    const VAddr end = address + size;
    for (const auto& write : pending_writes) {
        if (address < write.end && write.begin < end && !draw_pipe->Reached(write.position)) {
            return true;
        }
    }
    return false;
}

void Rasterizer::CollectRingBindings(const Shader::Info& stage, const PreparedDraw* prepared,
                           boost::container::static_vector<RingBinding, Shader::NUM_BUFFERS>& out) {
    const PreparedStage* prepared_stage = nullptr;
    if (prepared && !SanctuaryToggle::Disabled(SanctuaryToggle::PreparedResources)) {
        for (u32 i = 0; i < prepared->num_stages; ++i) {
            const auto& candidate = prepared->stages[i];
            if (&candidate.program->info == &stage &&
                candidate.num_buffers == stage.buffers.size()) {
                prepared_stage = &candidate;
                break;
            }
        }
    }
    const u64 alignment = std::max<u64>(instance.StorageMinAlignment(),
                                        instance.UniformMinAlignment());
    const auto copy = [&](u32 index, const void* source, VAddr address, u64 size) {
        const auto offset = constant_ring->Allocate(size, alignment);
        if (!offset) {
            return;
        }
        u8* dst = constant_ring->Data(*offset);
        if (source) {
            std::memcpy(dst, source, size);
        } else {
            memory->CopySparseMemory(address, dst, size);
        }
        constant_ring->Flush(*offset, size);
        out.push_back({index, static_cast<u32>(size), *offset, address});
    };
    for (u32 index = 0; index < stage.buffers.size(); ++index) {
        const auto& desc = stage.buffers[index];
        if (desc.IsSpecial()) {
            if (desc.buffer_type == Shader::BufferType::Flatbuf &&
                !stage.flattened_ud_buf.empty()) {
                copy(index, stage.flattened_ud_buf.data(), 0,
                     stage.flattened_ud_buf.size() * sizeof(u32));
            }
            continue;
        }
        const auto vsharp = prepared_stage ? prepared_stage->buffer_sharps[index]
                                           : desc.GetSharp(stage);
        const VAddr address = vsharp.base_address;
        if (address == 0 || vsharp.GetSize() == 0) {
            continue;
        }
        const u64 size = memory->ClampRangeSize(address, vsharp.GetSize());
        if (desc.is_written) {
            NotePendingGpuWrite(address, size);
            continue;
        }
        // The stream path of BufferCache::ObtainBuffer, taken here: small, read-only, not
        // written by the GPU (now or by work still queued for the recording thread).
        // Queued writes first: once recorded, they show up in the buffer cache's checks.
        if (size == 0 || size > VideoCore::BufferCache::STREAM_THRESHOLD ||
            PendingWriteOverlaps(address, size) || buffer_cache.IsRegionGpuModified(address, size) ||
            buffer_cache.SharedWritePending(address, size)) {
            continue;
        }
        copy(index, nullptr, address, size);
    }
}

void Rasterizer::PostDraw(const Pipeline* pipeline, const PreparedDraw* used_prepared,
                          bool is_indexed, u32 index_offset, const AmdGpu::ComputeProgram* cs,
                          const IndirectDraw* indirect) {
    auto& dirty = liverpool->pipe_dirty;
    if (!pipe_synced) {
        // Stage B has not run yet: its register copy starts as this one.
        pipe_regs = liverpool->regs;
        dirty.Clear();
        pipe_synced = true;
    }
    std::array<u16, AmdGpu::RegDirty::NumBlocks> blocks;
    u32 num_blocks = 0;
    dirty.blocks.ForEach([&](u32 block) { blocks[num_blocks++] = static_cast<u16>(block); });
    const auto stages =
        pipeline ? pipeline->GetStages() : std::span<const Shader::Info* const>{};
    // Constants: copied here into the ring, the recording thread only binds them.
    thread_local std::array<boost::container::static_vector<RingBinding, Shader::NUM_BUFFERS>,
                            Shader::MaxStageTypes>
        rings;
    u32 num_stages = 0;
    u32 size = sizeof(DrawPacket) + AlignPacket(num_blocks * sizeof(u16)) +
               num_blocks * AmdGpu::RegDirty::BlockWords * sizeof(u32);
    for (const auto* stage : stages) {
        if (stage) {
            auto& ring = rings[num_stages];
            ring.clear();
            if (constant_ring && !SanctuaryToggle::Disabled(SanctuaryToggle::ConstantRing)) {
                CpuProfile::Scope scope{CpuProfile::RingCopy};
                CollectRingBindings(*stage, used_prepared, ring);
            }
            ++num_stages;
            size += sizeof(PacketStage) +
                    AlignPacket(u32(stage->user_data.size() + stage->flattened_ud_buf.size()) *
                                sizeof(u32)) +
                    u32(ring.size() * sizeof(RingBinding));
        }
    }
    if (cs) {
        size += AlignPacket(sizeof(AmdGpu::ComputeProgram));
    }
    if (indirect) {
        size += AlignPacket(sizeof(IndirectDraw));
    }
    const u32 interval = VerifyInterval();
    const bool verify = interval && (draw_pipe->packets % interval) == 0;
    if (verify) {
        size += sizeof(AmdGpu::Regs);
    }

    u64 ring_bytes = 0;
    u8* out = [&] {
        const u64 queue_start = CpuProfile::Stamp();
        u8* const begin = draw_pipe->Begin(size);
        if (queue_start) {
            CpuProfile::Add(CpuProfile::PipeQueue, __rdtsc() - queue_start);
        }
        return begin;
    }();
    u8* const start = out;
    auto& packet = *reinterpret_cast<DrawPacket*>(out);
    packet.kind = cs         ? (indirect ? PacketKind::IndirectDispatch : PacketKind::Dispatch)
                  : indirect ? PacketKind::Indirect
                  : pipeline ? PacketKind::Draw
                             : PacketKind::Special;
    packet.pipeline = pipeline;
    packet.prepared = used_prepared;
    packet.index_offset = index_offset;
    packet.is_indexed = is_indexed;
    packet.regs_reset = dirty.reset;
    packet.num_blocks = static_cast<u16>(num_blocks);
    packet.num_stages = num_stages;
    packet.verify = verify;
    packet.cb_extent = liverpool->last_cb_extent;
    packet.db_extent = liverpool->last_db_extent;
    packet.ring_end = constant_ring ? constant_ring->Position() : 0;
    out += sizeof(DrawPacket);
    std::memcpy(out, blocks.data(), num_blocks * sizeof(u16));
    out += AlignPacket(num_blocks * sizeof(u16));
    {
        const u64 reg_start = CpuProfile::Stamp();
        for (u32 i = 0; i < num_blocks; ++i) {
            std::memcpy(out,
                        liverpool->regs.reg_array.data() + blocks[i] * AmdGpu::RegDirty::BlockWords,
                        AmdGpu::RegDirty::BlockWords * sizeof(u32));
            out += AmdGpu::RegDirty::BlockWords * sizeof(u32);
        }
        if (reg_start) {
            CpuProfile::Add(CpuProfile::RegCopy, __rdtsc() - reg_start);
        }
    }
    u32 stage_index = 0;
    for (const auto* stage : stages) {
        if (!stage) {
            continue;
        }
        const auto& ring = rings[stage_index++];
        auto& header = *reinterpret_cast<PacketStage*>(out);
        header = {stage,
                  stage->pgm_base,
                  static_cast<u32>(stage->user_data.size()),
                  static_cast<u32>(stage->flattened_ud_buf.size()),
                  static_cast<u32>(ring.size()),
                  0};
        out += sizeof(PacketStage);
        std::memcpy(out, ring.data(), ring.size() * sizeof(RingBinding));
        out += ring.size() * sizeof(RingBinding);
        ring_bytes += ring.size() * sizeof(RingBinding);
        const u64 user_start = CpuProfile::Stamp();
        std::memcpy(out, stage->user_data.data(), stage->user_data.size_bytes());
        std::memcpy(out + stage->user_data.size_bytes(), stage->flattened_ud_buf.data(),
                    stage->flattened_ud_buf.size() * sizeof(u32));
        out += AlignPacket(u32(stage->user_data.size() + stage->flattened_ud_buf.size()) *
                           sizeof(u32));
        if (user_start) {
            CpuProfile::Add(CpuProfile::UserCopy, __rdtsc() - user_start);
        }
    }
    if (cs) {
        std::memcpy(out, cs, sizeof(AmdGpu::ComputeProgram));
        out += AlignPacket(sizeof(AmdGpu::ComputeProgram));
    }
    if (indirect) {
        std::memcpy(out, indirect, sizeof(IndirectDraw));
        out += AlignPacket(sizeof(IndirectDraw));
    }
    if (verify) {
        std::memcpy(out, &liverpool->regs, sizeof(AmdGpu::Regs));
        out += sizeof(AmdGpu::Regs);
    }
    dirty.Clear();
    {
        const u64 queue_start = CpuProfile::Stamp();
        draw_pipe->Commit(static_cast<u32>(out - start));
        if (queue_start) {
            CpuProfile::Add(CpuProfile::PipeQueue, __rdtsc() - queue_start);
        }
    }
    if (CpuProfile::Enabled()) {
        CpuProfile::Add(CpuProfile::PacketBytes, static_cast<u64>(out - start));
        CpuProfile::Add(CpuProfile::RegBytes, u64{num_blocks} * AmdGpu::RegDirty::BlockWords * 4);
        u64 user_bytes = 0;
        for (const auto* stage : stages) {
            if (stage) {
                user_bytes += stage->user_data.size() * sizeof(u32) +
                              stage->flattened_ud_buf.size() * sizeof(u32);
            }
        }
        CpuProfile::Add(CpuProfile::UserBytes, user_bytes);
        CpuProfile::Add(CpuProfile::RingBytes, ring_bytes);
    }
    PrintPipeStats();
}

void Rasterizer::RetireSubmission() {
    if (!draw_pipe || !OnStageA()) {
        return;
    }
    while (!pipe_keepalive.empty() && draw_pipe->Reached(pipe_keepalive.front().first)) {
        pipe_keepalive.pop_front();
    }
    if (!draw_pipe->Idle()) {
        pipe_keepalive.emplace_back(draw_pipe->Head(), draw_prep->KeepCurrent());
    }
}

bool Rasterizer::OcclusionDump(u64* results, s32 pairs) {
    return occlusion_queries && occlusion_queries->Dump(results, pairs);
}

bool Rasterizer::GpuClockStamp(u64* address) {
    return guest_clock && guest_clock->Stamp(address);
}

void Rasterizer::StreamOutUpdate(const AmdGpu::PM4CmdStrmoutBufferUpdate& packet) {
    stream_out->Update(packet);
}

bool Rasterizer::StreamOutSupported() const {
    return instance.IsTransformFeedbackSupported();
}

bool Rasterizer::RunInOrder(OrderedTask task, const void* data, u32 size, u64 toggle) {
    if (!UseDrawPipe() || SanctuaryToggle::Disabled(toggle)) {
        DrainDrawPipe(DrawPipe::ReasonRasterizer);
        task(*this, static_cast<const u8*>(data));
        return false;
    }
    const u32 total = sizeof(TaskPacket) + AlignPacket(size);
    u8* out = draw_pipe->Begin(total);
    *reinterpret_cast<TaskPacket*>(out) = {PacketKind::Task, size, task};
    std::memcpy(out + sizeof(TaskPacket), data, size);
    draw_pipe->Commit(total);
    return true;
}

void Rasterizer::RunDrawPacket(void* context, const u8* data, u32 size) {
    auto& self = *static_cast<Rasterizer*>(context);
    CpuProfile::Begin();
    if (*reinterpret_cast<const PacketKind*>(data) == PacketKind::Task) {
        const auto& task = *reinterpret_cast<const TaskPacket*>(data);
        task.task(self, data + sizeof(TaskPacket));
        CpuProfile::Mark(CpuProfile::Tasks);
        return;
    }
    const auto& packet = *reinterpret_cast<const DrawPacket*>(data);
    const u8* in = data + sizeof(DrawPacket);
    const auto* blocks = reinterpret_cast<const u16*>(in);
    in += AlignPacket(packet.num_blocks * sizeof(u16));
    auto& regs = self.pipe_regs;
    if (packet.regs_reset) {
        regs.SetDefaults();
    }
    for (u32 i = 0; i < packet.num_blocks; ++i) {
        std::memcpy(regs.reg_array.data() + blocks[i] * AmdGpu::RegDirty::BlockWords, in,
                    AmdGpu::RegDirty::BlockWords * sizeof(u32));
        in += AmdGpu::RegDirty::BlockWords * sizeof(u32);
    }
    ASSERT(packet.num_stages <= Shader::Info::MaxUdSnapshots);
    for (u32 i = 0; i < packet.num_stages; ++i) {
        const auto& stage = *reinterpret_cast<const PacketStage*>(in);
        in += sizeof(PacketStage);
        self.ring_stages[i] = {stage.info, reinterpret_cast<const RingBinding*>(in),
                               stage.num_ring};
        in += stage.num_ring * sizeof(RingBinding);
        const auto* words = reinterpret_cast<const u32*>(in);
        Shader::Info::ud_snapshots[i] = {stage.info, words, stage.ud_size, words + stage.ud_size,
                                         stage.flat_size, stage.pgm_base};
        in += AlignPacket((stage.ud_size + stage.flat_size) * sizeof(u32));
    }
    Shader::Info::num_ud_snapshots = packet.num_stages;
    self.num_ring_stages = packet.num_stages;
    const AmdGpu::ComputeProgram* cs = nullptr;
    if (packet.kind == PacketKind::Dispatch || packet.kind == PacketKind::IndirectDispatch) {
        cs = reinterpret_cast<const AmdGpu::ComputeProgram*>(in);
        in += AlignPacket(sizeof(AmdGpu::ComputeProgram));
    }
    const IndirectDraw* indirect = nullptr;
    if (packet.kind == PacketKind::Indirect || packet.kind == PacketKind::IndirectDispatch) {
        indirect = reinterpret_cast<const IndirectDraw*>(in);
        in += AlignPacket(sizeof(IndirectDraw));
    }
    if (packet.verify) {
        // The resource tables the GPU thread walked must read the same now: else a write
        // still queued here (WriteData, DMA) changed them after that thread read them.
        static u32 flat_reports = 0;
        for (u32 i = 0; i < packet.num_stages && flat_reports < 32; ++i) {
            const auto& snapshot = Shader::Info::ud_snapshots[i];
            const auto& srt = snapshot.info->srt_info;
            // Stages the pipeline selection did not refresh (no user data) keep their tables.
            if (!srt.walker_func || snapshot.flat_size == 0 || snapshot.user_data_size == 0) {
                continue;
            }
            std::vector<u32> flat(snapshot.flat_size);
            std::memcpy(flat.data(), snapshot.user_data,
                        std::min(snapshot.user_data_size, snapshot.flat_size) * sizeof(u32));
            // Pointers in the tables may be stale by now: a fault only skips the check.
            sigjmp_buf recover;
            if (sigsetjmp(recover, 0)) {
                runtime_fault_recover = nullptr;
                continue;
            }
            runtime_fault_recover = &recover;
            srt.walker_func(snapshot.user_data, flat.data());
            runtime_fault_recover = nullptr;
            if (std::memcmp(flat.data(), snapshot.flat, snapshot.flat_size * sizeof(u32)) != 0) {
                u32 first = 0, count = 0;
                for (u32 w = 0; w < snapshot.flat_size; ++w) {
                    if (flat[w] != snapshot.flat[w]) {
                        first = count++ ? first : w;
                    }
                }
                std::printf("Draw pipe: resource tables of shader %016llx changed after the GPU "
                            "thread read them (%u of %u words, first %u: %#x -> %#x, user data "
                            "%u words)\n",
                            static_cast<unsigned long long>(snapshot.info->pgm_hash), count,
                            snapshot.flat_size, first, snapshot.flat[first], flat[first],
                            snapshot.user_data_size);
                ++flat_reports;
            }
        }
        const auto* live = reinterpret_cast<const AmdGpu::Regs*>(in);
        in += sizeof(AmdGpu::Regs);
        static u32 reports = 0;
        for (u32 block = 0; block < AmdGpu::RegDirty::NumBlocks && reports < 32; ++block) {
            const u32 at = block * AmdGpu::RegDirty::BlockWords;
            if (std::memcmp(regs.reg_array.data() + at, live->reg_array.data() + at,
                            AmdGpu::RegDirty::BlockWords * sizeof(u32)) != 0) {
                for (u32 w = at; w < at + AmdGpu::RegDirty::BlockWords; ++w) {
                    if (regs.reg_array[w] != live->reg_array[w]) {
                        std::printf("Draw pipe: register copy differs at word %#x (%#x vs %#x)\n",
                                    w, regs.reg_array[w], live->reg_array[w]);
                        ++reports;
                        break;
                    }
                }
            }
        }
    }
    ASSERT(static_cast<u32>(in - data) == size);
    stage_regs = &regs;
    self.pipe_cb_extent = packet.cb_extent;
    self.pipe_db_extent = packet.db_extent;
    CpuProfile::Mark(CpuProfile::Unpack);
    if (packet.kind == PacketKind::Special) {
        // A draw FilterDraw handles (fast clear elimination, resolve, depth copy, skip).
        FrameCapture::Poll();
        self.scheduler.PopPendingOperations();
        self.FilterDraw();
        CpuProfile::Mark(CpuProfile::Special);
    } else if (cs) {
        stage_cs = cs;
        const auto* pipeline = static_cast<const ComputePipeline*>(packet.pipeline);
        if (indirect) {
            self.DispatchIndirectRecord(pipeline, indirect->args, indirect->stride);
        } else {
            self.DispatchRecord(pipeline);
        }
        stage_cs = nullptr;
        CpuProfile::Mark(CpuProfile::Dispatch);
    } else if (indirect) {
        self.DrawIndirectRecord(static_cast<const GraphicsPipeline*>(packet.pipeline),
                                packet.is_indexed, *indirect);
        CpuProfile::Mark(CpuProfile::Indirect);
    } else {
        self.DrawRecord(static_cast<const GraphicsPipeline*>(packet.pipeline), packet.prepared,
                        packet.is_indexed, packet.index_offset);
        CpuProfile::Mark(CpuProfile::Other);
    }
    self.MaybeSplitSubmission();
    CpuProfile::Mark(CpuProfile::Split);
    Shader::Info::num_ud_snapshots = 0;
    self.num_ring_stages = 0;
    if (self.constant_ring) {
        self.constant_ring->Stamp(packet.ring_end);
    }
    CpuProfile::Mark(CpuProfile::Unpack);
}

void Rasterizer::PrintPipeStats() {
    static const bool stats = std::getenv("SANCTUARY_FRAME_STATS") != nullptr;
    if (!stats || (draw_pipe->packets & 1023) != 0) {
        return;
    }
    static auto window = std::chrono::steady_clock::now();
    static u64 last_packets = 0, last_drains = 0, last_drain_cycles = 0, last_busy = 0;
    static u64 last_tsc = __rdtsc();
    const auto now = std::chrono::steady_clock::now();
    const double seconds = std::chrono::duration<double>(now - window).count();
    if (seconds < 5.0) {
        return;
    }
    const u64 tsc = __rdtsc();
    const double cycles = double(tsc - last_tsc);
    const u64 busy = draw_pipe->busy_cycles.load(std::memory_order_relaxed);
    std::printf("Draw pipe: %.0f draws/s pipelined, %.0f drains/s that waited, stage A waited "
                "%.1f%%, stage B busy %.1f%%\n",
                (draw_pipe->packets - last_packets) / seconds,
                (draw_pipe->drains - last_drains) / seconds,
                100.0 * (draw_pipe->drain_cycles - last_drain_cycles) / cycles,
                100.0 * (busy - last_busy) / cycles);
    std::printf("  drains by reason/s:");
    for (u32 r = 0; r < DrawPipe::NumReasons; ++r) {
        if (const u64 n = draw_pipe->drains_by_reason[r]) {
            static constexpr const char* names[] = {"ConstRam", "commands", "compute",
                                                    "submission end", "draw", "rasterizer"};
            const double share = 100.0 * draw_pipe->cycles_by_reason[r] / cycles;
            draw_pipe->cycles_by_reason[r] = 0;
            if (r < 256) {
                std::printf(" %s=%.0f (%.1f%%)",
                            magic_enum::enum_name(AmdGpu::PM4ItOpcode(r)).data(), n / seconds,
                            share);
            } else {
                std::printf(" %s=%.0f (%.1f%%)", names[r - 256], n / seconds, share);
            }
        }
    }
    std::printf("\n  stage A waits over 0.5%%:");
    for (const auto& [function, lines] : drain_sites) {
        for (const auto& [line, waited] : lines) {
            if (waited * 200 > cycles) {
                std::printf(" %s:%u %.1f%%", function, line, 100.0 * waited / cycles);
            }
        }
    }
    std::printf("\n");
    drain_sites.clear();
    draw_pipe->drains_by_reason = {};
    window = now;
    last_tsc = tsc;
    last_packets = draw_pipe->packets;
    last_drains = draw_pipe->drains;
    last_drain_cycles = draw_pipe->drain_cycles;
    last_busy = busy;
}

bool Rasterizer::FilterDrawPasses() const {
    // FilterDraw's checks without its side effects: false when it would skip the draw or run
    // a pass of its own (fast clear elimination, resolve, depth/stencil copy).
    const auto& regs = Regs();
    using Mode = AmdGpu::ColorControl::OperationMode;
    const auto mode = regs.color_control.mode;
    if (mode == Mode::EliminateFastClear || mode == Mode::FmaskDecompress ||
        mode == Mode::Resolve || regs.primitive_type == AmdGpu::PrimitiveType::None) {
        return false;
    }
    LogDecompressDraw(regs);
    const bool depth_copy = IsDepthCopy(regs);
    const bool stencil_copy = IsStencilCopy(regs);
    return !(mode == Mode::Disable && (depth_copy || stencil_copy));
}

// knack_pc: SANCTUARY_SKIP_PS=<ps hash>[/<vs hash>[/<index count>]][,...] drops those draws: a pixel
// shader, optionally only with that vertex shader and index count (0 or left out: any).
// `num_indices` is 0 for indirect draws (the count is in GPU memory): only entries without an
// index count drop them.
/// knack_pc diagnostic: the pixel shader SANCTUARY_CAPTURE_PS names (hex hash), or 0.
static u64 CapturedPs() {
    static const u64 hash = [] {
        const char* v = std::getenv("SANCTUARY_CAPTURE_PS");
        return v ? std::strtoull(v, nullptr, 16) : 0;
    }();
    return hash;
}

/// sanctuary: SANCTUARY_CAPTURE_PS may list several hashes separated by commas.
static bool IsCapturedPs(u64 hash) {
    static const std::vector<u64> list = [] {
        std::vector<u64> out;
        if (const char* v = std::getenv("SANCTUARY_CAPTURE_PS")) {
            const char* p = v;
            while (*p) {
                char* end;
                const u64 h = std::strtoull(p, &end, 16);
                if (end == p) {
                    break;
                }
                out.push_back(h);
                p = *end == ',' ? end + 1 : end;
            }
        }
        return out;
    }();
    return hash && std::find(list.begin(), list.end(), hash) != list.end();
}

static bool SkippedDraw(const GraphicsPipeline* pipeline, u32 num_indices) {
    struct Entry {
        u64 ps, vs;
        u32 indices;
    };
    static const std::vector<Entry> skipped = [] {
        std::vector<Entry> list;
        if (const char* v = std::getenv("SANCTUARY_SKIP_PS")) {
            for (char* p = const_cast<char*>(v); *p;) {
                Entry e{std::strtoull(p, &p, 16), 0, 0};
                if (*p == '/') e.vs = std::strtoull(p + 1, &p, 16);
                if (*p == '/') e.indices = u32(std::strtoul(p + 1, &p, 10));
                list.push_back(e);
                while (*p == ',') ++p;
            }
        }
        return list;
    }();
    const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
    if (skipped.empty()) return false;
    const auto* vs = pipeline->GetStages()[u32(Shader::SwStage::Vertex)];
    return ps && std::ranges::any_of(skipped, [&](const Entry& e) {
        return e.ps == ps->pgm_hash && (!e.vs || (vs && e.vs == vs->pgm_hash)) &&
               (!e.indices || e.indices == num_indices);
    });
}

void Rasterizer::Draw(bool is_indexed, u32 index_offset, const PreparedDraw* prepared) {
    RENDERER_TRACE;
    SanctuaryStats::draws.fetch_add(1, std::memory_order_relaxed);
    if (Dw8ShadowSkip()) {
        return;
    }

    // sanctuary: with the draw pipeline this thread only selects the pipeline and hands the draw
    // to the recording thread (DrawRecord there); draws FilterDraw handles itself run here.
    const bool pipelined = UseDrawPipe();
    if (pipelined && !FilterDrawPasses() &&
        !SanctuaryToggle::Disabled(SanctuaryToggle::PipelinedMemoryWrites)) {
        CpuProfile::Begin();
        PostDraw(nullptr, nullptr, false, 0);
        CpuProfile::Mark(CpuProfile::PacketBuild);
        return;
    }
    if (!pipelined || !FilterDrawPasses()) {
        DrainDrawPipe(DrawPipe::ReasonDraw);
        FrameCapture::Poll();
        scheduler.PopPendingOperations();
        if (!FilterDraw()) {
            return;
        }
    }
    CpuProfile::Begin();
    CpuProfile::Count(CpuProfile::Lookups);
    const GraphicsPipeline* pipeline = pipeline_cache.GetGraphicsPipeline({}, prepared);
    const PreparedDraw* used_prepared = pipeline_cache.UsedPrepared();
    if (prepared) {
        draw_prep->Count(pipeline != nullptr &&
                         prepared->state.load(std::memory_order_acquire) == PreparedDraw::Ready &&
                         prepared->reg_checksum == liverpool->gfx_reg_checksum);
    }
    CpuProfile::Mark(CpuProfile::PipelineLookup);
    if (!pipeline) {
        return;
    }
    if (pipelined && FilterDrawPasses()) {
        PostDraw(pipeline, used_prepared, is_indexed, index_offset);
        CpuProfile::Mark(CpuProfile::PacketBuild);
        return;
    }
    DrawRecord(pipeline, used_prepared, is_indexed, index_offset);
    CpuProfile::Mark(CpuProfile::Other);
    MaybeSplitSubmission();
    CpuProfile::Mark(CpuProfile::Split);
}

/// sanctuary: the GPU gets a guest submission's work only when it ends (one Vulkan submission
/// per guest submission): until then it idles while the CPU records (~2 ms a frame in DW8XL's
/// battles, GPU profile). With split_submit (experimental, on by default; dw8xl.ini, menu,
/// SANCTUARY_SPLIT_SUBMIT) the work goes out every SplitSubmitDraws draws, so the GPU starts on
/// the first part while the rest is recorded (52 -> 60 FPS in a heavy battle scene).
void Rasterizer::MaybeSplitSubmission() {
    constexpr u32 SplitSubmitDraws = 500;
    if (!SanctuarySettings::Get().split_submit.load(std::memory_order_relaxed)) {
        return;
    }
    const u64 tick = scheduler.CurrentTick();
    if (tick != split_tick) {
        split_tick = tick;
        split_draws = 0;
    }
    if (++split_draws < SplitSubmitDraws) {
        return;
    }
    scheduler.Flush();
    split_tick = scheduler.CurrentTick();
    split_draws = 0;
}

void Rasterizer::DiagPassBoundary(bool force) {
    // sanctuary (GitHub #15): SANCTUARY_DIAG_STATS=1 alone (no launcher "diagnostic mode") follows
    // the passes too: it prints a line per target instead of writing it (TextureCache).
    static const bool enabled = [] {
        const char* images = std::getenv("SANCTUARY_DIAG_IMAGES");
        const char* stats = std::getenv("SANCTUARY_DIAG_STATS");
        return (images && *images == '1') || (stats && *stats == '1');
    }();
    if (!enabled) {
        return;
    }
    // GitHub #15: a capture starts and ends inside BeginPass, not here: the totals of the capture in
    // progress are cleared on the first call after it starts and printed (one line, with the pass
    // the first NaN appeared in) on the first call after it ends.
    static bool was_recording = false;
    if (const bool recording = FrameCapture::IsRecording(); recording != was_recording) {
        was_recording = recording;
        if (recording) {
            texture_cache.DiagStatsReset();
        } else {
            texture_cache.DiagStatsSummary();
        }
    }
    const auto& regs = Regs();
    std::array<VAddr, 8> addresses{};
    for (u32 cb = 0; cb < addresses.size(); ++cb) {
        if (regs.color_buffers[cb]) {
            addresses[cb] = regs.color_buffers[cb].Address();
        }
    }
    if (!force && addresses == diag_addresses) {
        return;
    }
    if (FrameCapture::IsRecording() && !diag_targets.empty()) {
        char tag[16];
        std::snprintf(tag, sizeof(tag), "p%03u", diag_pass++);
        const auto targets = diag_targets;
        for (const auto image_id : targets) {
            texture_cache.DiagDumpImage(image_id, tag, diag_entry);
        }
        // GitHub #52: here and not in the draw that samples them: reading back moves the image out
        // of the layout that draw's descriptors name.
        const auto cubes = diag_cubes;
        for (const auto& [image_id, shader] : cubes) {
            char cube_tag[32];
            std::snprintf(cube_tag, sizeof(cube_tag), "%s_ps%08x", tag, u32(shader >> 32));
            texture_cache.DiagDumpCube(image_id, cube_tag);
        }
    }
    diag_cubes.clear();
    diag_targets.clear();
    diag_entry = ~0u;
    diag_addresses = force ? std::array<VAddr, 8>{} : addresses;
}

// sanctuary (GitHub #15): which draw puts the first Inf into DW8XL's scene colour on AMD. The pass
// statistics name one shader per pass, but the material and effects passes are hundreds of draws
// with dozens of shaders. SANCTUARY_DIAG_DRAWS=1 (scene colour 0x10353e0000) or =<hex address>:
// during an F11 capture, after each draw into that target its RGB channels are read back and a
// line is printed whenever the NaN, Inf or negative count grows. Waits for the GPU per draw.
void Rasterizer::DiagDrawCheck(const GraphicsPipeline* pipeline) {
    static const VAddr watched = [] {
        const char* v = std::getenv("SANCTUARY_DIAG_DRAWS");
        if (!v || !*v || *v == '0') {
            return VAddr(0);
        }
        const VAddr address = (v[0] == '1' && v[1] == '\0') ? VAddr(0x10353e0000ULL)
                                                            : VAddr(std::strtoull(v, nullptr, 16));
        std::printf("Diag draws: checking every draw into %#llx during a capture\n",
                    static_cast<unsigned long long>(address));
        return address;
    }();
    if (!watched) {
        return;
    }
    // The draw recorded last; checked at the start of the next one, once its commands ran.
    struct Pending {
        VideoCore::ImageId target{};
        u64 vs = 0, ps = 0;
        u32 indices = 0, draw = 0, pass = 0;
        u32 blend = 0, mask = 0, export_format = 0;
        boost::container::static_vector<VideoCore::ImageId, Shader::NUM_IMAGES> images;
    };
    static bool was_recording = false;
    static bool has_pending = false;
    static Pending pending;
    static std::array<u64, 5> last{};
    static u32 draws = 0, printed = 0, checked = 0, detailed = 0;
    static const bool changes = [] {
        const char* v = std::getenv("SANCTUARY_DIAG_CHANGES");
        return v && *v == '1';
    }();
    static std::array<std::vector<u16>, 2> texels;
    static u32 change_lines = 0;
    const bool recording = FrameCapture::IsRecording();
    if (recording != was_recording) {
        if (was_recording) {
            // The line that shows the check ran, also when no draw added anything.
            std::printf("Diag draws: %u draws into %#llx checked, %u added NaN/Inf/negatives\n",
                        checked, static_cast<unsigned long long>(watched), printed);
        }
        checked = 0;
        was_recording = recording;
        has_pending = false;
        last = {};
        texels = {};
        change_lines = 0;
        draws = 0;
        printed = 0;
        detailed = 0;
    }
    if (!pipeline) {
        if (!has_pending || !recording) {
            return;
        }
        has_pending = false;
        std::array<u64, 5> counts{};
        float max_rgb = 0.0f, max_alpha = 0.0f;
        std::vector<u16>* copy = changes ? &texels[1] : nullptr;
        if (!texture_cache.DiagCountBad(pending.target, counts, &max_rgb, &max_alpha, copy)) {
            return;
        }
        ++checked;
        // SANCTUARY_DIAG_CHANGES=1 (GitHub #32): where each draw changed the target (how many
        // pixels, their bounding box), to find a draw by where it lands in the captured frame.
        if (changes) {
            const auto& image = texture_cache.GetImage(pending.target);
            const u32 pitch = image.info.pitch, width = image.info.size.width;
            const u32 height = image.info.size.height;
            if (texels[0].size() == texels[1].size() && change_lines < 2000) {
                u32 changed = 0, x0 = width, y0 = height, x1 = 0, y1 = 0;
                for (u32 y = 0; y < height; ++y) {
                    // 8 or 4 bytes a texel (RGBA16F or a 32-bit format).
                    const u64 bytes = texels[1].size() * 2 / (u64(pitch) * height);
                    const u8* before = reinterpret_cast<const u8*>(texels[0].data()) + u64(y) * pitch * bytes;
                    const u8* after = reinterpret_cast<const u8*>(texels[1].data()) + u64(y) * pitch * bytes;
                    for (u32 x = 0; x < width; ++x) {
                        if (std::memcmp(before + x * bytes, after + x * bytes, bytes) != 0) {
                            ++changed;
                            x0 = std::min(x0, x), x1 = std::max(x1, x);
                            y0 = std::min(y0, y), y1 = std::max(y1, y);
                        }
                    }
                }
                ++change_lines;
                std::printf("Diag changes: #%u [p%03u] vs %016llx ps %016llx indices %u: %u pixels",
                            pending.draw, pending.pass, static_cast<unsigned long long>(pending.vs),
                            static_cast<unsigned long long>(pending.ps), pending.indices, changed);
                if (changed) {
                    std::printf(" in %u,%u-%u,%u", x0, y0, x1, y1);
                }
                std::printf("\n");
            }
            std::swap(texels[0], texels[1]);
        }
        const bool grew = counts[0] > last[0] || counts[1] > last[1] || counts[2] > last[2] ||
                          counts[3] > last[3] || counts[4] > last[4];
        if (grew && printed < 300) {
            ++printed;
            const auto d = [&](u32 i) { return static_cast<long long>(counts[i] - last[i]); };
            std::printf("Diag draw: #%u [p%03u] vs %016llx ps %016llx indices %u: nan %llu (%+lld) "
                        "inf %llu (%+lld) neg %llu (%+lld) alpha bad %llu (%+lld) alpha out of "
                        "0..1 %llu (%+lld); max rgb %g alpha %g\n",
                        pending.draw, pending.pass, static_cast<unsigned long long>(pending.vs),
                        static_cast<unsigned long long>(pending.ps), pending.indices,
                        static_cast<unsigned long long>(counts[0]), d(0),
                        static_cast<unsigned long long>(counts[1]), d(1),
                        static_cast<unsigned long long>(counts[2]), d(2),
                        static_cast<unsigned long long>(counts[3]), d(3),
                        static_cast<unsigned long long>(counts[4]), d(4), max_rgb, max_alpha);
            // The first few offending draws: their blend state and what they sampled.
            if (detailed < 4 && pending.draw > 0) {
                ++detailed;
                AmdGpu::BlendControl bc{};
                std::memcpy(&bc, &pending.blend, sizeof(bc));
                std::printf("Diag draw detail: #%u blend %08x (en %u color src %u dst %u func %u, "
                            "separate alpha %u src %u dst %u func %u) target mask %08x export "
                            "format %u\n",
                            pending.draw, pending.blend, u32(bc.enable), u32(bc.color_src_factor),
                            u32(bc.color_dst_factor), u32(bc.color_func),
                            u32(bc.separate_alpha_blend), u32(bc.alpha_src_factor),
                            u32(bc.alpha_dst_factor), u32(bc.alpha_func), pending.mask,
                            pending.export_format);
                for (u32 i = 0; i < pending.images.size(); ++i) {
                    const auto image_id = pending.images[i];
                    if (!image_id) {
                        continue;
                    }
                    const auto& image = texture_cache.GetImage(image_id);
                    std::array<u64, 5> c{};
                    float image_rgb = 0.0f, image_alpha = 0.0f;
                    const bool read =
                        texture_cache.DiagCountBad(image_id, c, &image_rgb, &image_alpha);
                    if (read) {
                        std::printf("Diag draw detail: #%u texture %u %#llx %ux%u %s: nan %llu "
                                    "inf %llu neg %llu alpha bad %llu alpha out of 0..1 %llu; "
                                    "max rgb %g alpha %g\n",
                                    pending.draw, i,
                                    static_cast<unsigned long long>(image.info.guest_address),
                                    image.info.size.width, image.info.size.height,
                                    vk::to_string(image.info.pixel_format).c_str(),
                                    static_cast<unsigned long long>(c[0]),
                                    static_cast<unsigned long long>(c[1]),
                                    static_cast<unsigned long long>(c[2]),
                                    static_cast<unsigned long long>(c[3]),
                                    static_cast<unsigned long long>(c[4]), image_rgb, image_alpha);
                    } else {
                        std::printf("Diag draw detail: #%u texture %u %#llx %ux%u %s\n",
                                    pending.draw, i,
                                    static_cast<unsigned long long>(image.info.guest_address),
                                    image.info.size.width, image.info.size.height,
                                    vk::to_string(image.info.pixel_format).c_str());
                    }
                }
            }
        }
        last = counts;
        return;
    }
    const auto& regs = Regs();
    if (!recording || !regs.color_buffers[0] || regs.color_buffers[0].Address() != watched ||
        !cb_descs[0].first) {
        return;
    }
    const auto& stages = pipeline->GetStages();
    const auto* vs = stages[u32(Shader::SwStage::Vertex)];
    const auto* ps = stages[u32(Shader::SwStage::Fragment)];
    pending.target = cb_descs[0].first;
    pending.vs = vs ? vs->pgm_hash : 0;
    pending.ps = ps ? ps->pgm_hash : 0;
    pending.indices = regs.num_indices;
    pending.draw = draws++;
    pending.pass = diag_pass;
    std::memcpy(&pending.blend, &regs.blend_control[0], sizeof(pending.blend));
    pending.mask = regs.color_target_mask.raw;
    pending.export_format = u32(pipeline->GetGraphicsKey().color_buffers[0].export_format);
    pending.images.assign(bound_images.begin(), bound_images.end());
    has_pending = true;
}

u64 Rasterizer::FeedbackEpoch() {
    const auto& regs = Regs();
    std::array<VAddr, AmdGpu::NUM_COLOR_BUFFERS> targets{};
    for (u32 cb = 0; cb < targets.size(); ++cb) {
        if (regs.color_buffers[cb]) {
            targets[cb] = regs.color_buffers[cb].Address();
        }
    }
    if (targets != feedback_targets || feedback_dispatches != dispatch_count) {
        feedback_targets = targets;
        feedback_dispatches = dispatch_count;
        ++feedback_epoch;
    }
    return feedback_epoch;
}

/// DW8XL: the post chain starts with a draw into a target smaller than the guest frame (the
/// 480x270 downsample of the scene color), without depth: the scene, transparents included, is
/// complete. The AMD scene-color clean-up (GitHub #15, whatever the upscaler's setting is) and
/// the upscaler's pass before post run here, before the bloom downscale reads the scene.
void Rasterizer::MaybeStartPost() {
    if (!Dw8Layout() || !cb_descs[0].first || db_desc.first) {
        return;
    }
    const auto& target = texture_cache.GetImage(cb_descs[0].first);
    if (!scene_targets->Geometry().BelowGuest({target.info.size.width, target.info.size.height})) {
        return;
    }
    if (upscaler->SanitizeOn()) {
        upscaler->SanitizeScene();
    }
    if (upscaler->Enabled() && upscaler->RunBeforePost() && frame_generation->Enabled()) {
        frame_generation->BeginFrame(last_display_buffer, upscaler->TakeFrameGenInputs());
    }
}

/// sanctuary: a GPU checkpoint for a draw (vk_checkpoints.h); 0 when they are off.
static u32 NoteDraw(const char* what, const GraphicsPipeline* pipeline, u64 count) {
    const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
    return Checkpoints::Note(what, pipeline->GetStage(Shader::SwStage::Vertex).pgm_hash,
                             ps ? ps->pgm_hash : 0, count);
}

void Rasterizer::DrawRecord(const GraphicsPipeline* pipeline, const PreparedDraw* used_prepared,
                            bool is_indexed, u32 index_offset) {
    if (DrawPipe::OnStageB()) {
        FrameCapture::Poll();
        scheduler.PopPendingOperations();
        CpuProfile::Mark(CpuProfile::PendingOps);
    }
    // Here, not in Draw: pipelined draws pick their pipeline on the recording thread.
    if (SkippedDraw(pipeline, Regs().num_indices)) {
        return;
    }
    if (Dw8GameAoDraw(pipeline)) {
        return;
    }
    DiagPassBoundary(false);
    DiagDrawCheck(nullptr);
    const auto& regs = Regs();
    // sanctuary: the pass copying a finished frame to a display buffer; the previous draw's
    // target is that frame.
    // Once per frame: the game's HUD draws into the display buffer as well (Diablo III).
    if (camera_motion->Enabled() && regs.color_buffers[0] &&
        FrameCapture::IsDisplayBuffer(regs.color_buffers[0].Address()) &&
        regs.color_buffers[0].Address() != last_display_buffer) {
        last_display_buffer = regs.color_buffers[0].Address();
        display_draws = 0;
        scene_started = false;
        // The finished frame: the last colour target drawn (Diablo III has a draw without
        // targets just before its display copy).
        const auto finished = cb_descs[0].first ? cb_descs[0].first : last_frame_color;
        // Diablo III below the window size: FSR 3 to the window before this display copy.
        // FXAA (while FSR 3 is off) on the same finished frame, before the HUD.
        fxaa->Run(finished);
        upscaler->RunDisplayUpscale(finished);
        if (frame_generation->Enabled() && !Dw8Layout()) {
            frame_generation->BeginFrame(last_display_buffer, upscaler->TakeFrameGenInputs());
        }
        dw8_hudless_taken = false;
        display_image = {};
        camera_motion->OnDisplayPass(finished);
        if (upscaler->OnFrameStart()) {
            object_motion->InvalidateHistory();
            camera_motion->InvalidateHistory();
        }
        camera_motion->SetJitter(upscaler->Jitter());
        object_motion->OnFrameStart();
        NoteFrameStart();
        static const char* scene_debug = std::getenv("SANCTUARY_SCENE_DEBUG");
        scene_debug_frame = scene_debug && std::remove(scene_debug) == 0;
        scene_targets->debug = scene_debug_frame;
    } else if (regs.color_buffers[0] &&
               FrameCapture::IsDisplayBuffer(regs.color_buffers[0].Address()) &&
               regs.color_buffers[0].Address() != last_display_buffer) {
        // Without an upscaler: still count the frame (SANCTUARY_GPU_PROFILE, SANCTUARY_BUFFER_STATS),
        // once per display buffer since the HUD draws into it as well.
        // ponytail: assumes flips rotate display buffers; a single-buffer game counts one frame.
        last_display_buffer = regs.color_buffers[0].Address();
        display_draws = 0;
        NoteFrameStart();
    }
    if (cb_descs[0].first) {
        last_frame_color = cb_descs[0].first; // the previous draw's target
    }
    bind_prepared = used_prepared;
    motion_draw = pipeline->GetGraphicsKey().motion_vectors;
    motion_geometry = 0;

    CpuProfile::Mark(CpuProfile::FrameHooks);
    PrepareRenderState(pipeline);
    CpuProfile::Mark(CpuProfile::RenderState);
    MaybeStartPost();
    if (Dw8Layout() && !scene_targets->InPost() &&
        scene_targets->PostGeometry().Redirected() &&
        scene_targets->PostGeometry().raster != scene_targets->Size() &&
        regs.color_buffers[0] && regs.color_buffers[0].Address() == last_display_buffer) {
        const u64 vs_hash = pipeline->GetStage(Shader::SwStage::Vertex).pgm_hash;
        const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
        const u64 ps_hash = ps ? ps->pgm_hash : 0;
        if (vs_hash == 0x0c2125dfca8dd184ULL || vs_hash == 0x009c97dd15ecc4f3ULL ||
            ps_hash == 0x2c8b46b3643dc504ULL) {
            if (upscaler->SceneColor()) {
                scene_targets->PromoteToPost(upscaler->SceneColor());
            }
            scene_targets->EnterPost();
        }
    }
    if (upscaler->Enabled() && std::popcount(pipeline->GetGraphicsKey().mrt_mask) == 1) {
        const auto& viewport = Regs().viewports[0];
        upscaler->OnDraw(pipeline->GetStage(Shader::SwStage::Vertex).pgm_hash,
                         cb_descs[0].first, db_desc.first,
                         UiComposition::NativeViewport(viewport.xscale * 2, viewport.yscale * 2));
    }
    const PreparedDraw* draw_prepared = bind_prepared;
    // sanctuary: vertex and index buffers are resolved while the helper binds textures (their
    // commands are recorded after BeginRendering, as before).
    draw_inputs = {pipeline, draw_prepared, index_offset, is_indexed, true, false};
    dw8_object_valid = false;
    CpuProfile::Mark(CpuProfile::FrameHooks);
    const bool bound = BindResources(pipeline);
    bind_prepared = nullptr; // indirect draws and dispatches bind without prepared sharps
    const bool inputs_resolved = draw_inputs.resolved;
    draw_inputs.pending = false;
    if (!bound) {
        return;
    }
    CpuProfile::Count(CpuProfile::Draws);
    SlowLaps::Start();
    DiagDrawCheck(pipeline);
    // knack_pc diagnostic: SANCTUARY_DIAG_IMAGES=1 with SANCTUARY_CAPTURE_PS: a recorded frame also writes
    // the textures of that pixel shader's first draws (out/diag, or SANCTUARY_DIAG_DIR). With
    // SANCTUARY_DIAG_ADDR only that image, first draw only (TextureCache::DiagDumpImage).
    if (FrameCapture::IsRecording()) {
        static const bool diag = [] {
            const char* images = std::getenv("SANCTUARY_DIAG_IMAGES");
            const char* stats = std::getenv("SANCTUARY_DIAG_STATS");
            return (images && *images == '1') || (stats && *stats == '1');
        }();
        static const u32 max_dumps = std::getenv("SANCTUARY_DIAG_ADDR") ? 1u : 3u;
        static u64 frame = ~u64(0);
        static std::unordered_map<u64, u32> dumped_per_ps;
        const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
        // GitHub #52: the cube maps of a pass, for DiagPassBoundary to write.
        static const bool cubes = [] {
            const char* images = std::getenv("SANCTUARY_DIAG_IMAGES");
            const char* stats = std::getenv("SANCTUARY_DIAG_STATS");
            return images && *images == '1' && !(stats && *stats == '1');
        }();
        if (cubes && ps) {
            static u64 cube_frame = ~u64(0);
            static std::vector<std::pair<VAddr, u64>> seen; // address, pixel shader
            if (cube_frame != FrameCapture::Flips()) {
                cube_frame = FrameCapture::Flips();
                seen.clear();
            }
            for (const auto image_id : bound_images) {
                const auto& info = texture_cache.GetImage(image_id).info;
                const std::pair key{info.guest_address, ps->pgm_hash};
                if (info.resources.layers < 6 || info.props.is_depth ||
                    std::ranges::find(seen, key) != seen.end()) {
                    continue;
                }
                const bool first = std::ranges::none_of(
                    seen, [&](const auto& entry) { return entry.first == key.first; });
                seen.push_back(key);
                std::printf("Diag cube: ps %016llx samples %#llx %ux%u %s layers %u levels %u\n",
                            static_cast<unsigned long long>(ps->pgm_hash),
                            static_cast<unsigned long long>(info.guest_address), info.size.width,
                            info.size.height, vk::to_string(info.pixel_format).c_str(),
                            info.resources.layers, info.resources.levels);
                if (first) {
                    diag_cubes.emplace_back(image_id, ps->pgm_hash);
                }
            }
        }
        if (diag && ps && IsCapturedPs(ps->pgm_hash)) {
            if (frame != FrameCapture::Flips()) {
                frame = FrameCapture::Flips();
                dumped_per_ps.clear();
            }
            u32& dumped = dumped_per_ps[ps->pgm_hash];
            if (dumped < max_dumps) {
                char tag[32];
                std::snprintf(tag, sizeof(tag), "ps%08x_d%02u_n%u", u32(ps->pgm_hash), dumped++, Regs().num_indices);
                const auto images = bound_images;
                for (const auto image_id : images) {
                    texture_cache.DiagDumpImage(image_id, tag);
                }
            }
        }
    }
    SlowLaps::Lap("diagnostics");
    const auto state = BeginRendering(pipeline);
    SlowLaps::End("begin rendering", 20.0);
    CpuProfile::Mark(CpuProfile::BeginRendering);

    if (!inputs_resolved) {
        ResolveVertexBuffers(pipeline, draw_prepared);
        if (is_indexed) {
            ResolveIndexBuffer(index_offset);
        }
    }
    EmitVertexBuffers();
    if (is_indexed) {
        EmitIndexBuffer();
    }
    CpuProfile::Mark(CpuProfile::DrawInputs);

    if (needs_barrier) {
        runtime.FlushBarriers();
    }
    CpuProfile::Mark(CpuProfile::Barriers);

    // sanctuary: screen-space (clip disabled) draws into the upscaler's output-size images.
    push_data.xscale *= target_scale[0];
    push_data.xoffset *= target_scale[0];
    push_data.yscale *= target_scale[1];
    push_data.yoffset *= target_scale[1];
    if (motion_draw && motion_geometry) {
        const auto& vs = pipeline->GetStage(Shader::SwStage::Vertex);
        const auto [base_vertex, first_instance] =
            GetDrawOffsets(regs, vs, pipeline->GetFetchShader());
        const u32 index_size =
            regs.index_buffer_type.index_type == AmdGpu::IndexType::Index16 ? 2u : 4u;
        const VAddr index_address = is_indexed
            ? regs.index_base_address.Address<VAddr>() + u64(index_offset) * index_size : 0;
        // Without a character-size skeleton the draw is gated on its bone palette changing
        // since last frame (model constants follow the camera, the palette does not). The
        // check comes first: most gated draws are static world pieces with long index lists.
        static const bool all_motion = [] {
            const char* value = std::getenv("SANCTUARY_OBJECT_MOTION_ALL");
            return value && value[0] == '1';
        }();
        bool gated = !all_motion && !Dw8Layout();
        u64 palette = 0;
        for (const auto& resource : vs.buffers) {
            if (resource.IsSpecial()) continue;
            const auto buffer = resource.GetSharp(vs);
            const u32 size = buffer.GetSize();
            if (!buffer.Valid() || buffer.GetStride() != 16) continue;
            const auto role = Motion::ClassifyBuffer(size);
            if (role == Motion::BufferRole::Skeleton) {
                gated = false;
                break;
            }
            const VAddr address = buffer.base_address;
            if (role == Motion::BufferRole::SmallSkeleton &&
                memory->IsValidGpuMapping(address, 0) &&
                memory->ClampRangeSize(address, size) == size) {
                palette = XXH3_64bits_withSeed(reinterpret_cast<const void*>(address), size,
                                               palette);
            }
        }
        push_data.motion_param = 0;
        if (!gated || object_motion->Moving({.shader = vs.pgm_hash,
                                             .geometry = motion_geometry,
                                             .indices = index_address,
                                             .index_count = regs.num_indices,
                                             .instances = regs.num_instances.NumInstances(),
                                             .first_instance = first_instance},
                                            palette)) {
            Motion::VertexRange range{base_vertex, regs.num_indices};
            u64 topology = 0;
            if (is_indexed) {
                range = {};
                const u64 bytes = u64(regs.num_indices) * index_size;
                if (index_address && memory->IsValidGpuMapping(index_address, 0) &&
                    memory->ClampRangeSize(index_address, bytes) == bytes) {
                    const bool restart = regs.enable_primitive_restart != 0;
                    const u32 count = regs.num_indices;
                    const auto scanned = object_motion->IndexRange(
                        {index_address, count, index_size, s32(base_vertex), restart}, [&] {
                            const auto* data = reinterpret_cast<const void*>(index_address);
                            const auto scan_range =
                                index_size == 2
                                    ? Motion::IndexedRange(
                                          std::span(static_cast<const u16*>(data), count),
                                          s32(base_vertex), restart)
                                    : Motion::IndexedRange(
                                          std::span(static_cast<const u32*>(data), count),
                                          s32(base_vertex), restart);
                            return Motion::IndexRangeCache::Result{scan_range,
                                                                   XXH3_64bits(data, bytes)};
                        });
                    range = scanned.range;
                    topology = scanned.topology;
                }
            }
            push_data.motion_param = object_motion->PrepareDraw({
                .shader = vs.pgm_hash,
                .geometry = motion_geometry,
                .indices = index_address,
                .topology = topology,
                .index_count = regs.num_indices,
                .instances = regs.num_instances.NumInstances(),
                .first_instance = first_instance,
                .vertices = range,
            }, Dw8Layout() && dw8_object_valid ? dw8_object_position : nullptr);
        }
    }
    // sanctuary (GitHub #46): the point light shadow mode, for the one shader that reads it. After
    // BeginRendering, whose memo keeps the plain scene size.
    if (const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
        ps && ps->pgm_hash == Shader::Optimization::Dw8LightShadowPs) {
        push_data.scene_size |=
            u32(SanctuarySettings::Get().light_shadows.load(std::memory_order_relaxed))
            << Shader::PushData::LightShadowModeShift;
    }
    CpuProfile::Mark(CpuProfile::Motion);
    pipeline->BindResources(set_writes, push_data);
    CpuProfile::Mark(CpuProfile::Descriptors);
    // sanctuary: a geometry shader that streams out writes it as transform feedback.
    std::optional<StreamOut::Binding> xfb;
    if (StreamOut::Streams(instance, regs, pipeline->GetStages()[u32(Shader::SwStage::Geometry)])) {
        xfb = stream_out->Prepare(regs, *pipeline->GetStages()[u32(Shader::SwStage::Geometry)]);
    }
    // sanctuary: jitter geometry drawn with the scene depth, not full-screen passes (a shifted
    // full-screen quad leaves an edge column unwritten).
    draw_jitter = {};
    if (upscaler->Enabled() && db_desc.first &&
        (db_desc.first == camera_motion->Depth() ||
         db_desc.first == camera_motion->GeometryDepth()) &&
        (regs.num_indices > 6 || regs.num_instances.NumInstances() > 1) && Dw8Jittered(pipeline)) {
        draw_jitter = upscaler->Jitter();
    }
    // sanctuary: a stream-out pass without a pixel shader (DW8XL's fire simulation) only writes
    // its buffer: nothing of it is drawn.
    stream_out_discard = xfb && !pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
    CpuProfile::Mark(CpuProfile::Other);
    tall_span_allowed = true;
    UpdateDynamicState(pipeline, is_indexed);
    tall_span_allowed = false;
    CpuProfile::Mark(CpuProfile::DynamicState);
    stream_out_discard = false;
    SlowLaps::Start();
    MarkPass(pipeline, state);
    SlowLaps::Lap("profiler mark");
    scheduler.BeginRendering(state);
    SlowLaps::Lap("scheduler begin");
    if (auto* profiler = GpuProfiler::Get()) {
        profiler->CountDraw();
    }
    SlowLaps::End("pass start", 20.0);
    CpuProfile::Mark(CpuProfile::BeginRendering);

    const auto& vs_info = pipeline->GetStage(Shader::SwStage::Vertex);
    const auto& fetch_shader = pipeline->GetFetchShader();
    const auto [vertex_offset, instance_offset] = GetDrawOffsets(regs, vs_info, fetch_shader);

    const vk::Pipeline handle = pipeline->Handle();
    const vk::Pipeline square = SquarePass(*pipeline);
    const u32 num_indices = regs.num_indices;
    const u32 num_instances = regs.num_instances.NumInstances();
    const u32 first_vertex = vertex_offset;
    const u32 first_instance = instance_offset;
    const u32 checkpoint = NoteDraw("draw", pipeline, num_indices);
    scheduler.Record([=](vk::CommandBuffer cmdbuf) {
        Checkpoints::Start(cmdbuf, checkpoint);
        SCOPE_EXIT {
            Checkpoints::Finish(cmdbuf, checkpoint);
        };
        const auto draw = [&] {
            if (is_indexed) {
                cmdbuf.drawIndexed(num_indices, num_instances, 0, s32(first_vertex),
                                   first_instance);
            } else {
                cmdbuf.draw(num_indices, num_instances, first_vertex, first_instance);
            }
        };
        cmdbuf.bindPipeline(vk::PipelineBindPoint::eGraphics, handle);
        if (xfb) {
            cmdbuf.bindTransformFeedbackBuffersEXT(0, xfb->buffer, xfb->offset, xfb->size);
            if (xfb->resume) {
                cmdbuf.beginTransformFeedbackEXT(0, xfb->counter, xfb->counter_offset);
            } else {
                cmdbuf.beginTransformFeedbackEXT(0, {}, {});
            }
            draw();
            cmdbuf.endTransformFeedbackEXT(0, xfb->counter, xfb->counter_offset);
            return;
        }
        draw();
        if (square) [[unlikely]] {
            cmdbuf.bindPipeline(vk::PipelineBindPoint::eGraphics, square);
            draw();
        }
    });
    CpuProfile::Mark(CpuProfile::Record);
    if (FrameCapture::Active()) {
        const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
        FrameCapture::Text(fmt::format("  draw state: prim {} gs {} vtx_point_size {} indexed {} | vs {:08x} ps {:08x} indices {} x{}",
                                       u32(regs.primitive_type),
                                       pipeline->GetStages()[u32(Shader::SwStage::Geometry)] != nullptr,
                                       u32(regs.vs_output_control.use_vtx_point_size), is_indexed,
                                       vs_info.pgm_hash, ps ? ps->pgm_hash : 0, num_indices, num_instances));
        // sanctuary: the depth/stencil registers of the draw (which test decides what it writes).
        {
            const auto& dc = regs.depth_control;
            const auto& sc = regs.stencil_control;
            const auto& sr = regs.stencil_ref_front;
            FrameCapture::Text(fmt::format(
                "  ds regs: z en {} wr {} func {} bounds {} | st en {} func {} ref {} mask {:#x} "
                "wmask {:#x} opval {} ops fail/zpass/zfail {}/{}/{} | clear z {} s {} | db_render {:#x} "
                "| cmask {:#x} | db_shader {:#x} | db_depth_control {:#010x} | db_z_info {:#x} st_info {:#x} | z {:#x}/{:#x} s {:#x}/{:#x} view {:#x} pitch {} h {}",
                u32(dc.depth_enable), u32(dc.depth_write_enable), u32(dc.depth_func),
                u32(dc.depth_bounds_enable), u32(dc.stencil_enable), u32(dc.stencil_ref_func),
                sr.stencil_test_val, sr.stencil_mask, sr.stencil_write_mask, sr.stencil_op_val,
                u32(sc.stencil_fail_front), u32(sc.stencil_zpass_front), u32(sc.stencil_zfail_front),
                regs.depth_clear, regs.stencil_clear,
                *reinterpret_cast<const u32*>(&regs.depth_render_control),
                *reinterpret_cast<const u32*>(&regs.color_target_mask),
                *reinterpret_cast<const u32*>(&regs.depth_shader_control),
                *reinterpret_cast<const u32*>(&regs.depth_control),
                *reinterpret_cast<const u32*>(&regs.depth_buffer.z_info),
                *reinterpret_cast<const u32*>(&regs.depth_buffer.stencil_info),
                regs.depth_buffer.DepthAddress(), regs.depth_buffer.DepthWriteAddress(),
                regs.depth_buffer.StencilAddress(), regs.depth_buffer.StencilWriteAddress(),
                *reinterpret_cast<const u32*>(&regs.depth_view), regs.depth_buffer.Pitch(),
                regs.depth_buffer.Height()));
        }
        FrameCapture::Draw(vs_info.pgm_hash, ps ? ps->pgm_hash : 0, num_indices, num_instances);
        if (const auto& bc = regs.blend_control[0]; bc.enable && regs.color_buffers[0]) {
            const auto& key = pipeline->GetGraphicsKey();
            char note[320];
            std::snprintf(note, sizeof(note),
                          "\n  blend ps %08x idx %u: src %u dst %u func %u z %u%u | alpha %u %u/%u/%u "
                          "swap4th %u fmt %u/%u exp %u mask %x att %u src1 %u",
                          u32(ps ? ps->pgm_hash : 0), num_indices, u32(bc.color_src_factor),
                          u32(bc.color_dst_factor), u32(bc.color_func),
                          u32(regs.depth_control.depth_enable),
                          u32(regs.depth_control.depth_write_enable), u32(bc.separate_alpha_blend),
                          u32(bc.alpha_src_factor), u32(bc.alpha_dst_factor), u32(bc.alpha_func),
                          u32(key.color_buffers[0].swizzle.a), u32(key.color_buffers[0].data_format),
                          u32(key.color_buffers[0].num_format),
                          u32(key.color_buffers[0].export_format), key.cb_shader_mask.GetMask(0),
                          key.num_color_attachments, key.alpha_to_src1);
            FrameCapture::Note(note);
        }
    }
    // Diablo III's SSAO upscale writes the full-size R8 visibility used by scene lighting.
    // Matched structurally by role (single R8Unorm target, no depth target, 4-index fullscreen
    // quad, 4 sampled inputs: one full-res scene depth, two half-res buffers including R8Unorm
    // half-res SSAO, and one small vignette) so it works across 1.00, 1.46, and 1.47 builds
    // regardless of shader hashes or resource-slot order. The stock draw has already completed
    // and is retained whenever any input or state does not match.
    if (const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
        SanctuarySettings::Get().gtao.load(std::memory_order_relaxed) !=
            SanctuarySettings::GtaoOff &&
        ps && num_indices == 4 && num_instances == 1 && ps->images.size() == 4 &&
        state.num_color_attachments == 1 && !db_desc.first && cb_descs[0].first) {
        bool applied_gtao = false;
        std::array<float, 4> projection{};
        VideoCore::ImageId depth_id{};
        const auto target_id = cb_descs[0].first;
        const auto& target = texture_cache.GetImage(target_id);
        if (gtao_input.captured && !scene_targets->Redirected() && target_scale[0] == 1.0f &&
            target_scale[1] == 1.0f && target.info.pixel_format == vk::Format::eR8Unorm) {
            const u32 w = target.info.size.width;
            const u32 h = target.info.size.height;
            const auto is_half = [&](const VideoCore::Image& img) {
                return (img.info.size.width == w / 2 || img.info.size.width == (w + 1) / 2) &&
                       (img.info.size.height == h / 2 || img.info.size.height == (h + 1) / 2);
            };
            int depth_idx = -1, vignette_idx = -1;
            int depth_count = 0, vignette_count = 0, half_count = 0, half_r8_count = 0;
            for (int i = 0; i < 4; ++i) {
                const auto& b = gtao_input.bindings[i];
                if (!b.id) {
                    continue;
                }
                const auto& img = texture_cache.GetImage(b.id);
                const bool is_depth_fmt =
                    img.info.pixel_format == vk::Format::eD32Sfloat ||
                    img.info.pixel_format == vk::Format::eD32SfloatS8Uint;
                if (is_depth_fmt && img.info.size.width == w && img.info.size.height == h &&
                    b.native && b.base_single) {
                    depth_idx = i;
                    ++depth_count;
                } else if (is_half(img)) {
                    ++half_count;
                    if (img.info.pixel_format == vk::Format::eR8Unorm) {
                        ++half_r8_count;
                    }
                } else if (b.native && b.view && img.info.size.width <= 256 &&
                           img.info.size.height <= 256 && img.info.size.width < w / 2 &&
                           img.info.size.height < h / 2) {
                    vignette_idx = i;
                    ++vignette_count;
                }
            }
            const bool layout_matches = depth_count == 1 && vignette_count == 1 &&
                                        half_count == 2 && half_r8_count >= 1;
            if (layout_matches) {
                depth_id = gtao_input.bindings[depth_idx].id;
            }
            const auto& range = cb_descs[0].second.view_info.range;
            const auto& native_view =
                texture_cache.FindRenderTarget(target_id, cb_descs[0].second).image_view;
            // Dynamic resolution draws into the top-left of the same full-sized images.
            // A clipped draw with a larger viewport only updates part of an existing AO map.
            const auto& dynamic = scheduler.GetDynamicState();
            const auto& vp = dynamic.viewports.front();
            const auto& scissor = dynamic.scissors.front();
            const vk::Extent2D scene_extent{
                std::min(scissor.extent.width, w),
                std::min(scissor.extent.height, h)};
            const bool scene_viewport = dynamic.viewports.size() == 1 &&
                                        dynamic.scissors.size() == 1 && vp.x == 0 &&
                                        std::min(vp.y, vp.y + vp.height) == 0 &&
                                        vp.width == scene_extent.width &&
                                        std::abs(vp.height) == scene_extent.height &&
                                        scissor.offset.x == 0 && scissor.offset.y == 0;
            if (layout_matches && camera_motion->GtaoProjectionFor(depth_id, projection) &&
                native_view && state.color_attachments[0].image_view == *native_view &&
                state.width == w && state.height == h && range.base.level == 0 &&
                range.base.layer == 0 && range.extent.levels == 1 && range.extent.layers == 1 &&
                scene_viewport) {
                applied_gtao = gtao->Run(depth_id, target_id, projection,
                                         gtao_input.bindings[vignette_idx].view,
                                         gtao_input.bindings[vignette_idx].layout, scene_extent);
            }
        }
        static const bool trace = std::getenv("SANCTUARY_GTAO_TRACE") != nullptr;
        if (trace && target.info.pixel_format == vk::Format::eR8Unorm) {
            std::fprintf(stderr,
                         "ao-pass frame=%llu applied=%d captured=%d vs=%08x ps=%08x depth=%u "
                         "target=%u area=%ux%u scissor=%dx%d projection=%.6f,%.6f,%.8f,%.8f\n",
                         static_cast<unsigned long long>(FrameCapture::Flips()), int(applied_gtao),
                         int(gtao_input.captured), u32(vs_info.pgm_hash), u32(ps->pgm_hash),
                         depth_id.index, target_id.index, state.width, state.height,
                         int(regs.screen_scissor.bottom_right_x),
                         int(regs.screen_scissor.bottom_right_y), projection[0], projection[1],
                         projection[2], projection[3]);
        }
    }
    DebugState.IncDrawCall();

    ResetBindings(false);
    CpuProfile::Mark(CpuProfile::Other);
    scheduler.KickRecording();
    CpuProfile::Mark(CpuProfile::Record);
}

void Rasterizer::DrawIndirect(bool is_indexed, VAddr arg_address, u32 offset, u32 stride,
                              u32 max_count, VAddr count_address, u16 vertex_sgpr_offset,
                              u16 instance_sgpr_offset) {
    RENDERER_TRACE;
    // sanctuary: like direct draws, handed to the recording thread after the pipeline selection
    // (else the GPU thread waited here for a whole frame of queued draws).
    const bool pipelined = UseDrawPipe() && FilterDrawPasses() &&
                           !SanctuaryToggle::Disabled(SanctuaryToggle::PipelinedIndirectDraws);
    if (!pipelined) {
        DrainDrawPipe();
        scheduler.PopPendingOperations();
        if (!FilterDraw()) {
            return;
        }
    }

    const DrawIndirectParams params = {
        .vertex_sgpr_offset = vertex_sgpr_offset,
        .instance_sgpr_offset = instance_sgpr_offset,
    };
    CpuProfile::Begin();
    CpuProfile::Count(CpuProfile::Lookups);
    const GraphicsPipeline* pipeline = pipeline_cache.GetGraphicsPipeline(params);
    CpuProfile::Mark(CpuProfile::PipelineLookup);
    if (!pipeline) {
        return;
    }
    const IndirectDraw indirect = {arg_address + offset, count_address, stride, max_count};
    if (pipelined) {
        PostDraw(pipeline, nullptr, is_indexed, 0, nullptr, &indirect);
        CpuProfile::Mark(CpuProfile::PacketBuild);
        return;
    }
    DrawIndirectRecord(pipeline, is_indexed, indirect);
    CpuProfile::Mark(CpuProfile::Indirect);
}

void Rasterizer::DrawIndirectRecord(const GraphicsPipeline* pipeline, bool is_indexed,
                                    const IndirectDraw& indirect) {
    if (DrawPipe::OnStageB()) {
        FrameCapture::Poll();
        scheduler.PopPendingOperations();
    }
    if (SkippedDraw(pipeline, 0)) {
        return;
    }
    const VAddr count_address = indirect.count;
    const u32 stride = indirect.stride;
    const u32 max_count = indirect.max_count;

    // Indirect arguments may be GPU-written: leave these draws on camera fallback.
    motion_draw = false;
    motion_geometry = 0;
    PrepareRenderState(pipeline);
    MaybeStartPost();
    if (upscaler->Enabled() && std::popcount(pipeline->GetGraphicsKey().mrt_mask) == 1) {
        const auto& viewport = Regs().viewports[0];
        upscaler->OnDraw(pipeline->GetStage(Shader::SwStage::Vertex).pgm_hash,
                         cb_descs[0].first, db_desc.first,
                         UiComposition::NativeViewport(viewport.xscale * 2, viewport.yscale * 2));
    }
    if (!BindResources(pipeline)) {
        return;
    }
    const auto state = BeginRendering(pipeline);

    BindVertexBuffers(pipeline);
    if (is_indexed) {
        BindIndexBuffer();
    }

    const auto [buffer, base] =
        buffer_cache.ObtainBuffer(indirect.args, stride * max_count, false);
    needs_barrier |= runtime.IsBufferAccessed(buffer, base, stride * max_count);

    const VideoCore::Buffer* count_buffer;
    u64 count_offset;
    if (count_address != 0) {
        std::tie(count_buffer, count_offset) = buffer_cache.ObtainBuffer(count_address, 4, false);
        needs_barrier |= runtime.IsBufferAccessed(count_buffer, count_offset, 4);
    }

    if (needs_barrier) {
        runtime.FlushBarriers();
    }

    // sanctuary: screen-space (clip disabled) draws into the upscaler's output-size images.
    push_data.xscale *= target_scale[0];
    push_data.xoffset *= target_scale[0];
    push_data.yscale *= target_scale[1];
    push_data.yoffset *= target_scale[1];
    pipeline->BindResources(set_writes, push_data);
    draw_jitter = {};
    if (upscaler->Enabled() && db_desc.first &&
        (db_desc.first == camera_motion->Depth() ||
         db_desc.first == camera_motion->GeometryDepth()) && Dw8Jittered(pipeline)) {
        draw_jitter = upscaler->Jitter();
    }
    UpdateDynamicState(pipeline, is_indexed);
    MarkPass(pipeline, state);
    scheduler.BeginRendering(state);
    if (auto* profiler = GpuProfiler::Get()) {
        profiler->CountDraw();
    }

    ASSERT(stride == (is_indexed ? sizeof(VkDrawIndexedIndirectCommand)
                                 : sizeof(VkDrawIndirectCommand)));
    const vk::Pipeline handle = pipeline->Handle();
    const vk::Pipeline square = SquarePass(*pipeline);
    const vk::Buffer args = buffer->Handle();
    const u64 args_offset = base;
    const vk::Buffer counts = count_address != 0 ? count_buffer->Handle() : vk::Buffer{};
    const u64 counts_offset = count_address != 0 ? count_offset : 0;
    const u32 checkpoint = NoteDraw("indirect draw", pipeline, max_count);
    scheduler.Record([=](vk::CommandBuffer cmdbuf) {
        Checkpoints::Start(cmdbuf, checkpoint);
        SCOPE_EXIT {
            Checkpoints::Finish(cmdbuf, checkpoint);
        };
        for (const vk::Pipeline bound : {handle, square}) {
            if (!bound) {
                break;
            }
            cmdbuf.bindPipeline(vk::PipelineBindPoint::eGraphics, bound);
            if (is_indexed) {
                if (counts) {
                    cmdbuf.drawIndexedIndirectCount(args, args_offset, counts, counts_offset, max_count,
                                                    stride);
                } else {
                    cmdbuf.drawIndexedIndirect(args, args_offset, max_count, stride);
                }
            } else if (counts) {
                cmdbuf.drawIndirectCount(args, args_offset, counts, counts_offset, max_count, stride);
            } else {
                cmdbuf.drawIndirect(args, args_offset, max_count, stride);
            }
        }
    });
    DebugState.IncDrawCall();

    ResetBindings(false);
    scheduler.KickRecording();
}

void Rasterizer::DispatchDirect() {
    RENDERER_TRACE;
    SanctuaryStats::dispatches.fetch_add(1, std::memory_order_relaxed);
    // sanctuary: like draws, handed to the draw recording thread after the pipeline selection.
    const bool pipelined = UseDrawPipe() && !SanctuaryToggle::Disabled(SanctuaryToggle::PipelinedDispatch);
    if (!pipelined) {
        DrainDrawPipe();
    }
    CpuProfile::Begin();
    CpuProfile::Count(CpuProfile::Lookups);
    const ComputePipeline* pipeline = pipeline_cache.GetComputePipeline();
    CpuProfile::Mark(CpuProfile::PipelineLookup);
    if (!pipeline) {
        return;
    }
    if (pipelined) {
        PostDraw(pipeline, nullptr, false, 0, &CsRegs());
        CpuProfile::Mark(CpuProfile::PacketBuild);
        return;
    }
    DispatchRecord(pipeline);
    CpuProfile::Mark(CpuProfile::Dispatch);
}

void Rasterizer::DispatchRecord(const ComputePipeline* pipeline) {
    FrameCapture::Poll();
    gbuffer_draw = false;

    scheduler.PopPendingOperations();
    DiagPassBoundary(true);

    const auto& cs_program = CsRegs();

    const auto& cs = pipeline->GetStage(Shader::SwStage::Compute);
    // After the resource binding: its transfers (image uploads, downloads) mark themselves.
    const auto mark = [&] {
        if (auto* profiler = GpuProfiler::Get()) {
            profiler->Mark(cs.pgm_hash ^ 0xD15Aull, [&] {
                return fmt::format("dispatch cs {:016x} ({}x{}x{} groups)", cs.pgm_hash,
                                   cs_program.dim_x, cs_program.dim_y, cs_program.dim_z);
            });
        }
    };
    if (upscaler->Enabled()) {
        upscaler->OnDispatch(cs.pgm_hash);
    }
    if (ExecuteShaderHLE(cs, Regs(), cs_program, *this)) {
        return;
    }

    if (!BindResources(pipeline)) {
        return;
    }

    if (needs_barrier) {
        runtime.FlushBarriers();
    }

    scheduler.EndRendering();
    mark();
    pipeline->BindResources(set_writes, push_data);

    const vk::Pipeline handle = pipeline->Handle();
    const u32 dim_x = cs_program.dim_x, dim_y = cs_program.dim_y, dim_z = cs_program.dim_z;
    if (FrameCapture::Active()) {
        FrameCapture::Dispatch(cs.pgm_hash, dim_x, dim_y, dim_z);
    }
    const u32 checkpoint =
        Checkpoints::Note("dispatch", cs.pgm_hash, 0, u64(dim_x) * dim_y * dim_z);
    scheduler.Record([=](vk::CommandBuffer cmdbuf) {
        if (Scheduler::FullBarriers()) {
            Scheduler::RecordFullBarrier(cmdbuf);
        }
        cmdbuf.bindPipeline(vk::PipelineBindPoint::eCompute, handle);
        Checkpoints::Start(cmdbuf, checkpoint);
        cmdbuf.dispatch(dim_x, dim_y, dim_z);
        Checkpoints::Finish(cmdbuf, checkpoint);
        if (Scheduler::FullBarriers()) {
            Scheduler::RecordFullBarrier(cmdbuf);
        }
    });
    DebugState.IncDispatch();
    ++dispatch_count;

    // knack_pc diagnostic: SANCTUARY_CAPTURE_DOWNLOAD=<hex address>:<bytes>:<hex cs hash>: in a
    // recorded frame, the GPU's copy of that region after the first dispatch and after each
    // dispatch of that shader, summarized in 28-float records (count, bad values, largest).
    static const auto download = [] {
        struct { VAddr addr = 0; u32 size = 0; u64 cs = 0; } d;
        if (const char* v = std::getenv("SANCTUARY_CAPTURE_DOWNLOAD")) {
            char* p;
            d.addr = std::strtoull(v, &p, 16);
            d.size = u32(std::strtoul(p + (*p == ':'), &p, 10));
            d.cs = std::strtoull(p + (*p == ':'), nullptr, 16);
        }
        return d;
    }();
    static u64 download_frame = ~u64(0);
    if (download.size && FrameCapture::IsRecording() &&
        (cs.pgm_hash == download.cs || download.cs == 1 || download_frame != FrameCapture::Flips())) {
        download_frame = FrameCapture::Flips();
        const auto bytes = buffer_cache.DebugRead(download.addr, download.size);
        const auto* f = reinterpret_cast<const float*>(bytes.data());
        u32 nonzero = 0, bad = 0;
        float largest = 0;
        std::string list;
        for (u32 i = 0; i < download.size / 4; ++i) {
            const float v = f[i];
            nonzero += v != 0.0f;
            if (!std::isfinite(v) || std::abs(v) > 1e6f) {
                if (bad++ < 16) {
                    list += fmt::format(" r{}[{}]={}", i / 28, i % 28, v);
                }
            } else {
                largest = std::max(largest, std::abs(v));
            }
        }
        std::string records;
        if (download.size <= 256) {
            for (u32 i = 0; i < download.size / 4; ++i) records += fmt::format(" {}", f[i]);
        } else
        for (u32 r = 0; r < download.size / 112 && records.size() < 600; ++r) {
            bool any = false;
            for (u32 k = 0; k < 28; ++k) any |= f[r * 28 + k] != 0.0f;
            if (any) records += fmt::format(" {}", r);
        }
        FrameCapture::Note(fmt::format("{}  download after cs {:08x}: nonzero {} bad {} largest {}{} records{}",
                                       '\n',
                                       u32(cs.pgm_hash), nonzero, bad, largest, list, records).c_str());
    }

    // sanctuary diagnostics: SANCTUARY_DIAG_IMAGES=1 writes the images a dispatch read and wrote, after
    // it, while a frame capture records (SANCTUARY_CAPTURE_TRIGGER).
    static const bool diag_images = [] {
        const char* images = std::getenv("SANCTUARY_DIAG_IMAGES");
        const char* stats = std::getenv("SANCTUARY_DIAG_STATS");
        return (images && *images == '1') || (stats && *stats == '1');
    }();
    if (diag_images && FrameCapture::IsRecording()) {
        char tag[32];
        std::snprintf(tag, sizeof(tag), "cs%08x", static_cast<u32>(cs.pgm_hash));
        const auto images = bound_images;
        const u32 diag_pass_index = FrameCapture::CurrentPassIndex();
        for (const auto image_id : images) {
            texture_cache.DiagDumpImage(image_id, tag, diag_pass_index);
        }
    }

    ResetBindings(true);
    scheduler.KickRecording();
}

void Rasterizer::DispatchIndirect(VAddr address, u32 offset, u32 size) {
    RENDERER_TRACE;
    // sanctuary: handed to the recording thread like direct dispatches.
    const bool pipelined = UseDrawPipe() && !SanctuaryToggle::Disabled(SanctuaryToggle::PipelinedIndirectDraws);
    if (!pipelined) {
        DrainDrawPipe();
    }
    CpuProfile::Begin();
    CpuProfile::Count(CpuProfile::Lookups);
    const ComputePipeline* pipeline = pipeline_cache.GetComputePipeline();
    CpuProfile::Mark(CpuProfile::PipelineLookup);
    if (!pipeline) {
        return;
    }
    if (pipelined) {
        const IndirectDraw indirect = {address + offset, 0, size, 1};
        PostDraw(pipeline, nullptr, false, 0, &CsRegs(), &indirect);
        CpuProfile::Mark(CpuProfile::PacketBuild);
        return;
    }
    DispatchIndirectRecord(pipeline, address + offset, size);
    CpuProfile::Mark(CpuProfile::Dispatch);
}

void Rasterizer::DispatchIndirectRecord(const ComputePipeline* pipeline, VAddr address,
                                        u32 size) {
    scheduler.PopPendingOperations();
    const u32 offset = 0;

    if (!BindResources(pipeline)) {
        return;
    }

    const auto [buffer, base] = buffer_cache.ObtainBuffer(address + offset, size, false);
    needs_barrier |= runtime.IsBufferAccessed(buffer, base, size);

    if (needs_barrier) {
        runtime.FlushBarriers();
    }

    scheduler.EndRendering();
    pipeline->BindResources(set_writes, push_data);

    const vk::Pipeline handle = pipeline->Handle();
    const vk::Buffer args = buffer->Handle();
    const u64 args_offset = base;
    const u32 checkpoint = Checkpoints::Note(
        "indirect dispatch", pipeline->GetStage(Shader::SwStage::Compute).pgm_hash, 0, 0);
    scheduler.Record([=](vk::CommandBuffer cmdbuf) {
        if (Scheduler::FullBarriers()) {
            Scheduler::RecordFullBarrier(cmdbuf);
        }
        cmdbuf.bindPipeline(vk::PipelineBindPoint::eCompute, handle);
        Checkpoints::Start(cmdbuf, checkpoint);
        cmdbuf.dispatchIndirect(args, args_offset);
        Checkpoints::Finish(cmdbuf, checkpoint);
        if (Scheduler::FullBarriers()) {
            Scheduler::RecordFullBarrier(cmdbuf);
        }
    });
    DebugState.IncDispatch();
    ++dispatch_count;

    ResetBindings(true);
    scheduler.KickRecording();
}

u64 Rasterizer::Flush() {
    DrainDrawPipe();
    const CpuProfile::Scope submit{CpuProfile::Submit};
    const u64 current_tick = scheduler.CurrentTick();
    SubmitInfo info{};
    scheduler.Flush(info);
    return current_tick;
}

void Rasterizer::Finish() {
    DrainDrawPipe();
    scheduler.Finish();
}

void Rasterizer::OnSubmit() {
    DrainDrawPipe();
    const CpuProfile::Scope work{CpuProfile::SubmitWork};
    // SANCTUARY_FRAME_STATS: the parts of a slow submission end (see Scheduler's "Slow submit").
    using Clock = std::chrono::steady_clock;
    const auto t0 = SanctuaryStats::enabled ? Clock::now() : Clock::time_point{};
    if (fault_process_pending) {
        fault_process_pending = false;
        buffer_cache.ProcessFaultBuffer();
    }
    const auto t1 = SanctuaryStats::enabled ? Clock::now() : t0;
    texture_cache.ProcessDownloadImages();
    const auto t2 = SanctuaryStats::enabled ? Clock::now() : t0;
    texture_cache.RunGarbageCollector();
    const auto t3 = SanctuaryStats::enabled ? Clock::now() : t0;
    runtime.TickFrame();
    if (SanctuaryStats::enabled) {
        const auto t4 = Clock::now();
        const auto ms = [](Clock::time_point a, Clock::time_point b) {
            return std::chrono::duration<double, std::milli>(b - a).count();
        };
        if (ms(t0, t4) >= 4.0) {
            std::printf("Slow submission end work: %.1f ms on %s: fault buffer %.1f, downloads "
                        "%.1f, GC %.1f, staging trim %.1f\n",
                        ms(t0, t4), DrawPipe::OnStageB() ? "stage B" : "stage A", ms(t0, t1),
                        ms(t1, t2), ms(t2, t3), ms(t3, t4));
        }
    }
}

const PreparedStage* Rasterizer::FindPreparedStage(const Shader::Info& stage) const {
    // Sharps a draw-preparation worker read from the same flattened user data.
    if (!bind_prepared || SanctuaryToggle::Disabled(SanctuaryToggle::PreparedResources)) {
        return nullptr;
    }
    for (u32 i = 0; i < bind_prepared->num_stages; ++i) {
        const auto& candidate = bind_prepared->stages[i];
        if (&candidate.program->info == &stage &&
            candidate.num_images == stage.images.size() &&
            candidate.num_samplers == stage.samplers.size() &&
            candidate.num_buffers == stage.buffers.size()) {
            return &candidate;
        }
    }
    return nullptr;
}

bool Rasterizer::BindHelperWanted() {
    // A spinning helper pays off only with cores to spare (the recording thread spins too).
    const char* env = std::getenv("SANCTUARY_TEXTURE_HELPER");
    if (env && env[0]) {
        return env[0] == '1';
    }
    // Measured neutral on 16 threads (docs/parallel_gpu.md): opt-in.
    return false;
}

bool Rasterizer::HelperEligible(const Pipeline* pipeline) const {
    // MsaaResolve records its copies on this thread only.
    if (pipeline->IsCompute() || !bind_helper.Available() || FrameCapture::Active() ||
        AmdGpu::MsaaResolve() || SanctuaryToggle::Disabled(SanctuaryToggle::TextureBindHelper) ||
        SanctuaryToggle::Disabled(SanctuaryToggle::TextureBindingMemo) ||
        SanctuaryToggle::Disabled(SanctuaryToggle::UpdateImageFastPath)) {
        return false;
    }
    for (const auto* stage : pipeline->GetStages()) {
        if (!stage) {
            continue;
        }
        // Mip arrays make the descriptor layout depend on the T#s.
        for (const auto& image : stage->images) {
            if (image.mip_fallback_mode != Shader::MipStorageFallbackMode::None) {
                return false;
            }
        }
        // Storage writes invalidate cached images from the buffer side.
        for (const auto& buffer : stage->buffers) {
            if (!buffer.IsSpecial() && buffer.is_written) {
                return false;
            }
        }
    }
    return true;
}

bool Rasterizer::TexturesBindableOnHelper(const Shader::Info& stage,
                                          const PreparedStage* prepared) {
    const u64 generation = texture_cache.RegistryGeneration();
    for (u32 image_index = 0; image_index < stage.images.size(); ++image_index) {
        const auto& image_desc = stage.images[image_index];
        if (image_desc.is_written) {
            return false;
        }
        const auto tsharp =
            prepared ? prepared->image_sharps[image_index] : image_desc.GetSharp(stage);
        const auto data_fmt = tsharp.GetDataFmt();
        const auto num_fmt = tsharp.GetNumberFmt();
        if (tsharp.Address() == 0 || data_fmt == AmdGpu::DataFormat::FormatInvalid ||
            !memory->IsValidGpuMapping(tsharp.Address(), 0) ||
            !IsKnownFormat(data_fmt, num_fmt)) {
            continue; // null descriptor
        }
        const auto& entry =
            prepared ? CachedImageDescEntry(tsharp, image_desc, prepared->image_hashes[image_index])
                     : CachedImageDescEntry(tsharp, image_desc);
        if (entry.found_generation != generation) {
            return false;
        }
        VideoCore::ImageId image_id = entry.found_id;
        auto* image = &texture_cache.GetImage(image_id);
        if (const auto depth_image_id = texture_cache.GetAssociatedDepth(*image)) {
            image_id = depth_image_id;
            image = &texture_cache.GetImage(image_id);
        }
        if (image->binding.needs_rebind || !texture_cache.IsUpToDate(image_id) ||
            scene_targets->Tracks(image->image_uid) ||
            (upscaler->Enabled() && upscaler->RedirectsSampled(image_id))) {
            return false;
        }
    }
    return true;
}

void Rasterizer::RunTextureTask(void* context) {
    auto& self = *static_cast<Rasterizer*>(context);
    CpuProfile::SetRole(CpuProfile::Helper);
    const CpuProfile::Scope busy{CpuProfile::Textures};
    auto& task = self.texture_task;
    for (u32 i = 0; i < task.count; ++i) {
        auto& stage = task.stages[i];
        if (!self.TexturesBindableOnHelper(*stage.info, stage.prepared)) {
            return;
        }
        auto binding = stage.binding;
        u32 write_index = stage.write_index;
        self.BindTextures(*stage.info, stage.prepared, binding, write_index, task.barrier, true);
        task.completed = i + 1;
    }
}

void Rasterizer::JoinBindHelper(void* context) {
    if (!BindHelper::OnHelper()) {
        static_cast<Rasterizer*>(context)->bind_helper.Join();
    }
}

bool Rasterizer::BindResources(const Pipeline* pipeline) {
    if (IsComputeImageCopy(pipeline) || IsComputeMetaClear(pipeline) ||
        IsComputeImageClear(pipeline)) {
        return false;
    }

    set_write_index = 0;
    set_writes.clear();
    buffer_infos.clear();
    image_infos.clear();
    gtao_input = {};
    // sanctuary: G-buffer passes sample material textures for a scene rendered below the output
    // size; the temporal upscaler restores the detail of the output's mip level (FSR guide:
    // log2(render / output)). Shadows, post-processing and UI keep the guest's bias. Diablo
    // III's G-buffer has five or more targets; DW8XL's three, and its material and effect
    // passes draw with the scene depth: the geometry the upscaler jitters (PrepareRenderState).
    sampler_lod_bias = 0.0f;
    const auto scene_material = [&] {
        const auto& key = static_cast<const GraphicsPipeline*>(pipeline)->GetGraphicsKey();
        if (!Dw8Layout()) return std::popcount(key.mrt_mask & 0xff) >= 5;
        const auto& regs = Regs();
        return db_desc.first &&
               (db_desc.first == camera_motion->Depth() ||
                db_desc.first == camera_motion->GeometryDepth()) &&
               (regs.num_indices > 6 || regs.num_instances.NumInstances() > 1);
    };
    if (!pipeline->IsCompute() && !SanctuaryToggle::Disabled(SanctuaryToggle::SceneMipBias) &&
        scene_material()) {
        sampler_lod_bias = upscaler->SceneMipBias();
        // Reported when it changes (0 after the upscale, the post chain's draws, is not news).
        static float reported = 0.0f;
        if (sampler_lod_bias != 0.0f && sampler_lod_bias != reported) {
            reported = sampler_lod_bias;
            std::printf("Upscaler: scene texture LOD bias %.2f\n", sampler_lod_bias);
        }
    }

    bool uses_dma = false;

    static const bool stats = std::getenv("SANCTUARY_FRAME_STATS") != nullptr;
    if (stats && ((helper_full + helper_partial + helper_serial) & 1023) == 0) {
        static auto window = std::chrono::steady_clock::now();
        const auto now = std::chrono::steady_clock::now();
        if (now - window >= std::chrono::seconds(5)) {
            window = now;
            const double forks = std::max<double>(1, helper_full + helper_partial);
            std::printf("Texture helper: %llu binds in parallel, %llu partly, %llu serial; "
                        "per fork %.0f cycles helper task, %.0f cycles GPU thread wait\n",
                        static_cast<unsigned long long>(helper_full),
                        static_cast<unsigned long long>(helper_partial),
                        static_cast<unsigned long long>(helper_serial),
                        bind_helper.task_cycles.exchange(0) / forks,
                        bind_helper.wait_cycles / forks);
            bind_helper.wait_cycles = 0;
            helper_full = helper_partial = helper_serial = 0;
        }
    }

    // Bind resource buffers and textures.
    Shader::Backend::Bindings binding{};
    push_data = MakeUserData(Regs());
    CpuProfile::Mark(CpuProfile::Other);
    if (!HelperEligible(pipeline)) {
        ++helper_serial;
        for (const auto* stage : pipeline->GetStages()) {
            if (!stage) {
                continue;
            }
            set_writes.resize(set_writes.size() + stage->buffers.size() + stage->images.size() +
                              stage->samplers.size());
            stage->PushUd(binding, push_data);
            const PreparedStage* prepared = FindPreparedStage(*stage);
            BindBuffers(*stage, prepared, binding, push_data, set_write_index);
            CpuProfile::Mark(CpuProfile::Buffers);
            BindTextures(*stage, prepared, binding, set_write_index, needs_barrier);
            CpuProfile::Mark(CpuProfile::Textures);
            uses_dma |= stage->uses_dma;
        }
    } else {
        // sanctuary: textures on the helper, buffers here. Without mip arrays every stage's
        // descriptors are [buffers][images][samplers], one each, so both sides know their
        // binding numbers and descriptor write slots up front.
        struct BufferStage {
            const Shader::Info* info;
            const PreparedStage* prepared;
            Shader::Backend::Bindings binding;
            u32 write_index;
        };
        std::array<BufferStage, Shader::MaxStageTypes> buffer_stages;
        auto& task = texture_task;
        task.count = 0;
        task.completed = 0;
        task.barrier = false;
        for (const auto* stage : pipeline->GetStages()) {
            if (!stage) {
                continue;
            }
            const u32 num_buffers = static_cast<u32>(stage->buffers.size());
            const u32 num_descriptors =
                num_buffers + static_cast<u32>(stage->images.size() + stage->samplers.size());
            set_writes.resize(set_writes.size() + num_descriptors);
            stage->PushUd(binding, push_data);
            const PreparedStage* prepared = FindPreparedStage(*stage);
            buffer_stages[task.count] = {stage, prepared, binding, set_write_index};
            auto texture_binding = binding;
            texture_binding.buffer += num_buffers;
            texture_binding.unified += num_buffers;
            task.stages[task.count] = {stage, prepared, texture_binding,
                                       set_write_index + num_buffers};
            ++task.count;
            binding.buffer += num_buffers;
            binding.unified += num_descriptors;
            set_write_index += num_descriptors;
            uses_dma |= stage->uses_dma;
        }
        bind_helper.Fork(&RunTextureTask, this);
        CpuProfile::Mark(CpuProfile::Other);
        for (u32 i = 0; i < task.count; ++i) {
            auto& stage = buffer_stages[i];
            BindBuffers(*stage.info, stage.prepared, stage.binding, push_data, stage.write_index);
        }
        CpuProfile::Mark(CpuProfile::Buffers);
        if (draw_inputs.pending && !SanctuaryToggle::Disabled(SanctuaryToggle::EarlyDrawInputs)) {
            ResolveVertexBuffers(draw_inputs.pipeline, draw_inputs.prepared);
            if (draw_inputs.is_indexed) {
                ResolveIndexBuffer(draw_inputs.index_offset);
            }
            draw_inputs.resolved = true;
        }
        CpuProfile::Mark(CpuProfile::DrawInputs);
        bind_helper.Join();
        CpuProfile::Mark(CpuProfile::HelperWait);
        needs_barrier |= task.barrier;
        ++(task.completed == task.count ? helper_full
                                        : task.completed ? helper_partial : helper_serial);
        // Stages the helper left (an image needing work that records commands).
        for (u32 i = task.completed; i < task.count; ++i) {
            auto& stage = task.stages[i];
            u32 write_index = stage.write_index;
            BindTextures(*stage.info, stage.prepared, stage.binding, write_index, needs_barrier);
        }
        CpuProfile::Mark(CpuProfile::Textures);
    }

    if (uses_dma) {
        buffer_cache.SynchronizeDmaBuffers();
        fault_process_pending = true;
        CpuProfile::Mark(CpuProfile::Buffers);
    }

    return true;
}

void Rasterizer::BindVertexBuffers(const GraphicsPipeline* pipeline, const PreparedDraw* prepared) {
    ResolveVertexBuffers(pipeline, prepared);
    EmitVertexBuffers();
}

void Rasterizer::EmitVertexBuffers() {
    // sanctuary: only the used entries go into the recording chunk (the static vectors hold 32 of
    // each: ~3 KiB copied per draw).
    auto& v = vertex_binds;
    const bool dynamic_input = instance.IsVertexInputDynamicState();
    const u32 num_buffers = v.num_buffers;
    scheduler.ReserveRecordData(
        v.bindings.size() * sizeof(v.bindings[0]) + v.attributes.size() * sizeof(v.attributes[0]) +
        num_buffers * (sizeof(vk::Buffer) + 3 * sizeof(vk::DeviceSize)) + 128);
    if (dynamic_input) {
        scheduler.Record([bindings = scheduler.RecordData(std::span<const vk::VertexInputBindingDescription2EXT>{v.bindings.data(), v.bindings.size()}),
                          attributes = scheduler.RecordData(std::span<const vk::VertexInputAttributeDescription2EXT>{
                              v.attributes.data(), v.attributes.size()})](
                             vk::CommandBuffer cmdbuf) {
            cmdbuf.setVertexInputEXT(bindings, attributes);
        });
    }
    if (num_buffers == 0) {
        return;
    }
    const auto buffers = scheduler.RecordData(std::span<const vk::Buffer>{v.host_buffers.data(), num_buffers});
    const auto offsets = scheduler.RecordData(std::span<const vk::DeviceSize>{v.host_offsets.data(), num_buffers});
    if (dynamic_input) {
        scheduler.Record([num_buffers, buffers, offsets](vk::CommandBuffer cmdbuf) {
            cmdbuf.bindVertexBuffers(0, num_buffers, buffers.data(), offsets.data());
        });
        return;
    }
    const auto sizes = scheduler.RecordData(std::span<const vk::DeviceSize>{v.host_sizes.data(), num_buffers});
    const auto strides = scheduler.RecordData(std::span<const vk::DeviceSize>{v.host_strides.data(), num_buffers});
    scheduler.Record([num_buffers, buffers, offsets, sizes, strides](vk::CommandBuffer cmdbuf) {
        cmdbuf.bindVertexBuffers2(0, num_buffers, buffers.data(), offsets.data(), sizes.data(),
                                  strides.data());
    });
}

void Rasterizer::ResolveVertexBuffers(const GraphicsPipeline* pipeline,
                                      const PreparedDraw* prepared) {
    const auto& regs = Regs();
    auto& v = vertex_binds;
    v.num_buffers = 0;
    v.host_buffers.clear();
    v.host_offsets.clear();
    v.host_sizes.clear();
    v.host_strides.clear();
    auto& attributes = v.attributes;
    auto& bindings = v.bindings;
    attributes.clear();
    bindings.clear();
    VertexInputs<vk::VertexInputBindingDivisorDescriptionEXT> divisors;
    VertexInputs<AmdGpu::Buffer> guest_buffers;
    // Inputs a draw-preparation worker read from the same registers and (verified) user data.
    const auto& fetch = pipeline->GetFetchShader();
    const PreparedVertexInputs* ready =
        prepared && prepared->vertex.valid && instance.IsVertexInputDynamicState() && fetch &&
                fetch->attributes.size() == prepared->vertex.count && !FrameCapture::Active() &&
                !SanctuaryToggle::Disabled(SanctuaryToggle::PreparedResources)
            ? &prepared->vertex
            : nullptr;
    if (ready) {
        attributes.assign(ready->attributes, ready->attributes + ready->count);
        bindings.assign(ready->bindings, ready->bindings + ready->count);
        guest_buffers.assign(ready->buffers, ready->buffers + ready->count);
    } else {
        pipeline->GetVertexInputs(attributes, bindings, divisors, guest_buffers,
                                  regs.vgt_instance_step_rate_0, regs.vgt_instance_step_rate_1);
    }

    if (bindings.empty()) {
        // If there are no bindings, there is nothing further to do.
        return;
    }
    if (motion_draw && !guest_buffers.empty()) {
        // Include every stream: identical position buffers can be paired with different
        // skinning/instance data. Index topology and base offsets are matched separately.
        motion_geometry = ready ? ready->buffers_hash
                                : XXH3_64bits(guest_buffers.data(),
                                              guest_buffers.size() * sizeof(AmdGpu::Buffer));
    }
    // knack_pc: the vertex streams and attribute formats of SANCTUARY_CAPTURE_PS draws.
    static const u64 watched_ps = [] {
        const char* v = std::getenv("SANCTUARY_CAPTURE_PS");
        return v ? std::strtoull(v, nullptr, 16) : 0;
    }();
    if (watched_ps && FrameCapture::Active()) {
        const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
        if (ps && ps->pgm_hash == watched_ps) {
            for (u32 i = 0; i < guest_buffers.size(); ++i) {
                const auto& vb = guest_buffers[i];
                if (vb.base_address && memory->IsValidGpuMapping(vb.base_address, 0)) {
                    FrameCapture::Buffer(0xFE7C0000u + i, i, vb.base_address,
                                         reinterpret_cast<const void*>(vb.base_address),
                                         memory->ClampRangeSize(vb.base_address, vb.GetSize()));
                }
            }
            std::string formats;
            for (const auto& a : attributes) {
                formats += fmt::format(" loc{}:b{}:{}+{}", a.location, a.binding,
                                       vk::to_string(a.format), a.offset);
            }
            for (const auto& b : bindings) {
                formats += fmt::format(" b{}:stride{}", b.binding, b.stride);
            }
            FrameCapture::Text("  vertex inputs" + formats);
            // GitHub #32: the streams whole and exact, and (in ResolveIndexBuffer) the indices.
            // SANCTUARY_CAPTURE_RAW_INDICES=<n>[,<n>...]: only draws of those index counts. Each
            // stream once (the attributes of an interleaved buffer share it at small offsets).
            static const std::vector<u32> raw_counts = [] {
                std::vector<u32> counts;
                if (const char* v = std::getenv("SANCTUARY_CAPTURE_RAW_INDICES")) {
                    for (const char* p = v; *p;) {
                        char* end;
                        counts.push_back(u32(std::strtoul(p, &end, 10)));
                        p = *end ? end + 1 : end;
                    }
                }
                return counts;
            }();
            const bool raw = raw_counts.empty() ||
                             std::ranges::find(raw_counts, Regs().num_indices) != raw_counts.end();
            if (raw) {
                ++capture_raw_draw;
            }
            std::vector<VAddr> dumped;
            for (u32 i = 0; raw && i < guest_buffers.size(); ++i) {
                const auto& vb = guest_buffers[i];
                const bool seen = std::ranges::any_of(dumped, [&](VAddr base) {
                    return vb.base_address >= base && vb.base_address < base + vb.GetStride();
                });
                if (!seen && vb.base_address && memory->IsValidGpuMapping(vb.base_address, 0)) {
                    dumped.push_back(vb.base_address);
                    CaptureRaw(fmt::format("vb{}_at{:x}_stride{}", i, vb.base_address,
                                           u32(vb.GetStride())),
                               vb.base_address,
                               memory->ClampRangeSize(vb.base_address, vb.GetSize()));
                }
            }
            capture_raw_indices = raw;
        }
    }
    // Object motion research: vertex streams of G-buffer draws.
    if (FrameCapture::Active() && gbuffer_draw) {
        for (const auto& vb : guest_buffers) {
            char note[128];
            std::snprintf(note, sizeof(note), "\n  gb vb at %#llx size %u stride %u",
                          (unsigned long long)vb.base_address, u32(vb.GetSize()),
                          u32(vb.GetStride()));
            FrameCapture::Note(note);
        }
    }

    struct BufferRange {
        VAddr base_address;
        VAddr end_address;
        const VideoCore::Buffer* buffer;
        u64 offset;

        [[nodiscard]] size_t GetSize() const {
            return end_address - base_address;
        }
    };

    // Build list of ranges covering the requested buffers
    VertexInputs<BufferRange> ranges{};
    VertexInputs<BufferRange> ranges_merged{};
    if (ready) {
        for (u32 i = 0; i < ready->num_ranges; ++i) {
            ranges_merged.emplace_back(ready->ranges[i].base, ready->ranges[i].end);
        }
    } else {
        for (const auto& buffer : guest_buffers) {
            if (buffer.base_address != 0 && buffer.GetSize() > 0) {
                ranges.emplace_back(buffer.base_address, buffer.base_address + buffer.GetSize());
            }
        }
    }

    // Merge connecting ranges together
    if (!ranges.empty()) {
        std::ranges::sort(ranges, [](const BufferRange& lhv, const BufferRange& rhv) {
            return lhv.base_address < rhv.base_address;
        });
        ranges_merged.emplace_back(ranges[0]);
        for (auto range : ranges) {
            auto& prev_range = ranges_merged.back();
            if (prev_range.end_address < range.base_address) {
                ranges_merged.emplace_back(range);
            } else {
                prev_range.end_address = std::max(prev_range.end_address, range.end_address);
            }
        }
    }

    // Map buffers for merged ranges
    for (auto& range : ranges_merged) {
        const u64 size = memory->ClampRangeSize(range.base_address, range.GetSize());
        std::tie(range.buffer, range.offset) =
            buffer_cache.ObtainBuffer(range.base_address, size, false);
        needs_barrier |= runtime.IsBufferAccessed(range.buffer, range.offset, size);
    }

    // Bind vertex buffers
    auto& host_buffers = v.host_buffers;
    auto& host_offsets = v.host_offsets;
    auto& host_sizes = v.host_sizes;
    auto& host_strides = v.host_strides;
    u32 stream_with_memory = 0;
    for (const auto& buffer : guest_buffers) {
        if (buffer.base_address != 0 && buffer.GetSize() > 0) {
            const auto host_buffer_info =
                ready ? ranges_merged.begin() + ready->range_index[stream_with_memory++]
                      : std::ranges::find_if(ranges_merged, [&](const BufferRange& range) {
                            return buffer.base_address >= range.base_address &&
                                   buffer.base_address < range.end_address;
                        });
            ASSERT(host_buffer_info != ranges_merged.cend());
            host_buffers.emplace_back(host_buffer_info->buffer->Handle());
            host_offsets.push_back(host_buffer_info->offset + buffer.base_address -
                                   host_buffer_info->base_address);
        } else {
            host_buffers.emplace_back(VK_NULL_HANDLE);
            host_offsets.push_back(0);
        }
        host_sizes.push_back(buffer.GetSize());
        host_strides.push_back(buffer.GetStride());
    }

    v.num_buffers = static_cast<u32>(guest_buffers.size());
}

// GitHub #32 (SANCTUARY_CAPTURE_PS): guest memory written as is next to the capture text, as
// draw<N>_<what>.bin.
void Rasterizer::CaptureRaw(const std::string& what, VAddr address, u64 size) {
    const char* user = std::getenv("SANCTUARY_GPU_USER_DIR");
    const char* dir = std::getenv("SANCTUARY_CAPTURE_DIR");
    const std::filesystem::path path =
        (dir && dir[0] ? std::filesystem::path(dir)
                       : std::filesystem::path(user && user[0] ? user : "user") / "captures") /
        fmt::format("draw{}_{}.bin", capture_raw_draw, what);
    if (std::FILE* file = std::fopen(path.string().c_str(), "wb")) {
        std::fwrite(reinterpret_cast<const void*>(address), 1, std::min<u64>(size, 64_MB), file);
        std::fclose(file);
    }
}

void Rasterizer::BindIndexBuffer(u32 index_offset) {
    ResolveIndexBuffer(index_offset);
    EmitIndexBuffer();
}

void Rasterizer::EmitIndexBuffer() {
    scheduler.Record([handle = index_bind.handle, offset = index_bind.offset,
                      type = index_bind.type](vk::CommandBuffer cmdbuf) {
        cmdbuf.bindIndexBuffer(handle, offset, type);
    });
}

void Rasterizer::ResolveIndexBuffer(u32 index_offset) {
    const auto& regs = Regs();

    // Figure out index type and size.
    const bool is_index16 = regs.index_buffer_type.index_type == AmdGpu::IndexType::Index16;
    const vk::IndexType index_type = is_index16 ? vk::IndexType::eUint16 : vk::IndexType::eUint32;
    const u32 index_size = is_index16 ? sizeof(u16) : sizeof(u32);
    const VAddr index_address =
        regs.index_base_address.Address<VAddr>() + index_offset * index_size;

    // Bind index buffer.
    const u32 index_buffer_size = regs.num_indices * index_size;
    if (capture_raw_indices) {
        capture_raw_indices = false;
        CaptureRaw(fmt::format("ib{}", index_size * 8), index_address, index_buffer_size);
    }
    const auto [buffer, offset] =
        buffer_cache.ObtainBuffer(index_address, index_buffer_size, false);
    needs_barrier |= runtime.IsBufferAccessed(buffer, offset, index_buffer_size);
    index_bind = {buffer->Handle(), offset, index_type};
}

void Rasterizer::ResetBindings(bool is_compute) {
    for (auto& image_id : bound_images) {
        texture_cache.GetImage(image_id).binding = {};
    }
    for (const auto [buffer, offset, size, is_written] : bound_buffers) {
        const auto dst_stage = is_compute ? vk::PipelineStageFlagBits2::eComputeShader
                                          : vk::PipelineStageFlagBits2::eAllGraphics;
        const auto write_flag =
            is_written ? vk::AccessFlagBits2::eShaderWrite : vk::AccessFlagBits2::eNone;
        runtime.AccessBuffer(buffer, offset, size, dst_stage,
                             vk::AccessFlagBits2::eShaderRead | write_flag);
    }
    bound_images.clear();
    bound_buffers.clear();
    needs_barrier = false;
}

bool Rasterizer::IsComputeMetaClear(const Pipeline* pipeline) {
    if (!pipeline->IsCompute()) {
        return false;
    }

    // Most of the time when a metadata is updated with a shader it gets cleared. It means
    // we can skip the whole dispatch and update the tracked state instead. Also, it is not
    // intended to be consumed and in such rare cases (e.g. HTile introspection, CRAA) we
    // will need its full emulation anyways.
    const auto& info = pipeline->GetStage(Shader::SwStage::Compute);

    // Assume if a shader reads metadata, it is a copy shader.
    for (const auto& desc : info.buffers) {
        const VAddr address = desc.GetSharp(info).base_address;
        if (!desc.IsSpecial() && !desc.is_written && texture_cache.IsMeta(address)) {
            return false;
        }
    }

    // Metadata surfaces are tiled and thus need address calculation to be written properly.
    // If a shader wants to encode HTILE, for example, from a depth image it will have to compute
    // proper tile address from dispatch invocation id. This address calculation contains an xor
    // operation so use it as a heuristic for metadata writes that are probably not clears.
    if (!info.has_bitwise_xor) {
        // Assume if a shader writes metadata without address calculation, it is a clear shader.
        for (const auto& desc : info.buffers) {
            const VAddr address = desc.GetSharp(info).base_address;
            if (!desc.IsSpecial() && desc.is_written && texture_cache.ClearMeta(address)) {
                // Assume all slices were updates
                LOG_TRACE(Render_Vulkan, "Metadata update skipped");
                return true;
            }
        }
    }
    return false;
}

bool Rasterizer::IsComputeImageCopy(const Pipeline* pipeline) {
    if (!pipeline->IsCompute()) {
        return false;
    }

    // Ensure shader only has 2 bound buffers
    const auto& cs_pgm = CsRegs();
    const auto& info = pipeline->GetStage(Shader::SwStage::Compute);
    if (cs_pgm.num_thread_x.full != 64 || info.buffers.size() != 2 || !info.images.empty()) {
        return false;
    }

    // Those 2 buffers must both be formatted. One must be source and another destination.
    const auto& desc0 = info.buffers[0];
    const auto& desc1 = info.buffers[1];
    if (!desc0.is_formatted || !desc1.is_formatted || desc0.is_written == desc1.is_written) {
        return false;
    }

    // Buffers must have the same size and each thread of the dispatch must copy 1 dword of data
    const AmdGpu::Buffer buf0 = desc0.GetSharp(info);
    const AmdGpu::Buffer buf1 = desc1.GetSharp(info);
    if (buf0.GetSize() != buf1.GetSize() || cs_pgm.dim_x != (buf0.GetSize() / 256)) {
        return false;
    }

    // Find images the buffer alias
    const auto image0_id = texture_cache.FindImageFromRange(buf0.base_address, buf0.GetSize());
    if (!image0_id) {
        return false;
    }
    const auto image1_id =
        texture_cache.FindImageFromRange(buf1.base_address, buf1.GetSize(), false);
    if (!image1_id) {
        return false;
    }

    // Image copy must be valid
    VideoCore::Image& image0 = texture_cache.GetImage(image0_id);
    VideoCore::Image& image1 = texture_cache.GetImage(image1_id);
    if (image0.info.guest_size != image1.info.guest_size ||
        image0.info.pitch != image1.info.pitch || image0.info.guest_size != buf0.GetSize() ||
        image0.info.num_bits != image1.info.num_bits) {
        return false;
    }

    // Perform image copy
    VideoCore::Image& src_image = desc0.is_written ? image1 : image0;
    VideoCore::Image& dst_image = desc0.is_written ? image0 : image1;
    if (scene_debug_frame) {
        std::printf("Scene compute copy: %s %ux%u at %#llx (proxy %d) -> %s %ux%u at %#llx (proxy %d, "
                    "eligible %d)\n",
                    vk::to_string(src_image.info.pixel_format).c_str(), src_image.info.size.width,
                    src_image.info.size.height, (unsigned long long)src_image.info.guest_address,
                    int(src_image.scene_proxy), vk::to_string(dst_image.info.pixel_format).c_str(),
                    dst_image.info.size.width, dst_image.info.size.height,
                    (unsigned long long)dst_image.info.guest_address, int(dst_image.scene_proxy),
                    int(scene_targets->Eligible(dst_image)));
    }
    // sanctuary: DW8XL copies its scene depth into a linear-depth target this way: between the
    // proxies when the depth is drawn at another size (no resolve to the guest size first).
    if (scene_targets->CopyDepthToColor(desc0.is_written ? image1_id : image0_id,
                                        desc0.is_written ? image0_id : image1_id)) {
        dst_image.flags |= VideoCore::ImageFlagBits::GpuModified;
        dst_image.flags &= ~VideoCore::ImageFlagBits::Dirty;
        return true;
    }
    runtime.CopyColorAndDepth(&src_image, &dst_image);
    return true;
}

bool Rasterizer::IsComputeImageClear(const Pipeline* pipeline) {
    if (!pipeline->IsCompute()) {
        return false;
    }

    // Ensure shader only has 2 bound buffers
    const auto& cs_pgm = CsRegs();
    const auto& info = pipeline->GetStage(Shader::SwStage::Compute);
    if (cs_pgm.num_thread_x.full != 64 || info.buffers.size() != 2 || !info.images.empty()) {
        return false;
    }

    // From those 2 buffers, first must hold the clear vector and second the image being cleared
    const auto& desc0 = info.buffers[0];
    const auto& desc1 = info.buffers[1];
    if (desc0.is_formatted || !desc1.is_formatted || desc0.is_written || !desc1.is_written) {
        return false;
    }

    // First buffer must have size of vec4 and second the size of a single layer
    const AmdGpu::Buffer buf0 = desc0.GetSharp(info);
    const AmdGpu::Buffer buf1 = desc1.GetSharp(info);
    const u32 buf1_bpp = AmdGpu::NumBitsPerBlock(buf1.GetDataFmt());
    if (buf0.GetSize() != 16 || (cs_pgm.dim_x * 128ULL * (buf1_bpp / 8)) != buf1.GetSize()) {
        return false;
    }

    // Find image the buffer alias
    const auto image1_id =
        texture_cache.FindImageFromRange(buf1.base_address, buf1.GetSize(), false);
    if (!image1_id) {
        return false;
    }

    // Image clear must be valid
    VideoCore::Image& image1 = texture_cache.GetImage(image1_id);
    if (image1.info.guest_size != buf1.GetSize() || image1.info.num_bits != buf1_bpp ||
        image1.info.props.is_depth) {
        return false;
    }

    // Perform image clear
    const float* values = reinterpret_cast<float*>(buf0.base_address);
    const vk::ClearValue clear = {
        .color = {.float32 = std::array<float, 4>{values[0], values[1], values[2], values[3]}},
    };
    const VideoCore::SubresourceRange range = {
        .base =
            {
                .level = 0,
                .layer = 0,
            },
        .extent = image1.info.resources,
    };
    runtime.ClearImage(&image1, range, clear);
    return true;
}

void Rasterizer::BindBuffers(const Shader::Info& stage, const PreparedStage* prepared,
                             Shader::Backend::Bindings& binding,
                             Shader::PushData& push_data, u32& write_index) {
    const u64 alignment = instance.StorageMinAlignment();
    for (u32 buffer_index = 0; buffer_index < stage.buffers.size(); ++buffer_index) {
        const auto& desc = stage.buffers[buffer_index];
        const RingBinding* ring = num_ring_stages ? FindRingBinding(stage, buffer_index) : nullptr;
        if (ring) {
            // Copied by the GPU command thread into the constant ring (read-only).
            // sanctuary: dump the ring's own copy, not the guest address. A binding whose bytes came
            // from the host keeps `address` as a label only, and it can be zero; IsValidGpuMapping
            // merely range checks against the 40 bit GPU limit, so zero passed through and the
            // dump read address zero (crash on the frame capture key).
            if (FrameCapture::Active()) {
                FrameCapture::Buffer(stage.pgm_hash, buffer_index, ring->address,
                                     constant_ring->Data(ring->offset), ring->size);
            }
            if (ring->size == 448 && stage.pgm_hash == Dw8SunShader && Dw8Layout()) {
                const auto* sun = reinterpret_cast<const float*>(constant_ring->Data(ring->offset));
                camera_motion->OnDw8SunCamera(sun + 84);
                if (camera_log_path) {
                    LogDw8Camera(sun);
                }
            }
            if (!desc.IsSpecial()) {
                // Diablo III: the per-draw block with the object-to-clip matrix.
                if (ring->size == CameraMotion::ObjectBlockSize &&
                    stage.sw_stage == Shader::SwStage::Vertex && camera_motion->Enabled()) {
                    if (camera_motion->OnObjectBlock(
                            reinterpret_cast<const float*>(constant_ring->Data(ring->offset)),
                            stage.pgm_hash) &&
                        db_desc.first) {
                        camera_motion->NoteGeometryDepth(db_desc.first);
                        if (Regs().depth_control.depth_write_enable) {
                            camera_motion->NoteGtaoDepth(
                                db_desc.first,
                                reinterpret_cast<const float*>(constant_ring->Data(ring->offset)));
                        }
                    }
                }
                if (gbuffer_draw && Dw8Layout() && stage.sw_stage == Shader::SwStage::Vertex &&
                    ring->size <= 4096) {
                    const auto& vp = Regs().viewports[0];
                    if (!dw8_object_valid) {
                        dw8_object_valid = CameraMotion::Dw8ObjectPosition(
                            reinterpret_cast<const float*>(constant_ring->Data(ring->offset)),
                            u32(ring->size / 4), dw8_object_position);
                    }
                    camera_motion->OnDw8Constants(
                        reinterpret_cast<const float*>(constant_ring->Data(ring->offset)),
                        u32(ring->size / 4), vp.xscale < 0.0f, vp.yscale > 0.0f, Dw8DepthScale(),
                        Dw8DepthOffset());
                }
                if (ring->size == 864 && gbuffer_draw &&
                    memory->IsValidGpuMapping(ring->address, 0)) {
                    camera_motion->OnConstants(reinterpret_cast<const float*>(ring->address));
                }
                push_data.AddOffset(binding.buffer, 0);
            }
            buffer_infos.emplace_back(constant_ring->Handle(), ring->offset, ring->size);
        } else if (desc.IsSpecial()) {
            if (desc.buffer_type == Shader::BufferType::GdsBuffer) {
                const auto* gds_buf = buffer_cache.GetGdsBuffer();
                buffer_infos.emplace_back(gds_buf->Handle(), 0, gds_buf->SizeBytes());
                needs_barrier |= runtime.IsBufferAccessed(gds_buf, 0, gds_buf->SizeBytes());
            } else if (desc.buffer_type == Shader::BufferType::Flatbuf) {
                auto& vk_buffer = buffer_cache.GetStreamBuffer();
                const u32 ubo_size = stage.FlatUserData().size() * sizeof(u32);
                if (FrameCapture::Active()) {
                    FrameCapture::Buffer(stage.pgm_hash, binding.buffer, 0,
                                         stage.FlatUserData().data(), ubo_size);
                }
                const u64 offset =
                    vk_buffer.Copy(stage.FlatUserData().data(), ubo_size, alignment);
                buffer_infos.emplace_back(vk_buffer.Handle(), offset, ubo_size);
            } else if (desc.buffer_type == Shader::BufferType::ClipPlanes) {
                // Permutations compiled without enabled planes never read the buffer, so the
                // declared binding is satisfied with a null descriptor instead of a copy.
                if (Regs().clipper_control.user_clip_plane_enable == 0) {
                    buffer_infos.emplace_back(VK_NULL_HANDLE, 0, VK_WHOLE_SIZE);
                } else {
                    auto& vk_buffer = buffer_cache.GetStreamBuffer();
                    std::array<float, AmdGpu::NUM_CLIP_PLANES * 4> planes{};
                    for (u32 i = 0; i < AmdGpu::NUM_CLIP_PLANES; ++i) {
                        const auto& plane = Regs().clip_user_data[i];
                        planes[i * 4 + 0] = std::bit_cast<float>(plane.data_x);
                        planes[i * 4 + 1] = std::bit_cast<float>(plane.data_y);
                        planes[i * 4 + 2] = std::bit_cast<float>(plane.data_z);
                        planes[i * 4 + 3] = std::bit_cast<float>(plane.data_w);
                    }
                    const u32 ubo_size = static_cast<u32>(sizeof(planes));
                    const u64 offset = vk_buffer.Copy(planes.data(), ubo_size, alignment);
                    buffer_infos.emplace_back(vk_buffer.Handle(), offset, ubo_size);
                }
            } else if (desc.buffer_type == Shader::BufferType::BdaPagetable) {
                const auto* bda_buffer = buffer_cache.GetBdaPageTableBuffer();
                buffer_infos.emplace_back(bda_buffer->Handle(), 0, bda_buffer->SizeBytes());
            } else if (desc.buffer_type == Shader::BufferType::FaultBuffer) {
                const auto* fault_buffer = buffer_cache.GetFaultBuffer();
                buffer_infos.emplace_back(fault_buffer->Handle(), 0, fault_buffer->SizeBytes());
            } else if (desc.buffer_type == Shader::BufferType::SharedMemory) {
                auto& lds_buffer = buffer_cache.GetStreamBuffer();
                const auto& cs_program = CsRegs();
                const auto lds_size = cs_program.SharedMemSize() * cs_program.NumWorkgroups();
                const auto [data, offset] = lds_buffer.Map(lds_size, alignment);
                std::memset(data, 0, lds_size);
                lds_buffer.Commit();
                buffer_infos.emplace_back(lds_buffer.Handle(), offset, lds_size);
            } else {
                UNREACHABLE_MSG("Unexpected buffer type {}", u32(desc.buffer_type));
            }
        } else {
            const auto vsharp =
                prepared ? prepared->buffer_sharps[buffer_index] : desc.GetSharp(stage);
            if (stage.pgm_hash == Dw8SunShader && vsharp.GetSize() == 448 && Dw8Layout() &&
                memory->IsValidGpuMapping(vsharp.base_address, 448)) {
                const auto* sun = reinterpret_cast<const float*>(vsharp.base_address);
                camera_motion->OnDw8SunCamera(sun + 84);
                if (camera_log_path) {
                    LogDw8Camera(sun);
                }
            }
            if (vsharp.GetSize() == CameraMotion::ObjectBlockSize &&
                stage.sw_stage == Shader::SwStage::Vertex && camera_motion->Enabled() &&
                memory->IsValidGpuMapping(vsharp.base_address, CameraMotion::ObjectBlockSize)) {
                if (camera_motion->OnObjectBlock(
                        reinterpret_cast<const float*>(vsharp.base_address), stage.pgm_hash) &&
                    db_desc.first) {
                    camera_motion->NoteGeometryDepth(db_desc.first);
                    if (Regs().depth_control.depth_write_enable) {
                        camera_motion->NoteGtaoDepth(
                            db_desc.first, reinterpret_cast<const float*>(vsharp.base_address));
                    }
                }
            }
            if (gbuffer_draw && Dw8Layout() && stage.sw_stage == Shader::SwStage::Vertex &&
                vsharp.GetSize() >= 112 && vsharp.GetSize() <= 4096 &&
                memory->IsValidGpuMapping(vsharp.base_address, vsharp.GetSize())) {
                const auto& vp = Regs().viewports[0];
                if (!dw8_object_valid) {
                    dw8_object_valid = CameraMotion::Dw8ObjectPosition(
                        reinterpret_cast<const float*>(vsharp.base_address),
                        u32(vsharp.GetSize() / 4), dw8_object_position);
                }
                camera_motion->OnDw8Constants(reinterpret_cast<const float*>(vsharp.base_address),
                                              u32(vsharp.GetSize() / 4), vp.xscale < 0.0f,
                                              vp.yscale > 0.0f, Dw8DepthScale(), Dw8DepthOffset());
            }
            if (vsharp.GetSize() == 864 && gbuffer_draw &&
                memory->IsValidGpuMapping(vsharp.base_address, 0)) {
                camera_motion->OnConstants(reinterpret_cast<const float*>(vsharp.base_address));
            }
            // Object motion research: the vertex shader buffers of G-buffer draws.
            if (FrameCapture::Active() && gbuffer_draw && stage.sw_stage == Shader::SwStage::Vertex &&
                vsharp.base_address != 0 && memory->IsValidGpuMapping(vsharp.base_address, 0)) {
                const auto* f = reinterpret_cast<const float*>(vsharp.base_address);
                char note[192];
                std::snprintf(note, sizeof(note),
                              "\n  gb vs %08x slot %u at %#llx size %u stride %u: %g %g %g %g",
                              u32(stage.pgm_hash), binding.buffer,
                              (unsigned long long)vsharp.base_address, u32(vsharp.GetSize()),
                              u32(vsharp.GetStride()), f[0], f[1], f[2], f[3]);
                FrameCapture::Note(note);
            }
            if (FrameCapture::Active() && vsharp.base_address != 0 && vsharp.GetSize() != 0 &&
                memory->IsValidGpuMapping(vsharp.base_address, 0)) {
                FrameCapture::Buffer(stage.pgm_hash, binding.buffer, vsharp.base_address,
                                     reinterpret_cast<const void*>(vsharp.base_address),
                                     memory->ClampRangeSize(vsharp.base_address, vsharp.GetSize()));
            }
            if (vsharp.base_address == 0 || vsharp.GetSize() == 0) {
                buffer_infos.emplace_back(VK_NULL_HANDLE, 0, VK_WHOLE_SIZE);
            } else {
                const u64 size = memory->ClampRangeSize(vsharp.base_address, vsharp.GetSize());
                if (size != vsharp.GetSize()) {
                    LOG_ERROR(Render, "Clamped size from {} to {} for stage {:#x}",
                              vsharp.GetSize(), size, stage.pgm_hash);
                }
                if (desc.is_written) VideoCore::SetGpuWriterTag(stage.pgm_hash);
                const auto [buffer, offset] = buffer_cache.ObtainBuffer(
                    vsharp.base_address, size, desc.is_written, desc.is_formatted);
                if (desc.is_written) VideoCore::SetGpuWriterTag(0);
                const u64 offset_aligned = Common::AlignDown(offset, alignment);
                const u64 adjust = offset - offset_aligned;
                if (adjust % 4 != 0) {
                    LOG_WARNING(Render_Vulkan, "Buffer binding in shader {:#x} isn't dword aligned",
                                stage.pgm_hash);
                }
                push_data.AddOffset(binding.buffer, adjust);
                buffer_infos.emplace_back(buffer->Handle(), offset_aligned, size + adjust);
                bound_buffers.emplace_back(buffer, offset, size, desc.is_written);
                if (desc.is_written) {
                    // Raw storage-buffer writes can also make an aliased cached image stale.
                    texture_cache.InvalidateMemoryFromGPU(vsharp.base_address, size);
                }
                needs_barrier |= runtime.IsBufferAccessed(buffer, offset, size, desc.is_written);
            }
        }

        auto& set_write = set_writes[write_index++];
        set_write.dstSet = VK_NULL_HANDLE;
        set_write.dstBinding = binding.unified++;
        set_write.dstArrayElement = 0;
        set_write.descriptorCount = 1;
        set_write.descriptorType = vk::DescriptorType::eStorageBuffer;
        set_write.pBufferInfo = &buffer_infos.back();
        ++binding.buffer;
    }
}

Rasterizer::ImageDescCacheEntry& Rasterizer::CachedImageDescEntry(const AmdGpu::Image& sharp,
                                                                   const Shader::ImageResource& res,
                                                                   u64 hash) {
    std::array<u64, 4> key;
    std::memcpy(key.data(), &sharp, sizeof(key));
    // sanctuary: needs_native too, since FindImage resolves partial height views only for it.
    const u32 flags = u32(res.is_written) | u32(res.is_depth) << 1 | u32(res.is_array) << 2 |
                      u32(res.needs_native) << 3;
    // Two-way set associative: a frame binds a few thousand distinct T#s.
    auto* set = &image_desc_cache[(hash % (image_desc_cache.size() / 2)) * 2];
    const auto matches = [&](const ImageDescCacheEntry& e) {
        return e.flags == flags && e.sharp == key;
    };
    const bool disabled = SanctuaryToggle::Disabled(SanctuaryToggle::ImageDescCache);
    ImageDescCacheEntry* slot = nullptr;
    if (!disabled && matches(set[0])) {
        slot = &set[0];
    } else if (!disabled && matches(set[1])) {
        slot = &set[1];
    } else {
        // Replace the least recently used way that no binding of this call points at.
        slot = set[0].last_use <= set[1].last_use ? &set[0] : &set[1];
        if (slot->pinned == bind_epoch) {
            slot = slot == &set[0] ? &set[1] : &set[0];
        }
        if (slot->pinned == bind_epoch) {
            slot = &image_desc_overflow.emplace_back();
        }
    }
    slot->last_use = ++desc_use_counter;
    auto& entry = *slot;
    if (entry.flags != flags || entry.sharp != key ||
        SanctuaryToggle::Disabled(SanctuaryToggle::ImageDescCache)) {
        entry.desc = VideoCore::TextureCache::ImageDesc{sharp, res};
        entry.sharp = key;
        entry.flags = flags;
        entry.found_generation = ~0ULL;
        entry.view_memo = {};
    }
    return entry;
}

void Rasterizer::BindTextures(const Shader::Info& stage, const PreparedStage* prepared,
                              Shader::Backend::Bindings& binding, u32& write_index,
                              bool& barrier, bool on_helper) {
    const u32 first_image_idx = image_infos.size();
    const bool gtao_stage =
        stage.sw_stage == Shader::SwStage::Fragment && stage.images.size() == 4 &&
        SanctuarySettings::Get().gtao.load(std::memory_order_relaxed) !=
            SanctuarySettings::GtaoOff &&
        Regs().color_buffers[0].GetDataFmt() == AmdGpu::DataFormat::Format8 &&
        Regs().color_buffers[0].GetNumberFmt() == AmdGpu::NumberFormat::Unorm;
    TextureSet* set_slot = nullptr;
    if (!gtao_stage && !on_helper &&
        BindTexturesFromSet(stage, prepared, first_image_idx, barrier, set_slot)) {
        // Descriptor writes: one per image (no mip arrays in a memoized set).
        for (u32 i = 0; i < stage.images.size(); ++i) {
            auto& set_write = set_writes[write_index++];
            set_write.dstSet = VK_NULL_HANDLE;
            set_write.dstBinding = binding.unified++;
            set_write.dstArrayElement = 0;
            set_write.descriptorCount = 1;
            set_write.descriptorType = vk::DescriptorType::eSampledImage;
            set_write.pImageInfo = &image_infos[first_image_idx + i];
        }
        BindSamplers(stage, prepared, binding, write_index);
        return;
    }
    image_bindings.clear();
    image_binding_entries.clear();
    image_desc_overflow.clear();
    image_desc_storage.clear();
    ++bind_epoch;
    // To emulate storing to explicit mip levels, build a descriptor array with each mip level.
    boost::container::small_vector<u32, 8> image_descriptor_array_sizes;
    // TextureSetMemo: what this call resolves, to remember when the set qualifies.
    std::array<TextureSetEntry, TextureSet::MaxImages> resolved{};
    bool set_ok = set_slot != nullptr;
    // SampleSceneProxies: bindings that may read a reduced scene proxy instead of the native
    // image (normalized sampling only; see Shader::ImageResource::needs_native).
    boost::container::small_vector<bool, 16> binding_proxy_ok;
    std::array<bool, 4> gtao_native{};
    const bool sample_proxies = !SanctuaryToggle::Disabled(SanctuaryToggle::SampleSceneProxies) &&
                                !on_helper && scene_targets->Redirected();

    for (u32 image_index = 0; image_index < stage.images.size(); ++image_index) {
        const auto& image_desc = stage.images[image_index];
        const auto tsharp =
            prepared ? prepared->image_sharps[image_index] : image_desc.GetSharp(stage);
        // sanctuary: a hash lookup per texture per draw for a diagnostic only.
        static const bool warn_meta = std::getenv("SANCTUARY_WARN_META_TEXTURE") != nullptr;
        if (warn_meta && texture_cache.IsMeta(tsharp.Address())) {
            LOG_WARNING(Render_Vulkan, "Unexpected metadata read by a shader (texture)");
        }

        const auto data_fmt = tsharp.GetDataFmt();
        const auto num_fmt = tsharp.GetNumberFmt();
        if (tsharp.Address() == 0 || data_fmt == AmdGpu::DataFormat::FormatInvalid) {
            image_bindings.emplace_back(VideoCore::ImageId{}, &image_desc_storage.emplace_back());
            image_binding_entries.push_back(nullptr);
            binding_proxy_ok.push_back(false);
            image_descriptor_array_sizes.push_back(1);
            continue;
        }

        if (!memory->IsValidGpuMapping(tsharp.Address(), 0) ||
            !IsKnownFormat(data_fmt, num_fmt)) {
            LOG_WARNING(Render_Vulkan,
                        "Rejecting invalid T# address={:#x}, pitch={}, width={}, "
                        "data_format={}, num_format={}",
                        tsharp.Address(), tsharp.pitch, tsharp.width, static_cast<u32>(data_fmt),
                        static_cast<u32>(num_fmt));
            image_bindings.emplace_back(VideoCore::ImageId{}, &image_desc_storage.emplace_back());
            image_binding_entries.push_back(nullptr);
            binding_proxy_ok.push_back(false);
            image_descriptor_array_sizes.push_back(1);
            continue;
        }

        const Shader::MipStorageFallbackMode mip_fallback_mode = image_desc.mip_fallback_mode;
        // Same as image_desc.NumBindings(stage), without fetching the T# again.
        const u32 num_bindings =
            mip_fallback_mode == Shader::MipStorageFallbackMode::DynamicIndex
                ? static_cast<u32>(tsharp.last_level - tsharp.base_level + 1)
                : 1u;
        const bool proxy_candidate = sample_proxies && num_bindings == 1 &&
                                     !image_desc.needs_native && !image_desc.is_written &&
                                     mip_fallback_mode == Shader::MipStorageFallbackMode::None;

        auto& desc_entry =
            prepared ? CachedImageDescEntry(tsharp, image_desc, prepared->image_hashes[image_index])
                     : CachedImageDescEntry(tsharp, image_desc);
        // SANCTUARY_SCENE_DEBUG: proxied scene targets this binding reads at the native size, and why.
        const auto debug_native = [&](const VideoCore::Image& image) {
            if (!scene_debug_frame || proxy_candidate || !image.scene_proxy) return;
            std::printf("Scene native read: %s %016llx %s %ux%u needs_native %d written %d "
                        "bindings %u mip_fallback %d\n",
                        stage.sw_stage == Shader::SwStage::Compute ? "cs" : "gfx",
                        (unsigned long long)stage.pgm_hash,
                        vk::to_string(image.info.pixel_format).c_str(), image.info.size.width,
                        image.info.size.height, int(image_desc.needs_native),
                        int(image_desc.is_written), num_bindings, int(mip_fallback_mode));
        };
        for (auto i = 0; i < num_bindings; i++) {
            // sanctuary: a plain binding (no mip override) of the same T# resolves to the same image
            // while no image was registered or unregistered.
            if (mip_fallback_mode == Shader::MipStorageFallbackMode::None &&
                desc_entry.found_generation == texture_cache.RegistryGeneration() &&
                !SanctuaryToggle::Disabled(SanctuaryToggle::TextureBindingMemo)) {
                desc_entry.pinned = bind_epoch;
                auto& [image_id, _] =
                    image_bindings.emplace_back(desc_entry.found_id, &desc_entry.found_desc);
                image_binding_entries.push_back(&desc_entry);
                binding_proxy_ok.push_back(proxy_candidate);
                texture_cache.MarkFound(image_id);
                auto* image = &texture_cache.GetImage(image_id);
                if (auto depth_image_id = texture_cache.GetAssociatedDepth(*image)) {
                    image_id = depth_image_id;
                    image = &texture_cache.GetImage(image_id);
                }
                debug_native(*image);
                if (image->binding.is_bound) {
                    image->binding.force_general |= image_desc.is_written;
                }
                image->binding.is_bound = 1u;
                continue;
            }
            auto& desc = image_desc_storage.emplace_back(desc_entry.desc);
            auto& [image_id, _] = image_bindings.emplace_back(VideoCore::ImageId{}, &desc);
            image_binding_entries.push_back(nullptr);
            binding_proxy_ok.push_back(proxy_candidate);

            if (mip_fallback_mode == Shader::MipStorageFallbackMode::ConstantIndex) {
                ASSERT(num_bindings == 1);
                desc.view_info.range.base.level += image_desc.constant_mip_index;
                desc.view_info.range.extent.levels = 1;
            } else if (mip_fallback_mode == Shader::MipStorageFallbackMode::DynamicIndex) {
                desc.view_info.range.base.level += i;
                desc.view_info.range.extent.levels = 1;
            }

            const u64 generation = texture_cache.RegistryGeneration();
            image_id = texture_cache.FindImage(desc);
            if (mip_fallback_mode == Shader::MipStorageFallbackMode::None &&
                generation == texture_cache.RegistryGeneration() &&
                desc_entry.pinned != bind_epoch) {
                desc_entry.found_generation = generation;
                desc_entry.found_id = image_id;
                desc_entry.found_desc = desc;
                desc_entry.view_memo = {};
            }
            auto* image = &texture_cache.GetImage(image_id);
            if (auto depth_image_id = texture_cache.GetAssociatedDepth(*image)) {
                // If this image has an associated depth image, it's a stencil attachment.
                // Redirect the access to the actual depth-stencil buffer.
                image_id = depth_image_id;
                image = &texture_cache.GetImage(image_id);
            }
            debug_native(*image);
            if (image->binding.is_bound) {
                // The image is already bound. In case if it is about to be used as storage we
                // need to force general layout on it.
                image->binding.force_general |= image_desc.is_written;
            }
            image->binding.is_bound = 1u;
        }

        image_descriptor_array_sizes.push_back(num_bindings);
    }

    // Second pass to re-bind images that were updated after binding
    for (u32 binding_index = 0; binding_index < image_bindings.size(); ++binding_index) {
        auto& [image_id, desc_ptr] = image_bindings[binding_index];
        auto* memo_entry = image_binding_entries[binding_index];
        const auto& desc = *desc_ptr;
        bool is_storage = desc.type == VideoCore::TextureCache::BindingType::Storage;
        if (!image_id) {
            image_infos.emplace_back(VK_NULL_HANDLE, VK_NULL_HANDLE, vk::ImageLayout::eGeneral);
        } else {
            if (auto& old_image = texture_cache.GetImage(image_id);
                old_image.binding.needs_rebind) {
                old_image.binding = {};
                auto& rebind_desc = image_desc_storage.emplace_back(desc);
                desc_ptr = &rebind_desc;
                image_id = texture_cache.FindImage(rebind_desc);
                memo_entry = nullptr;
                set_ok = false;
            }

            bound_images.emplace_back(image_id);

            auto& image = texture_cache.GetImage(image_id);
            auto& image_view = texture_cache.FindTexture(
                image_id, desc, memo_entry ? &memo_entry->view_memo : nullptr, !on_helper);
            const auto binding = image.binding;
            // knack_pc diagnostic: the image each binding of a SANCTUARY_CAPTURE_PS shader resolves to.
            if (FrameCapture::Active() && IsCapturedPs(stage.pgm_hash)) {
                FrameCapture::Text(fmt::format(
                    "  image {:08x} slot {}: wants {:#x} {} {}x{} tile {} | got #{} {:#x} {} {}x{} "
                    "tile {} flags {:#x} target {} proxy-ok {}",
                    u32(stage.pgm_hash), binding_index, desc.info.guest_address,
                    vk::to_string(desc.info.pixel_format), desc.info.size.width,
                    desc.info.size.height, u32(desc.info.tile_mode), image_id.index,
                    image.info.guest_address, vk::to_string(image.info.pixel_format),
                    image.info.size.width, image.info.size.height, u32(image.info.tile_mode),
                    u32(image.flags), u32(binding.is_target), u32(binding_proxy_ok[binding_index])));
            }

            // sanctuary: a proxied scene image sampled with normalized coordinates reads the proxy:
            // no resample to the native size (the native image is not touched).
            const auto redirected = [&] {
                return upscaler->Enabled() && upscaler->RedirectsSampled(image_id);
            };
            // knack_pc: a color target the draw also samples is read from a copy taken once per
            // pass (TextureCache::FeedbackCopy); else the feedback loop layout. sanctuary
            // (GitHub #15): on by default without the feedback loop layout
            // (AmdPathsOff::FeedbackCopy).
            static const bool feedback_copy =
                AmdPathsOff::FeedbackCopy(instance.IsAttachmentFeedbackLoopLayoutSupported());
            // sanctuary (GitHub #37): on AMD (feedback_copy) a SceneFeedbackProxy draw sampled
            // the proxy in eGeneral while drawing it (coloured blocks at 2K/4K); it samples a
            // copy of the proxy taken once per pass instead. SANCTUARY_PROXY_FEEDBACK_COPY=0
            // restores the old behaviour.
            static const bool proxy_copy = [] {
                const char* v = std::getenv("SANCTUARY_PROXY_FEEDBACK_COPY");
                return !v || *v != '0';
            }();
            // SceneFeedbackProxy: a color target this draw also samples (DW8XL's distortion
            // effects) reads its proxy in the feedback layout, and BeginRenderingFull draws into
            // that proxy. Natively, each such draw cost a full-screen resolve of the proxy and,
            // for the next reduced draw, a full-screen refill.
            if (binding_proxy_ok[binding_index] && binding.is_target && image.scene_proxy &&
                !is_storage && !binding.force_general && !image.info.props.is_depth &&
                !SanctuaryToggle::Disabled(SanctuaryToggle::SceneFeedbackProxy) && !redirected()) {
                const bool copy = feedback_copy && proxy_copy;
                if (const auto proxy = scene_targets->FeedbackProxy(
                        image, desc.view_info, copy ? FeedbackEpoch() : ~u64(0),
                        stage.sw_stage == Shader::SwStage::Fragment
                            ? vk::PipelineStageFlagBits2::eFragmentShader
                            : vk::PipelineStageFlagBits2::eVertexShader)) {
                    if (copy) {
                        static const bool logged = [] {
                            std::printf("Scene feedback: proxy copy for sampled targets "
                                        "(AMD, #37)\n");
                            return true;
                        }();
                        (void)logged;
                    }
                    image.usage.texture = 1u;
                    image.binding.proxy_feedback = 1u;
                    image_infos.emplace_back(VK_NULL_HANDLE, proxy->view, proxy->layout);
                    set_ok = false;
                    ++proxy_samples;
                    continue;
                }
            }
            if (binding_proxy_ok[binding_index] && !is_storage && !binding.force_general &&
                !binding.is_target && !redirected()) {
                if (const auto proxy = scene_targets->SampleProxy(image, desc.view_info)) {
                    image.usage.texture = 1u;
                    image_infos.emplace_back(VK_NULL_HANDLE, proxy->view, proxy->layout);
                    if (set_ok && binding_index < resolved.size()) {
                        resolved[binding_index] = {image_id, proxy->view, image.backing,
                                                   desc.view_info.range, true};
                    }
                    ++proxy_samples;
                    continue;
                }
            }
            image.binding.native_sampled = 1u;
            // SANCTUARY_SCENE_DEBUG / first occurrences: why a scene target this draw renders to
            // is read natively (it keeps the draw native: a resolve and a refill of its proxy).
            if (binding.is_target && image.scene_proxy && !on_helper && scene_targets->Redirected() &&
                !image.info.props.is_depth) {
                static u32 reported = 0;
                if (scene_debug_frame || reported < 16) {
                    ++reported;
                    std::printf("Scene feedback native: %s %016llx %s %ux%u proxy_ok %d "
                                "storage %d general %d levels %u proxy_current %d "
                                "redirected %d\n",
                                stage.sw_stage == Shader::SwStage::Compute ? "cs" : "gfx",
                                (unsigned long long)stage.pgm_hash,
                                vk::to_string(image.info.pixel_format).c_str(),
                                image.info.size.width, image.info.size.height,
                                int(binding_proxy_ok[binding_index]),
                                int(is_storage), int(binding.force_general),
                                desc.view_info.range.extent.levels,
                                int(scene_targets->ProxyCurrent(image, desc.view_info.range.base.level)),
                                int(redirected()));
                }
            }
            // sanctuary: AmdGpu::MsaaResolve (sanctuary_msaa.h): a sampled multisampled color image
            // is read from a copy holding the mean of its samples, taken once per pass.
            if (AmdGpu::ReadsSampleMean(image.info.props.is_depth, image.backing->num_samples,
                                        image.info.num_samples) &&
                !on_helper && !is_storage && !binding.force_general && !binding.is_target) {
                image.usage.texture = 1u;
                if (FrameCapture::Active()) {
                    FrameCapture::Sampled(image.info, false);
                }
                // `image` is not used below: creating the copy may move the images.
                const auto copy_id = texture_cache.MsaaAverage(image_id, FeedbackEpoch());
                // Not GetImage: the copy is not registered, so it has no LRU entry to touch.
                auto& copy = *texture_cache.TryGetImage(copy_id, 0);
                auto& copy_view = texture_cache.FindTexture(copy_id, desc, nullptr, false);
                barrier |= runtime.Transit(&copy, vk::ImageLayout::eShaderReadOnlyOptimal,
                                           vk::PipelineStageFlagBits2::eAllCommands,
                                           vk::AccessFlagBits2::eShaderRead, desc.view_info.range);
                image_infos.emplace_back(VK_NULL_HANDLE, *copy_view.image_view,
                                         copy.backing->state.layout);
                set_ok = false;
                continue;
            }
            // It did not change Knack's smoke noise (2026-10-22).
            if (feedback_copy && binding.is_target && !binding.force_general && !is_storage &&
                !image.info.props.is_depth) {
                const auto copy_id = texture_cache.FeedbackCopy(image_id, FeedbackEpoch());
                auto& copy = texture_cache.GetImage(copy_id);
                auto& copy_view = texture_cache.FindTexture(copy_id, desc, nullptr, false);
                barrier |= runtime.Transit(&copy, vk::ImageLayout::eShaderReadOnlyOptimal,
                                           vk::PipelineStageFlagBits2::eAllCommands,
                                           vk::AccessFlagBits2::eShaderRead, desc.view_info.range);
                if (FrameCapture::Active()) {
                    FrameCapture::Sampled(image.info, false);
                }
                image_infos.emplace_back(VK_NULL_HANDLE, *copy_view.image_view,
                                         copy.backing->state.layout);
                set_ok = false;
                continue;
            }
            // The image is either bound as storage in a separate descriptor or bound as render
            // target in feedback loop. Depth images are excluded because they can't be bound as
            // storage and feedback loop doesn't make sense for them
            if ((binding.force_general || binding.is_target) && !image.info.props.is_depth) {
                if (instance.IsAttachmentFeedbackLoopLayoutSupported() && image.binding.is_target) {
                    barrier |= runtime.Transit(
                        &image, vk::ImageLayout::eAttachmentFeedbackLoopOptimalEXT,
                        vk::PipelineStageFlagBits2::eAllGraphics, vk::AccessFlagBits2::eShaderRead);
                } else {
                    barrier |= runtime.Transit(
                        &image, vk::ImageLayout::eGeneral, vk::PipelineStageFlagBits2::eAllCommands,
                        vk::AccessFlagBits2::eShaderRead | vk::AccessFlagBits2::eShaderWrite);
                }
            } else {
                if (is_storage) {
                    barrier |= runtime.Transit(
                        &image, vk::ImageLayout::eGeneral, vk::PipelineStageFlagBits2::eAllCommands,
                        vk::AccessFlagBits2::eShaderRead | vk::AccessFlagBits2::eShaderWrite,
                        desc.view_info.range);
                } else {
                    const auto new_layout = image.info.props.is_depth
                                                ? vk::ImageLayout::eDepthStencilReadOnlyOptimal
                                                : vk::ImageLayout::eShaderReadOnlyOptimal;
                    barrier |= runtime.Transit(
                        &image, new_layout, vk::PipelineStageFlagBits2::eAllCommands,
                        vk::AccessFlagBits2::eShaderRead, desc.view_info.range);
                }
            }
            image.usage.storage |= is_storage;
            image.usage.texture |= !is_storage;
            if (FrameCapture::Active()) {
                FrameCapture::Sampled(image.info, is_storage, image_view.info.format);
            }
            if (!is_storage) {
                LogWatchedSample(Regs(), image.info, image_view.info.format);
            }

            vk::ImageView view = *image_view.image_view;
            vk::ImageLayout layout = image.backing->state.layout;
            if (upscaler->Enabled()) {
                // sanctuary: the display pass reads the upscaled frame (scaled presets).
                upscaler->RedirectSampled(image_id, image_view.info, view, layout);
            }
            image_infos.emplace_back(VK_NULL_HANDLE, view, layout);
            if (gtao_stage && binding_index < gtao_native.size() &&
                !(upscaler->Enabled() && upscaler->RedirectsSampled(image_id))) {
                gtao_native[binding_index] = true;
            }
            if (set_ok && binding_index < resolved.size()) {
                resolved[binding_index] = {image_id, *image_view.image_view, image.backing,
                                           desc.view_info.range};
                set_ok = !is_storage && !binding.force_general && !binding.is_target;
            }
        }
    }
    if (gtao_stage && image_bindings.size() == 4 &&
        image_descriptor_array_sizes.size() == 4 &&
        std::all_of(image_descriptor_array_sizes.begin(), image_descriptor_array_sizes.end(),
                    [](u32 count) { return count == 1; })) {
        for (u32 i = 0; i < 4; ++i) {
            const auto& range = image_bindings[i].second->view_info.range;
            const bool base_single = range.base.level == 0 && range.base.layer == 0 &&
                                     range.extent.levels == 1 && range.extent.layers == 1;
            gtao_input.bindings[i] = {
                .id = image_bindings[i].first,
                .view = image_infos[first_image_idx + i].imageView,
                .layout = image_infos[first_image_idx + i].imageLayout,
                .native = gtao_native[i],
                .base_single = base_single,
            };
        }
        gtao_input.captured = true;
    }
    if (set_ok && image_bindings.size() == stage.images.size()) {
        // Remember the set: the same T#s resolve the same way while no image is (un)registered.
        set_slot->generation = texture_cache.RegistryGeneration();
        set_slot->scene_generation = scene_targets->Generation();
        set_slot->count = static_cast<u32>(stage.images.size());
        std::copy_n(resolved.begin(), set_slot->count, set_slot->entries.begin());
    } else if (set_slot) {
        set_slot->key = 0;
    }

    u32 image_info_idx = first_image_idx;
    u32 image_binding_idx = 0;
    for (u32 array_size : image_descriptor_array_sizes) {
        const auto& desc = *image_bindings[image_binding_idx].second;
        const bool is_storage = desc.type == VideoCore::TextureCache::BindingType::Storage;
        auto& set_write = set_writes[write_index++];
        set_write.dstSet = VK_NULL_HANDLE;
        set_write.dstBinding = binding.unified;
        set_write.dstArrayElement = 0;
        set_write.descriptorCount = array_size;
        set_write.descriptorType =
            is_storage ? vk::DescriptorType::eStorageImage : vk::DescriptorType::eSampledImage;
        set_write.pImageInfo = &image_infos[image_info_idx];

        image_info_idx += array_size;
        image_binding_idx += array_size;
        binding.unified += array_size;
    }

    BindSamplers(stage, prepared, binding, write_index);
}

void Rasterizer::BindSamplers(const Shader::Info& stage, const PreparedStage* prepared,
                              Shader::Backend::Bindings& binding, u32& write_index) {
    for (u32 sampler_index = 0; sampler_index < stage.samplers.size(); ++sampler_index) {
        const auto& sampler = stage.samplers[sampler_index];
        auto ssharp =
            prepared ? prepared->sampler_sharps[sampler_index] : sampler.GetSharp(stage);
        const auto vk_sampler = texture_cache.GetSampler(
            ssharp, Regs().ta_bc_base, sampler.is_depth, sampler.is_depth ? 0.0f : sampler_lod_bias);
        image_infos.emplace_back(vk_sampler, VK_NULL_HANDLE, vk::ImageLayout::eGeneral);
        auto& set_write = set_writes[write_index++];
        set_write.dstSet = VK_NULL_HANDLE;
        set_write.dstBinding = binding.unified++;
        set_write.dstArrayElement = 0;
        set_write.descriptorCount = 1;
        set_write.descriptorType = vk::DescriptorType::eSampler;
        set_write.pImageInfo = &image_infos.back();
    }
}

Rasterizer::BeginSignature Rasterizer::MakeBeginSignature(const GraphicsPipeline* pipeline) const {
    const auto& key = pipeline->GetGraphicsKey();
    const auto& regs = Regs();
    BeginSignature sig;
    const u32 num_color = std::bit_width(key.mrt_mask);
    for (u32 cb = 0; cb < num_color && cb < AmdGpu::NUM_COLOR_BUFFERS; ++cb) {
        sig.ids[cb] = cb_descs[cb].first;
        if (cb_descs[cb].first) {
            sig.views[cb] = cb_descs[cb].second.view_info;
        }
        sig.color_samples[cb] = key.color_samples[cb];
    }
    sig.ids[AmdGpu::NUM_COLOR_BUFFERS] = db_desc.first;
    if (db_desc.first) {
        sig.views[AmdGpu::NUM_COLOR_BUFFERS] = db_desc.second.view_info;
    }
    sig.mrt_mask = key.mrt_mask;
    sig.num_samples = key.num_samples;
    sig.motion = key.motion_vectors;
    sig.gbuffer_draw = gbuffer_draw;
    sig.scene_started = scene_started;
    sig.raster_scaling = upscaler->RasterScaling();
    sig.upscaler_state = upscaler->RedirectState();
    sig.generation = texture_cache.RegistryGeneration();
    sig.scene_generation = scene_targets->Generation();
    std::memcpy(&sig.depth_control, &regs.depth_control, sizeof(u32));
    sig.depth_valid = regs.depth_buffer.DepthValid();
    sig.stencil_valid = regs.depth_buffer.StencilValid();
    sig.stencil_write = db_desc.first && GetEffectiveDepthStencilState(regs).stencil_write_enable;
    return sig;
}

bool Rasterizer::BindTexturesFromSet(const Shader::Info& stage, const PreparedStage* prepared,
                                     u32 first_image_idx, bool& barrier, TextureSet*& slot) {
    const u32 count = static_cast<u32>(stage.images.size());
    // UnpreparedTextureSets: without a draw-preparation worker (DW8XL's profile turns them off)
    // the T#s are read here and keyed by a strong hash of their 8 dwords.
    if ((!prepared && SanctuaryToggle::Disabled(SanctuaryToggle::UnpreparedTextureSets)) ||
        count == 0 || count > TextureSet::MaxImages ||
        SanctuaryToggle::Disabled(SanctuaryToggle::TextureSetMemo) || FrameCapture::Active()) {
        return false;
    }
    for (const auto& image : stage.images) {
        if (image.is_written || image.mip_fallback_mode != Shader::MipStorageFallbackMode::None) {
            return false;
        }
    }
    std::array<u64, TextureSet::MaxImages> sharp_hashes;
    const u64* image_hashes = prepared ? prepared->image_hashes : sharp_hashes.data();
    if (!prepared) {
        for (u32 i = 0; i < count; ++i) {
            const auto& res = stage.images[i];
            const AmdGpu::Image sharp = res.GetSharp(stage);
            const u64 flags = u64(res.is_depth) | u64(res.is_array) << 1 |
                              u64(res.needs_native) << 2;
            sharp_hashes[i] = XXH3_64bits_withSeed(&sharp, sizeof(sharp), flags);
        }
    }
    u64 key = XXH3_64bits_withSeed(image_hashes, count * sizeof(u64),
                                   reinterpret_cast<u64>(&stage) ^ (prepared ? 0 : 2));
    key |= 1; // 0 marks an empty slot
    auto& set = texture_sets[key % texture_sets.size()];
    slot = &set;
    const u64 generation = texture_cache.RegistryGeneration();
    const bool match = set.key == key && set.stage == &stage && set.count == count &&
                       set.generation == generation &&
                       set.scene_generation == scene_targets->Generation() &&
                       std::equal(set.hashes.begin(), set.hashes.begin() + count, image_hashes);
    if (!match) {
        ++texture_set_why[set.key != key ? 0 : set.generation != generation ? 1 : 3];
        ++texture_set_misses;
        set.key = key;
        set.stage = &stage;
        set.count = 0;
        set.generation = ~0ull;
        std::copy_n(image_hashes, count, set.hashes.begin());
        return false;
    }
    // Every image still has the backing its view belongs to and needs no refresh.
    const bool touch_on = !SanctuaryToggle::Disabled(SanctuaryToggle::TextureSetTouch);
    for (u32 i = 0; i < count; ++i) {
        const auto& entry = set.entries[i];
        if (!entry.id) {
            continue;
        }
        // TextureSetTouch: the first use of an image in a GC period (every submission) touches
        // it here, as BindTextures' UpdateImage would, instead of missing the whole set.
        if (touch_on && texture_cache.IsCleanUntouched(entry.id)) {
            texture_cache.UpdateImage(entry.id);
        }
        const auto& image = texture_cache.GetImage(entry.id);
        // Proxy entries need a current proxy; native entries of a proxied image go through
        // BindTextures, which may sample the proxy instead.
        const bool proxies_on = !SanctuaryToggle::Disabled(SanctuaryToggle::SampleSceneProxies);
        if (image.backing != entry.backing || image.binding.needs_rebind ||
            image.binding.is_target || !texture_cache.IsUpToDate(entry.id) ||
            (entry.proxy ? !proxies_on ||
                               !scene_targets->ProxyCurrent(image, entry.range.base.level,
                                                            entry.range.extent.levels)
                         : image.scene_proxy && proxies_on) ||
            (upscaler->Enabled() && upscaler->RedirectsSampled(entry.id)) ||
            // BindTextures reads such an image from its sample-mean copy (never memoized);
            // MsaaResolve can be switched on after the set was remembered.
            AmdGpu::ReadsSampleMean(image.info.props.is_depth, image.backing->num_samples,
                                    image.info.num_samples)) {
            ++texture_set_why[2];
            ++texture_set_misses;
            set.generation = ~0ull;
            return false;
        }
    }
    ++texture_set_hits;
    slot = nullptr;
    for (u32 i = 0; i < count; ++i) {
        const auto& entry = set.entries[i];
        if (!entry.id) {
            image_infos.emplace_back(VK_NULL_HANDLE, VK_NULL_HANDLE, vk::ImageLayout::eGeneral);
            continue;
        }
        texture_cache.MarkFound(entry.id);
        auto& image = texture_cache.GetImage(entry.id);
        image.binding.is_bound = 1u;
        bound_images.emplace_back(entry.id);
        image.usage.texture = 1u;
        if (entry.proxy) {
            image_infos.emplace_back(VK_NULL_HANDLE, entry.view,
                                     scene_targets->PrepareSample(image, entry.range.base.level));
            ++proxy_samples;
            continue;
        }
        const auto new_layout = image.info.props.is_depth
                                    ? vk::ImageLayout::eDepthStencilReadOnlyOptimal
                                    : vk::ImageLayout::eShaderReadOnlyOptimal;
        barrier |= runtime.Transit(&image, new_layout, vk::PipelineStageFlagBits2::eAllCommands,
                                   vk::AccessFlagBits2::eShaderRead, entry.range);
        image_infos.emplace_back(VK_NULL_HANDLE, entry.view, image.backing->state.layout);
    }
    (void)first_image_idx;
    return true;
}

RenderState Rasterizer::BeginRendering(const GraphicsPipeline* pipeline) {
    // sanctuary: RenderStateMemo (see BeginMemo).
    const bool memo_on = !SanctuaryToggle::Disabled(SanctuaryToggle::RenderStateMemo) && !FrameCapture::Active();
    if (SanctuaryStats::enabled && ((begin_memo_hits + begin_memo_misses) & 0x3FFFF) == 0x3FFFF) {
        std::printf("Render state memo: %llu hits, %llu misses; texture sets: %llu hits, %llu "
                    "misses\n",
                    static_cast<unsigned long long>(begin_memo_hits),
                    static_cast<unsigned long long>(begin_memo_misses),
                    static_cast<unsigned long long>(texture_set_hits),
                    static_cast<unsigned long long>(texture_set_misses));
        std::printf("  texture set misses: other key %llu, generation %llu, image check %llu, "
                    "other %llu\n",
                    (unsigned long long)texture_set_why[0], (unsigned long long)texture_set_why[1],
                    (unsigned long long)texture_set_why[2], (unsigned long long)texture_set_why[3]);
        std::printf("  scene proxies sampled directly: %llu bindings\n",
                    static_cast<unsigned long long>(proxy_samples));
        proxy_samples = 0;
        texture_set_why = {};
        begin_memo_hits = begin_memo_misses = texture_set_hits = texture_set_misses = 0;
    }
    BeginSignature signature;
    if (memo_on) {
        signature = MakeBeginSignature(pipeline);
        const auto& regs = Regs();
        bool usable = begin_memo.valid && scheduler.IsRenderingWith(begin_memo.state) &&
                      !regs.depth_render_control.depth_clear_enable &&
                      !regs.depth_render_control.stencil_clear_enable &&
                      signature == begin_memo.signature;
        for (const auto id : signature.ids) {
            if (usable && id) {
                const auto& image = texture_cache.GetImage(id);
                usable = !image.binding.is_bound && !image.binding.needs_rebind;
            }
        }
        SlowLaps::Lap("memo check");
        if (usable) {
            ++begin_memo_hits;
            attachment_feedback_loop = false;
            push_data.scene_size = begin_memo.scene_size;
            target_scale = begin_memo.target_scale;
            return begin_memo.state;
        }
        ++begin_memo_misses;
    }
    begin_memo.valid = false;
    RenderState state = BeginRenderingFull(pipeline);
    if (memo_on && !attachment_feedback_loop) {
        // (is_clear of the depth attachment shares its bytes with has_depth.)
        bool clears = state.depth_stencil_attachment.depth_clear ||
                      state.depth_stencil_attachment.stencil_clear;
        for (u32 i = 0; i < state.num_color_attachments; ++i) {
            clears |= state.color_attachments[i].is_clear != 0;
        }
        if (!clears) {
            // Recomputed after the full path: it may have started the scene (scene_started).
            begin_memo = {true, MakeBeginSignature(pipeline), state, push_data.scene_size,
                          target_scale};
        }
    }
    return state;
}

RenderState Rasterizer::BeginRenderingFull(const GraphicsPipeline* pipeline) {
    attachment_feedback_loop = false;
    // sanctuary: frame analyzer census of this pass (sample counts and path, stencil, clears).
    const bool census_on = FrameCapture::Active();
    PassCensus::State census;
    using VulkanUpscalerTarget = TemporalUpscaler::Target;
    VulkanUpscalerTarget redirect{};
    bool color_redirected = false, depth_redirected = false;
    std::pair<u32, u32> guest_extent{1, 1};
    std::pair<vk::ImageView, vk::ImageLayout> original_color{};
    const auto& regs = Regs();
    const auto& key = pipeline->GetGraphicsKey();
    // DW8XL's G-buffer has three targets (gbuffer_draw, PrepareRenderState).
    if ((std::popcount(key.mrt_mask & 0x7f) >= 5 || (Dw8Layout() && gbuffer_draw)) &&
        db_desc.first &&
        scene_targets->EligibleScene(texture_cache.GetImage(db_desc.first))) scene_started = true;
    // A proxy attachment cannot represent MSAA or a feedback loop that reads the
    // same image through the guest's native descriptor during this draw.
    bool reduced = scene_started && upscaler->RasterScaling() && key.num_samples == 1;
    // SANCTUARY_SCENE_DEBUG=<file>: once the file exists, why the passes of one frame keep the
    // native size (see NoteFrameStart).
    const bool debug_pass = scene_debug_frame;
    std::string why;
    if (debug_pass) {
        // Before the scene (scene_started false) too: what those native passes do to the proxied
        // targets (a full clear needs no resolve first).
        why = fmt::format("pass vs {:08x} ps {:08x} mrt {:#x} samples {} raster_scaling {} scene {} "
                          "clears: cb0 {} depth {} stencil {}:",
                          pipeline->GetStage(Shader::SwStage::Vertex).pgm_hash,
                          key.mrt_mask ? pipeline->GetStage(Shader::SwStage::Fragment).pgm_hash
                                       : 0,
                          key.mrt_mask, u32(key.num_samples), upscaler->RasterScaling(),
                          scene_started,
                          regs.color_buffers[0] &&
                              texture_cache.IsMetaCleared(regs.color_buffers[0].CmaskAddress(), 0),
                          u32(regs.depth_render_control.depth_clear_enable),
                          u32(regs.depth_render_control.stencil_clear_enable));
    }
    // Only this pass's attachments: slots past the mask's width keep earlier passes' targets,
    // often the G-buffer images the lighting passes sample (bound), which kept those native.
    const u32 num_attachments = SanctuaryToggle::Disabled(SanctuaryToggle::SceneAttachmentsOnly)
                                    ? u32(cb_descs.size())
                                    : u32(std::bit_width(key.mrt_mask));
    // All attachments of a reduced pass share one proxy size (scene or half resolution).
    std::optional<SceneResolution::Size> pass_size;
    u32 pass_divisor = 1; // half-size passes: the post chain's targets can have their own scale
    const auto same_size = [&](const VideoCore::Image& image, u32 level) {
        const auto proxy = scene_targets->ProxySize(image, level);
        if (!pass_size) {
            pass_size = proxy;
            pass_divisor = std::max(1u, scene_targets->Divisor(image));
        }
        return *pass_size == proxy;
    };
    // SceneFeedbackProxy: bound only through its proxy (BindTextures), the target stays reduced.
    const auto proxy_feedback_only = [](const VideoCore::Image& image) {
        return image.binding.proxy_feedback && !image.binding.native_sampled &&
               !image.binding.force_general;
    };
    bool feedback_target = false;
    for (u32 cb = 0; cb < num_attachments; ++cb) {
        const auto& [id, desc] = cb_descs[cb];
        if (id) {
            const auto& image = texture_cache.GetImage(id);
            feedback_target |= image.binding.is_bound != 0;
            // Mip levels of eligible chains have their own proxies (SceneTargets::Get).
            if (!scene_targets->Eligible(image) ||
                (image.binding.is_bound && !proxy_feedback_only(image)) ||
                image.binding.needs_rebind || desc.view_info.range.base.layer ||
                !same_size(image, desc.view_info.range.base.level)) reduced = false;
            if (debug_pass) {
                why += fmt::format(" [{} {:#x} {}x{} eligible {} bound {} proxy-only {} rebind {} level {} layer {}]",
                                   vk::to_string(image.info.pixel_format), image.info.guest_address,
                                   image.info.size.width,
                                   image.info.size.height, scene_targets->Eligible(image),
                                   u32(image.binding.is_bound), u32(proxy_feedback_only(image)),
                                   u32(image.binding.needs_rebind),
                                   desc.view_info.range.base.level,
                                   desc.view_info.range.base.layer);
            }
        }
    }
    if (db_desc.first && (!scene_targets->Eligible(texture_cache.GetImage(db_desc.first)) ||
                          !same_size(texture_cache.GetImage(db_desc.first), 0))) {
        reduced = false;
    }
    if (debug_pass) {
        if (db_desc.first) {
            const auto& depth = texture_cache.GetImage(db_desc.first);
            why += fmt::format(" depth [{} {}x{} eligible {}]",
                               vk::to_string(depth.info.pixel_format), depth.info.size.width,
                               depth.info.size.height, scene_targets->Eligible(depth));
        }
        std::printf("Scene pass: reduced %d %s\n", reduced, why.c_str());
    }
    push_data.scene_size =
        reduced ? SceneResolution::Pack(scene_targets->Geometry().Pushed(pass_divisor)) : 0;
    SlowLaps::Lap("scene check");
    if (SanctuaryStats::enabled) {
        SanctuaryStats::reduced_draws.fetch_add(reduced, std::memory_order_relaxed);
        SanctuaryStats::scene_draws.fetch_add(scene_started, std::memory_order_relaxed);
        if (feedback_target && scene_started) {
            (reduced ? SanctuaryStats::feedback_proxy_draws : SanctuaryStats::feedback_native_draws)
                .fetch_add(1, std::memory_order_relaxed);
        }
    }
    RenderState state;
    state.width = instance.GetMaxFramebufferWidth();
    state.height = instance.GetMaxFramebufferHeight();
    state.num_layers = std::numeric_limits<u16>::max();
    state.num_color_attachments = std::bit_width(key.mrt_mask);
    for (auto cb = 0u; cb < state.num_color_attachments; ++cb) {
        auto& [image_id, desc] = cb_descs[cb];
        if (!image_id) {
            state.color_attachments[cb] = {};
            continue;
        }
        auto* image = &texture_cache.GetImage(image_id);
        if (image->binding.needs_rebind) {
            last_targets[cb].generation = ~0ULL; // FindImage may rewrite the description
            image_id = bound_images.emplace_back(texture_cache.FindImage(desc));
            image = &texture_cache.GetImage(image_id);
            SlowLaps::Lap("color find image", image->info.guest_address);
        }
        texture_cache.UpdateImage(image_id);
        SlowLaps::Lap("color update image", image->info.guest_address);
        runtime.SetBackingSamples(image, key.color_samples[cb]);
        SlowLaps::Lap("color backing samples", image->info.guest_address);
        const auto& image_view = texture_cache.FindRenderTarget(image_id, desc);
        SlowLaps::Lap("color target view", image->info.guest_address);
        const auto slice = image_view.info.range.base.layer;
        const auto mip = image_view.info.range.base.level;

        const auto& col_buf = regs.color_buffers[cb];
        const bool is_clear = texture_cache.IsMetaCleared(col_buf.CmaskAddress(), slice);
        texture_cache.TouchMeta(col_buf.CmaskAddress(), slice, false);

        if (reduced) {
            // The native image is resolved lazily when a shader/copy actually reads it.
        } else if (image->binding.is_bound) {
            ASSERT_MSG(!image->binding.force_general,
                       "Having image both as storage and render target is unsupported");
            runtime.FlushBarriers();
            needs_barrier |=
                runtime.Transit(image,
                                instance.IsAttachmentFeedbackLoopLayoutSupported()
                                    ? vk::ImageLayout::eAttachmentFeedbackLoopOptimalEXT
                                    : vk::ImageLayout::eGeneral,
                                vk::PipelineStageFlagBits2::eColorAttachmentOutput,
                                vk::AccessFlagBits2::eColorAttachmentWrite |
                                    vk::AccessFlagBits2::eColorAttachmentRead);
            attachment_feedback_loop = true;
            if (image->binding.proxy_feedback) {
                // Bound through its proxy, drawn natively after all (another attachment or the
                // depth kept the pass native): the proxy holds the content before this draw, in
                // the layout of its descriptor again (the resolve above transitioned it).
                scene_targets->KeepFeedback(*image, mip);
            }
        } else {
            needs_barrier |= runtime.Transit(image, vk::ImageLayout::eColorAttachmentOptimal,
                                             vk::PipelineStageFlagBits2::eColorAttachmentOutput,
                                             vk::AccessFlagBits2::eColorAttachmentWrite |
                                                 vk::AccessFlagBits2::eColorAttachmentRead,
                                             desc.view_info.range);
        }
        SlowLaps::Lap("color transition", image->info.guest_address);

        state.width = std::min<u32>(state.width, std::max(image->info.size.width >> mip, 1u));
        state.height = std::min<u32>(state.height, std::max(image->info.size.height >> mip, 1u));
        state.num_layers = std::min<u32>(state.num_layers, image_view.info.range.extent.layers);

        const auto clear_value =
            is_clear ? LiverpoolToVK::ColorBufferClearValue(col_buf) : vk::ClearValue{};
        auto& attachment = state.color_attachments[cb];
        attachment.image_view = *image_view.image_view;
        attachment.image_layout = image->backing->state.layout;
        attachment.clear_value = clear_value.color.uint32;
        attachment.is_clear = is_clear;

        if (reduced) {
            const bool feedback = image->binding.proxy_feedback != 0;
            const auto target = scene_targets->Attachment(image_id, desc.view_info, true, feedback);
            attachment.image_view = target.view;
            attachment.image_layout = target.layout;
            attachment_feedback_loop |= feedback;
            SlowLaps::Lap("color scene proxy", image->info.guest_address);
        }
        image->usage.render_target = 1u;
        if (cb == 0 && upscaler->Enabled()) {
            color_redirected = upscaler->RedirectColor(image_id, desc.view_info, redirect);
            SlowLaps::Lap("upscaler color", image->info.guest_address);
            if (color_redirected) {
                guest_extent = {image->info.size.width, image->info.size.height};
                original_color = {attachment.image_view, attachment.image_layout};
                attachment.image_view = redirect.view;
                attachment.image_layout = redirect.layout;
            }
        }
    }
    for (u32 cb = state.num_color_attachments; cb < state.color_attachments.size(); ++cb) {
        state.color_attachments[cb] = {};
    }

    if (auto image_id = db_desc.first; image_id) {
        auto& desc = db_desc.second;
        const auto htile_address = regs.depth_htile_data_base.GetAddress();
        const auto& image_view = texture_cache.FindDepthTarget(image_id, desc);
        auto& image = texture_cache.GetImage(image_id);
        SlowLaps::Lap("depth target view", image.info.guest_address);

        const auto slice = image_view.info.range.base.layer;
        const bool is_depth_clear =
            (regs.depth_render_control.depth_clear_enable && regs.depth_control.depth_enable &&
             regs.depth_control.depth_write_enable) ||
            texture_cache.IsMetaCleared(htile_address, slice);
        const bool is_stencil_clear = regs.depth_render_control.stencil_clear_enable;
        texture_cache.TouchMeta(htile_address, slice, false);
        ASSERT(desc.view_info.range.extent.levels == 1 && !image.binding.needs_rebind);

        const bool has_stencil = image.info.props.has_stencil;
        // Stencil writes can be enabled while depth writes are off.
        const bool stencil_write =
            has_stencil && regs.depth_control.stencil_enable && !desc.view_info.is_storage;
        const auto new_layout = desc.view_info.is_storage
                                    ? has_stencil ? vk::ImageLayout::eDepthStencilAttachmentOptimal
                                                  : vk::ImageLayout::eDepthAttachmentOptimal
                                : stencil_write
                                    ? vk::ImageLayout::eDepthReadOnlyStencilAttachmentOptimal
                                : has_stencil ? vk::ImageLayout::eDepthStencilReadOnlyOptimal
                                              : vk::ImageLayout::eDepthReadOnlyOptimal;
        if (census_on) {
            census.depth_samples = u8(regs.depth_buffer.NumSamples());
            census.stencil_test = regs.depth_control.stencil_enable;
            census.stencil_write = stencil_write;
            census.stencil_clear = is_stencil_clear;
            census.depth_clear = !is_depth_clear ? PassCensus::DepthClear::None
                                 : texture_cache.IsMetaCleared(htile_address, slice)
                                     ? PassCensus::DepthClear::Htile
                                     : PassCensus::DepthClear::Register;
            census.depth_layout = vk::to_string(new_layout);
            census.depth_size = {image.info.size.width, image.info.size.height};
        }
        const auto ds = GetEffectiveDepthStencilState(regs);
        const bool contents_may_change = is_depth_clear || is_stencil_clear ||
                                         ds.depth_write_enable || ds.stencil_write_enable;
        // DW8XL starts its frame natively with a pass that clears the scene depth and stencil:
        // the proxy's newest depth (last frame's) was resolved first for nothing.
        const auto& range = desc.view_info.range;
        const bool full_clear =
            image.scene_proxy && is_depth_clear &&
            (is_stencil_clear || !regs.depth_buffer.StencilValid()) &&
            state.width >= image.info.size.width && state.height >= image.info.size.height &&
            image.info.resources.levels == 1 && image.info.resources.layers == 1 &&
            range.base.level == 0 && range.base.layer == 0;
        if (!reduced && full_clear) {
            scene_targets->Discard(image);
        }
        if (!reduced) needs_barrier |= runtime.Transit(&image, new_layout,
                                         vk::PipelineStageFlagBits2::eEarlyFragmentTests |
                                             vk::PipelineStageFlagBits2::eLateFragmentTests,
                                         vk::AccessFlagBits2::eDepthStencilAttachmentWrite |
                                             vk::AccessFlagBits2::eDepthStencilAttachmentRead,
                                         desc.view_info.range, contents_may_change);
        SlowLaps::Lap("depth transition", image.info.guest_address);

        state.width = std::min<u32>(state.width, image.info.size.width);
        state.height = std::min<u32>(state.height, image.info.size.height);
        state.num_layers = std::min<u32>(state.num_layers, image_view.info.range.extent.layers);

        auto& attachment = state.depth_stencil_attachment;
        attachment.image_view = *image_view.image_view;
        attachment.image_layout = image.backing->state.layout;
        attachment.clear_value = {};
        attachment.is_clear = 0;

        if (regs.depth_buffer.DepthValid()) {
            attachment.clear_value[0] = is_depth_clear ? std::bit_cast<u32>(regs.depth_clear) : 0u;
            attachment.has_depth = true;
            attachment.depth_clear = is_depth_clear;
        }
        if (regs.depth_buffer.StencilValid()) {
            attachment.clear_value[1] = is_stencil_clear ? regs.stencil_clear : 0u;
            attachment.has_stencil = true;
            attachment.stencil_clear = is_stencil_clear;
        }

        if (reduced) {
            // The scene's first G-buffer pass clears depth and stencil: no fill from native.
            const auto target = scene_targets->Attachment(image_id, desc.view_info,
                                                          contents_may_change, false, !full_clear);
            attachment.image_view = target.view;
            attachment.image_layout = target.layout;
            SlowLaps::Lap("depth scene proxy", image.info.guest_address);
        }
        image.usage.depth_target = true;
        if (upscaler->Enabled()) {
            VulkanUpscalerTarget depth_redirect;
            depth_redirected = upscaler->RedirectDepth(image_id, depth_redirect);
            SlowLaps::Lap("upscaler depth", image.info.guest_address);
            if (depth_redirected) {
                guest_extent = {image.info.size.width, image.info.size.height};
                attachment.image_view = depth_redirect.view;
                attachment.image_layout = depth_redirect.layout;
                redirect = depth_redirect;
            }
        }
    } else {
        state.depth_stencil_attachment = {};
    }

    // sanctuary: a pass drawn into the upscaler's output-size images (UI, display pass): every
    // attachment must be redirected, viewports and scissors are scaled.
    target_scale = {1.0f, 1.0f};
    if (color_redirected || depth_redirected) {
        u32 color_targets = 0;
        for (u32 cb = 0; cb < state.num_color_attachments; ++cb) {
            color_targets += state.color_attachments[cb].image_view ? 1 : 0;
        }
        const bool has_depth = bool(db_desc.first);
        if ((color_targets > 0 && !color_redirected) || (has_depth && !depth_redirected) ||
            color_targets > 1) {
            static u32 warned = 0;
            if (warned < 8) {
                ++warned;
                const auto describe = [&](VideoCore::ImageId id) {
                    if (!id) {
                        return std::string{"-"};
                    }
                    const auto& info = texture_cache.GetImage(id).info;
                    return fmt::format("{:#x} {}x{} {}", info.guest_address, info.size.width,
                                       info.size.height, vk::to_string(info.pixel_format));
                };
                std::printf("Upscaler: pass not redirected (color %s: %s, depth %s: %s, %u "
                            "targets)\n",
                            color_redirected ? "yes" : "no", describe(cb_descs[0].first).c_str(),
                            depth_redirected ? "yes" : "no", describe(db_desc.first).c_str(),
                            state.num_color_attachments);
            }
            if (color_redirected) {
                state.color_attachments[0].image_view = original_color.first;
                state.color_attachments[0].image_layout = original_color.second;
            }
            if (depth_redirected) {
                auto& depth_image = texture_cache.GetImage(db_desc.first);
                state.depth_stencil_attachment.image_view =
                    *texture_cache.FindDepthTarget(db_desc.first, db_desc.second).image_view;
                state.depth_stencil_attachment.image_layout = depth_image.backing->state.layout;
            }
        } else {
            state.width = redirect.width;
            state.height = redirect.height;
            // The UI movie viewport is now 1920x1080 even when the scene is 960x540.
            // A native viewport (or native window-space UI vertices) must not be doubled
            // again. The final display copy still uses the guest render-size coordinates.
            const auto& viewport = regs.viewports[0];
            const bool native_coordinates = redirect.native_ui &&
                (UiComposition::NativeViewport(viewport.xscale * 2, viewport.yscale * 2) ||
                 (regs.IsClipDisabled() && !regs.viewport_control.xscale_enable &&
                  !regs.viewport_control.yscale_enable));
            target_scale = UiComposition::Scale(guest_extent.first, guest_extent.second,
                                                redirect.width, redirect.height,
                                                native_coordinates);
        }
    }

    if (state.num_layers == std::numeric_limits<u16>::max()) {
        state.num_layers = 1;
    }
    SlowLaps::Lap("redirect check");

    if (reduced) {
        // Half-size passes: the scale of the full size they stand for (Geometry::Full).
        const auto& geometry = scene_targets->Geometry();
        const auto proxy = pass_size.value_or(geometry.raster);
        state.width = proxy.width;
        state.height = proxy.height;
        target_scale = geometry.Scale(pass_divisor);
    }
    if (census_on) {
        std::array<const VideoCore::ImageInfo*, AmdGpu::NUM_COLOR_BUFFERS> colors{};
        for (u32 cb = 0; cb < state.num_color_attachments; ++cb) {
            if (cb_descs[cb].first) {
                colors[cb] = &texture_cache.GetImage(cb_descs[cb].first).info;
                census.color_samples.push_back(u8(regs.color_buffers[cb].NumSamples()));
            }
        }
        const auto* depth =
            db_desc.first ? &texture_cache.GetImage(db_desc.first).info : nullptr;
        census.raster_samples = u8(key.num_samples);
        census.path = PassCensus::ResolveSamplePath(
            census.color_samples, census.depth_samples, depth != nullptr,
            instance.IsMixedAnySamplesSupported(), instance.IsMixedDepthSamplesSupported());
        census.sample_shading =
            regs.ps_input_addr.persp_sample_ena || regs.ps_input_addr.linear_sample_ena;
        census.feedback_loop = attachment_feedback_loop;
        census.area = {state.width, state.height};
        FrameCapture::BeginPass(colors.data(), state.num_color_attachments, depth,
                                PassCensus::Format(census));
        diag_targets.clear();
        for (u32 cb = 0; cb < state.num_color_attachments; ++cb) {
            if (cb_descs[cb].first) {
                diag_targets.push_back(cb_descs[cb].first);
            }
        }
        diag_entry = FrameCapture::CurrentPassIndex();
    }
    // sanctuary: object motion vector attachment of G-buffer pipelines.
    if (key.motion_vectors) {
        // Diablo III: skinned models are also drawn outside the scene (outline passes).
        const u32 samples = std::max<u32>(key.color_samples[Shader::MotionVectors::Output], 1u);
        const bool scene = samples == 1 || !camera_motion->GeometryDepth() ||
                           db_desc.first == camera_motion->GeometryDepth();
        object_motion->Attach(state, state.width, state.height, samples, scene);
        SlowLaps::Lap("object motion");
    }
    return state;
}

void Rasterizer::Resolve() {
    const auto& mrt0_hint = CbExtent(0);
    const auto& mrt1_hint = CbExtent(1);
    VideoCore::TextureCache::ImageDesc mrt0_desc{Regs().color_buffers[0], mrt0_hint};
    VideoCore::TextureCache::ImageDesc mrt1_desc{Regs().color_buffers[1], mrt1_hint};
    auto& mrt0_image = texture_cache.GetImage(texture_cache.FindImage(mrt0_desc, true));
    auto& mrt1_image = texture_cache.GetImage(texture_cache.FindImage(mrt1_desc, true));

    ScopeMarkerBegin(fmt::format("Resolve:MRT0={:#x}:MRT1={:#x}",
                                 Regs().color_buffers[0].Address(),
                                 Regs().color_buffers[1].Address()));
    runtime.ResolveImage(&mrt0_image, &mrt1_image, mrt0_desc.view_info.range,
                         mrt1_desc.view_info.range);
    ScopeMarkerEnd();
}

void Rasterizer::DepthStencilCopy(bool is_depth, bool is_stencil) {
    auto& regs = Regs();

    auto read_desc = VideoCore::TextureCache::ImageDesc(
        regs.depth_buffer, regs.depth_view, regs.depth_control,
        regs.depth_htile_data_base.GetAddress(), DbExtent(), false);
    auto write_desc = VideoCore::TextureCache::ImageDesc(
        regs.depth_buffer, regs.depth_view, regs.depth_control,
        regs.depth_htile_data_base.GetAddress(), DbExtent(), true);

    auto& read_image = texture_cache.GetImage(texture_cache.FindImage(read_desc));
    auto& write_image = texture_cache.GetImage(texture_cache.FindImage(write_desc));

    VideoCore::SubresourceRange sub_range;
    sub_range.base.layer = Regs().depth_view.slice_start;
    sub_range.extent.layers = Regs().depth_view.NumSlices() - sub_range.base.layer;

    ScopeMarkerBegin(fmt::format(
        "DepthStencilCopy:DR={:#x}:SR={:#x}:DW={:#x}:SW={:#x}", regs.depth_buffer.DepthAddress(),
        regs.depth_buffer.StencilAddress(), regs.depth_buffer.DepthWriteAddress(),
        regs.depth_buffer.StencilWriteAddress()));

    runtime.CopyDepthStencil(&read_image, &write_image, sub_range);

    ScopeMarkerEnd();
}

void Rasterizer::FillBuffer(VAddr address, u32 num_bytes, u32 value, bool is_gds) {
    DrainDrawPipe();
    ASSERT_MSG(address % 4 == 0 && num_bytes % 4 == 0,
               "FillBuffer address and size must be a multiple of 4 bytes");
    if (!is_gds) {
        texture_cache.ClearMeta(address);
        if (!buffer_cache.IsRegionGpuModified(address, num_bytes) &&
            !buffer_cache.SharedWritePending(address, num_bytes)) {
            u32* buffer = std::bit_cast<u32*>(address);
            std::fill(buffer, buffer + (num_bytes / sizeof(u32)), value);
            return;
        }
    }
    const auto [buffer, offset] = [&] -> std::pair<const VideoCore::Buffer*, u64> {
        if (is_gds) {
            return {buffer_cache.GetGdsBuffer(), address};
        }
        VideoCore::SetGpuWriterTag(1);
        const auto result = buffer_cache.ObtainBuffer(address, num_bytes, true);
        VideoCore::SetGpuWriterTag(0);
        return result;
    }();
    runtime.FillBuffer(buffer, offset, num_bytes, value);
}

void Rasterizer::CopyBuffer(VAddr dst, VAddr src, u32 num_bytes, bool dst_gds, bool src_gds) {
    DrainDrawPipe();
    if (num_bytes >= (1u << 20)) {
        static int logged = 0;
        if (logged < 32) {
            ++logged;
            std::printf("CopyBuffer: %#llx -> %#llx, %u bytes, src image %d dst image %d\n",
                        (unsigned long long)src, (unsigned long long)dst, num_bytes,
                        (int)bool(texture_cache.FindImageFromRange(src, num_bytes)),
                        (int)bool(texture_cache.FindImageFromRange(dst, num_bytes)));
        }
    }
    if (!dst_gds && !buffer_cache.IsRegionGpuModified(dst, num_bytes) &&
        !buffer_cache.SharedWritePending(dst, num_bytes)) {
        if (!src_gds && !buffer_cache.IsRegionGpuModified(src, num_bytes) &&
            !buffer_cache.SharedWritePending(src, num_bytes) &&
            !texture_cache.FindImageFromRange(src, num_bytes)) {
            // Both buffers were not transferred to GPU yet. Can safely copy in host memory.
            std::memcpy(std::bit_cast<void*>(dst), std::bit_cast<void*>(src), num_bytes);
            return;
        }
    }
    texture_cache.InvalidateMemoryFromGPU(dst, num_bytes);
    const auto* gds_buffer = buffer_cache.GetGdsBuffer();
    const auto [src_buffer, src_offset] = [&] -> std::pair<const VideoCore::Buffer*, u64> {
        if (src_gds) {
            return {gds_buffer, src};
        }
        return buffer_cache.ObtainBuffer(src, num_bytes, false, true);
    }();
    const auto [dst_buffer, dst_offset] = [&] -> std::pair<const VideoCore::Buffer*, u64> {
        if (dst_gds) {
            return {gds_buffer, dst};
        }
        VideoCore::SetGpuWriterTag(2);
        const auto result = buffer_cache.ObtainBuffer(dst, num_bytes, true, true);
        VideoCore::SetGpuWriterTag(0);
        return result;
    }();
    const vk::BufferCopy copy = {
        .srcOffset = src_offset,
        .dstOffset = dst_offset,
        .size = num_bytes,
    };
    runtime.CopyBuffer(src_buffer, dst_buffer, std::span{&copy, 1});
}

u32 Rasterizer::ReadDataFromGds(u32 gds_offset) {
    DrainDrawPipe();
    auto* gds_buf = buffer_cache.GetGdsBuffer();
    u32 value;
    std::memcpy(&value, gds_buf->mapped_data.data() + gds_offset, sizeof(u32));
    return value;
}

bool Rasterizer::InvalidateMemory(VAddr addr, u64 size, bool assume_locks) {
    DrainDrawPipe();
    if (!IsMapped(addr, size)) {
        // Not GPU mapped memory, can skip invalidation logic entirely.
        return false;
    }
    texture_cache.ResolveReadbacks(addr, size, assume_locks, VideoCore::ReadbackSource::CpuWrite);
    buffer_cache.InvalidateMemory(addr, size, assume_locks);
    texture_cache.InvalidateMemory(addr, size);
    return true;
}

bool Rasterizer::OnWriteFault(VAddr addr, bool assume_locks) {
    DrainDrawPipe();
    if (!InvalidateMemory(addr, 8, assume_locks)) {
        return false;
    }
    buffer_cache.ExtendWriteFault(addr);
    return true;
}

bool Rasterizer::ReadMemory(VAddr addr, u64 size, bool assume_locks) {
    DrainDrawPipe();
    if (!IsMapped(addr, size)) {
        // Not GPU mapped memory, can skip invalidation logic entirely.
        return false;
    }
    const bool image_readback =
        texture_cache.ResolveReadbacks(addr, size, assume_locks, VideoCore::ReadbackSource::CpuRead);
    if (!image_readback || buffer_cache.IsRegionGpuModified(addr, size)) {
        buffer_cache.ReadMemory(addr, size, false, assume_locks);
    }
    return true;
}

void Rasterizer::ProcessDownloadImages() {
    DrainDrawPipe();
    buffer_cache.RecordHotReadbacks();
    texture_cache.ProcessDownloadImages();
}

bool Rasterizer::IsMapped(VAddr addr, u64 size) {
    if (size == 0) {
        // There is no memory, so not mapped.
        return false;
    }
    if (static_cast<u64>(addr) > std::numeric_limits<u64>::max() - size) {
        // Memory range wrapped the address space, cannot be mapped.
        return false;
    }
    const auto range = decltype(mapped_ranges)::interval_type::right_open(addr, addr + size);

    Common::RecursiveSharedLock lock{mapped_ranges_mutex};
    return boost::icl::contains(mapped_ranges, range);
}

void Rasterizer::MapMemory(VAddr addr, u64 size) {
    {
        std::scoped_lock lock{mapped_ranges_mutex};
        mapped_ranges += decltype(mapped_ranges)::interval_type::right_open(addr, addr + size);
    }
}

void Rasterizer::RegisterMemory(VAddr addr, u64 size) {
    page_manager.OnGpuMap(addr, size);
}

void Rasterizer::UnmapMemory(VAddr addr, u64 size) {
    DrainDrawPipe();
    buffer_cache.UnmapMemory(addr, size);
    buffer_cache.InvalidateMemory(addr, size);
    texture_cache.UnmapMemory(addr, size);
    {
        std::scoped_lock lock{mapped_ranges_mutex};
        mapped_ranges -= decltype(mapped_ranges)::interval_type::right_open(addr, addr + size);
    }
}

// sanctuary (DW8XL 16:10): the vertical extent of a HUD sprite draw (vertex shader
// 0c2125dfca8dd184, positions in canvas pixels projected by a 2/width, -2/height constant):
// the y of its position attribute (semantic 0, 32-bit floats) over the draw's vertices. Empty
// when the layout differs or the memory cannot be read.
std::optional<std::pair<float, float>> Rasterizer::Dw8SpriteSpan(
    const GraphicsPipeline& pipeline, const Shader::Info& vs) const {
    const auto& fetch = pipeline.GetFetchShader();
    if (!fetch) return {};
    const auto& regs = Regs();
    const auto it = std::ranges::find_if(fetch->attributes,
                                         [](const auto& a) { return a.semantic == 0; });
    if (it == fetch->attributes.end() || it->num_elements < 2 ||
        it->GetStepRate() != Shader::Gcn::VertexAttribute::InstanceIdType::None) {
        return {};
    }
    const auto buffer = it->GetSharp(vs);
    const auto dfmt = buffer.GetDataFmt();
    if (!buffer.Valid() || buffer.GetNumberFmt() != AmdGpu::NumberFormat::Float ||
        (dfmt != AmdGpu::DataFormat::Format32_32 && dfmt != AmdGpu::DataFormat::Format32_32_32 &&
         dfmt != AmdGpu::DataFormat::Format32_32_32_32)) {
        return {};
    }
    const u32 stride = buffer.GetStride();
    const u32 count = regs.num_indices;
    const u32 first = GetDrawOffsets(regs, vs, fetch).first;
    if (stride < 8 || count == 0 || count > 4096 || u64(first) + count > buffer.num_records) {
        return {};
    }
    const VAddr start = buffer.base_address + u64(first) * stride + it->inst_offset;
    const u64 bytes = u64(count - 1) * stride + 8;
    if (!memory->IsValidGpuMapping(start, 0) || memory->ClampRangeSize(start, bytes) != bytes) {
        return {};
    }
    float low = std::numeric_limits<float>::max(), high = std::numeric_limits<float>::lowest();
    for (u32 v = 0; v < count; ++v) {
        float y;
        std::memcpy(&y, reinterpret_cast<const u8*>(start + u64(v) * stride + 4), sizeof(y));
        if (!std::isfinite(y)) return {};
        low = std::min(low, y);
        high = std::max(high, y);
    }
    return std::pair{low, high};
}

void Rasterizer::UpdateDynamicState(const GraphicsPipeline* pipeline, const bool is_indexed) const {
    const auto* vs = pipeline ? pipeline->GetStages()[u32(Shader::SwStage::Vertex)] : nullptr;
    const auto* ps = pipeline ? pipeline->GetStages()[u32(Shader::SwStage::Fragment)] : nullptr;
    tall_span.reset();
    if (tall_span_allowed && vs &&
        (vs->pgm_hash == 0x0c2125dfca8dd184ULL || vs->pgm_hash == 0x009c97dd15ecc4f3ULL) &&
        !is_indexed && TallViewport().from && TallEdges()) {
        tall_span = Dw8SpriteSpan(*pipeline, *vs);
    }
    UpdateViewportScissorState(vs ? vs->pgm_hash : 0, ps ? ps->pgm_hash : 0);
    UpdateDepthStencilState();
    UpdatePrimitiveState(is_indexed);
    UpdateRasterizationState();
    UpdateColorBlendingState(pipeline);

    auto& dynamic_state = scheduler.GetDynamicState();
    dynamic_state.CommitWith(instance.IsDepthBoundsSupported(),
                             instance.IsDynamicColorWriteMaskSupported(),
                             instance.IsAttachmentFeedbackLoopDynamicStateSupported(),
                             [&](auto&& command) { scheduler.Record(std::move(command)); });
}

namespace {
// DW8XL's 2D (HUD, menus): laid out in the native 1920 pixels whatever the viewport.
constexpr u64 Dw8SpriteVs = 0x0c2125dfca8dd184ULL;
// Animated menu layers carry a transform followed by a 1920x1080 projection.
constexpr u64 Dw8MenuTransformVs = 0x009c97dd15ecc4f3ULL;
std::vector<u64> HashList(const char* name, const char* fallback) {
    std::vector<u64> out;
    const char* v = std::getenv(name);
    const std::string text = v ? v : fallback;
    for (std::size_t at = 0; at < text.size();) {
        const std::size_t end = std::min(text.find(',', at), text.size());
        if (end > at) out.push_back(std::strtoull(text.substr(at, end - at).c_str(), nullptr, 16));
        at = end + 1;
    }
    return out;
}
// Full-screen pictures drawn over the full render width (movies): fitted into the centered 16:9
// area, pillarboxed like the rest of the 2D. SANCTUARY_WIDE_FIT_PS overrides the list.
bool Dw8FitSprite(u64 ps_hash) {
    static const std::vector<u64> hashes = HashList("SANCTUARY_WIDE_FIT_PS", "32ab3bfbd073d392");
    return std::find(hashes.begin(), hashes.end(), ps_hash) != hashes.end();
}
// Story stage page: the background and officer model are drawn at 16:9 into a full-width
// picture, which this shader copies over the full width: fitted into the centered 16:9 area like
// the menu around it. The vertex shader is the game's generic full-screen pass (also used by the
// battle's post effects), so the pixel shader picks the copy. SANCTUARY_WIDE_CENTER_PS overrides it.
bool Dw8CenterCopy(u64 vs_hash, u64 ps_hash) {
    static const std::vector<u64> hashes = HashList("SANCTUARY_WIDE_CENTER_PS",
                                                    "e2091d07e05d21bc");
    return vs_hash == 0x64d0a80d25ddb7f7ULL &&
           std::find(hashes.begin(), hashes.end(), ps_hash) != hashes.end();
}
// The stage map in that picture is projected with the patched (wide) aspect around a fixed
// off-center point at NDC x 0.4325: widened around that point to the 16:9 layout the copy above
// expects.
bool Dw8StageMap(u64 vs_hash, u64 ps_hash) {
    return vs_hash == 0x263ff56e94384ba5ULL && ps_hash == 0xd67bd82128d58c0fULL;
}
constexpr float Dw8StageMapCenter = 0.4325f;
} // namespace

void Rasterizer::UpdateViewportScissorState(u64 vs_hash, u64 ps_hash) const {
    const auto& regs = Regs();
    bool tall_edge = false;
    const auto combined_scissor_value_tl = [](s16 scr, s16 win, s16 gen, s16 win_offset) {
        return std::max({scr, s16(win + win_offset), s16(gen + win_offset)});
    };
    const auto combined_scissor_value_br = [](s16 scr, s16 win, s16 gen, s16 win_offset) {
        return std::min({scr, s16(win + win_offset), s16(gen + win_offset)});
    };
    const bool enable_offset = !regs.window_scissor.window_offset_disable;

    AmdGpu::Scissor scsr{};
    scsr.top_left_x = combined_scissor_value_tl(
        regs.screen_scissor.top_left_x, s16(regs.window_scissor.top_left_x),
        s16(regs.generic_scissor.top_left_x),
        enable_offset ? regs.window_offset.window_x_offset : 0);
    scsr.top_left_y = combined_scissor_value_tl(
        regs.screen_scissor.top_left_y, s16(regs.window_scissor.top_left_y),
        s16(regs.generic_scissor.top_left_y),
        enable_offset ? regs.window_offset.window_y_offset : 0);
    scsr.bottom_right_x = combined_scissor_value_br(
        regs.screen_scissor.bottom_right_x, regs.window_scissor.bottom_right_x,
        regs.generic_scissor.bottom_right_x,
        enable_offset ? regs.window_offset.window_x_offset : 0);
    scsr.bottom_right_y = combined_scissor_value_br(
        regs.screen_scissor.bottom_right_y, regs.window_scissor.bottom_right_y,
        regs.generic_scissor.bottom_right_y,
        enable_offset ? regs.window_offset.window_y_offset : 0);

    boost::container::static_vector<vk::Viewport, AmdGpu::NUM_VIEWPORTS> viewports;
    boost::container::static_vector<vk::Rect2D, AmdGpu::NUM_VIEWPORTS> scissors;

    if (regs.polygon_control.enable_window_offset &&
        (regs.window_offset.window_x_offset != 0 || regs.window_offset.window_y_offset != 0)) {
        LOG_ERROR(Render_Vulkan,
                  "PA_SU_SC_MODE_CNTL.VTX_WINDOW_OFFSET_ENABLE support is not yet implemented.");
    }

    const auto& vp_ctl = regs.viewport_control;
    for (u32 i = 0; i < AmdGpu::NUM_VIEWPORTS; i++) {
        const auto& vp = regs.viewports[i];
        const auto& vp_d = regs.viewport_depths[i];
        if (vp.xscale == 0) {
            continue;
        }

        const auto zoffset = vp_ctl.zoffset_enable ? vp.zoffset : 0.f;
        const auto zscale = vp_ctl.zscale_enable ? vp.zscale : 1.f;

        vk::Viewport viewport{};
        s16 wide_shift = 0;
        float scissor_x_scale = 1.0f;
        const char* wide_case = "none"; // F11 capture note (ultrawide HUD placement)
        s16 tall_shift = 0;
        float scissor_y_scale = 1.0f;
        const char* tall_case = "none"; // F11 capture note (16:10 HUD placement)
        const bool transformed_menu = vs_hash == Dw8MenuTransformVs;
        const bool ui_shader = vs_hash == Dw8SpriteVs || transformed_menu;

        // https://gitlab.freedesktop.org/mesa/mesa/-/blob/209a0ed/src/amd/vulkan/radv_pipeline_graphics.c#L688-689
        // https://gitlab.freedesktop.org/mesa/mesa/-/blob/209a0ed/src/amd/vulkan/radv_cmd_buffer.c#L3103-3109
        // When the clip space is ranged [-1...1], the zoffset is centered.
        // By reversing the above viewport calculations, we get the following:
        if (regs.clipper_control.clip_space == AmdGpu::ClipSpace::MinusWToW) {
            viewport.minDepth = zoffset - zscale;
            viewport.maxDepth = zoffset + zscale;
        } else {
            viewport.minDepth = zoffset;
            viewport.maxDepth = zoffset + zscale;
        }

        if (!instance.IsDepthRangeUnrestrictedSupported()) {
            // Unrestricted depth range not supported by device. Restrict to valid range.
            viewport.minDepth = std::max(viewport.minDepth, 0.f);
            viewport.maxDepth = std::min(viewport.maxDepth, 1.f);
        }

        if (regs.IsClipDisabled()) {
            // In case if clipping is disabled we patch the shader to convert vertex position
            // from screen space coordinates to NDC by defining a render space as full hardware
            // window range [0..16383, 0..16383] and setting the viewport to its size.
            viewport.x = 0.f;
            viewport.y = 0.f;
            // sanctuary (SANCTUARY_WIDE_VIEWPORT): 2D in screen coordinates within the native
            // width, centered like the 2D with viewports below.
            if (const auto& wide = WideViewport(); wide.from &&
                (regs.screen_scissor.bottom_right_x <= s16(wide.from) || ui_shader) &&
                regs.color_buffers[0].Pitch() >= u32(wide.to)) {
                wide_shift = s16((wide.to - wide.from) / 2);
                wide_case = "screen-centered";
                // In guest pixels; the window coordinates are already in target pixels
                // (PushData xoffset/xscale times target_scale).
                viewport.x = float(wide_shift) * target_scale[0];
            }
            // sanctuary (SANCTUARY_TALL_VIEWPORT): the same within the native height.
            if (const auto& tall = TallViewport(); tall.from &&
                (regs.screen_scissor.bottom_right_y <= s16(tall.from) || ui_shader) &&
                regs.color_buffers[0].Height() >= u32(tall.to)) {
                tall_shift = s16((tall.to - tall.from) / 2);
                tall_case = "screen-centered";
                viewport.y = float(tall_shift) * target_scale[1];
            }
            viewport.width = float(std::min<u32>(instance.GetMaxViewportWidth(), 16_KB));
            viewport.height = float(std::min<u32>(instance.GetMaxViewportHeight(), 16_KB));
        } else {
            auto xoffset = vp_ctl.xoffset_enable ? vp.xoffset : 0.f;
            auto xscale = vp_ctl.xscale_enable ? vp.xscale : 1.f;
            // sanctuary (DW8XL wide render sizes, SANCTUARY_WIDE_VIEWPORT=<native width>:<render
            // width>): the game renders into targets of the patched width but keeps 16:9
            // viewports. Scene draws (screen scissor at the full width) are stretched to it, with
            // the cameras' patched aspect ratio; 2D draws (scissor within the native width: HUD,
            // menus, movies) keep their size, centered.
            if (const auto& wide = WideViewport(); wide.from) {
                const bool native = std::abs(xscale * 2.0f - wide.from) < 0.5f;
                const bool full = std::abs(xscale * 2.0f - wide.to) < 0.5f;
                // Sprites the game places in the full render width, projected from the 3D scene
                // (health bars, the target officer's arrow: GitHub #25), are left where they
                // are: those tested against the depth of a scene drawn this frame. HUD text
                // draws without depth testing; menus over a paused battle test depth but no
                // G-buffer was drawn for frames, and the battlefield map's lines (the colour
                // shader of the health bars) draw without depth. The flip count runs on the
                // game's thread, a few frames ahead of the recording.
                const bool depth_tested =
                    regs.depth_buffer.DepthValid() && regs.depth_control.depth_enable &&
                    regs.depth_control.depth_func == AmdGpu::CompareFunc::LessEqual;
                const bool scene_frame = FrameCapture::Flips() - last_gbuffer_flip <= 3;
                const bool world = full && vs_hash == Dw8SpriteVs && depth_tested && scene_frame;
                const bool sprite = ui_shader && !world;
                const auto& target = regs.color_buffers[0];
                // Both fades draw a 1920-wide quad. The menu uses a full-width
                // projection, while the battle fade uses the native viewport.
                const bool fade = (native || full) && vs_hash == Dw8SpriteVs &&
                                  ps_hash == 0x838da27fe94dd284ULL && regs.num_indices == 4 &&
                                  regs.depth_control.depth_func == AmdGpu::CompareFunc::Always &&
                                  regs.color_target_mask.GetMask(0) == 0xf &&
                                  FrameCapture::IsDisplayBuffer(target.Address());
                // The loading panel samples its RGBA16F portrait and backdrop
                // with UVs normalized to 1920 pixels, even on a wider target.
                if (fade || ((native || full) && sprite && target.Pitch() >= u32(wide.to) &&
                    target.GetDataFmt() == AmdGpu::DataFormat::Format16_16_16_16 &&
                    target.GetNumberFmt() == AmdGpu::NumberFormat::Float)) {
                    scissor_x_scale = wide.to / wide.from;
                    wide_case = fade ? "fade-stretched" : "panel-stretched";
                    xscale *= scissor_x_scale;
                    xoffset *= scissor_x_scale;
                } else if (full && ((sprite && (transformed_menu || Dw8FitSprite(ps_hash))) ||
                                    (!ui_shader && Dw8CenterCopy(vs_hash, ps_hash) &&
                                     target.Pitch() >= u32(wide.to)))) {
                    xscale *= wide.from / wide.to;
                    wide_case = "fit";
                    if (transformed_menu || !ui_shader)
                        wide_shift = s16((wide.to - wide.from) / 2);
                } else if (full && !ui_shader && Dw8StageMap(vs_hash, ps_hash) &&
                           target.Pitch() >= u32(wide.to)) {
                    const float k = wide.to / wide.from;
                    wide_case = "stage-map";
                    xoffset -= Dw8StageMapCenter * xscale * (k - 1.0f);
                    xscale *= k;
                } else if (native && !sprite && regs.screen_scissor.bottom_right_x >= wide.to) {
                    xscale *= wide.to / wide.from;
                    xoffset *= wide.to / wide.from;
                    wide_case = "scene-stretched";
                } else if ((native || (full && sprite)) &&
                           regs.color_buffers[0].Pitch() >= u32(wide.to)) {
                    wide_shift = s16((wide.to - wide.from) / 2);
                    xoffset += wide_shift;
                    wide_case = "centered";
                } else if (world) {
                    wide_case = "world";
                }
            }
            auto yoffset = vp_ctl.yoffset_enable ? vp.yoffset : 0.f;
            auto yscale = vp_ctl.yscale_enable ? vp.yscale : 1.f;
            // sanctuary (DW8XL 16:10, SANCTUARY_TALL_VIEWPORT=1080:<render height>): the vertical
            // counterpart of the ultrawide placement above. Scene draws (screen scissor at the
            // full height) are stretched to it; 2D draws keep their 1080 lines, centered (bars
            // above and below, like the ultrawide pillarbox). The viewport's y scale may be
            // negative (a flipped projection): compared by magnitude.
            if (const auto& tall = TallViewport(); tall.from) {
                const float height = std::abs(yscale) * 2.0f;
                const bool native = std::abs(height - tall.from) < 0.5f;
                const bool full = std::abs(height - tall.to) < 0.5f;
                const bool depth_tested =
                    regs.depth_buffer.DepthValid() && regs.depth_control.depth_enable &&
                    regs.depth_control.depth_func == AmdGpu::CompareFunc::LessEqual;
                const bool scene_frame = FrameCapture::Flips() - last_gbuffer_flip <= 3;
                // At 16:10 the HUD shares the patched 1920x1200 viewport and projection with
                // the sprites projected from the scene, and also tests depth: against a depth
                // buffer the game clears for it, with depth compression off (DB_RENDER_CONTROL
                // 0x60), while the scene's sprites draw before that clear (0x0).
                const bool world = full && vs_hash == Dw8SpriteVs && depth_tested && scene_frame &&
                                   !regs.depth_render_control.depth_compress_disable;
                const bool sprite = ui_shader && !world;
                const auto& target = regs.color_buffers[0];
                const bool tall_target = target.Height() >= u32(tall.to);
                const float k = tall.to / tall.from;
                const bool fade = (native || full) && vs_hash == Dw8SpriteVs &&
                                  ps_hash == 0x838da27fe94dd284ULL && regs.num_indices == 4 &&
                                  regs.depth_control.depth_func == AmdGpu::CompareFunc::Always &&
                                  regs.color_target_mask.GetMask(0) == 0xf &&
                                  FrameCapture::IsDisplayBuffer(target.Address());
                // The loading panel (RGBA16F layers the display pass copies over the whole
                // screen): the patched game lays it out in the full height itself (its backdrop
                // tiles cover lines 0..1280, the picture centered): drawn as it is. Stretched,
                // its 256/512-line tiles showed seams; centered, it moved down twice.
                const bool panel = (native || full) && sprite && tall_target &&
                                   target.GetDataFmt() == AmdGpu::DataFormat::Format16_16_16_16 &&
                                   target.GetNumberFmt() == AmdGpu::NumberFormat::Float;
                if (panel) {
                    tall_case = "panel-native";
                } else if (fade) {
                    scissor_y_scale = k;
                    tall_case = "fade-stretched";
                    yscale *= k;
                    yoffset *= k;
                } else if (full && ((sprite && (transformed_menu || Dw8FitSprite(ps_hash))) ||
                                    (!ui_shader && Dw8CenterCopy(vs_hash, ps_hash) &&
                                     tall_target))) {
                    yscale /= k;
                    tall_case = "fit";
                    if (transformed_menu || !ui_shader)
                        tall_shift = s16((tall.to - tall.from) / 2);
                } else if (native && !sprite && regs.screen_scissor.bottom_right_y >= tall.to) {
                    yscale *= k;
                    yoffset *= k;
                    tall_case = "scene-stretched";
                } else if ((native || (full && sprite)) && tall_target) {
                    tall_shift = s16((tall.to - tall.from) / 2);
                    yoffset += tall_shift;
                    tall_case = "centered";
                } else if (world) {
                    tall_case = "world";
                }
            }

            // sanctuary: sub-pixel jitter of scene geometry for the temporal upscaler; the same
            // shift as jittering the projection.
            viewport.x = (xoffset - xscale) * target_scale[0] + draw_jitter[0];
            viewport.y = (yoffset - yscale) * target_scale[1] + draw_jitter[1];
            viewport.width = xscale * 2.0f * target_scale[0];
            viewport.height = yscale * 2.0f * target_scale[1];
        }

        viewports.push_back(viewport);
        if (FrameCapture::IsRecording() && WideViewport().from) {
            // Which ultrawide placement each draw got (a misplaced HUD element: find its shaders).
            const auto line = fmt::format("\n  vp{} vs {:016x} ps {:016x}: {} xscale {:.1f} xoffset "
                                          "{:.1f} shift {} clip {} -> x {:.1f} w {:.1f}",
                                          i, vs_hash, ps_hash, wide_case, vp.xscale, vp.xoffset,
                                          wide_shift, regs.IsClipDisabled() ? "off" : "on",
                                          viewport.x, viewport.width);
            FrameCapture::Note(line.c_str());
        }
        if (FrameCapture::IsRecording() && TallViewport().from) {
            // Which 16:10 placement each draw got.
            const auto line = fmt::format("\n  vp{} vs {:016x} ps {:016x}: {} yscale {:.1f} yoffset "
                                          "{:.1f} shift {} clip {} -> y {:.1f} h {:.1f}",
                                          i, vs_hash, ps_hash, tall_case, vp.yscale, vp.yoffset,
                                          tall_shift, regs.IsClipDisabled() ? "off" : "on",
                                          viewport.y, viewport.height);
            FrameCapture::Note(line.c_str());
        }

        // 16:10 edges: centered battle HUD on the display (the G-buffer drawn within the
        // last flips: not menus over a paused battle, loading screens or the title), placed by
        // the extent of its vertices (unknown: left centered).
        if (tall_shift && i == 0 && tall_span && vs_hash == Dw8SpriteVs &&
            FrameCapture::Flips() - last_gbuffer_flip <= 3 &&
            FrameCapture::IsDisplayBuffer(regs.color_buffers[0].Address())) {
            tall_edge = true;
        }
        auto vp_scsr = scsr;
        // The scissor of canvas lines [from, to) moved down by `shift` (the 16:10 placement).
        const auto tall_scissor = [&](int from, int to, int shift) {
            auto band = vp_scsr;
            const int top = std::clamp<int>(band.top_left_y, from, to);
            const int bottom = std::clamp<int>(band.bottom_right_y, top, to);
            band.top_left_y = s16(top + shift);
            band.bottom_right_y = s16(bottom + shift);
            return band;
        };
        if (tall_shift) {
            // The same for the 16:10 placement, within the native height.
            vp_scsr = tall_scissor(0, static_cast<int>(TallViewport().from), tall_shift);
        }
        if (wide_shift) {
            // Centered menu and HUD draws may request a full-target scissor.
            // Intersect it with the native canvas before translating its edges.
            const int width = static_cast<int>(WideViewport().from);
            const int left = std::clamp<int>(vp_scsr.top_left_x, 0, width);
            const int right = std::clamp<int>(vp_scsr.bottom_right_x, left, width);
            vp_scsr.top_left_x = s16(left + wide_shift);
            vp_scsr.bottom_right_x = s16(right + wide_shift);
        }
        if (regs.mode_control.vport_scissor_enable && !wide_shift && !tall_shift) {
            vp_scsr.top_left_x =
                std::max(vp_scsr.top_left_x, s16(regs.viewport_scissors[i].top_left_x));
            vp_scsr.top_left_y =
                std::max(vp_scsr.top_left_y, s16(regs.viewport_scissors[i].top_left_y));
            vp_scsr.bottom_right_x = std::min(AmdGpu::Scissor::Clamp(vp_scsr.bottom_right_x),
                                              regs.viewport_scissors[i].bottom_right_x);
            vp_scsr.bottom_right_y = std::min(AmdGpu::Scissor::Clamp(vp_scsr.bottom_right_y),
                                              regs.viewport_scissors[i].bottom_right_y);
        }
        const auto to_rect = [&](const AmdGpu::Scissor& s) -> vk::Rect2D {
            if (target_scale[0] != 1.0f || target_scale[1] != 1.0f || scissor_x_scale != 1.0f ||
                scissor_y_scale != 1.0f) {
                const auto scale = [](s32 v, float f) { return s32(std::lround(float(v) * f)); };
                const float sx = target_scale[0] * scissor_x_scale;
                const float sy = target_scale[1] * scissor_y_scale;
                const s32 x0 = scale(s.top_left_x, sx);
                const s32 y0 = scale(s.top_left_y, sy);
                const s32 x1 = scale(s.top_left_x + s32(s.GetWidth()), sx);
                const s32 y1 = scale(s.top_left_y + s32(s.GetHeight()), sy);
                return {.offset = {x0, y0},
                        .extent = {u32(std::max(x1 - x0, 0)), u32(std::max(y1 - y0, 0))}};
            }
            return {.offset = {s.top_left_x, s.top_left_y},
                    .extent = {s.GetWidth(), s.GetHeight()}};
        };
        if (tall_edge) {
            // Top: entirely above the middle (the map reaches line 524). Bottom: entirely below
            // line 640 (the portrait and gauges start near 716). Between, centered: the chain
            // counter's number (lines 520..588) and its label (582..618) stay together.
            const float middle = TallViewport().from / 2.0f;
            const float bottom_from = middle + 100.0f;
            const int shift = tall_span->second <= middle       ? 0
                              : tall_span->first >= bottom_from ? tall_shift * 2
                                                                : tall_shift;
            viewports.back().y += float(shift - tall_shift) * target_scale[1];
            vp_scsr = tall_scissor(0, static_cast<int>(TallViewport().from), shift);
            if (FrameCapture::IsRecording()) {
                FrameCapture::Note(fmt::format(" edge: lines {:.0f}..{:.0f} shift {}",
                                               tall_span->first, tall_span->second, shift)
                                       .c_str());
            }
        }
        scissors.push_back(to_rect(vp_scsr));
    }

    if (viewports.empty()) {
        // Vulkan requires providing at least one viewport.
        constexpr vk::Viewport empty_viewport = {
            .x = -1.0f,
            .y = -1.0f,
            .width = 1.0f,
            .height = 1.0f,
            .minDepth = 0.0f,
            .maxDepth = 1.0f,
        };
        constexpr vk::Rect2D empty_scissor = {
            .offset = {0, 0},
            .extent = {1, 1},
        };
        viewports.push_back(empty_viewport);
        scissors.push_back(empty_scissor);
    }

    auto& dynamic_state = scheduler.GetDynamicState();
    dynamic_state.SetViewports(viewports);
    dynamic_state.SetScissors(scissors);
}

vk::Pipeline Rasterizer::SquarePass(const GraphicsPipeline& pipeline) const {
    const vk::Pipeline square = pipeline.SquarePassHandle();
    static const bool enabled = [] {
        const char* env = std::getenv("SANCTUARY_SQUARE_PASS");
        return !env || env[0] != '0';
    }();
    if (!square || !enabled) [[likely]] {
        return {};
    }
    // MIN(s * s, d * d) = MIN(s, d)^2: the second draw needs the first one's coverage, which a
    // depth or stencil write would change.
    const auto& regs = Regs();
    const bool depth_write = regs.depth_control.depth_enable &&
                             regs.depth_control.depth_write_enable && regs.depth_buffer.DepthValid();
    if (depth_write || regs.depth_control.stencil_enable) {
        static bool warned = false;
        if (!std::exchange(warned, true)) {
            LOG_WARNING(Render_Vulkan, "Scaled MIN/MAX blend not squared: the draw writes depth "
                                       "or stencil");
        }
        return {};
    }
    return square;
}

void Rasterizer::UpdateDepthStencilState() const {
    const auto& regs = Regs();
    auto& dynamic_state = scheduler.GetDynamicState();

    const auto depth_stencil = GetEffectiveDepthStencilState(regs);
    const bool depth_test_enabled = depth_stencil.depth_test_enable;
    dynamic_state.SetDepthTestEnabled(depth_test_enabled);
    dynamic_state.SetDepthWriteEnabled(depth_stencil.depth_write_enable &&
                                       !regs.depth_render_control.depth_clear_enable);
    if (depth_test_enabled) {
        dynamic_state.SetDepthCompareOp(LiverpoolToVK::CompareOp(regs.depth_control.depth_func));
    }

    const bool depth_bounds_test_enabled = depth_stencil.depth_bounds_enable;
    dynamic_state.SetDepthBoundsTestEnabled(depth_bounds_test_enabled);
    if (depth_bounds_test_enabled) {
        dynamic_state.SetDepthBounds(regs.depth_bounds_min, regs.depth_bounds_max);
    }

    const auto depth_bias_enabled = regs.polygon_control.NeedsBias();
    dynamic_state.SetDepthBiasEnabled(depth_bias_enabled);
    if (depth_bias_enabled) {
        const bool front = regs.polygon_control.enable_polygon_offset_front;
        // sanctuary: SANCTUARY_LIGHTING_TEST=bias passes the slope scale as the guest gives it.
        const float slope = front ? regs.poly_offset.front_scale : regs.poly_offset.back_scale;
        dynamic_state.SetDepthBias(
            front ? regs.poly_offset.front_offset : regs.poly_offset.back_offset,
            regs.poly_offset.depth_bias, LightingTest::Current().bias ? slope : slope / 16.f);
    }

    const bool stencil_test_enabled = depth_stencil.stencil_test_enable;
    dynamic_state.SetStencilTestEnabled(stencil_test_enabled);
    if (stencil_test_enabled) {
        const StencilOps front_ops{
            .fail_op = LiverpoolToVK::StencilOp(regs.stencil_control.stencil_fail_front),
            .pass_op = LiverpoolToVK::StencilOp(regs.stencil_control.stencil_zpass_front),
            .depth_fail_op = LiverpoolToVK::StencilOp(regs.stencil_control.stencil_zfail_front),
            .compare_op = LiverpoolToVK::CompareOp(regs.depth_control.stencil_ref_func),
        };
        const StencilOps back_ops = regs.depth_control.backface_enable ? StencilOps{
            .fail_op = LiverpoolToVK::StencilOp(regs.stencil_control.stencil_fail_back),
            .pass_op = LiverpoolToVK::StencilOp(regs.stencil_control.stencil_zpass_back),
            .depth_fail_op = LiverpoolToVK::StencilOp(regs.stencil_control.stencil_zfail_back),
            .compare_op = LiverpoolToVK::CompareOp(regs.depth_control.stencil_bf_func),
        } : front_ops;
        dynamic_state.SetStencilOps(front_ops, back_ops);

        const bool stencil_clear = regs.depth_render_control.stencil_clear_enable;
        const auto front = regs.stencil_ref_front;
        const auto back =
            regs.depth_control.backface_enable ? regs.stencil_ref_back : regs.stencil_ref_front;
        // GCN REPLACE_OP writes DB_STENCILREFMASK.STENCILOPVAL, so a face whose stencil ops
        // include ReplaceOp takes its Vulkan reference from op_val.
        const auto& sc = regs.stencil_control;
        const auto uses_op_val = [](AmdGpu::StencilFunc fail, AmdGpu::StencilFunc zpass,
                                    AmdGpu::StencilFunc zfail) {
            return fail == AmdGpu::StencilFunc::ReplaceOp ||
                   zpass == AmdGpu::StencilFunc::ReplaceOp ||
                   zfail == AmdGpu::StencilFunc::ReplaceOp;
        };
        const bool front_op =
            uses_op_val(sc.stencil_fail_front, sc.stencil_zpass_front, sc.stencil_zfail_front);
        const bool back_op =
            regs.depth_control.backface_enable
                ? uses_op_val(sc.stencil_fail_back, sc.stencil_zpass_back, sc.stencil_zfail_back)
                : front_op;
        const auto ref_conflict = [](AmdGpu::CompareFunc func, const AmdGpu::StencilRefMask& ref) {
            return func != AmdGpu::CompareFunc::Always && func != AmdGpu::CompareFunc::Never &&
                   ref.stencil_test_val != ref.stencil_op_val;
        };
        if ((front_op && ref_conflict(regs.depth_control.stencil_ref_func, front)) ||
            (back_op && regs.depth_control.backface_enable &&
             ref_conflict(regs.depth_control.stencil_bf_func, back))) {
            LOG_WARNING(Render_Vulkan, "Stencil test requires test_val while ReplaceOp requires "
                                       "op_val; the stencil test will use op_val");
        }
        dynamic_state.SetStencilReferences(front_op ? front.stencil_op_val : front.stencil_test_val,
                                           back_op ? back.stencil_op_val : back.stencil_test_val);
        dynamic_state.SetStencilWriteMasks(!stencil_clear ? front.stencil_write_mask : 0U,
                                           !stencil_clear ? back.stencil_write_mask : 0U);
        dynamic_state.SetStencilCompareMasks(front.stencil_mask, back.stencil_mask);
    }
}

void Rasterizer::UpdatePrimitiveState(const bool is_indexed) const {
    const auto& regs = Regs();
    auto& dynamic_state = scheduler.GetDynamicState();

    const auto is_list_topology = [](const AmdGpu::PrimitiveType type) {
        const auto topology = LiverpoolToVK::PrimitiveType(type);
        return topology == vk::PrimitiveTopology::ePointList ||
               topology == vk::PrimitiveTopology::eLineList ||
               topology == vk::PrimitiveTopology::eTriangleList ||
               topology == vk::PrimitiveTopology::eLineListWithAdjacency ||
               topology == vk::PrimitiveTopology::eTriangleListWithAdjacency;
    };
    const auto is_patch_list_topology = [](const AmdGpu::PrimitiveType type) {
        // Quad and rect lists are emulated using tessellation.
        return type == AmdGpu::PrimitiveType::PatchPrimitive ||
               type == AmdGpu::PrimitiveType::QuadList || type == AmdGpu::PrimitiveType::RectList;
    };

    const auto prim_restart =
        (regs.enable_primitive_restart & 1) != 0 &&
        (instance.IsListRestartSupported() || !is_list_topology(regs.primitive_type)) &&
        (instance.IsPatchListRestartSupported() || !is_patch_list_topology(regs.primitive_type));
    ASSERT_MSG(!is_indexed || !prim_restart || regs.primitive_restart_index == 0xFFFF ||
                   regs.primitive_restart_index == 0xFFFFFFFF,
               "Primitive restart index other than -1 is not supported yet");

    const auto cull_mode = LiverpoolToVK::IsPrimitiveCulled(regs.primitive_type)
                               ? LiverpoolToVK::CullMode(regs.polygon_control.CullingMode())
                               : vk::CullModeFlagBits::eNone;
    const auto front_face = LiverpoolToVK::FrontFace(regs.polygon_control.front_face);

    dynamic_state.SetPrimitiveRestartEnabled(prim_restart);
    dynamic_state.SetRasterizerDiscardEnabled(regs.clipper_control.dx_rasterization_kill ||
                                              stream_out_discard);
    dynamic_state.SetCullMode(cull_mode);
    dynamic_state.SetFrontFace(front_face);
}

void Rasterizer::UpdateRasterizationState() const {
    const auto& regs = Regs();
    auto& dynamic_state = scheduler.GetDynamicState();
    dynamic_state.SetLineWidth(regs.line_control.Width());
}

void Rasterizer::UpdateColorBlendingState(const GraphicsPipeline* pipeline) const {
    const auto& regs = Regs();
    auto& dynamic_state = scheduler.GetDynamicState();
    dynamic_state.SetBlendConstants(regs.blend_constants);
    dynamic_state.SetColorWriteMasks(pipeline->GetGraphicsKey().write_masks);
    dynamic_state.SetAttachmentFeedbackLoopEnabled(attachment_feedback_loop);
}

void Rasterizer::ScopeMarkerBegin(const std::string_view& str, bool from_guest) {
    DrainDrawPipe();
    if ((from_guest && !EmulatorSettings.IsVkGuestMarkersEnabled()) ||
        (!from_guest && !EmulatorSettings.IsVkHostMarkersEnabled())) {
        return;
    }
    const auto cmdbuf = scheduler.CommandBuffer();
    cmdbuf.beginDebugUtilsLabelEXT(vk::DebugUtilsLabelEXT{
        .pLabelName = str.data(),
    });
}

void Rasterizer::ScopeMarkerEnd(bool from_guest) {
    DrainDrawPipe();
    if ((from_guest && !EmulatorSettings.IsVkGuestMarkersEnabled()) ||
        (!from_guest && !EmulatorSettings.IsVkHostMarkersEnabled())) {
        return;
    }
    const auto cmdbuf = scheduler.CommandBuffer();
    cmdbuf.endDebugUtilsLabelEXT();
}

void Rasterizer::ScopedMarkerInsert(const std::string_view& str, bool from_guest) {
    DrainDrawPipe();
    if ((from_guest && !EmulatorSettings.IsVkGuestMarkersEnabled()) ||
        (!from_guest && !EmulatorSettings.IsVkHostMarkersEnabled())) {
        return;
    }
    const auto cmdbuf = scheduler.CommandBuffer();
    cmdbuf.insertDebugUtilsLabelEXT(vk::DebugUtilsLabelEXT{
        .pLabelName = str.data(),
    });
}

void Rasterizer::ScopedMarkerInsertColor(const std::string_view& str, const u32 color,
                                         bool from_guest) {
    DrainDrawPipe();
    if ((from_guest && !EmulatorSettings.IsVkGuestMarkersEnabled()) ||
        (!from_guest && !EmulatorSettings.IsVkHostMarkersEnabled())) {
        return;
    }
    const auto cmdbuf = scheduler.CommandBuffer();
    cmdbuf.insertDebugUtilsLabelEXT(vk::DebugUtilsLabelEXT{
        .pLabelName = str.data(),
        .color = std::array<f32, 4>(
            {(f32)((color >> 16) & 0xff) / 255.0f, (f32)((color >> 8) & 0xff) / 255.0f,
             (f32)(color & 0xff) / 255.0f, (f32)((color >> 24) & 0xff) / 255.0f})});
}

std::thread::id Rasterizer::GetGpuCommandProcessorThread() {
    return liverpool->GetGpuCommandProcessorThread();
}

#if defined(__linux__) || defined(_WIN32)
u32 Rasterizer::GetGpuCommandProcessorThreadId() {
    return liverpool->GetGpuCommandProcessorThreadId();
}
#endif

} // namespace Vulkan

namespace Vulkan {

void Rasterizer::MarkPass(const GraphicsPipeline* pipeline, const RenderState& state) {
    auto* profiler = GpuProfiler::Get();
    if (!profiler || !scheduler.WillBeginRendering(state)) {
        return;
    }
    const auto& vs = pipeline->GetStage(Shader::SwStage::Vertex);
    const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
    std::array<u64, AmdGpu::NUM_COLOR_BUFFERS + 6> parts{};
    parts[0] = state.width | u64(state.height) << 32;
    parts[1] = vs.pgm_hash;
    parts[2] = ps ? ps->pgm_hash : 0;
    parts[3] = db_desc.first ? u64(texture_cache.GetImage(db_desc.first).info.pixel_format) : 0;
    for (u32 cb = 0; cb < state.num_color_attachments && cb < AmdGpu::NUM_COLOR_BUFFERS; ++cb) {
        parts[4 + cb] = cb_descs[cb].first
                            ? u64(texture_cache.GetImage(cb_descs[cb].first).info.pixel_format) + 1
                            : 0;
    }
    const u64 key = XXH3_64bits(parts.data(), sizeof(parts));
    profiler->Mark(key, [&] {
        std::string targets;
        for (u32 cb = 0; cb < state.num_color_attachments; ++cb) {
            targets += cb_descs[cb].first
                           ? vk::to_string(texture_cache.GetImage(cb_descs[cb].first).info.pixel_format)
                           : std::string{"-"};
            targets += ' ';
        }
        return fmt::format("pass {}x{} [{}] depth {} vs {:016x} ps {:016x}", state.width,
                           state.height, targets,
                           db_desc.first ? vk::to_string(
                                               texture_cache.GetImage(db_desc.first).info.pixel_format)
                                         : std::string{"-"},
                           vs.pgm_hash, ps ? ps->pgm_hash : 0);
    });
}

void Rasterizer::NoteFrameStart() {
    if (auto* profiler = GpuProfiler::Get()) {
        profiler->BeginFrame();
    }
    const u64 frame = SanctuaryStats::gpu_frames.fetch_add(1, std::memory_order_relaxed) + 1;
    // SANCTUARY_BUFFER_STATS=1: how many earlier frames the GPU has not finished when the GPU thread
    // starts a frame — the lag that decides whether guest memory can be read in place.
    static const bool stats = [] {
        const char* value = std::getenv("SANCTUARY_BUFFER_STATS");
        return value && value[0] == '1';
    }();
    if (!stats) {
        return;
    }
    static std::array<u64, 16> frame_ticks{};
    static std::array<u64, 17> lag_histogram{};
    u32 lag = 0;
    for (u32 back = 1; back < frame_ticks.size() && back < frame; ++back) {
        const u64 tick = frame_ticks[(frame - back) % frame_ticks.size()];
        if (tick && !scheduler.IsFree(tick)) {
            lag = back;
        }
    }
    ++lag_histogram[lag];
    frame_ticks[frame % frame_ticks.size()] = scheduler.CurrentTick();
    if (frame % 600 == 0) {
        std::printf("GPU lag at frame start (frames not finished: count):");
        for (u32 i = 0; i < lag_histogram.size(); ++i) {
            if (lag_histogram[i]) {
                std::printf(" %u:%llu", i, static_cast<unsigned long long>(lag_histogram[i]));
            }
        }
        std::printf("\n");
        lag_histogram = {};
    }
}

} // namespace Vulkan
