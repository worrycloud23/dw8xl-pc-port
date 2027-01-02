// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary: DW8XL-specific Rasterizer hooks extracted from vk_rasterizer.cpp.

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <vector>

#include "sanctuary_settings.h"
#include "video_core/renderer_vulkan/vk_camera_motion.h"
#include "video_core/renderer_vulkan/vk_graphics_pipeline.h"
#include "video_core/renderer_vulkan/vk_rasterizer.h"
#include "video_core/renderer_vulkan/vk_temporal_upscaler.h"

namespace Vulkan {

namespace {

/// sanctuary (#21 bisect): a comma separated list of 16-digit shader hashes in `variable`.
std::vector<u64> HashList(const char* variable) {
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

const std::vector<u64>& NoJitterPs() {
    static const std::vector<u64> list = HashList("SANCTUARY_NO_JITTER_PS");
    return list;
}

const std::vector<u64>& NoJitterVs() {
    static const std::vector<u64> list = HashList("SANCTUARY_NO_JITTER_VS");
    return list;
}

} // namespace

float Rasterizer::Dw8DepthScale() {
    const auto& regs = Regs();
    return regs.viewport_control.zscale_enable ? regs.viewports[0].zscale : 1.0f;
}

float Rasterizer::Dw8DepthOffset() {
    const auto& regs = Regs();
    return regs.viewport_control.zoffset_enable ? regs.viewports[0].zoffset : 0.0f;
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

// sanctuary: when Depth of Field is off (toggle off or strength 0), Dw8DofCocPs (985da567) already
// writes CoC=0 into scene alpha. Allow the half-res bokeh gather (973e17d4) to run once per target
// so the blur target clears cleanly to zero, then skip it on subsequent frames.
bool Rasterizer::Dw8DofSkip(const GraphicsPipeline* pipeline) {
    constexpr u64 Dw8DofGatherPs = 0x973e17d4605ec771ULL;
    if (!Dw8Layout() || !pipeline) {
        return false;
    }
    const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
    if (!ps || ps->pgm_hash != Dw8DofGatherPs) {
        return false;
    }
    const auto& settings = SanctuarySettings::Get();
    const bool dof_off = !settings.depth_of_field.load(std::memory_order_relaxed) ||
                         settings.dof_strength.load(std::memory_order_relaxed) <= 0;
    if (!dof_off) {
        if (!dw8_dof_blur_cleared.empty()) {
            dw8_dof_blur_cleared.clear();
        }
        return false;
    }
    const auto& cb0 = Regs().color_buffers[0];
    if (!cb0) {
        return false;
    }
    const VAddr addr = cb0.Address();
    if (dw8_dof_blur_cleared.contains(addr)) {
        return true;
    }
    if (dw8_dof_blur_cleared.size() > 32) {
        dw8_dof_blur_cleared.clear();
    }
    dw8_dof_blur_cleared.insert(addr);
    return false;
}

// sanctuary (GitHub #42): DW8XL draws sun shadow casters into one 2048x4096 depth target without
// colour targets, and fire/brazier cube faces into 256x256 R32Sfloat + D16UnormS8Uint targets.
// Medium/low shadow detail trims small casters (< 500/1500 indices). `light_shadows`:
//   0 original penumbra (full casters), 1 smooth + fast (skips < 1500 indices in fire cubes),
//   2 smooth (full casters), 3 off (clears each fire cube face once, then skips fire draws/clears).
bool Rasterizer::Dw8ShadowSkip() {
    if (!Dw8Layout()) {
        return false;
    }
    const auto& settings = SanctuarySettings::Get();
    const int shadow_detail = settings.shadow_detail.load(std::memory_order_relaxed);
    const int light_shadows = settings.light_shadows.load(std::memory_order_relaxed);
    const auto& regs = Regs();
    const auto& db = regs.depth_buffer;
    const u32 indices = regs.num_indices;
    const auto& cb0 = regs.color_buffers[0];
    if (cb0 && !regs.color_buffers[1] && cb0.Pitch() == 256 && cb0.Height() == 256 &&
        cb0.GetDataFmt() == AmdGpu::DataFormat::Format32 &&
        cb0.GetNumberFmt() == AmdGpu::NumberFormat::Float &&
        db.DepthValid() && db.Pitch() == 256 && db.Height() == 256 &&
        regs.depth_control.depth_write_enable) {
        const VAddr addr = cb0.Address();
        if (light_shadows == 3) {
            if (indices > 6) {
                return true;
            }
            if (dw8_fire_cleared.contains(addr)) {
                return true;
            }
            if (dw8_fire_cleared.size() > 256) {
                dw8_fire_cleared.clear();
            }
            dw8_fire_cleared.insert(addr);
            return false;
        }
        if (indices <= 6) {
            return false;
        }
        const u32 fire_limit = (light_shadows == 1 || shadow_detail >= 2) ? 1500u
                               : (shadow_detail == 1 ? 500u : 0u);
        if (fire_limit > 0 && indices < fire_limit) {
            return true;
        }
        dw8_fire_cleared.erase(addr);
        return false;
    }
    if (shadow_detail <= 0 || indices <= 6 ||
        indices >= (shadow_detail == 1 ? 500u : 1500u) || cb0 ||
        !regs.depth_control.depth_write_enable) {
        return false;
    }
    return db.DepthValid() && db.Pitch() == 2048 && db.Height() >= 4096;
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

} // namespace Vulkan
