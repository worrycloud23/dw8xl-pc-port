// SPDX-License-Identifier: GPL-2.0-or-later

#include "common/assert.h"
#include "sanctuary_overlay.h"
#include "video_core/host_shaders/present_comp.h"
#include "video_core/renderer_vulkan/host_passes/present_pass.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_platform.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "video_core/renderer_vulkan/vk_shader_util.h"

namespace Vulkan::HostPasses {

namespace {
constexpr vk::ImageSubresourceRange ColorRange{vk::ImageAspectFlagBits::eColor, 0, 1, 0, 1};

struct Params {
    s32 offset[2];
    s32 size[2];
    s32 extent[2];
    s32 overlay;
};
} // namespace

void PresentPass::Create(const Instance& instance, vk::Format format_) {
    device = instance.GetDevice();
    allocator = instance.GetAllocator();
    format = format_;
    families = {instance.GetGraphicsQueueFamilyIndex(), instance.GetComputePresentFamilyIndex()};

    sampler = Check<"create present sampler">(device.createSamplerUnique({
        .magFilter = vk::Filter::eLinear,
        .minFilter = vk::Filter::eLinear,
        .addressModeU = vk::SamplerAddressMode::eClampToEdge,
        .addressModeV = vk::SamplerAddressMode::eClampToEdge,
        .addressModeW = vk::SamplerAddressMode::eClampToEdge,
    }));
    std::array<vk::DescriptorSetLayoutBinding, 3> bindings{};
    for (u32 i = 0; i < bindings.size(); ++i) {
        bindings[i] = vk::DescriptorSetLayoutBinding{
            .binding = i,
            .descriptorType = i < 2 ? vk::DescriptorType::eCombinedImageSampler
                                    : vk::DescriptorType::eStorageImage,
            .descriptorCount = 1,
            .stageFlags = vk::ShaderStageFlagBits::eCompute,
        };
    }
    set_layout = Check<"create present set layout">(device.createDescriptorSetLayoutUnique({
        .flags = vk::DescriptorSetLayoutCreateFlagBits::ePushDescriptorKHR,
        .bindingCount = u32(bindings.size()),
        .pBindings = bindings.data(),
    }));
    const vk::PushConstantRange push{vk::ShaderStageFlagBits::eCompute, 0, sizeof(Params)};
    pipeline_layout = Check<"create present pipeline layout">(device.createPipelineLayoutUnique({
        .setLayoutCount = 1,
        .pSetLayouts = &set_layout.get(),
        .pushConstantRangeCount = 1,
        .pPushConstantRanges = &push,
    }));
    const auto module = CompileSPV(PRESENT_COMP, device);
    ASSERT(module);
    const vk::ComputePipelineCreateInfo info{
        .stage{
            .stage = vk::ShaderStageFlagBits::eCompute,
            .module = module,
            .pName = "main",
        },
        .layout = pipeline_layout.get(),
    };
    pipeline = Check<"create present pipeline">(device.createComputePipelineUnique({}, info));
    device.destroyShaderModule(module);
}

void PresentPass::Resize(vk::Extent2D extent) {
    layer_extent = extent;
    for (auto& layer : layers) {
        layer.view.reset();
        layer.image = VideoCore::UniqueImage(device, allocator);
        layer.image.Create(vk::ImageCreateInfo{
            .imageType = vk::ImageType::e2D,
            .format = format,
            .extent = {extent.width, extent.height, 1},
            .mipLevels = 1,
            .arrayLayers = 1,
            .samples = vk::SampleCountFlagBits::e1,
            .usage = vk::ImageUsageFlagBits::eColorAttachment | vk::ImageUsageFlagBits::eSampled,
            .sharingMode = vk::SharingMode::eConcurrent,
            .queueFamilyIndexCount = u32(families.size()),
            .pQueueFamilyIndices = families.data(),
        });
        layer.view = Check<"create overlay layer view">(device.createImageViewUnique({
            .image = layer.image,
            .viewType = vk::ImageViewType::e2D,
            .format = format,
            .subresourceRange = ColorRange,
        }));
        layer.number = 0;
    }
}

const PresentPass::Layer* PresentPass::UpdateOverlay(Scheduler& graphics, Scheduler& compute,
                                                     vk::Extent2D extent) {
    // Also while nothing is shown: the FPS readout counts every frame.
    SanctuaryOverlay::CountShownFrame();
    // A window being minimized has a 0x0 surface for a moment: no image can be that size.
    if (!extent.width || !extent.height || !SanctuaryOverlay::Visible()) {
        for (auto& layer : layers) {
            layer.number = 0;
        }
        return nullptr;
    }
    if (extent != layer_extent) {
        graphics.Finish();
        compute.Finish();
        Resize(extent);
    }
    Layer* newest = nullptr;
    u32 drawing = 0;
    for (auto& layer : layers) {
        if (!graphics.IsFree(layer.drawn_tick)) {
            ++drawing;
        } else if (layer.number && (!newest || layer.number > newest->number)) {
            newest = &layer;
        }
    }
    shown = newest;
    // ImGui keeps vertex buffers for two draws in flight at least.
    if (drawing >= 2) {
        return newest;
    }
    for (auto& layer : layers) {
        if (&layer == newest || !graphics.IsFree(layer.drawn_tick) ||
            !compute.IsFree(layer.read_tick)) {
            continue;
        }
        const auto cmdbuf = graphics.CommandBuffer();
        const auto barrier = [&](vk::PipelineStageFlags2 src, vk::AccessFlags2 src_access,
                                 vk::PipelineStageFlags2 dst, vk::AccessFlags2 dst_access,
                                 vk::ImageLayout from, vk::ImageLayout to) {
            const vk::ImageMemoryBarrier2 info{
                .srcStageMask = src,
                .srcAccessMask = src_access,
                .dstStageMask = dst,
                .dstAccessMask = dst_access,
                .oldLayout = from,
                .newLayout = to,
                .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .image = layer.image,
                .subresourceRange = ColorRange,
            };
            cmdbuf.pipelineBarrier2({.imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &info});
        };
        const auto output = vk::PipelineStageFlagBits2::eColorAttachmentOutput;
        const auto write = vk::AccessFlagBits2::eColorAttachmentWrite;
        const auto read_write = write | vk::AccessFlagBits2::eColorAttachmentRead;
        barrier(output, {}, output, read_write, vk::ImageLayout::eUndefined,
                vk::ImageLayout::eColorAttachmentOptimal);
        // Cleared to transparent: ImGui's blending then leaves premultiplied colours.
        const vk::RenderingAttachmentInfo clear{
            .imageView = layer.view.get(),
            .imageLayout = vk::ImageLayout::eColorAttachmentOptimal,
            .loadOp = vk::AttachmentLoadOp::eClear,
            .storeOp = vk::AttachmentStoreOp::eStore,
        };
        cmdbuf.beginRendering(vk::RenderingInfo{
            .renderArea = {{0, 0}, extent},
            .layerCount = 1,
            .colorAttachmentCount = 1,
            .pColorAttachments = &clear,
        });
        cmdbuf.endRendering();
        barrier(output, write, output, read_write, vk::ImageLayout::eColorAttachmentOptimal,
                vk::ImageLayout::eColorAttachmentOptimal);
        SanctuaryOverlay::Render(cmdbuf, layer.view.get(), extent, false);
        barrier(output, write, vk::PipelineStageFlagBits2::eAllCommands, {},
                vk::ImageLayout::eColorAttachmentOptimal, vk::ImageLayout::eGeneral);
        layer.drawn_tick = graphics.CurrentTick();
        layer.number = next_number++;
        SubmitInfo submit{};
        graphics.Flush(submit);
        break;
    }
    return newest;
}

void PresentPass::Render(vk::CommandBuffer cmdbuf, vk::ImageView frame, vk::Rect2D fit,
                         const Layer* overlay, vk::ImageView window, vk::Extent2D extent) {
    if (!extent.width || !extent.height) {
        return;
    }
    const std::array images{
        vk::DescriptorImageInfo{sampler.get(), frame, vk::ImageLayout::eGeneral},
        // Never read without an overlay, but it has to be a valid image.
        vk::DescriptorImageInfo{sampler.get(), overlay ? overlay->view.get() : frame,
                                vk::ImageLayout::eGeneral},
        vk::DescriptorImageInfo{{}, window, vk::ImageLayout::eGeneral},
    };
    std::array<vk::WriteDescriptorSet, 3> writes{};
    for (u32 i = 0; i < writes.size(); ++i) {
        writes[i] = vk::WriteDescriptorSet{
            .dstBinding = i,
            .descriptorCount = 1,
            .descriptorType = i < 2 ? vk::DescriptorType::eCombinedImageSampler
                                    : vk::DescriptorType::eStorageImage,
            .pImageInfo = &images[i],
        };
    }
    const Params params{
        .offset = {fit.offset.x, fit.offset.y},
        .size = {s32(fit.extent.width), s32(fit.extent.height)},
        .extent = {s32(extent.width), s32(extent.height)},
        .overlay = overlay ? 1 : 0,
    };
    cmdbuf.bindPipeline(vk::PipelineBindPoint::eCompute, pipeline.get());
    cmdbuf.pushDescriptorSetKHR(vk::PipelineBindPoint::eCompute, pipeline_layout.get(), 0, writes);
    cmdbuf.pushConstants(pipeline_layout.get(), vk::ShaderStageFlagBits::eCompute, 0,
                         sizeof(params), &params);
    cmdbuf.dispatch((extent.width + 7) / 8, (extent.height + 7) / 8, 1);
}

} // namespace Vulkan::HostPasses
