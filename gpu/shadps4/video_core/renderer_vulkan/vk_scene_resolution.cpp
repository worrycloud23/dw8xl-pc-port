// SPDX-License-Identifier: GPL-2.0-or-later
#include "video_core/renderer_vulkan/vk_scene_resolution.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_pass_stats.h"
#include "video_core/renderer_vulkan/vk_runtime.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "video_core/renderer_vulkan/vk_shader_util.h"
#include "video_core/texture_cache/texture_cache.h"
#include "video_core/host_shaders/depth_copy_comp.h"
#include "video_core/host_shaders/depth_resample_frag.h"
#include "video_core/host_shaders/depth_stencil_resample_frag.h"
#include "video_core/host_shaders/depth_stencil_bits_frag.h"
#include "video_core/host_shaders/fs_tri_vert.h"
#include "sanctuary_toggles.h"
#include <cstdio>
#include <cstdlib>
#ifdef _WIN32
extern "C" __declspec(dllimport) unsigned short __stdcall RtlCaptureStackBackTrace(
    unsigned long, unsigned long, void**, unsigned long*);
extern "C" __declspec(dllimport) void* __stdcall GetModuleHandleW(const wchar_t*);
#endif

namespace Vulkan {
SceneTargets::SceneTargets(const Instance& i, Scheduler& s, Runtime& r,
                           VideoCore::TextureCache& t)
    : SceneTargets(i, s, r, [&t](VideoCore::ImageId id, u64 uid) {
        return t.TryGetImage(id, uid);
    }) {}
SceneTargets::SceneTargets(const Instance& i, Scheduler& s, Runtime& r, Lookup get,
                           SceneResolution::Size guest)
    : instance{i}, scheduler{s}, runtime{r}, lookup{std::move(get)},
      stages{SceneResolution::Geometry{guest, guest}, SceneResolution::Geometry{guest, guest}} {
    runtime.scene_targets = this;
    const char* force = std::getenv("SANCTUARY_SCENE_STENCIL_BITS");
    force_stencil_bits = force && force[0] == '1';
    CreateResampleResources();
}
SceneTargets::~SceneTargets() {
    scheduler.Finish();
    runtime.scene_targets = nullptr;
}
vk::FormatFeatureFlags SceneTargets::Features(vk::Format format) const {
    // Called for every attachment of every draw: the driver query was ~5% of the GPU thread.
    // Core formats index a flat table; extension formats (large enum values) use the map.
    const auto index = u32(format);
    if (index < format_table.size() && format_known[index]) return format_table[index];
    if (index >= format_table.size()) {
        if (const auto it = format_features.find(format); it != format_features.end()) {
            return it->second;
        }
    }
    const auto features =
        instance.GetPhysicalDevice().getFormatProperties(format).optimalTilingFeatures;
    if (index < format_table.size()) {
        format_table[index] = features;
        format_known[index] = true;
    } else {
        format_features.emplace(format, features);
    }
    return features;
}
bool SceneTargets::Blittable(vk::Format format) const {
    const auto features = Features(format);
    const auto required = vk::FormatFeatureFlagBits::eBlitSrc | vk::FormatFeatureFlagBits::eBlitDst;
    return (features & required) == required;
}
bool SceneTargets::ShaderResampled(const VideoCore::Image& image) const {
    const auto format = image.backing->image.image_ci.format;
    if (!image.info.props.is_depth || (Blittable(format) && !force_stencil_bits)) return false;
    const auto features = Features(format);
    const auto required = vk::FormatFeatureFlagBits::eSampledImage |
                          vk::FormatFeatureFlagBits::eDepthStencilAttachment;
    // Without shader stencil export (e.g. Pascal) depth/stencil stays native: the eight-draw
    // stencil resampler costs too much on such GPUs. SANCTUARY_SCENE_STENCIL_BITS=1 forces it (tests).
    return (features & required) == required &&
           (!(image.aspect_mask & vk::ImageAspectFlagBits::eStencil) ||
            instance.IsShaderStencilExportSupported() || force_stencil_bits);
}
// 1 for the guest frame size, 2 for half of it (the game's post-processing chain), else 0.
// A half-size proxy keeps the full size's factor, so the shaders' FragCoord conversion
// (Geometry::Pushed) stays correct for it.
static u32 SizeDivisor(const VideoCore::ImageInfo& i, const SceneResolution::Geometry& geometry) {
    const u32 div = geometry.Divisor({i.size.width, i.size.height});
    return div == 2 && SanctuaryToggle::Disabled(SanctuaryToggle::SceneHalfRes) ? 0 : div;
}
bool SceneTargets::Eligible(const VideoCore::Image& image) const {
    const auto& i = image.info;
    const u32 div = SizeDivisor(i, Geometry());
    if (!div || i.size.depth != 1 || i.resources.layers != 1 || i.num_samples != 1 ||
        i.props.is_block || !image.backing || image.backing->num_samples != 1) {
        return false;
    }
    if (i.resources.levels != 1) {
        // Mip chains (the bloom pyramid at half resolution): one blitted proxy per level.
        return div == 2 && i.resources.levels <= 16 && !i.props.is_depth &&
               Blittable(image.backing->image.image_ci.format);
    }
    return Blittable(image.backing->image.image_ci.format) || ShaderResampled(image);
}
bool SceneTargets::EligibleScene(const VideoCore::Image& image) const {
    return SceneResolution::Size{image.info.size.width, image.info.size.height} ==
               Geometry().guest && Eligible(image);
}
SceneResolution::Size SceneTargets::ProxySize(const VideoCore::Image& image, u32 level) const {
    return Geometry().Proxy(SizeDivisor(image.info, Geometry()), level);
}
u32 SceneTargets::Divisor(const VideoCore::Image& image) const {
    return SizeDivisor(image.info, Geometry());
}
bool SceneTargets::SetSize(SceneResolution::Size scene, SceneResolution::Size post) {
    // The post chain's half-size targets (bloom, depth of field) at half the scene's size, not
    // the output's: at 4K they cost about 1 ms at 1920x1080 for blurred images. Never below
    // the guest's 960x540 nor above half the output. SANCTUARY_POST_HALF_FULL=1: the old size.
    static const bool half_full = std::getenv("SANCTUARY_POST_HALF_FULL") != nullptr;
    const auto& guest_size = stages[0].guest;
    const auto even = [](u32 v) { return std::max(2u, v & ~1u); };
    SceneResolution::Size post_half{
        even(std::min(std::max(guest_size.width / 2, scene.width / 2), post.width / 2)),
        even(std::min(std::max(guest_size.height / 2, scene.height / 2), post.height / 2))};
    if (half_full || post_half == SceneResolution::Size{post.width / 2, post.height / 2}) {
        post_half = {0, 0};
    }
    if (scene == stages[0].raster && post == stages[1].raster && post_half == stages[1].half) {
        ReleaseDeleted();
        return false;
    }
    ResolveAll();
    scheduler.Finish();
    entries.clear(); // no command buffer can still reference these images/views
    tracked.clear();
    ++generation;
    recent = {};
    stages[0].raster = scene;
    stages[1].raster = post;
    stages[1].half = post_half;
    const auto half = stages[0].Proxy(2);
    const auto& guest = stages[0].guest;
    std::printf("Scene resolution: raster %ux%u, half-resolution targets %ux%u, guest %ux%u, "
                "UI %ux%u (live)\n", scene.width, scene.height, half.width, half.height,
                guest.width, guest.height, SceneResolution::Canvas.width,
                SceneResolution::Canvas.height);
    if (post != scene) {
        const auto post_targets = stages[1].Proxy(2);
        std::printf("Scene resolution: post chain, display and HUD at %ux%u (upscaled before "
                    "post), its half-resolution targets %ux%u\n", post.width, post.height,
                    post_targets.width, post_targets.height);
    }
    return true;
}
void SceneTargets::ReleaseDeleted() {
    // GitHub #34: proxies were only freed on a resolution change. Each stage load or mode
    // switch the game re-creates render targets, the texture cache deletes the old images, and
    // their proxies (tens of MB each at 1440p) stayed: after hours, out of video memory.
    std::vector<std::unique_ptr<Entry>> dead;
    u64 dead_bytes = 0;
    for (auto it = entries.begin(); it != entries.end();) {
        Entry& e = *it->second;
        if (lookup(e.source, e.uid)) {
            ++it;
            continue;
        }
        dead_bytes += e.image.size_bytes;
        tracked.erase(e.uid);
        dead.push_back(std::move(it->second));
        it = entries.erase(it);
    }
    if (dead.empty()) return;
    ++generation; // views handed out before may be of the released proxies
    recent = {};
    static int reported;
    if (reported < 30) {
        ++reported;
        u64 kept_bytes = 0;
        for (const auto& [key, e] : entries) kept_bytes += e->image.size_bytes;
        std::printf("Scene targets: %zu proxies of deleted guest images released (%.1f MB); "
                    "%zu kept (%.1f MB) (#34)\n", dead.size(), double(dead_bytes) / (1 << 20),
                    entries.size(), double(kept_bytes) / (1 << 20));
    }
    // Command buffers in flight may still use them.
    scheduler.DeferOperation([dead = std::move(dead)]() mutable { dead.clear(); });
}
void SceneTargets::ResolveAll() {
    for (auto& [key, entry] : entries) {
        if (entry->state.dirty) {
            if (auto* image = lookup(entry->source, entry->uid)) Copy(*entry, *image, true);
        }
    }
}
void SceneTargets::NativeAccess(VideoCore::Image& image, vk::AccessFlags2 access) {
    if (copying || !image.scene_proxy) return; // most images never had a proxy
    constexpr auto writes = vk::AccessFlagBits2::eShaderWrite | vk::AccessFlagBits2::eTransferWrite |
        vk::AccessFlagBits2::eColorAttachmentWrite | vk::AccessFlagBits2::eDepthStencilAttachmentWrite |
        vk::AccessFlagBits2::eMemoryWrite;
    const u32 levels = std::min(16u, image.info.resources.levels);
    for (u32 level = 0; level < levels; ++level) {
        for (u32 stage = 0; stage < u32(stages.size()); ++stage) {
            const auto it = entries.find(Key(image.image_uid, level, stage));
            if (it == entries.end()) continue;
            auto& entry = *it->second;
            if (entry.state.dirty) Copy(entry, image, true);
            if (access & writes) entry.state.NativeWrite();
        }
    }
}
void SceneTargets::Discard(VideoCore::Image& image) {
    if (!image.scene_proxy) return;
    const u32 levels = std::min(16u, image.info.resources.levels);
    for (u32 level = 0; level < levels; ++level) {
        for (u32 stage = 0; stage < u32(stages.size()); ++stage) {
            if (const auto it = entries.find(Key(image.image_uid, level, stage)); it != entries.end()) {
                if (debug && it->second->state.dirty) {
                    std::printf("Scene discard: %s %ux%u level %u (cleared natively)\n",
                                vk::to_string(image.info.pixel_format).c_str(),
                                image.info.size.width, image.info.size.height, level);
                }
                it->second->state.NativeWrite();
            }
        }
    }
}
void SceneTargets::SetStage(bool post) {
    const u32 before = Index();
    post_stage = post;
    // Views handed out before (BindTextures' remembered sets, the render state memo) are the
    // other stage's proxies.
    if (Index() != before) {
        ++generation;
        recent = {};
    }
}
void SceneTargets::TransitionImage(vk::Image image, vk::ImageLayout& current,
                                   vk::ImageAspectFlags aspect, vk::ImageLayout layout,
                                   vk::PipelineStageFlags2 stages, vk::AccessFlags2 access,
                                   vk::PipelineStageFlags2 src_stages,
                                   vk::AccessFlags2 src_access) {
    scheduler.EndRendering();
    const vk::ImageMemoryBarrier2 barrier{
        .srcStageMask = src_stages, .srcAccessMask = src_access,
        .dstStageMask = stages, .dstAccessMask = access,
        .oldLayout = current, .newLayout = layout,
        .image = image, .subresourceRange = {aspect, 0, 1, 0, 1},
    };
    PassStats::Barrier(std::source_location::current(), 1, 0, 0);
    scheduler.Record([barrier](vk::CommandBuffer cmd) {
        cmd.pipelineBarrier2({.imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &barrier});
    });
    current = layout;
}
void SceneTargets::Transition(Entry& e, vk::ImageAspectFlags aspect, vk::ImageLayout layout,
                              vk::PipelineStageFlags2 stages, vk::AccessFlags2 access) {
    TransitionImage(e.image, e.layout, aspect, layout, stages, access);
}
void SceneTargets::Copy(Entry& e, VideoCore::Image& original, bool to_native) {
    copying = true;
    scheduler.EndRendering();
    const Runtime::TransferMark mark{runtime, to_native ? "scene proxy resolve" : "scene proxy fill",
                                     original};
    if (debug) {
        std::printf("Scene %s: %s %#llx %ux%u level %u", to_native ? "resolve" : "fill",
                    vk::to_string(original.info.pixel_format).c_str(),
                    (unsigned long long)original.info.guest_address, original.info.size.width,
                    original.info.size.height, e.level);
#ifdef _WIN32
        // Who asked for it: return addresses as offsets into the exe, for llvm-symbolizer.
        void* frames[10];
        const unsigned n = RtlCaptureStackBackTrace(1, 10, frames, nullptr);
        const auto base = reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr));
        std::printf(" from");
        for (unsigned i = 0; i < n; ++i) {
            std::printf(" %llx", (unsigned long long)(reinterpret_cast<uintptr_t>(frames[i]) - base));
        }
#endif
        std::printf("\n");
    }
    const vk::Image src = to_native ? vk::Image(e.image) : original.GetImage();
    const vk::Image dst = to_native ? original.GetImage() : vk::Image(e.image);
    if (ShaderResampled(original)) {
        constexpr auto read_layout = vk::ImageLayout::eShaderReadOnlyOptimal;
        constexpr auto write_layout = vk::ImageLayout::eDepthStencilAttachmentOptimal;
        constexpr auto read_stage = vk::PipelineStageFlagBits2::eFragmentShader;
        constexpr auto write_stage = vk::PipelineStageFlagBits2::eEarlyFragmentTests |
                                     vk::PipelineStageFlagBits2::eLateFragmentTests;
        constexpr auto read_access = vk::AccessFlagBits2::eShaderSampledRead;
        constexpr auto write_access = vk::AccessFlagBits2::eDepthStencilAttachmentRead |
                                      vk::AccessFlagBits2::eDepthStencilAttachmentWrite;
        runtime.Transit(&original, to_native ? write_layout : read_layout,
                        to_native ? write_stage : read_stage,
                        to_native ? write_access : read_access);
        runtime.FlushBarriers();
        Transition(e, original.aspect_mask, to_native ? read_layout : write_layout,
                   to_native ? read_stage : write_stage, to_native ? read_access : write_access);
        const auto& proxy = e.image.image_ci.extent;
        Resample(src, dst, original,
                 to_native ? vk::Extent2D{original.info.size.width, original.info.size.height}
                           : vk::Extent2D{proxy.width, proxy.height});
        // (Depth proxies are single-level: Eligible.)
        if (to_native) e.state.Resolved(); else e.state.CopiedToProxy();
        copying = false;
        return;
    }
    const VideoCore::SubresourceRange level_range{.base = {e.level, 0}, .extent = {1, 1}};
    runtime.Transit(&original, to_native ? vk::ImageLayout::eTransferDstOptimal
                                       : vk::ImageLayout::eTransferSrcOptimal,
                    vk::PipelineStageFlagBits2::eTransfer,
                    to_native ? vk::AccessFlagBits2::eTransferWrite : vk::AccessFlagBits2::eTransferRead,
                    level_range);
    runtime.FlushBarriers();
    Transition(e, original.aspect_mask,
               to_native ? vk::ImageLayout::eTransferSrcOptimal : vk::ImageLayout::eTransferDstOptimal,
               vk::PipelineStageFlagBits2::eTransfer,
               to_native ? vk::AccessFlagBits2::eTransferRead : vk::AccessFlagBits2::eTransferWrite);
    const vk::Offset3D native{s32(std::max(1u, original.info.size.width >> e.level)),
                              s32(std::max(1u, original.info.size.height >> e.level)), 1};
    const vk::Offset3D reduced{s32(e.image.image_ci.extent.width),
                               s32(e.image.image_ci.extent.height), 1};
    for (auto aspect : {vk::ImageAspectFlagBits::eColor, vk::ImageAspectFlagBits::eDepth,
                        vk::ImageAspectFlagBits::eStencil}) {
        if (!(original.aspect_mask & aspect)) continue;
        const vk::ImageBlit region{
            .srcSubresource = {aspect, to_native ? 0u : e.level, 0, 1},
            .srcOffsets = std::array{vk::Offset3D{}, to_native ? reduced : native},
            .dstSubresource = {aspect, to_native ? e.level : 0u, 0, 1},
            .dstOffsets = std::array{vk::Offset3D{}, to_native ? native : reduced},
        };
        // Nearest preserves depth/stencil and avoids assuming linear blit support for
        // integer G-buffer formats. FSR reconstructs color at the HDR scene boundary.
        scheduler.Record([src,dst,region](vk::CommandBuffer cmd) {
            cmd.blitImage(src, vk::ImageLayout::eTransferSrcOptimal, dst,
                          vk::ImageLayout::eTransferDstOptimal, region, vk::Filter::eNearest);
        });
    }
    if (to_native) e.state.Resolved(); else e.state.CopiedToProxy();
    copying = false;
}
void SceneTargets::Resample(vk::Image src, vk::Image dst, const VideoCore::Image& original,
                            vk::Extent2D dst_size) {
    const auto device = instance.GetDevice();
    const auto format = original.backing->image.image_ci.format;
    const bool stencil = bool(original.aspect_mask & vk::ImageAspectFlagBits::eStencil);
    const bool stencil_bits = stencil && !depth_stencil_frag;
    const auto make_view = [&](vk::Image image, vk::ImageAspectFlags aspect,
                               vk::ImageUsageFlags usage) {
        const vk::ImageViewUsageCreateInfo usage_ci{.usage = usage};
        return Check(device.createImageView({
            .pNext = &usage_ci, .image = image, .viewType = vk::ImageViewType::e2D,
            .format = format, .subresourceRange = {aspect, 0, 1, 0, 1},
        }));
    };
    const auto depth_view = make_view(src, vk::ImageAspectFlagBits::eDepth,
                                      vk::ImageUsageFlagBits::eSampled);
    const auto stencil_view = stencil ? make_view(src, vk::ImageAspectFlagBits::eStencil,
                                                  vk::ImageUsageFlagBits::eSampled)
                                      : vk::ImageView{};
    const auto target_view = make_view(dst, original.aspect_mask,
                                       vk::ImageUsageFlagBits::eDepthStencilAttachment);
    scheduler.DeferOperation([device, depth_view, stencil_view, target_view] {
        device.destroyImageView(depth_view);
        if (stencil_view) device.destroyImageView(stencil_view);
        device.destroyImageView(target_view);
    });
    const auto pipeline = ResamplePipeline(format, stencil);
    const auto layout = *resample_layout;
    scheduler.Record([=](vk::CommandBuffer cmd) {
        const vk::RenderingAttachmentInfo attachment{
            .imageView = target_view,
            .imageLayout = vk::ImageLayout::eDepthStencilAttachmentOptimal,
            .loadOp = vk::AttachmentLoadOp::eDontCare,
            .storeOp = vk::AttachmentStoreOp::eStore,
        };
        auto stencil_attachment = attachment;
        if (stencil_bits) {
            stencil_attachment.loadOp = vk::AttachmentLoadOp::eClear;
            stencil_attachment.clearValue.depthStencil = vk::ClearDepthStencilValue{0.f, 0};
        }
        cmd.beginRendering({
            .renderArea = {{0, 0}, dst_size}, .layerCount = 1,
            .pDepthAttachment = &attachment,
            .pStencilAttachment = stencil ? &stencil_attachment : nullptr,
        });
        const std::array infos{
            vk::DescriptorImageInfo{{}, depth_view, vk::ImageLayout::eShaderReadOnlyOptimal},
            vk::DescriptorImageInfo{{}, stencil_view, vk::ImageLayout::eShaderReadOnlyOptimal},
        };
        const std::array writes{
            vk::WriteDescriptorSet{.dstBinding = 0, .descriptorCount = 1,
                                   .descriptorType = vk::DescriptorType::eSampledImage,
                                   .pImageInfo = &infos[0]},
            vk::WriteDescriptorSet{.dstBinding = 1, .descriptorCount = 1,
                                   .descriptorType = vk::DescriptorType::eSampledImage,
                                   .pImageInfo = &infos[1]},
        };
        cmd.pushDescriptorSetKHR(vk::PipelineBindPoint::eGraphics, layout, 0,
                                 vk::ArrayProxy<const vk::WriteDescriptorSet>(
                                     stencil ? 2u : 1u, writes.data()));
        cmd.bindPipeline(vk::PipelineBindPoint::eGraphics, pipeline);
        cmd.setViewportWithCount(vk::Viewport{0.f, 0.f, float(dst_size.width),
                                              float(dst_size.height), 0.f, 1.f});
        cmd.setScissorWithCount(vk::Rect2D{{0, 0}, dst_size});
        if (stencil_bits) {
            // Copy depth first, then reconstruct all eight stencil bits without needing
            // VK_EXT_shader_stencil_export (e.g. Pascal). Discard keeps unset bits clear.
            for (u32 bit : {0u, 1u, 2u, 4u, 8u, 16u, 32u, 64u, 128u}) {
                cmd.pushConstants(layout, vk::ShaderStageFlagBits::eFragment, 0, sizeof(bit), &bit);
                cmd.setStencilWriteMask(vk::StencilFaceFlagBits::eFrontAndBack, bit);
                cmd.setStencilReference(vk::StencilFaceFlagBits::eFrontAndBack, bit);
                cmd.draw(3, 1, 0, 0);
            }
        } else {
            cmd.draw(3, 1, 0, 0);
        }
        cmd.endRendering();
    });
    // The guest pipelines' dynamic state must be emitted again after this pipeline.
    scheduler.GetDynamicState().Invalidate();
}
void SceneTargets::CreateResampleResources() {
    const auto device = instance.GetDevice();
    fs_tri_vert = vk::UniqueShaderModule(CompileSPV(FS_TRI_VERT, device), device);
    depth_frag = vk::UniqueShaderModule(CompileSPV(DEPTH_RESAMPLE_FRAG, device), device);
    if (instance.IsShaderStencilExportSupported() && !force_stencil_bits) {
        depth_stencil_frag =
            vk::UniqueShaderModule(CompileSPV(DEPTH_STENCIL_RESAMPLE_FRAG, device), device);
    }
    if (!depth_stencil_frag) {
        stencil_bits_frag =
            vk::UniqueShaderModule(CompileSPV(DEPTH_STENCIL_BITS_FRAG, device), device);
    }
    const std::array bindings{
        vk::DescriptorSetLayoutBinding{0, vk::DescriptorType::eSampledImage, 1,
                                       vk::ShaderStageFlagBits::eFragment},
        vk::DescriptorSetLayoutBinding{1, vk::DescriptorType::eSampledImage, 1,
                                       vk::ShaderStageFlagBits::eFragment},
    };
    resample_set_layout = Check(device.createDescriptorSetLayoutUnique({
        .flags = vk::DescriptorSetLayoutCreateFlagBits::ePushDescriptorKHR,
        .bindingCount = u32(bindings.size()), .pBindings = bindings.data(),
    }));
    const auto set_layout = *resample_set_layout;
    const vk::PushConstantRange push{vk::ShaderStageFlagBits::eFragment, 0, sizeof(u32)};
    resample_layout = Check(device.createPipelineLayoutUnique({
        .setLayoutCount = 1, .pSetLayouts = &set_layout,
        .pushConstantRangeCount = 1, .pPushConstantRanges = &push,
    }));
}
vk::Pipeline SceneTargets::ResamplePipeline(vk::Format format, bool stencil) {
    const bool stencil_bits = stencil && !depth_stencil_frag;
    const std::pair key{format, stencil};
    for (const auto& [k, pipeline] : resample_pipelines) if (k == key) return *pipeline;
    const vk::PipelineInputAssemblyStateCreateInfo input_assembly{
        .topology = vk::PrimitiveTopology::eTriangleList,
    };
    const vk::PipelineMultisampleStateCreateInfo multisampling{
        .rasterizationSamples = vk::SampleCountFlagBits::e1,
    };
    // Reference, compare and write masks are static; the exported value replaces the reference.
    const vk::StencilOpState stencil_op{
        .failOp = vk::StencilOp::eReplace, .passOp = vk::StencilOp::eReplace,
        .depthFailOp = vk::StencilOp::eReplace, .compareOp = vk::CompareOp::eAlways,
        .compareMask = 0xff, .writeMask = 0xff, .reference = 0,
    };
    const vk::PipelineDepthStencilStateCreateInfo depth_state{
        .depthTestEnable = true, .depthWriteEnable = true,
        .depthCompareOp = vk::CompareOp::eAlways,
        .stencilTestEnable = stencil, .front = stencil_op, .back = stencil_op,
    };
    const std::array dynamic_states{vk::DynamicState::eViewportWithCount,
                                    vk::DynamicState::eScissorWithCount,
                                    vk::DynamicState::eStencilWriteMask,
                                    vk::DynamicState::eStencilReference};
    const vk::PipelineDynamicStateCreateInfo dynamic_info{
        .dynamicStateCount = stencil_bits ? 4u : 2u, .pDynamicStates = dynamic_states.data(),
    };
    const std::array stages{
        vk::PipelineShaderStageCreateInfo{.stage = vk::ShaderStageFlagBits::eVertex,
                                          .module = *fs_tri_vert, .pName = "main"},
        vk::PipelineShaderStageCreateInfo{.stage = vk::ShaderStageFlagBits::eFragment,
                                          .module = stencil ? (stencil_bits ? *stencil_bits_frag :
                                                             *depth_stencil_frag) : *depth_frag,
                                          .pName = "main"},
    };
    const vk::PipelineRenderingCreateInfo rendering{
        .depthAttachmentFormat = format,
        .stencilAttachmentFormat = stencil ? format : vk::Format::eUndefined,
    };
    const vk::PipelineColorBlendStateCreateInfo color_blending{};
    const vk::PipelineViewportStateCreateInfo viewport_info{};
    const vk::PipelineVertexInputStateCreateInfo vertex_input{};
    const vk::PipelineRasterizationStateCreateInfo raster{.lineWidth = 1.f};
    auto pipeline = Check(instance.GetDevice().createGraphicsPipelineUnique(VK_NULL_HANDLE, {
        .pNext = &rendering, .stageCount = u32(stages.size()), .pStages = stages.data(),
        .pVertexInputState = &vertex_input, .pInputAssemblyState = &input_assembly,
        .pViewportState = &viewport_info, .pRasterizationState = &raster,
        .pMultisampleState = &multisampling, .pDepthStencilState = &depth_state,
        .pColorBlendState = &color_blending, .pDynamicState = &dynamic_info,
        .layout = *resample_layout,
    }));
    const auto result = *pipeline;
    resample_pipelines.emplace_back(key, std::move(pipeline));
    return result;
}
SceneTargets::Entry& SceneTargets::Get(VideoCore::ImageId id, u32 level) {
    return GetAt(id, level, Index());
}
SceneTargets::Entry& SceneTargets::GetAt(VideoCore::ImageId id, u32 level, u32 stage, bool fill) {
    auto& original = *lookup(id, 0);
    const u64 key = Key(original.image_uid, level, stage);
    // A draw has up to six targets, mostly the same as the previous draw's.
    for (const auto& [recent_key, recent_entry] : recent) {
        if (recent_entry && recent_key == key) {
            if (fill && !recent_entry->state.valid) Fill(*recent_entry, original);
            return *recent_entry;
        }
    }
    auto& entry = entries[key];
    original.scene_proxy = true;
    if (!entry) {
        entry = std::make_unique<Entry>();
        entry->source = id;
        entry->uid = original.image_uid;
        entry->level = level;
        entry->stage = stage;
        entry->image = VideoCore::UniqueImage(instance.GetDevice(), instance.GetAllocator());
        auto ci = original.backing->image.image_ci;
        ci.pNext = nullptr;
        const auto& geometry = stages[stage];
        const auto proxy = geometry.Proxy(SizeDivisor(original.info, geometry), level);
        ci.extent = vk::Extent3D{proxy.width, proxy.height, 1};
        ci.mipLevels = 1;
        entry->image.Create(ci);
        tracked.insert(original.image_uid);
    }
    recent[recent_next++ % recent.size()] = {key, entry.get()};
    if (fill && !entry->state.valid) Fill(*entry, original);
    return *entry;
}
SceneTargets::Entry* SceneTargets::Sibling(const Entry& e) {
    const auto it = entries.find(Key(e.uid, e.level, e.stage ^ 1u));
    return it == entries.end() ? nullptr : it->second.get();
}
void SceneTargets::Fill(Entry& e, VideoCore::Image& original) {
    // At most one proxy of a level is newer than the native image (Written): this stage's
    // starts from it directly when it can be blitted, else through the native image.
    if (Entry* other = Sibling(e); other && other->state.dirty) {
        // The scene color at the scene's start: the post stage's proxy holds the last frame's
        // finished picture, which the new frame (sky, then geometry) overdraws. This proxy's
        // own content of the last frame stands in for it (no copy down each frame).
        if (e.stage == 0 && e.source == scene_color && scene_color &&
            e.layout != vk::ImageLayout::eUndefined &&
            !SanctuaryToggle::Disabled(SanctuaryToggle::SceneColorKeepsProxy)) {
            if (debug) {
                std::printf("Scene keeps proxy: %#llx (no stage copy)\n",
                            (unsigned long long)original.info.guest_address);
            }
            e.state.CopiedToProxy();
            return;
        }
        if (!ShaderResampled(original)) {
            CopyProxy(*other, e, original);
            return;
        }
        Copy(*other, original, true);
    }
    Copy(e, original, false);
}
void SceneTargets::Written(Entry& e) {
    e.state.ProxyWrite();
    if (Entry* other = Sibling(e)) {
        other->state = {};
    }
}
void SceneTargets::CopyProxy(Entry& from, Entry& to, const VideoCore::Image& original) {
    scheduler.EndRendering();
    const Runtime::TransferMark mark{runtime, "scene proxy stage copy", original};
    if (debug) {
        std::printf("Scene stage copy: %s %#llx %ux%u -> %ux%u level %u",
                    vk::to_string(original.info.pixel_format).c_str(),
                    (unsigned long long)original.info.guest_address,
                    from.image.image_ci.extent.width, from.image.image_ci.extent.height,
                    to.image.image_ci.extent.width, to.image.image_ci.extent.height, to.level);
#ifdef _WIN32
        void* frames[10];
        const unsigned n = RtlCaptureStackBackTrace(1, 10, frames, nullptr);
        const auto base = reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr));
        std::printf(" from");
        for (unsigned i = 0; i < n; ++i) {
            std::printf(" %llx", (unsigned long long)(reinterpret_cast<uintptr_t>(frames[i]) - base));
        }
#endif
        std::printf("\n");
    }
    Transition(from, original.aspect_mask, vk::ImageLayout::eTransferSrcOptimal,
               vk::PipelineStageFlagBits2::eTransfer, vk::AccessFlagBits2::eTransferRead);
    Transition(to, original.aspect_mask, vk::ImageLayout::eTransferDstOptimal,
               vk::PipelineStageFlagBits2::eTransfer, vk::AccessFlagBits2::eTransferWrite);
    const vk::Offset3D src{s32(from.image.image_ci.extent.width),
                           s32(from.image.image_ci.extent.height), 1};
    const vk::Offset3D dst{s32(to.image.image_ci.extent.width),
                           s32(to.image.image_ci.extent.height), 1};
    const vk::Image src_image = from.image, dst_image = to.image;
    for (auto aspect : {vk::ImageAspectFlagBits::eColor, vk::ImageAspectFlagBits::eDepth,
                        vk::ImageAspectFlagBits::eStencil}) {
        if (!(original.aspect_mask & aspect)) continue;
        const vk::ImageBlit region{
            .srcSubresource = {aspect, 0, 0, 1},
            .srcOffsets = std::array{vk::Offset3D{}, src},
            .dstSubresource = {aspect, 0, 0, 1},
            .dstOffsets = std::array{vk::Offset3D{}, dst},
        };
        const vk::Filter filter =
            aspect == vk::ImageAspectFlagBits::eColor &&
                    (Features(original.backing->image.image_ci.format) &
                     vk::FormatFeatureFlagBits::eSampledImageFilterLinear)
                ? vk::Filter::eLinear
                : vk::Filter::eNearest;
        // Linear for filterable color formats (keeps menu/no-camera frames smooth when upscaled);
        // nearest for integer G-buffer formats and depth/stencil.
        scheduler.Record([src_image, dst_image, region, filter](vk::CommandBuffer cmd) {
            cmd.blitImage(src_image, vk::ImageLayout::eTransferSrcOptimal, dst_image,
                          vk::ImageLayout::eTransferDstOptimal, region, filter);
        });
    }
    to.state.CopiedToProxy();
}
void SceneTargets::PromoteToPost(VideoCore::ImageId id) {
    if (copying || !PostGeometry().Redirected() || PostGeometry().raster == stages[0].raster) {
        return;
    }
    auto* original = lookup(id, 0);
    if (!original || !original->scene_proxy || original->info.props.is_depth ||
        !Eligible(*original)) {
        return;
    }
    const auto it = entries.find(Key(original->image_uid, 0, 0));
    if (it == entries.end() || !it->second->state.valid || !it->second->state.dirty) {
        return;
    }
    Entry& post = GetAt(id, 0, PostIndex(), true);
    Written(post);
}
SceneTargets::Target SceneTargets::MakeTarget(Entry& e, const VideoCore::Image& original,
                                              const VideoCore::ImageViewInfo& info) {
    const auto& extent = e.image.image_ci.extent;
    return {e.image, View(e, original, info), e.layout, e.image.image_ci.usage,
            vk::Extent2D{extent.width, extent.height}};
}
SceneTargets::Target SceneTargets::PostWrite(VideoCore::ImageId id,
                                             const VideoCore::ImageViewInfo& info, bool fill) {
    auto& original = *lookup(id, 0);
    auto& e = GetAt(id, 0, PostIndex(), fill);
    Transition(e, original.aspect_mask, vk::ImageLayout::eGeneral,
               vk::PipelineStageFlagBits2::eComputeShader,
               vk::AccessFlagBits2::eShaderRead | vk::AccessFlagBits2::eShaderWrite);
    Written(e);
    return MakeTarget(e, original, info);
}
bool SceneTargets::CopyDepthToColor(VideoCore::ImageId depth_id, VideoCore::ImageId color_id) {
    if (copying || SanctuaryToggle::Disabled(SanctuaryToggle::SceneDepthCopyProxy)) {
        return false;
    }
    auto& depth = *lookup(depth_id, 0);
    auto& color = *lookup(color_id, 0);
    if (!depth.scene_proxy || !depth.info.props.is_depth || color.info.props.is_depth ||
        color.info.pixel_format != vk::Format::eR32Sfloat ||
        depth.info.size.width != color.info.size.width ||
        depth.info.size.height != color.info.size.height || depth.info.resources.layers != 1 ||
        color.info.resources.layers != 1 || depth.info.num_samples != 1 ||
        color.info.num_samples != 1 || !Eligible(color)) {
        return false;
    }
    const auto it = entries.find(Key(depth.image_uid, 0, Index()));
    if (it == entries.end() || !it->second->state.valid) {
        return false;
    }
    Entry& from = *it->second;
    Entry& to = GetAt(color_id, 0, Index(), false);
    const vk::Extent3D extent = from.image.image_ci.extent;
    if (to.image.image_ci.extent != extent) {
        return false;
    }
    if (!(from.image.image_ci.usage & vk::ImageUsageFlagBits::eSampled) ||
        !(to.image.image_ci.usage & vk::ImageUsageFlagBits::eStorage)) {
        return false;
    }
    const auto device = instance.GetDevice();
    if (!depth_copy_pipeline) {
        const std::array<vk::DescriptorSetLayoutBinding, 2> bindings{{
            {.binding = 0, .descriptorType = vk::DescriptorType::eSampledImage,
             .descriptorCount = 1, .stageFlags = vk::ShaderStageFlagBits::eCompute},
            {.binding = 1, .descriptorType = vk::DescriptorType::eStorageImage,
             .descriptorCount = 1, .stageFlags = vk::ShaderStageFlagBits::eCompute},
        }};
        depth_copy_set_layout = Check(device.createDescriptorSetLayoutUnique({
            .flags = vk::DescriptorSetLayoutCreateFlagBits::ePushDescriptorKHR,
            .bindingCount = u32(bindings.size()), .pBindings = bindings.data(),
        }));
        const auto set_layout = *depth_copy_set_layout;
        depth_copy_layout = Check(device.createPipelineLayoutUnique({
            .setLayoutCount = 1, .pSetLayouts = &set_layout,
        }));
        const auto module = CompileSPV(DEPTH_COPY_COMP, device);
        depth_copy_pipeline = Check(device.createComputePipelineUnique(
            {}, vk::ComputePipelineCreateInfo{
                    .stage = {.stage = vk::ShaderStageFlagBits::eCompute,
                              .module = module, .pName = "main"},
                    .layout = *depth_copy_layout,
                }));
        device.destroyShaderModule(module);
    }
    scheduler.EndRendering();
    const Runtime::TransferMark mark{runtime, "scene proxy depth copy", color};
    if (debug) {
        std::printf("Scene depth copy: %#llx -> %#llx %ux%u (proxies)\n",
                    (unsigned long long)depth.info.guest_address,
                    (unsigned long long)color.info.guest_address, extent.width, extent.height);
    }
    // One compute pass (depth_copy.comp): a depth aspect cannot be vkCmdCopyImage'd to a color
    // image, and copying through a buffer cost about 0.65 ms each at 1706x960.
    const auto make_view = [&](vk::Image image, vk::Format format, vk::ImageAspectFlags aspect,
                               vk::ImageUsageFlags usage) {
        const vk::ImageViewUsageCreateInfo usage_ci{.usage = usage};
        return Check(device.createImageView({
            .pNext = &usage_ci, .image = image, .viewType = vk::ImageViewType::e2D,
            .format = format, .subresourceRange = {aspect, 0, 1, 0, 1},
        }));
    };
    const auto src_view = make_view(from.image, from.image.image_ci.format,
                                    vk::ImageAspectFlagBits::eDepth,
                                    vk::ImageUsageFlagBits::eSampled);
    const auto dst_view = make_view(to.image, vk::Format::eR32Sfloat,
                                    vk::ImageAspectFlagBits::eColor,
                                    vk::ImageUsageFlagBits::eStorage);
    scheduler.DeferOperation([device, src_view, dst_view] {
        device.destroyImageView(src_view);
        device.destroyImageView(dst_view);
    });
    Transition(from, depth.aspect_mask, vk::ImageLayout::eShaderReadOnlyOptimal,
               vk::PipelineStageFlagBits2::eComputeShader,
               vk::AccessFlagBits2::eShaderSampledRead);
    Transition(to, vk::ImageAspectFlagBits::eColor, vk::ImageLayout::eGeneral,
               vk::PipelineStageFlagBits2::eComputeShader, vk::AccessFlagBits2::eShaderStorageWrite);
    scheduler.Record([pipeline = *depth_copy_pipeline, layout = *depth_copy_layout, src_view,
                      dst_view, extent](vk::CommandBuffer cmd) {
        const vk::DescriptorImageInfo in{{}, src_view, vk::ImageLayout::eShaderReadOnlyOptimal};
        const vk::DescriptorImageInfo out{{}, dst_view, vk::ImageLayout::eGeneral};
        const std::array writes{
            vk::WriteDescriptorSet{.dstBinding = 0, .descriptorCount = 1,
                                   .descriptorType = vk::DescriptorType::eSampledImage,
                                   .pImageInfo = &in},
            vk::WriteDescriptorSet{.dstBinding = 1, .descriptorCount = 1,
                                   .descriptorType = vk::DescriptorType::eStorageImage,
                                   .pImageInfo = &out},
        };
        cmd.bindPipeline(vk::PipelineBindPoint::eCompute, pipeline);
        cmd.pushDescriptorSetKHR(vk::PipelineBindPoint::eCompute, layout, 0, writes);
        cmd.dispatch((extent.width + 7) / 8, (extent.height + 7) / 8, 1);
    });
    Written(to);
    return true;
}

std::optional<SceneTargets::Target> SceneTargets::DisplayProxy(
    const VideoCore::Image& image, const VideoCore::ImageViewInfo& info) {
    if (copying || !image.scene_proxy || image.info.props.is_depth) return std::nullopt;
    // The newest content: a proxy newer than the native image, else the current stage's.
    Entry* shown = nullptr;
    for (u32 stage = 0; stage < u32(stages.size()); ++stage) {
        const auto it = entries.find(Key(image.image_uid, 0, stage));
        if (it == entries.end() || !it->second->state.valid) continue;
        if (it->second->state.dirty || (!shown && stage == Index())) shown = it->second.get();
    }
    if (!shown || shown->image.image_ci.extent.width <= image.info.size.width) {
        return std::nullopt;
    }
    constexpr auto layout = vk::ImageLayout::eShaderReadOnlyOptimal;
    if (shown->layout != layout) {
        Transition(*shown, image.aspect_mask, layout, vk::PipelineStageFlagBits2::eFragmentShader,
                   vk::AccessFlagBits2::eShaderSampledRead);
    }
    return MakeTarget(*shown, image, info);
}
vk::ImageView SceneTargets::View(Entry& e, const VideoCore::Image& original,
                                 const VideoCore::ImageViewInfo& info) {
    for (const auto& [key,view] : e.views) if (key == info) return *view;
    const auto aspect = original.info.props.is_depth
        ? (info.is_storage ? original.aspect_mask : vk::ImageAspectFlags(vk::ImageAspectFlagBits::eDepth))
        : vk::ImageAspectFlags(vk::ImageAspectFlagBits::eColor);
    const auto format = original.info.props.is_depth ? original.backing->image.image_ci.format : info.format;
    auto view = Check(instance.GetDevice().createImageViewUnique({
        .image = e.image, .viewType = vk::ImageViewType::e2D, .format = format,
        .components = info.mapping, .subresourceRange = {aspect,0,1,0,1},
    }));
    const auto result = *view;
    e.views.emplace_back(info, std::move(view));
    return result;
}
SceneTargets::Target SceneTargets::Attachment(VideoCore::ImageId id,
                                               const VideoCore::ImageViewInfo& info, bool contents_may_change,
                                               bool feedback, bool fill) {
    auto& original = *lookup(id, 0);
    auto& e = GetAt(id, info.range.base.level, Index(), fill);
    const bool depth = original.info.props.is_depth;
    // DW8XL's heat haze samples the target it draws to, one draw at a time between the other
    // particles of a fire. The draws after it stay in the feedback layout and in its render pass:
    // going back to the attachment layout was a second barrier and pass per haze draw.
    const bool keep_feedback = !depth && instance.IsAttachmentFeedbackLoopLayoutSupported() &&
                               e.layout == FeedbackLayout();
    const auto layout = depth ? vk::ImageLayout::eDepthStencilAttachmentOptimal
                        : feedback || keep_feedback ? FeedbackLayout()
                                                    : vk::ImageLayout::eColorAttachmentOptimal;
    // Consecutive draws can stay in the same render pass.
    if (e.layout != layout) {
        Transition(e, original.aspect_mask, layout,
            depth ? vk::PipelineStageFlagBits2::eEarlyFragmentTests | vk::PipelineStageFlagBits2::eLateFragmentTests
                  : vk::PipelineStageFlags2(vk::PipelineStageFlagBits2::eColorAttachmentOutput),
            depth ? vk::AccessFlagBits2::eDepthStencilAttachmentRead | vk::AccessFlagBits2::eDepthStencilAttachmentWrite
                  : vk::AccessFlagBits2::eColorAttachmentRead | vk::AccessFlagBits2::eColorAttachmentWrite);
    }
    if (contents_may_change) Written(e);
    auto attachment_info = info;
    attachment_info.is_storage = true; // include stencil in attachment views
    return MakeTarget(e, original, attachment_info);
}
bool SceneTargets::ProxyCurrent(const VideoCore::Image& image, u32 level, u32 levels) const {
    if (copying || !image.scene_proxy || image.info.props.is_depth || levels != 1) {
        return false;
    }
    const auto it = entries.find(Key(image.image_uid, level, Index()));
    return it != entries.end() && it->second->state.valid;
}
vk::ImageLayout SceneTargets::PrepareSample(const VideoCore::Image& image, u32 level) {
    auto& e = *entries.find(Key(image.image_uid, level, Index()))->second;
    constexpr auto layout = vk::ImageLayout::eShaderReadOnlyOptimal;
    if (e.layout != layout) {
        Transition(e, image.aspect_mask, layout,
                   vk::PipelineStageFlagBits2::eVertexShader |
                       vk::PipelineStageFlagBits2::eFragmentShader |
                       vk::PipelineStageFlagBits2::eComputeShader,
                   vk::AccessFlagBits2::eShaderSampledRead);
    }
    return layout;
}
std::optional<SceneTargets::Target> SceneTargets::SampleProxy(
    const VideoCore::Image& image, const VideoCore::ImageViewInfo& info) {
    const u32 level = info.range.base.level;
    if (!ProxyCurrent(image, level, info.range.extent.levels)) {
        return std::nullopt;
    }
    auto& e = *entries.find(Key(image.image_uid, level, Index()))->second;
    const auto layout = PrepareSample(image, level);
    auto target = MakeTarget(e, image, info);
    target.layout = layout;
    return target;
}
vk::ImageLayout SceneTargets::FeedbackLayout() const {
    // Proxies copy the native image's create info: the feedback usage when it is supported.
    return instance.IsAttachmentFeedbackLoopLayoutSupported()
               ? vk::ImageLayout::eAttachmentFeedbackLoopOptimalEXT
               : vk::ImageLayout::eGeneral;
}
vk::ImageView SceneTargets::CopyView(Entry& e, const VideoCore::ImageViewInfo& info) {
    for (const auto& [key, view] : e.copy_views) {
        if (key == info) return *view;
    }
    auto view = Check(instance.GetDevice().createImageViewUnique({
        .image = e.copy, .viewType = vk::ImageViewType::e2D, .format = info.format,
        .components = info.mapping,
        .subresourceRange = {vk::ImageAspectFlagBits::eColor, 0, 1, 0, 1},
    }));
    const auto result = *view;
    e.copy_views.emplace_back(info, std::move(view));
    return result;
}
std::optional<SceneTargets::Target> SceneTargets::FeedbackProxy(
    const VideoCore::Image& image, const VideoCore::ImageViewInfo& info, u64 copy_epoch,
    vk::PipelineStageFlags2 reader) {
    const u32 level = info.range.base.level;
    if (!ProxyCurrent(image, level, info.range.extent.levels)) {
        return std::nullopt;
    }
    auto& e = *entries.find(Key(image.image_uid, level, Index()))->second;
    constexpr auto access = vk::AccessFlagBits2::eShaderSampledRead |
                            vk::AccessFlagBits2::eColorAttachmentRead |
                            vk::AccessFlagBits2::eColorAttachmentWrite;
    if (e.layout == vk::ImageLayout::eColorAttachmentOptimal ||
        e.layout == vk::ImageLayout::eAttachmentFeedbackLoopOptimalEXT) {
        // Only draws wrote the proxy in these layouts. Waiting for them from the reading stage on
        // lets the vertex work of the next draws run meanwhile.
        constexpr auto raster = vk::PipelineStageFlagBits2::eEarlyFragmentTests |
                                vk::PipelineStageFlagBits2::eFragmentShader |
                                vk::PipelineStageFlagBits2::eLateFragmentTests |
                                vk::PipelineStageFlagBits2::eColorAttachmentOutput;
        TransitionImage(e.image, e.layout, image.aspect_mask, FeedbackLayout(), raster | reader,
                        access, raster, vk::AccessFlagBits2::eColorAttachmentWrite);
    } else {
        Transition(e, image.aspect_mask, FeedbackLayout(),
                   reader | vk::PipelineStageFlagBits2::eFragmentShader |
                       vk::PipelineStageFlagBits2::eColorAttachmentOutput,
                   access);
    }
    if (copy_epoch == ~u64(0)) {
        return MakeTarget(e, image, info);
    }
    // sanctuary (GitHub #37): AMD without the feedback loop layout sampled the proxy in
    // eGeneral while drawing it (coloured blocks at 2K/4K). The draw still goes into the proxy
    // (FeedbackLayout, the layout BeginRenderingFull's Attachment expects); the sampler reads a
    // copy taken once per pass instead (same semantics as TextureCache::FeedbackCopy).
    const auto& extent = e.image.image_ci.extent;
    const auto& format = e.image.image_ci.format;
    if (!e.copy || e.copy.image_ci.extent != extent || e.copy.image_ci.format != format) {
        if (e.copy) {
            // The proxy (or its format) changed: release the old copy once the GPU is done.
            auto old_image = std::move(e.copy);
            auto old_views = std::move(e.copy_views);
            scheduler.DeferOperation(
                [old_image = std::move(old_image), old_views = std::move(old_views)]() mutable {
                    old_views.clear();
                    old_image.Destroy();
                });
        }
        e.copy = VideoCore::UniqueImage(instance.GetDevice(), instance.GetAllocator());
        // The proxy's create info (its flags: views may reinterpret the format, as on the proxy).
        auto ci = e.image.image_ci;
        ci.pNext = nullptr;
        ci.usage = vk::ImageUsageFlagBits::eSampled | vk::ImageUsageFlagBits::eTransferSrc |
                   vk::ImageUsageFlagBits::eTransferDst;
        ci.initialLayout = vk::ImageLayout::eUndefined;
        e.copy.Create(ci);
        e.copy_layout = vk::ImageLayout::eUndefined;
        e.copy_epoch = ~u64(0);
        e.copy_views.clear();
    }
    if (e.copy_epoch != copy_epoch) {
        // BindTextures runs before BeginRenderingFull: the copy is recorded before this pass's
        // rendering starts (as Runtime::CopyImage in the native FeedbackCopy path).
        constexpr auto transfer = vk::PipelineStageFlagBits2::eTransfer;
        Transition(e, image.aspect_mask, vk::ImageLayout::eTransferSrcOptimal, transfer,
                   vk::AccessFlagBits2::eTransferRead);
        TransitionImage(e.copy, e.copy_layout, vk::ImageAspectFlagBits::eColor,
                        vk::ImageLayout::eTransferDstOptimal, transfer,
                        vk::AccessFlagBits2::eTransferWrite);
        const vk::ImageCopy region{
            .srcSubresource = {vk::ImageAspectFlagBits::eColor, 0, 0, 1},
            .dstSubresource = {vk::ImageAspectFlagBits::eColor, 0, 0, 1},
            .extent = extent,
        };
        const vk::Image src = e.image;
        const vk::Image dst = e.copy;
        scheduler.Record([src, dst, region](vk::CommandBuffer cmd) {
            cmd.copyImage(src, vk::ImageLayout::eTransferSrcOptimal, dst,
                          vk::ImageLayout::eTransferDstOptimal, region);
        });
        // Proxy back to the feedback layout BeginRenderingFull draws it in; copy readable.
        Transition(e, image.aspect_mask, FeedbackLayout(),
                   vk::PipelineStageFlagBits2::eColorAttachmentOutput,
                   vk::AccessFlagBits2::eColorAttachmentRead |
                       vk::AccessFlagBits2::eColorAttachmentWrite);
        TransitionImage(e.copy, e.copy_layout, vk::ImageAspectFlagBits::eColor,
                        vk::ImageLayout::eShaderReadOnlyOptimal,
                        vk::PipelineStageFlagBits2::eVertexShader |
                            vk::PipelineStageFlagBits2::eFragmentShader |
                            vk::PipelineStageFlagBits2::eComputeShader,
                        vk::AccessFlagBits2::eShaderSampledRead);
        e.copy_epoch = copy_epoch;
    }
    const auto copy_view = CopyView(e, info);
    return Target{e.copy, copy_view, e.copy_layout, e.image.image_ci.usage,
                  vk::Extent2D{extent.width, extent.height}};
}
void SceneTargets::KeepFeedback(const VideoCore::Image& image, u32 level) {
    const auto it = entries.find(Key(image.image_uid, level, Index()));
    if (it == entries.end() || it->second->layout == FeedbackLayout()) return;
    Transition(*it->second, image.aspect_mask, FeedbackLayout(),
               vk::PipelineStageFlagBits2::eVertexShader | vk::PipelineStageFlagBits2::eFragmentShader,
               vk::AccessFlagBits2::eShaderSampledRead);
}
SceneTargets::Target SceneTargets::Read(VideoCore::ImageId id,
                                       const VideoCore::ImageViewInfo& info,
                                       vk::PipelineStageFlags2 stages, vk::AccessFlags2 access) {
    auto& original = *lookup(id, 0);
    auto& e = Get(id);
    Transition(e, original.aspect_mask, vk::ImageLayout::eGeneral, stages, access);
    return MakeTarget(e, original, info);
}
} // namespace Vulkan
