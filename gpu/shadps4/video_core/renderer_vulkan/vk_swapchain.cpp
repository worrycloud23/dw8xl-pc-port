// SPDX-FileCopyrightText: Copyright 2024-2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <SDL3/SDL_video.h>
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include "common/assert.h"
#include "common/logging/log.h"
#include "core/emulator_settings.h"
#include "sanctuary_graphics.h"
#include "sanctuary_settings.h"
#include "imgui/renderer/imgui_core.h"
#include "sdl_window.h"
#include "video_core/renderer_vulkan/vk_checkpoints.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_platform.h"
#include "video_core/renderer_vulkan/vk_swapchain.h"

namespace Vulkan {

static constexpr vk::SurfaceFormatKHR SURFACE_FORMAT_HDR = {
    .format = vk::Format::eA2B10G10R10UnormPack32,
    .colorSpace = vk::ColorSpaceKHR::eHdr10St2084EXT,
};

/// sanctuary: SANCTUARY_ACQUIRE_FENCE=0 never waits for an acquired image on the CPU, =1 (default)
/// always does (see AcquireNextImage).
static bool UseAcquireFence() {
    static const bool use = [] {
        const char* env = std::getenv("SANCTUARY_ACQUIRE_FENCE");
        return !(env && env[0] == '0');
    }();
    return use;
}

/// sanctuary: SANCTUARY_ACQUIRE_EARLY=0 turns off the acquire right after a present (see Present).
static bool AcquireEarly() {
    static const bool early = [] {
        const char* env = std::getenv("SANCTUARY_ACQUIRE_EARLY");
        return !(env && env[0] == '0');
    }();
    return early;
}

Swapchain::Swapchain(const Instance& instance_, const Frontend::WindowSDL& window_)
    : instance{instance_}, window{window_}, surface{CreateSurface(instance.GetInstance(), window)} {
    FindPresentFormat();
    FindComputePresent();
    FindPresentMode();

    Create(window.GetWidth(), window.GetHeight());
    ImGui::Core::Initialize(instance, window, image_count, surface_format.format);
}

Swapchain::~Swapchain() {
    Destroy();
    instance.GetInstance().destroySurfaceKHR(surface);
}

void Swapchain::Create(u32 width_, u32 height_) {
    width = width_;
    height = height_;
    needs_recreation = false;

    Destroy();
    frame_index = 0; // the new swapchain can have fewer images

    SetSurfaceProperties();

    const std::array queue_family_indices = {
        instance.GetGraphicsQueueFamilyIndex(),
        compute_present ? instance.GetComputePresentFamilyIndex()
                        : instance.GetPresentQueueFamilyIndex(),
    };

    const bool exclusive = queue_family_indices[0] == queue_family_indices[1];
    const u32 queue_family_indices_count = exclusive ? 1u : 2u;
    const vk::SharingMode sharing_mode =
        exclusive ? vk::SharingMode::eExclusive : vk::SharingMode::eConcurrent;
    const auto format = needs_hdr ? SURFACE_FORMAT_HDR : surface_format;
    const bool was_exclusive_off = exclusive_off;
    exclusive_off = WantsExclusiveOff();
    if (exclusive_off != was_exclusive_off) {
        std::printf("Swapchain: exclusive fullscreen %s\n", exclusive_off ? "refused" : "left to the driver");
    }
    const vk::SwapchainCreateInfoKHR swapchain_info = {
        .pNext = exclusive_off ? FullScreenExclusiveOff() : nullptr,
        .surface = surface,
        .minImageCount = image_count,
        .imageFormat = format.format,
        .imageColorSpace = format.colorSpace,
        .imageExtent = extent,
        .imageArrayLayers = 1,
        .imageUsage = vk::ImageUsageFlagBits::eColorAttachment |
                      vk::ImageUsageFlagBits::eTransferSrc | vk::ImageUsageFlagBits::eTransferDst |
                      (compute_present ? vk::ImageUsageFlagBits::eStorage : vk::ImageUsageFlags{}),
        .imageSharingMode = sharing_mode,
        .queueFamilyIndexCount = queue_family_indices_count,
        .pQueueFamilyIndices = queue_family_indices.data(),
        .preTransform = transform,
        .compositeAlpha = composite_alpha,
        .presentMode = present_mode,
        .clipped = true,
        .oldSwapchain = nullptr,
    };

    auto [swapchain_result, chain] = instance.GetDevice().createSwapchainKHR(swapchain_info);
    ASSERT_MSG(swapchain_result == vk::Result::eSuccess, "Failed to create swapchain: {}",
               vk::to_string(swapchain_result));
    swapchain = chain;

    SetupImages();
    RefreshSemaphores();
}

bool Swapchain::Recreate(u32 width_, u32 height_) {
    // sanctuary: the surface is 0x0 before the window's own size says so. A swapchain of that
    // size is not valid, and a blit into its images could lose the device.
    const auto [caps_result, caps] =
        instance.GetPhysicalDevice().getSurfaceCapabilitiesKHR(surface);
    if (caps_result == vk::Result::eSuccess &&
        (caps.currentExtent.width == 0 || caps.currentExtent.height == 0)) {
        if (!needs_recreation || !no_pixels) {
            std::printf("Swapchain: the window has no pixels, nothing shown until it has\n");
        }
        no_pixels = true;
        needs_recreation = true;
        return false;
    }
    no_pixels = false;
    LOG_DEBUG(Render_Vulkan, "Recreate the swapchain: width={} height={} HDR={}", width_, height_,
              needs_hdr);
    Create(width_, height_);
    return true;
}

void Swapchain::SetHDR(bool hdr) {
    if (needs_hdr == hdr) {
        return;
    }

    auto result = instance.GetDevice().waitIdle();
    if (result != vk::Result::eSuccess) {
        LOG_WARNING(ImGui, "Failed to wait for Vulkan device idle on mode change: {}",
                    vk::to_string(result));
    }

    needs_hdr = hdr;
    Recreate(width, height);
    ImGui::Core::OnSurfaceFormatChange(needs_hdr ? SURFACE_FORMAT_HDR.format
                                                 : surface_format.format);
}

bool Swapchain::AcquireNextImage() {
    vk::Device device = instance.GetDevice();
    // sanctuary: the present thread waits on the CPU (a fence signaled with image_acquired) until the
    // acquired image is really free, before the blit that waits for image_acquired is submitted.
    // The blit is submitted on the graphics queue, so a blit stuck waiting for the display would
    // hold back the game's next GPU work too (GitHub #103; presents themselves have a queue of
    // their own, vk_instance.cpp), and some drivers (amdvlk, V-Sync off) failed outright when the
    // GPU waited on an image they had not given back yet. To keep that wait short, the image is
    // usually acquired already right after the previous present (TryAcquireEarly).
    const vk::Fence fence = UseAcquireFence() ? image_acquired_fences[frame_index] : vk::Fence{};
    vk::Result result;
    last_acquire.early = acquired_early;
    if (acquired_early) {
        acquired_early = false;
        result = early_result;
    } else {
        result = device.acquireNextImageKHR(swapchain, std::numeric_limits<u64>::max(),
                                            image_acquired[frame_index], fence, &image_index);
    }
    last_acquire.called = std::chrono::steady_clock::now();
    if (fence && (result == vk::Result::eSuccess || result == vk::Result::eSuboptimalKHR)) {
        const auto wait_result = device.waitForFences(fence, true, std::numeric_limits<u64>::max());
        Checkpoints::Check(wait_result, "wait for a window image");
        if (wait_result != vk::Result::eSuccess) {
            LOG_WARNING(Render_Vulkan, "Failed to wait for an acquired swapchain image: {}",
                        vk::to_string(wait_result));
        }
        (void)device.resetFences(fence);
    }

    switch (result) {
    case vk::Result::eSuccess:
        break;
    case vk::Result::eSuboptimalKHR:
    case vk::Result::eErrorSurfaceLostKHR:
    case vk::Result::eErrorOutOfDateKHR:
    case vk::Result::eErrorUnknown:
        needs_recreation = true;
        break;
    default:
        Checkpoints::Check(result, "window image");
        LOG_CRITICAL(Render_Vulkan, "Swapchain acquire returned unknown result {}",
                     vk::to_string(result));
        UNREACHABLE();
        break;
    }

    return !needs_recreation;
}

bool Swapchain::Present() {
    const vk::PresentInfoKHR present_info = {
        .waitSemaphoreCount = 1,
        .pWaitSemaphores = &present_ready[image_index],
        .swapchainCount = 1,
        .pSwapchains = &swapchain,
        .pImageIndices = &image_index,
    };

    const vk::Queue queue =
        compute_present ? instance.GetComputePresentQueue() : instance.GetPresentQueue();
    auto result = queue.presentKHR(present_info);
    if (result == vk::Result::eErrorOutOfDateKHR || result == vk::Result::eSuboptimalKHR) {
        needs_recreation = true;
    } else {
        Checkpoints::Check(result, "present");
        ASSERT_MSG(result == vk::Result::eSuccess, "Swapchain presentation failed: {}",
                   vk::to_string(result));
    }

    frame_index = (frame_index + 1) % image_count;
    TryAcquireEarly();

    return !needs_recreation;
}

void Swapchain::TryAcquireEarly() {
    // sanctuary: ask for the next image now, without waiting: the display usually has one free
    // right after a present (always without V-Sync), and by the time the next frame needs it the
    // fence has long signaled, so AcquireNextImage does not wait. If none is free yet, the next
    // frame acquires as before.
    if (needs_recreation || !AcquireEarly()) {
        return;
    }
    const vk::Fence fence = UseAcquireFence() ? image_acquired_fences[frame_index] : vk::Fence{};
    u32 index = 0;
    const vk::Result result = instance.GetDevice().acquireNextImageKHR(
        swapchain, 0, image_acquired[frame_index], fence, &index);
    switch (result) {
    case vk::Result::eSuccess:
    case vk::Result::eSuboptimalKHR:
        image_index = index;
        early_result = result;
        acquired_early = true;
        break;
    case vk::Result::eNotReady:
    case vk::Result::eTimeout:
        break;
    default:
        needs_recreation = true;
        break;
    }
}

void Swapchain::SettleEarlyAcquire() {
    if (!acquired_early) {
        return;
    }
    acquired_early = false;
    if (UseAcquireFence()) {
        const vk::Device device = instance.GetDevice();
        (void)device.waitForFences(image_acquired_fences[frame_index], true, 1'000'000'000);
        (void)device.resetFences(image_acquired_fences[frame_index]);
    }
}

bool Swapchain::WantsExclusiveOff() const {
    return instance.IsFullScreenExclusiveSupported() &&
           SanctuarySettings::Get().display_mode != SanctuaryGraphics::Fullscreen;
}

void Swapchain::FindPresentFormat() {
    const auto [formats_result, formats] =
        instance.GetPhysicalDevice().getSurfaceFormatsKHR(surface);
    ASSERT_MSG(formats_result == vk::Result::eSuccess, "Failed to query surface formats: {}",
               vk::to_string(formats_result));

    // Check if the device supports HDR formats. Here we care of Rec.2020 PQ only as it is expected
    // game output. Other variants as e.g. linear Rec.2020 will require additional color space
    // rotation
    supports_hdr =
        std::find_if(formats.begin(), formats.end(), [](const vk::SurfaceFormatKHR& format) {
            return format == SURFACE_FORMAT_HDR;
        }) != formats.end();
    // Also make sure that user allowed us to use HDR
    supports_hdr &= EmulatorSettings.IsHdrAllowed();

    // If there is a single undefined surface format, the device doesn't care, so we'll just use
    // RGBA sRGB.
    if (formats[0].format == vk::Format::eUndefined) {
        surface_format.format = vk::Format::eR8G8B8A8Unorm;
        surface_format.colorSpace = vk::ColorSpaceKHR::eSrgbNonlinear;
        return;
    }

    // Try to find a suitable format.
    for (const vk::SurfaceFormatKHR& sformat : formats) {
        vk::Format format = sformat.format;
        if (format != vk::Format::eR8G8B8A8Unorm && format != vk::Format::eB8G8R8A8Unorm) {
            continue;
        }

        surface_format.format = format;
        surface_format.colorSpace = sformat.colorSpace;
        return;
    }

    UNREACHABLE_MSG("Unable to find required swapchain format!");
}

void Swapchain::FindComputePresent() {
    if (!instance.GetComputePresentQueue()) {
        return;
    }
    const auto gpu = instance.GetPhysicalDevice();
    const auto [support_result, support] =
        gpu.getSurfaceSupportKHR(instance.GetComputePresentFamilyIndex(), surface);
    const auto [caps_result, caps] = gpu.getSurfaceCapabilitiesKHR(surface);
    const auto [formats_result, formats] = gpu.getSurfaceFormatsKHR(surface);
    const auto storage = [&](vk::Format format) {
        return bool(gpu.getFormatProperties(format).optimalTilingFeatures &
                    vk::FormatFeatureFlagBits::eStorageImage);
    };
    if (support_result == vk::Result::eSuccess && support &&
        caps_result == vk::Result::eSuccess &&
        (caps.supportedUsageFlags & vk::ImageUsageFlagBits::eStorage) &&
        instance.IsStorageImageWriteWithoutFormatEnabled() &&
        formats_result == vk::Result::eSuccess) {
        compute_present = storage(surface_format.format);
        // Not every GPU writes BGRA from a shader: the RGBA twin, if the surface has it.
        for (const auto& other : formats) {
            if (!compute_present && other.format == vk::Format::eR8G8B8A8Unorm &&
                other.colorSpace == surface_format.colorSpace && storage(other.format)) {
                surface_format = other;
                compute_present = true;
            }
        }
    }
    std::printf("Swapchain: frames shown %s\n",
                compute_present ? "from the compute queue"
                                : "by a blit (the compute queue cannot write this surface)");
}

void Swapchain::FindPresentMode() {
    const auto [modes_result, modes] =
        instance.GetPhysicalDevice().getSurfacePresentModesKHR(surface);
    if (modes_result != vk::Result::eSuccess) {
        LOG_ERROR(Render, "Failed to query available present modes, falling back to Fifo as "
                          "guaranteed supported option.");
        present_mode = vk::PresentModeKHR::eFifo;
        return;
    }

    // sanctuary: VSync on is Fifo (no tearing, waits for the display); off is Mailbox when the
    // driver has it, else Immediate (tearing allowed), else Fifo.
    vsync = SanctuarySettings::Get().vsync;
    const auto has = [&](vk::PresentModeKHR mode) { return std::ranges::find(modes, mode) != modes.cend(); };
    // With frame generation on a display that is fast enough for both pictures (120 Hz and up),
    // VSync on is Mailbox too: no tearing either, and the presenter times the pictures itself.
    // With Fifo a busy GPU left them queued for the display, and the game waited for them.
    // SANCTUARY_FG_MAILBOX=0: Fifo as before.
    static const bool fg_mailbox = [] {
        const char* v = std::getenv("SANCTUARY_FG_MAILBOX");
        return !v || *v != '0';
    }();
    const SDL_DisplayMode* mode = SDL_GetCurrentDisplayMode(SDL_GetDisplayForWindow(window.GetSDLWindow()));
    const bool paced = vsync && fg_mailbox && SanctuarySettings::Get().frame_generation &&
                       has(vk::PresentModeKHR::eMailbox) && mode && mode->refresh_rate >= 119.0f;
    present_mode = paced   ? vk::PresentModeKHR::eMailbox
                   : vsync ? vk::PresentModeKHR::eFifo
                   : has(vk::PresentModeKHR::eMailbox) ? vk::PresentModeKHR::eMailbox
                   : has(vk::PresentModeKHR::eImmediate) ? vk::PresentModeKHR::eImmediate
                                                         : vk::PresentModeKHR::eFifo;
    std::printf("Swapchain: VSync %s (%s)\n", vsync ? "on" : "off", vk::to_string(present_mode).c_str());
}

void Swapchain::UpdateVsync() {
    const bool vsync_changed = SanctuarySettings::Get().vsync != vsync;
    if (!vsync_changed && WantsExclusiveOff() == exclusive_off) {
        return;
    }
    if (const auto result = instance.GetDevice().waitIdle(); result != vk::Result::eSuccess) {
        LOG_WARNING(Render_Vulkan, "Failed to wait for the device before a VSync change: {}",
                    vk::to_string(result));
    }
    if (vsync_changed) {
        FindPresentMode();
    }
    Recreate(width, height);
}

void Swapchain::SetSurfaceProperties() {
    const auto [capabilities_result, capabilities] =
        instance.GetPhysicalDevice().getSurfaceCapabilitiesKHR(surface);
    ASSERT_MSG(capabilities_result == vk::Result::eSuccess,
               "Failed to query surface capabilities: {}", vk::to_string(capabilities_result));

    extent = capabilities.currentExtent;
    if (capabilities.currentExtent.width == std::numeric_limits<u32>::max()) {
        extent.width = std::max(capabilities.minImageExtent.width,
                                std::min(capabilities.maxImageExtent.width, width));
        extent.height = std::max(capabilities.minImageExtent.height,
                                 std::min(capabilities.maxImageExtent.height, height));
    }

    // Select number of images in swap chain, we prefer one buffer in the background to work on
    // sanctuary: two more for frame generation made a busy GPU worse, with Fifo and with Mailbox.
    image_count = capabilities.minImageCount + 1;
    if (capabilities.maxImageCount > 0) {
        image_count = std::min(image_count, capabilities.maxImageCount);
    }

    // Prefer identity transform if possible
    transform = vk::SurfaceTransformFlagBitsKHR::eIdentity;
    if (!(capabilities.supportedTransforms & transform)) {
        transform = capabilities.currentTransform;
    }

    // Opaque is not supported everywhere.
    composite_alpha = vk::CompositeAlphaFlagBitsKHR::eOpaque;
    if (!(capabilities.supportedCompositeAlpha & vk::CompositeAlphaFlagBitsKHR::eOpaque)) {
        composite_alpha = vk::CompositeAlphaFlagBitsKHR::eInherit;
    }
}

void Swapchain::Destroy() {
    vk::Device device = instance.GetDevice();
    const auto wait_result = device.waitIdle();
    if (wait_result != vk::Result::eSuccess) {
        LOG_WARNING(Render_Vulkan, "Failed to wait for device to become idle: {}",
                    vk::to_string(wait_result));
    }
    SettleEarlyAcquire();

    for (auto& image_view : images_view) {
        device.destroyImageView(image_view);
    }
    images_view.clear();

    if (swapchain) {
        device.destroySwapchainKHR(swapchain);
    }

    for (const auto& sem : image_acquired) {
        device.destroySemaphore(sem);
    }
    for (const auto& sem : present_ready) {
        device.destroySemaphore(sem);
    }

    for (const auto& fence : image_acquired_fences) {
        device.destroyFence(fence);
    }

    image_acquired.clear();
    present_ready.clear();
    image_acquired_fences.clear();
}

void Swapchain::RefreshSemaphores() {
    const vk::Device device = instance.GetDevice();
    image_acquired.resize(image_count);
    present_ready.resize(image_count);

    for (vk::Semaphore& semaphore : image_acquired) {
        auto [semaphore_result, sem] = device.createSemaphore({});
        ASSERT_MSG(semaphore_result == vk::Result::eSuccess,
                   "Failed to create image acquired semaphore: {}",
                   vk::to_string(semaphore_result));
        semaphore = sem;
    }
    for (vk::Semaphore& semaphore : present_ready) {
        auto [semaphore_result, sem] = device.createSemaphore({});
        ASSERT_MSG(semaphore_result == vk::Result::eSuccess,
                   "Failed to create present ready semaphore: {}", vk::to_string(semaphore_result));
        semaphore = sem;
    }

    image_acquired_fences.resize(image_count);
    for (vk::Fence& fence : image_acquired_fences) {
        auto [fence_result, created] = device.createFence({});
        ASSERT_MSG(fence_result == vk::Result::eSuccess, "Failed to create image acquired fence: {}",
                   vk::to_string(fence_result));
        fence = created;
    }

    for (u32 i = 0; i < image_count; ++i) {
        SetObjectName(device, image_acquired[i], "Swapchain Semaphore: image_acquired {}", i);
        SetObjectName(device, present_ready[i], "Swapchain Semaphore: present_ready {}", i);
    }
}

void Swapchain::SetupImages() {
    vk::Device device = instance.GetDevice();
    auto [images_result, imgs] = device.getSwapchainImagesKHR(swapchain);
    ASSERT_MSG(images_result == vk::Result::eSuccess, "Failed to create swapchain images: {}",
               vk::to_string(images_result));
    images = std::move(imgs);
    image_count = static_cast<u32>(images.size());
    std::printf("Swapchain: %u images, %ux%u\n", image_count, extent.width, extent.height);
    images_view.resize(image_count);
    for (u32 i = 0; i < image_count; ++i) {
        if (images_view[i]) {
            device.destroyImageView(images_view[i]);
        }
        auto [im_view_result, im_view] = device.createImageView(vk::ImageViewCreateInfo{
            .image = images[i],
            .viewType = vk::ImageViewType::e2D,
            .format = needs_hdr ? SURFACE_FORMAT_HDR.format : surface_format.format,
            .subresourceRange =
                {
                    .aspectMask = vk::ImageAspectFlagBits::eColor,
                    .levelCount = 1,
                    .layerCount = 1,
                },
        });
        ASSERT_MSG(im_view_result == vk::Result::eSuccess, "Failed to create image view: {}",
                   vk::to_string(im_view_result));
        images_view[i] = im_view;
    }

    for (u32 i = 0; i < image_count; ++i) {
        SetObjectName(device, images[i], "Swapchain Image {}", i);
        SetObjectName(device, images_view[i], "Swapchain ImageView {}", i);
    }
}

} // namespace Vulkan
