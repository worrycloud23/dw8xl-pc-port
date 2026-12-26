// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <chrono>
#include <mutex>
#include <vector>
#include "common/types.h"
#include "video_core/renderer_vulkan/vk_common.h"

namespace Frontend {
class WindowSDL;
}

namespace Vulkan {

class Instance;
class Scheduler;

class Swapchain {
public:
    explicit Swapchain(const Instance& instance, const Frontend::WindowSDL& window);
    ~Swapchain();

    /// Creates (or recreates) the swapchain with a given size.
    void Create(u32 width, u32 height);

    /// Recreates the swapchain with a given size and current surface.
    /// sanctuary: false while the window has no pixels (being minimized): the old swapchain stays
    /// and must not be used until a later call succeeds (NeedsRecreation).
    bool Recreate(u32 width, u32 height);

    bool NeedsRecreation() const {
        return needs_recreation;
    }

    /// Acquires the next image in the swapchain.
    bool AcquireNextImage();

    /// Presents the current image and move to the next one
    bool Present();

    vk::SurfaceKHR GetSurface() const {
        return surface;
    }

    vk::Image Image() const {
        return images[image_index];
    }

    vk::ImageView ImageView() const {
        return images_view[image_index];
    }

    vk::SurfaceFormatKHR GetSurfaceFormat() const {
        return surface_format;
    }

    vk::SwapchainKHR GetHandle() const {
        return swapchain;
    }

    u32 GetWidth() const {
        return width;
    }

    u32 GetHeight() const {
        return height;
    }

    u32 GetImageCount() const {
        return image_count;
    }

    u32 GetFrameIndex() const {
        return frame_index;
    }

    vk::Extent2D GetExtent() const {
        return extent;
    }

    [[nodiscard]] vk::Semaphore GetImageAcquiredSemaphore() const {
        return image_acquired[frame_index];
    }

    [[nodiscard]] vk::Semaphore GetPresentReadySemaphore() const {
        return present_ready[image_index];
    }

    /// sanctuary: frames are written and presented on Instance::GetComputePresentQueue().
    bool ComputePresent() const {
        return compute_present;
    }

    /// sanctuary: PresentTrace: how the last AcquireNextImage went.
    struct AcquireInfo {
        bool early = false;
        std::chrono::steady_clock::time_point called{}; ///< the acquire returned; then the fence
    };
    const AcquireInfo& LastAcquire() const {
        return last_acquire;
    }

    u32 GetImageIndex() const {
        return image_index;
    }

    bool HasHDR() const {
        return supports_hdr;
    }

    void SetHDR(bool hdr);

    /// sanctuary: VSync and display mode from the in-game menu (SanctuarySettings); recreates the
    /// swapchain when either changed what it was made with. Present thread only.
    void UpdateVsync();

    bool GetHDR() const {
        return needs_hdr;
    }

private:
    /// Selects the best available swapchain image format
    void FindPresentFormat();

    /// sanctuary: whether the compute queue can write this surface's images and present them.
    void FindComputePresent();

    /// Selects the best available present mode
    void FindPresentMode();

    /// Sets the surface properties according to device capabilities
    void SetSurfaceProperties();

    /// Destroys current swapchain resources
    void Destroy();

    /// Performs creation of image views and framebuffers from the swapchain images
    void SetupImages();

    /// Creates the image acquired and present ready semaphores
    void RefreshSemaphores();

    /// sanctuary: whether a swapchain made now should refuse exclusive fullscreen.
    bool WantsExclusiveOff() const;

    /// sanctuary: acquires an image with a zero timeout right after a present (see Present).
    void TryAcquireEarly();

    /// sanctuary: waits until an early acquire left pending has signaled its fence.
    void SettleEarlyAcquire();

private:
    const Instance& instance;
    const Frontend::WindowSDL& window;
    vk::SwapchainKHR swapchain{};
    vk::SurfaceKHR surface{};
    vk::SurfaceFormatKHR surface_format;
    vk::Format view_format;
    vk::PresentModeKHR present_mode;
    bool vsync = true; ///< the setting present_mode was chosen for
    vk::Extent2D extent;
    vk::SurfaceTransformFlagBitsKHR transform;
    vk::CompositeAlphaFlagBitsKHR composite_alpha;
    std::vector<vk::Image> images;
    std::vector<vk::ImageView> images_view;
    std::vector<vk::Semaphore> image_acquired;
    std::vector<vk::Semaphore> present_ready;
    /// sanctuary: signaled with image_acquired; the present thread waits for it on the CPU (GitHub #103).
    std::vector<vk::Fence> image_acquired_fences;
    u32 width = 0;
    u32 height = 0;
    u32 image_count = 0;
    u32 image_index = 0;
    u32 frame_index = 0;
    bool needs_recreation = true;
    bool no_pixels = false; ///< sanctuary: the last Recreate found a 0x0 surface
    bool compute_present = false;
    bool exclusive_off = false; ///< sanctuary: the swapchain was made refusing exclusive fullscreen
    /// sanctuary: an image was already acquired after the last present: image_index, the fence and the
    /// semaphore of frame_index belong to it, early_result is what the acquire returned.
    bool acquired_early = false;
    AcquireInfo last_acquire;
    vk::Result early_result = vk::Result::eSuccess;
    bool needs_hdr = false;    // The game requested HDR swapchain
    bool supports_hdr = false; // SC supports HDR output
};

} // namespace Vulkan
