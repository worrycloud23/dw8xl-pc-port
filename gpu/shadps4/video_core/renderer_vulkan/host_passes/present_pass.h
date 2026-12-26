// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <array>
#include "common/types.h"
#include "video_core/renderer_vulkan/vk_common.h"
#include "video_core/texture_cache/image.h"

namespace Vulkan {
class Instance;
class Scheduler;
} // namespace Vulkan

namespace Vulkan::HostPasses {

/// sanctuary: shows a frame from the compute queue. On a graphics queue the blit to the window
/// waited for the game's work already on the GPU (4-14 ms in crowded battles), which bunched
/// generated and real frames together and then held up the game. Present thread only.
class PresentPass {
public:
    /// The menu / FPS counter, drawn on the graphics queue into an image of its own.
    struct Layer {
        VideoCore::UniqueImage image{};
        vk::UniqueImageView view;
        u64 drawn_tick = 0; ///< `graphics` tick of the draw
        u64 read_tick = 0;  ///< `compute` tick of the last pass that read it
        u64 number = 0;     ///< 0: not to be shown
    };

    void Create(const Instance& instance, vk::Format format);

    /// Draws the overlay for a later frame and returns the newest one the GPU has finished, or
    /// null. Call before recording into `compute`.
    const Layer* UpdateOverlay(Scheduler& graphics, Scheduler& compute, vk::Extent2D extent);

    /// The layer UpdateOverlay returned is read by the pass submitted with `compute` tick `tick`.
    void OverlayRead(u64 tick) {
        shown->read_tick = tick;
    }

    /// `frame` (layout General) into `window` (layout General).
    void Render(vk::CommandBuffer cmdbuf, vk::ImageView frame, vk::Rect2D fit,
                const Layer* overlay, vk::ImageView window, vk::Extent2D extent);

private:
    void Resize(vk::Extent2D extent);

    vk::Device device{};
    VmaAllocator allocator{};
    vk::Format format{};
    std::array<u32, 2> families{};
    vk::UniqueSampler sampler{};
    vk::UniqueDescriptorSetLayout set_layout{};
    vk::UniquePipelineLayout pipeline_layout{};
    vk::UniquePipeline pipeline{};

    // One shown, one read by the previous pass, two being drawn.
    std::array<Layer, 4> layers{};
    Layer* shown = nullptr;
    vk::Extent2D layer_extent{};
    u64 next_number = 1;
};

} // namespace Vulkan::HostPasses
