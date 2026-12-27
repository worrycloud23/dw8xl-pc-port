// SPDX-FileCopyrightText: Copyright 2024-2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include "common/debug.h"
#include "common/elf_info.h"
#include "common/io_file.h"
#include "common/path_util.h"
#include "common/singleton.h"
#include "core/debug_state.h"
#include "core/emulator_settings.h"
#include "sdl_window.h"
#include "video_core/buffer_cache/buffer.h"
#include "video_core/renderdoc.h"
#include "video_core/renderer_vulkan/vk_checkpoints.h"
#include "video_core/renderer_vulkan/vk_gpu_profiler.h"
#include "video_core/renderer_vulkan/vk_platform.h"
#include "sanctuary_overlay.h"
#include "sanctuary_settings.h"
#include "sanctuary_graphics.h"
#include "video_core/renderer_vulkan/vk_scene_resolution.h"
#include "video_core/renderer_vulkan/vk_temporal_upscaler.h"
#include "video_core/renderer_vulkan/vk_presenter.h"
#include "video_core/renderer_vulkan/vk_warmup_inbox.h"
#include "video_core/renderer_vulkan/vk_rasterizer.h"
#include "video_core/texture_cache/image.h"

#include <string>
#include <mutex>
#include <cstdlib>
#include <miniz.h>

#include <algorithm>
#include <thread>
#include <array>
#include <atomic>
#include <cctype>
#include <chrono>
#include <cmath>
#include <csetjmp>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <memory>
#include <span>
#include <sstream>
#include <system_error>
#include <vector>
#include <vk_mem_alloc.h>
#ifdef _WIN32
#include <windows.h>
#endif
#ifdef MemoryBarrier
#undef MemoryBarrier // sanctuary: winnt.h macro (through fmt), clashes with vk::MemoryBarrier
#endif

namespace Vulkan {

namespace {
// sanctuary: SANCTUARY_FRAME_STATS=1: frames actually shown (presented) per second and where the
// swap thread and the GPU thread waited for them, every 5 seconds (GitHub #103: V-Sync).
struct PresentStats {
    bool on = std::getenv("SANCTUARY_FRAME_STATS") != nullptr;
    std::atomic<u64> frame_wait_ns{0}, ahead_wait_ns{0};
    u64 shown = 0, acquire_ns = 0, acquire_max_ns = 0, present_ns = 0, present_max_ns = 0;
    u64 generated_acquire_ns = 0; ///< all generated frames of the window
    // Acquires that took over 1 ms, by whether the GPU had finished the previous blit at the start.
    std::array<u32, 2> slow_acquires{};
    std::array<u64, 2> slow_acquire_ns{};
    std::chrono::steady_clock::time_point start = std::chrono::steady_clock::now();

    static u64 Since(std::chrono::steady_clock::time_point t) {
        return u64(std::chrono::duration_cast<std::chrono::nanoseconds>(
                       std::chrono::steady_clock::now() - t).count());
    }
    void Shown(u64 acquire, u64 present) { // swap thread
        ++shown;
        acquire_ns += acquire;
        acquire_max_ns = std::max(acquire_max_ns, acquire);
        present_ns += present;
        present_max_ns = std::max(present_max_ns, present);
        const double s = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
        if (s < 5.0) {
            return;
        }
        std::printf("Present stats: %.1f FPS shown; acquire %.2f ms avg %.1f max, present %.2f ms avg "
                    "%.1f max; GPU thread waited %.0f ms for a free frame, %.0f ms for frames queued; "
                    "generated frames waited %.0f ms for the display; slow acquires: %u (%.0f ms) with the "
                    "last blit still on the GPU, %u (%.0f ms) with it done\n",
                    shown / s, acquire_ns / 1e6 / shown, acquire_max_ns / 1e6, present_ns / 1e6 / shown,
                    present_max_ns / 1e6, frame_wait_ns.exchange(0) / 1e6, ahead_wait_ns.exchange(0) / 1e6,
                    generated_acquire_ns / 1e6, slow_acquires[1], slow_acquire_ns[1] / 1e6,
                    slow_acquires[0], slow_acquire_ns[0] / 1e6);
        generated_acquire_ns = 0;
        slow_acquires = {};
        slow_acquire_ns = {};
        shown = acquire_ns = acquire_max_ns = present_ns = present_max_ns = 0;
        start = std::chrono::steady_clock::now();
    }
};
PresentStats g_present_stats;

/// sanctuary: SANCTUARY_FRAME_STATS=1 with frame generation: how evenly the frames are presented.
struct PairStats { // swap thread
    std::chrono::steady_clock::time_point last{}, start = std::chrono::steady_clock::now();
    bool last_generated = false;
    std::array<std::vector<double>, 2> gaps; ///< before a real frame, before a generated one

    void Shown(bool generated) {
        const auto now = std::chrono::steady_clock::now();
        if (last.time_since_epoch().count() && generated != last_generated) {
            gaps[generated].push_back(std::chrono::duration<double, std::milli>(now - last).count());
        }
        last = now;
        last_generated = generated;
        if (now - start < std::chrono::seconds(5)) {
            return;
        }
        start = now;
        if (gaps[0].size() > 10 && gaps[1].size() > 10) {
            std::printf("Frame generation pacing:");
            for (const bool g : {false, true}) {
                auto& v = gaps[g];
                std::sort(v.begin(), v.end());
                std::printf(" %s p5 %.1f median %.1f p95 %.1f ms, %u of %zu under 3 ms;",
                            g ? "real to generated" : "generated to real", v[v.size() / 20],
                            v[v.size() / 2], v[v.size() * 19 / 20],
                            u32(std::lower_bound(v.begin(), v.end(), 3.0) - v.begin()), v.size());
            }
            std::printf("\n");
        }
        gaps[0].clear();
        gaps[1].clear();
    }
};
PairStats g_pair_stats;

/// sanctuary: std::this_thread::sleep_until wakes up to 1.5 ms late on Windows.
void SleepUntil(std::chrono::steady_clock::time_point until) {
#ifdef _WIN32
#ifndef CREATE_WAITABLE_TIMER_HIGH_RESOLUTION
#define CREATE_WAITABLE_TIMER_HIGH_RESOLUTION 0x00000002
#endif
    static thread_local const HANDLE timer = CreateWaitableTimerExW(
        nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
    const auto left = std::chrono::duration_cast<std::chrono::nanoseconds>(
                          until - std::chrono::steady_clock::now()).count();
    if (left <= 0) {
        return;
    }
    LARGE_INTEGER due{};
    due.QuadPart = -(left / 100);
    if (timer && due.QuadPart && SetWaitableTimer(timer, &due, 0, nullptr, nullptr, FALSE)) {
        WaitForSingleObject(timer, INFINITE);
        return;
    }
#endif
    std::this_thread::sleep_until(until);
}

/// sanctuary: vkQueuePresentKHR needs its queue to itself. Presents have a queue of their own by
/// default (vk_instance.cpp), guarded by this mutex, so a present that waits for the display (a
/// 30-60 ms vkQueuePresentKHR shows up as "Slow submit: ... submit lock" in the game's log) does
/// not hold up the game's submissions. Without a second queue, presents share the graphics queue
/// and its submission lock (GitHub #103).
std::mutex& PresentQueueMutex(const Instance& instance, const Swapchain& swapchain) {
    return swapchain.ComputePresent() ? Scheduler::compute_present_mutex
                                      : Scheduler::PresentQueueMutex(instance);
}
} // namespace

bool CanBlitToSwapchain(const vk::PhysicalDevice physical_device, vk::Format format) {
    const vk::FormatProperties props{physical_device.getFormatProperties(format)};
    return static_cast<bool>(props.optimalTilingFeatures & vk::FormatFeatureFlagBits::eBlitDst);
}

[[nodiscard]] vk::ImageSubresourceLayers MakeImageSubresourceLayers() {
    return vk::ImageSubresourceLayers{
        .aspectMask = vk::ImageAspectFlagBits::eColor,
        .mipLevel = 0,
        .baseArrayLayer = 0,
        .layerCount = 1,
    };
}

[[nodiscard]] vk::ImageBlit MakeImageBlit(s32 frame_width, s32 frame_height, s32 dst_width,
                                          s32 dst_height, s32 offset_x, s32 offset_y) {
    return vk::ImageBlit{
        .srcSubresource = MakeImageSubresourceLayers(),
        .srcOffsets =
            std::array{
                vk::Offset3D{
                    .x = 0,
                    .y = 0,
                    .z = 0,
                },
                vk::Offset3D{
                    .x = frame_width,
                    .y = frame_height,
                    .z = 1,
                },
            },
        .dstSubresource = MakeImageSubresourceLayers(),
        .dstOffsets =
            std::array{
                vk::Offset3D{
                    .x = offset_x,
                    .y = offset_y,
                    .z = 0,
                },
                vk::Offset3D{
                    .x = offset_x + dst_width,
                    .y = offset_y + dst_height,
                    .z = 1,
                },
            },
    };
}

[[nodiscard]] vk::ImageBlit MakeImageBlitStretch(s32 frame_width, s32 frame_height,
                                                 s32 swapchain_width, s32 swapchain_height) {
    return MakeImageBlit(frame_width, frame_height, swapchain_width, swapchain_height, 0, 0);
}

static vk::Rect2D FitImage(s32 frame_width, s32 frame_height, s32 swapchain_width,
                           s32 swapchain_height) {
    float frame_aspect = static_cast<float>(frame_width) / frame_height;
    float swapchain_aspect = static_cast<float>(swapchain_width) / swapchain_height;

    u32 dst_width = swapchain_width;
    u32 dst_height = swapchain_height;

    if (frame_aspect > swapchain_aspect) {
        dst_height = static_cast<s32>(swapchain_width / frame_aspect);
    } else {
        dst_width = static_cast<s32>(swapchain_height * frame_aspect);
    }

    const s32 offset_x = (swapchain_width - dst_width) / 2;
    const s32 offset_y = (swapchain_height - dst_height) / 2;

    return vk::Rect2D{{offset_x, offset_y}, {dst_width, dst_height}};
}

[[nodiscard]] vk::ImageBlit MakeImageBlitFit(s32 frame_width, s32 frame_height, s32 swapchain_width,
                                             s32 swapchain_height) {
    const auto& dst_rect = FitImage(frame_width, frame_height, swapchain_width, swapchain_height);

    return MakeImageBlit(frame_width, frame_height, dst_rect.extent.width, dst_rect.extent.height,
                         dst_rect.offset.x, dst_rect.offset.y);
}

// sanctuary: F12 screenshots of the game's frame (without the overlay), saved as PNG to the user
// folder's screenshots/ once the GPU is done; the conversion follows upstream shadPS4.
namespace {

float PqToNits(float encoded) {
    constexpr float m1 = 2610.0f / 16384.0f;
    constexpr float m2 = 2523.0f / 32.0f;
    constexpr float c1 = 3424.0f / 4096.0f;
    constexpr float c2 = 2413.0f / 128.0f;
    constexpr float c3 = 2392.0f / 128.0f;
    const float vp = std::pow(std::clamp(encoded, 0.0f, 1.0f), 1.0f / m2);
    return 10000.0f * std::pow(std::max(vp - c1, 0.0f) / std::max(c2 - c3 * vp, 1e-6f), 1.0f / m1);
}

u8 HdrToSrgb8(float nits) {
    const float x = std::max(nits, 0.0f) / 100.0f; // 100-nit SDR white
    const float linear = std::clamp(2.0f * x / (1.0f + x), 0.0f, 1.0f);
    const float srgb = linear <= 0.0031308f ? 12.92f * linear : 1.055f * std::pow(linear, 1.0f / 2.4f) - 0.055f;
    return u8(std::clamp(srgb, 0.0f, 1.0f) * 255.0f + 0.5f);
}

bool ScreenshotToRgba8(const u8* src, u32 width, u32 height, vk::Format format, bool hdr,
                       std::vector<u8>& rgba) {
    const size_t pixels = size_t(width) * height;
    rgba.resize(pixels * 4);
    switch (format) {
    case vk::Format::eR8G8B8A8Unorm:
    case vk::Format::eR8G8B8A8Srgb:
        for (size_t i = 0; i < pixels; ++i) {
            std::memcpy(&rgba[i * 4], &src[i * 4], 3);
            rgba[i * 4 + 3] = 255;
        }
        return true;
    case vk::Format::eB8G8R8A8Unorm:
    case vk::Format::eB8G8R8A8Srgb:
        for (size_t i = 0; i < pixels; ++i) {
            rgba[i * 4 + 0] = src[i * 4 + 2];
            rgba[i * 4 + 1] = src[i * 4 + 1];
            rgba[i * 4 + 2] = src[i * 4 + 0];
            rgba[i * 4 + 3] = 255;
        }
        return true;
    case vk::Format::eA2B10G10R10UnormPack32: {
        static const auto nits = [] {
            std::array<float, 1024> lut{};
            for (size_t i = 0; i < lut.size(); ++i) {
                lut[i] = PqToNits(float(i) / 1023.0f);
            }
            return lut;
        }();
        for (size_t i = 0; i < pixels; ++i) {
            u32 packed;
            std::memcpy(&packed, &src[i * 4], 4);
            const u32 r = packed & 0x3FF, g = (packed >> 10) & 0x3FF, b = (packed >> 20) & 0x3FF;
            if (hdr) {
                // Rec.2020 PQ to SDR Rec.709.
                const float r2020 = nits[r], g2020 = nits[g], b2020 = nits[b];
                rgba[i * 4 + 0] = HdrToSrgb8(1.6605f * r2020 - 0.5876f * g2020 - 0.0728f * b2020);
                rgba[i * 4 + 1] = HdrToSrgb8(-0.1246f * r2020 + 1.1329f * g2020 - 0.0083f * b2020);
                rgba[i * 4 + 2] = HdrToSrgb8(-0.0182f * r2020 - 0.1006f * g2020 + 1.1187f * b2020);
            } else {
                rgba[i * 4 + 0] = u8((r * 255 + 511) / 1023);
                rgba[i * 4 + 1] = u8((g * 255 + 511) / 1023);
                rgba[i * 4 + 2] = u8((b * 255 + 511) / 1023);
            }
            rgba[i * 4 + 3] = 255;
        }
        return true;
    }
    default:
        return false;
    }
}

std::filesystem::path ScreenshotPath() {
    const auto& dir = Common::FS::GetUserPath(Common::FS::PathType::ScreenshotsDir);
    std::error_code ec;
    std::filesystem::create_directories(dir, ec);
    std::string serial{Common::ElfInfo::Instance().GameSerial()};
    if (serial.empty()) {
        serial = "sanctuary";
    }
    const auto now = std::chrono::system_clock::now();
    const std::time_t now_time = std::chrono::system_clock::to_time_t(now);
    std::tm local{};
#ifdef _WIN32
    localtime_s(&local, &now_time);
#else
    localtime_r(&now_time, &local);
#endif
    const auto ms =
        std::chrono::duration_cast<std::chrono::milliseconds>(now.time_since_epoch()).count() % 1000;
    char name[96];
    std::snprintf(name, sizeof(name), "%s_%04d%02d%02d_%02d%02d%02d_%03d.png", serial.c_str(),
                  local.tm_year + 1900, local.tm_mon + 1, local.tm_mday, local.tm_hour, local.tm_min,
                  local.tm_sec, int(ms));
    return dir / name;
}

/// Records the copy of `image` (layout TransferSrcOptimal) and saves it once the GPU is done.
void CaptureScreenshot(const Instance& instance, Scheduler& scheduler, vk::CommandBuffer cmdbuf,
                       const Frame& frame) {
    const VkBufferCreateInfo buffer_ci{.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
                                       .size = VkDeviceSize(frame.width) * frame.height * 4,
                                       .usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT};
    const VmaAllocationCreateInfo alloc_ci{
        .flags = VMA_ALLOCATION_CREATE_MAPPED_BIT | VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT,
        .usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST};
    VkBuffer buffer{};
    VmaAllocation allocation{};
    VmaAllocationInfo info{};
    if (vmaCreateBuffer(instance.GetAllocator(), &buffer_ci, &alloc_ci, &buffer, &allocation, &info) !=
        VK_SUCCESS) {
        LOG_ERROR(Render_Vulkan, "Screenshot: no memory for the readback");
        return;
    }
    cmdbuf.copyImageToBuffer(frame.image, vk::ImageLayout::eTransferSrcOptimal, buffer,
                             vk::BufferImageCopy{.imageSubresource = {vk::ImageAspectFlagBits::eColor, 0, 0, 1},
                                                 .imageExtent = {frame.width, frame.height, 1}});
    const vk::MemoryBarrier to_host{
        .srcAccessMask = vk::AccessFlagBits::eTransferWrite,
        .dstAccessMask = vk::AccessFlagBits::eHostRead,
    };
    cmdbuf.pipelineBarrier(vk::PipelineStageFlagBits::eTransfer, vk::PipelineStageFlagBits::eHost,
                           vk::DependencyFlags{}, to_host, {}, {});
    scheduler.DeferPriorityOperation([allocator = instance.GetAllocator(), buffer, allocation, info,
                                      width = frame.width, height = frame.height, format = frame.format,
                                      hdr = frame.is_hdr, path = ScreenshotPath()] {
        vmaInvalidateAllocation(allocator, allocation, 0, VK_WHOLE_SIZE);
        std::vector<u8> rgba;
        const bool converted =
            ScreenshotToRgba8(static_cast<const u8*>(info.pMappedData), width, height, format, hdr, rgba);
        vmaDestroyBuffer(allocator, buffer, allocation);
        if (!converted) {
            LOG_ERROR(Render_Vulkan, "Screenshot: unsupported format {}", vk::to_string(format));
            SanctuaryOverlay::ShowNotice(SanctuaryOverlay::Tr("Screenshot failed: unsupported image format"));
            return;
        }
        size_t png_size = 0;
        void* png = tdefl_write_image_to_png_file_in_memory_ex(rgba.data(), int(width), int(height), 4,
                                                               &png_size, 6, MZ_FALSE);
        bool saved = false;
        if (png) {
#ifdef _WIN32
            FILE* f = _wfopen(path.wstring().c_str(), L"wb"); // the user folder may not be ASCII
#else
            FILE* f = std::fopen(path.c_str(), "wb");
#endif
            if (f) {
                saved = std::fwrite(png, 1, png_size, f) == png_size;
                saved = std::fclose(f) == 0 && saved;
            }
            mz_free(png);
        }
        if (saved) {
            std::printf("Screenshot: %s (%ux%u)\n", Common::FS::PathToUTF8String(path).c_str(), width, height);
            SanctuaryOverlay::ShowNotice(SanctuaryOverlay::Tr("Screenshot saved: ") + Common::FS::PathToUTF8String(path.filename()));
        } else {
            LOG_ERROR(Render_Vulkan, "Screenshot: cannot write {}", Common::FS::PathToUTF8String(path));
            SanctuaryOverlay::ShowNotice(SanctuaryOverlay::Tr("Screenshot failed: cannot write the file"));
        }
    });
}

} // namespace

Presenter::Presenter(Frontend::WindowSDL& window_, AmdGpu::Liverpool* liverpool_)
    : window{window_}, liverpool{liverpool_},
      instance{window, EmulatorSettings.GetGpuId(), EmulatorSettings.IsVkValidationEnabled(),
               EmulatorSettings.IsVkCrashDiagnosticEnabled()},
      draw_scheduler{instance, true},
      // The blit to the window goes to the present queue too. On the graphics queue it waited
      // behind the game's next frame, already submitted: the window's image came back late, and
      // the game then waited for the presenter while the GPU had nothing to do.
      present_scheduler{instance, false, Scheduler::Target::Present},
      compute_scheduler{instance, false, Scheduler::Target::ComputePresent},
      flip_scheduler{instance},
      swapchain{instance, window}, runtime{instance, draw_scheduler},
      rasterizer{std::make_unique<Rasterizer>(instance, draw_scheduler, runtime, liverpool)},
      texture_cache{rasterizer->GetTextureCache()} {
    const u32 num_images = swapchain.GetImageCount();
    // sanctuary: frame generation holds each real frame for half an interval: one more frame, so
    // that the GPU thread does not wait for it.
    const u32 num_frames = num_images + (rasterizer->GetFrameGeneration().Enabled() ? 1 : 0);
    const vk::Device device = instance.GetDevice();

    // Create presentation frames.
    present_frames.resize(num_frames);
    for (u32 i = 0; i < num_frames; i++) {
        Frame& frame = present_frames[i];
        frame.id = i;
        auto fence = Check<"create present done fence">(
            device.createFence({.flags = vk::FenceCreateFlagBits::eSignaled}));
        frame.present_done = fence;
        free_queue.push(&frame);
    }

    fsr_pass.Create(device, instance.GetAllocator(), num_images);
    pp_pass.Create(device, swapchain.GetSurfaceFormat().format);
    trace = PresentTrace::Create(instance);
    if (swapchain.ComputePresent()) {
        present_pass.Create(instance, swapchain.GetSurfaceFormat().format);
    }
    SanctuaryOverlay::Init(instance, swapchain.GetSurfaceFormat().format, num_images);

    const bool binary_cache = EmulatorSettingsImpl::Flag("SANCTUARY_PIPELINE_BINARIES", true) &&
                              EmulatorSettings.IsPipelineCacheEnabled();
    const bool capture_only = EmulatorSettingsImpl::Flag("SANCTUARY_PIPELINE_BINARY_ISOLATED", false) &&
                              EmulatorSettingsImpl::Flag("SANCTUARY_PIPELINE_CAPTURE_ONLY", false);
    if (UseOnDemandPipelines(binary_cache, instance.GetPipelineBinaryGlobalKey().keySize != 0,
                            capture_only)) {
        rasterizer->GetPipelineCache().StartOnDemand();
        return;
    }

    // sanctuary: by default the cached pipelines load while the game runs (a corner note shows the
    // progress). Otherwise rebuilding them takes up to minutes before the first game frame:
    // show what is happening instead of a black window.
    const char* background_warmup = std::getenv("SANCTUARY_BACKGROUND_WARMUP");
    if ((!background_warmup || *background_warmup != '0') &&
        rasterizer->GetPipelineCache().StartBackgroundWarmUp()) {
        return;
    }
    SanctuaryOverlay::SetLoading(true, 0, 0);
    PresentLoadingFrame();
    auto last = std::chrono::steady_clock::now();
    rasterizer->GetPipelineCache().WarmUp([&](u32 done, u32 total) {
        const auto now = std::chrono::steady_clock::now();
        if (now - last < std::chrono::milliseconds(250)) {
            return;
        }
        last = now;
        SanctuaryOverlay::SetLoading(true, done, total);
        PresentLoadingFrame();
    });
    SanctuaryOverlay::SetLoading(false, 0, 0);

}

Presenter::~Presenter() {

    draw_scheduler.Finish();
    present_scheduler.Finish();
    compute_scheduler.Finish();
    flip_scheduler.Finish();
    Check(draw_scheduler.CommandBuffer().reset());
    Check(present_scheduler.CommandBuffer().reset());
    Check(compute_scheduler.CommandBuffer().reset());
    Check(flip_scheduler.CommandBuffer().reset());

    const vk::Device device = instance.GetDevice();
    for (auto& frame : present_frames) {
        vmaDestroyImage(instance.GetAllocator(), frame.image, frame.allocation);
        device.destroyImageView(frame.image_view);
        device.destroyFence(frame.present_done);
    }
}

bool Presenter::IsVideoOutSurface(const AmdGpu::ColorBuffer& color_buffer) const {
    return std::ranges::find(vo_buffers_addr, color_buffer.Address()) != vo_buffers_addr.cend();
}

void Presenter::RecreateFrame(Frame* frame, u32 width, u32 height) {
    const vk::Device device = instance.GetDevice();
    if (frame->image_view) {
        device.destroyImageView(frame->image_view);
    }
    if (frame->image) {
        vmaDestroyImage(instance.GetAllocator(), frame->image, frame->allocation);
    }

    const vk::Format format = swapchain.GetSurfaceFormat().format;
    // Shown from the compute queue where there is one.
    const std::array families{instance.GetGraphicsQueueFamilyIndex(),
                              instance.GetComputePresentFamilyIndex()};
    const bool shared = families[0] != families[1];
    const vk::ImageCreateInfo image_info = {
        .flags = vk::ImageCreateFlagBits::eMutableFormat,
        .imageType = vk::ImageType::e2D,
        .format = format,
        .extent = {width, height, 1},
        .mipLevels = 1,
        .arrayLayers = 1,
        .samples = vk::SampleCountFlagBits::e1,
        .usage = vk::ImageUsageFlagBits::eColorAttachment | vk::ImageUsageFlagBits::eTransferDst |
                 vk::ImageUsageFlagBits::eTransferSrc | vk::ImageUsageFlagBits::eSampled,
        .sharingMode = shared ? vk::SharingMode::eConcurrent : vk::SharingMode::eExclusive,
        .queueFamilyIndexCount = shared ? u32(families.size()) : 0u,
        .pQueueFamilyIndices = shared ? families.data() : nullptr,
    };

    const VmaAllocationCreateInfo alloc_info = {
        .flags = VMA_ALLOCATION_CREATE_WITHIN_BUDGET_BIT,
        .usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE,
        .requiredFlags = 0,
        .preferredFlags = 0,
        .pool = VK_NULL_HANDLE,
        .pUserData = nullptr,
    };

    VkImage unsafe_image{};
    VkImageCreateInfo unsafe_image_info = static_cast<VkImageCreateInfo>(image_info);

    VkResult result = vmaCreateImage(instance.GetAllocator(), &unsafe_image_info, &alloc_info,
                                     &unsafe_image, &frame->allocation, nullptr);
    if (result != VK_SUCCESS) [[unlikely]] {
        LOG_CRITICAL(Render_Vulkan, "Failed allocating texture with error {}",
                     vk::to_string(vk::Result{result}));
        UNREACHABLE();
    }
    frame->image = vk::Image{unsafe_image};
    SetObjectName(device, frame->image, "Frame image #{}", frame->id);

    const vk::ImageViewCreateInfo view_info = {
        .image = frame->image,
        .viewType = vk::ImageViewType::e2D,
        .format = format,
        .subresourceRange{
            .aspectMask = vk::ImageAspectFlagBits::eColor,
            .baseMipLevel = 0,
            .levelCount = 1,
            .baseArrayLayer = 0,
            .layerCount = 1,
        },
    };
    auto view = Check<"create frame image view">(device.createImageView(view_info));
    frame->image_view = view;
    frame->width = width;
    frame->height = height;

    frame->is_hdr = swapchain.GetHDR();
    frame->format = format;
}

Frame* Presenter::PrepareLastFrame() {
    if (last_submit_frame == nullptr) {
        return nullptr;
    }

    Frame* frame = last_submit_frame;

    while (true) {
        vk::Result result = instance.GetDevice().waitForFences(frame->present_done, false,
                                                               std::numeric_limits<u64>::max());
        if (result == vk::Result::eSuccess) {
            break;
        }
        if (result == vk::Result::eTimeout) {
            continue;
        }
        Checkpoints::Check(result, "wait for a frame");
        ASSERT_MSG(result != vk::Result::eErrorDeviceLost,
                   "Device lost during waiting for a frame");
    }

    auto& scheduler = flip_scheduler;
    scheduler.EndRendering();
    const auto cmdbuf = scheduler.CommandBuffer();

    const auto frame_subresources = vk::ImageSubresourceRange{
        .aspectMask = vk::ImageAspectFlagBits::eColor,
        .baseMipLevel = 0,
        .levelCount = 1,
        .baseArrayLayer = 0,
        .layerCount = VK_REMAINING_ARRAY_LAYERS,
    };

    const auto pre_barrier =
        vk::ImageMemoryBarrier2{.srcStageMask = vk::PipelineStageFlagBits2::eColorAttachmentOutput,
                                .srcAccessMask = vk::AccessFlagBits2::eColorAttachmentRead,
                                .dstStageMask = vk::PipelineStageFlagBits2::eColorAttachmentOutput,
                                .dstAccessMask = vk::AccessFlagBits2::eColorAttachmentWrite,
                                .oldLayout = vk::ImageLayout::eShaderReadOnlyOptimal,
                                .newLayout = vk::ImageLayout::eGeneral,
                                .image = frame->image,
                                .subresourceRange{frame_subresources}};

    cmdbuf.pipelineBarrier2(vk::DependencyInfo{
        .imageMemoryBarrierCount = 1,
        .pImageMemoryBarriers = &pre_barrier,
    });

    // Flush frame creation commands.
    frame->ready_semaphore = scheduler.GetWorkSemaphore()->Handle();
    frame->ready_tick = scheduler.CurrentTick();
    SubmitInfo info{};
    scheduler.Flush(info);
    return frame;
}

static vk::Format GetFrameViewFormat(const Libraries::VideoOut::PixelFormat format) {
    switch (format) {
    case Libraries::VideoOut::PixelFormat::A8B8G8R8Srgb:
        return vk::Format::eR8G8B8A8Srgb;
    case Libraries::VideoOut::PixelFormat::A8R8G8B8Srgb:
        return vk::Format::eB8G8R8A8Srgb;
    case Libraries::VideoOut::PixelFormat::A2R10G10B10:
    case Libraries::VideoOut::PixelFormat::A2R10G10B10Srgb:
    case Libraries::VideoOut::PixelFormat::A2R10G10B10Bt2020Pq:
        return vk::Format::eA2R10G10B10UnormPack32;
    default:
        break;
    }
    UNREACHABLE_MSG("Unknown format={}", static_cast<u32>(format));
    return {};
}

// sanctuary: raw copy of an image for SANCTUARY_FRAME_DUMP_TRIGGER, written once the GPU is done.
static void DumpRaw(const Instance& instance, Scheduler& scheduler, vk::CommandBuffer cmdbuf,
                    vk::Image image, vk::ImageLayout layout, u32 w, u32 h, const char* name,
                    int index) {
    const VkBufferCreateInfo buffer_ci{.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
                                       .size = VkDeviceSize(w) * h * 4,
                                       .usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT};
    const VmaAllocationCreateInfo alloc_ci{
        .flags = VMA_ALLOCATION_CREATE_MAPPED_BIT | VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT,
        .usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST};
    VkBuffer buffer{};
    VmaAllocation allocation{};
    VmaAllocationInfo info{};
    if (vmaCreateBuffer(instance.GetAllocator(), &buffer_ci, &alloc_ci, &buffer, &allocation,
                        &info) != VK_SUCCESS) {
        return;
    }
    cmdbuf.copyImageToBuffer(image, layout, buffer,
                             vk::BufferImageCopy{.imageSubresource = {vk::ImageAspectFlagBits::eColor, 0, 0, 1},
                                                 .imageExtent = {w, h, 1}});
    const char* dir = std::getenv("SANCTUARY_DUMP_DIR");
    char path[512];
    std::snprintf(path, sizeof(path), "%s/%s_%03d_%ux%u.raw", dir && *dir ? dir : "out/dump", name,
                  index, w, h);
    scheduler.DeferPriorityOperation([allocator = instance.GetAllocator(), buffer, allocation, info,
                                      size = buffer_ci.size, file = std::string{path}] {
        vmaInvalidateAllocation(allocator, allocation, 0, VK_WHOLE_SIZE);
        if (FILE* f = std::fopen(file.c_str(), "wb")) {
            std::fwrite(info.pMappedData, 1, size, f);
            std::fclose(f);
        }
        vmaDestroyBuffer(allocator, buffer, allocation);
    });
}

Frame* Presenter::PrepareFrame(const Libraries::VideoOut::BufferAttributeGroup& attribute,
                               VAddr cpu_address) {
    // sanctuary: SANCTUARY_FRAME_DUMP_TRIGGER=<file>: when the file exists it is removed and this frame's
    // guest display buffer and presented image are written to SANCTUARY_DUMP_DIR (default out/dump)
    // as raw 32-bit pixels (menus and movies included; the upscaler dumps scene frames only).
    static const char* frame_dump_trigger = std::getenv("SANCTUARY_FRAME_DUMP_TRIGGER");
    static int frame_dump_index = 0;
    // SANCTUARY_FRAME_DUMP_COUNT=<n>: a trigger dumps n frames in a row (motion studies).
    static const int frame_dump_count = std::max(1, std::atoi(std::getenv("SANCTUARY_FRAME_DUMP_COUNT")
                                                                  ? std::getenv("SANCTUARY_FRAME_DUMP_COUNT")
                                                                  : "1"));
    static int frame_dump_left = 0;
    if (frame_dump_trigger && std::remove(frame_dump_trigger) == 0) frame_dump_left = frame_dump_count;
    const bool frame_dump = frame_dump_left > 0;
    if (frame_dump) --frame_dump_left;
    // sanctuary: scaled upscaler presets: the output-size display buffer drawn by the port.
    TemporalUpscaler::Display display{};
    const bool upscaled = rasterizer->GetUpscaler().DisplayOverride(cpu_address, display);
    VideoCore::ImageId image_id{};
    if (!upscaled) {
        auto desc = VideoCore::TextureCache::ImageDesc{attribute, cpu_address};
        image_id = texture_cache.FindImage(desc);
        texture_cache.UpdateImage(image_id);
    }

    Frame* frame = GetRenderFrame();

    const auto frame_subresources = vk::ImageSubresourceRange{
        .aspectMask = vk::ImageAspectFlagBits::eColor,
        .baseMipLevel = 0,
        .levelCount = 1,
        .baseArrayLayer = 0,
        .layerCount = VK_REMAINING_ARRAY_LAYERS,
    };

    const auto pre_barrier = vk::ImageMemoryBarrier2{
        .srcStageMask = vk::PipelineStageFlagBits2::eColorAttachmentOutput,
        .srcAccessMask = vk::AccessFlagBits2::eColorAttachmentRead,
        .dstStageMask = vk::PipelineStageFlagBits2::eColorAttachmentOutput,
        .dstAccessMask = vk::AccessFlagBits2::eColorAttachmentWrite,
        .oldLayout = vk::ImageLayout::eUndefined,
        .newLayout = vk::ImageLayout::eColorAttachmentOptimal,
        .image = frame->image,
        .subresourceRange{frame_subresources},
    };

    draw_scheduler.EndRendering();
    const auto cmdbuf = draw_scheduler.CommandBuffer();
    cmdbuf.pipelineBarrier2(vk::DependencyInfo{
        .imageMemoryBarrierCount = 1,
        .pImageMemoryBarriers = &pre_barrier,
    });

    VideoCore::ImageViewInfo view_info{};
    view_info.format = GetFrameViewFormat(attribute.attrib.pixel_format);
    // Exclude alpha from output frame to avoid blending with UI.
    view_info.mapping.a = vk::ComponentSwizzle::eOne;

    vk::ImageView image_view{};
    vk::Extent2D image_size{};
    bool from_proxy = false; ///< a scene proxy larger than the guest buffer
    if (upscaled) {
        const auto device = instance.GetDevice();
        image_view = Check(device.createImageView({
            .image = display.image,
            .viewType = vk::ImageViewType::e2D,
            .format = view_info.format,
            .components = {vk::ComponentSwizzle::eIdentity, vk::ComponentSwizzle::eIdentity,
                           vk::ComponentSwizzle::eIdentity, vk::ComponentSwizzle::eOne},
            .subresourceRange = {vk::ImageAspectFlagBits::eColor, 0, 1, 0, 1},
        }));
        draw_scheduler.DeferOperation([device, image_view] { device.destroyImageView(image_view); });
        image_size = vk::Extent2D{display.width, display.height};
        const vk::ImageMemoryBarrier2 to_read{
            .srcStageMask = vk::PipelineStageFlagBits2::eColorAttachmentOutput,
            .srcAccessMask = vk::AccessFlagBits2::eColorAttachmentWrite,
            .dstStageMask = vk::PipelineStageFlagBits2::eAllCommands,
            .dstAccessMask = vk::AccessFlagBits2::eShaderRead,
            .oldLayout = vk::ImageLayout::eGeneral,
            .newLayout = vk::ImageLayout::eShaderReadOnlyOptimal,
            .image = display.image,
            .subresourceRange = {vk::ImageAspectFlagBits::eColor, 0, 1, 0, 1},
        };
        cmdbuf.pipelineBarrier2({.imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &to_read});
    } else {
        auto& image = texture_cache.GetImage(image_id);
        if (frame_dump) {
            runtime.Transit(&image, vk::ImageLayout::eTransferSrcOptimal,
                            vk::PipelineStageFlagBits2::eTransfer, vk::AccessFlagBits2::eTransferRead);
            runtime.FlushBarriers();
            DumpRaw(instance, draw_scheduler, cmdbuf, image.GetImage(),
                    vk::ImageLayout::eTransferSrcOptimal, image.info.size.width,
                    image.info.size.height, "display", frame_dump_index);
        }
        // sanctuary: a display buffer drawn at a larger raster size (scene proxies, e.g.
        // 3840x2160 for a 1920x1080 guest) is shown from its proxy: resolving it to the guest
        // size first threw the extra pixels away. The proxy of either stage (the next frame's
        // scene may have started): the one holding the newest content.
        auto& scene_targets = rasterizer->GetSceneTargets();
        std::optional<SceneTargets::Target> proxy;
        if (image.scene_proxy) {
            proxy = scene_targets.DisplayProxy(image, view_info);
            // Diagnostics for black flashes at larger render sizes: frames that switch between
            // the proxy and the guest-size buffer (the first 200 switches).
            static int last = -1, switches = 0;
            static u64 shown = 0;
            ++shown;
            if (int(bool(proxy)) != last && switches < 200) {
                ++switches;
                std::printf("Presenter: frame %llu from the %s (scene_proxy %d)\n",
                            (unsigned long long)shown, proxy ? "render-size proxy" : "guest-size buffer",
                            int(image.scene_proxy));
            }
            last = int(bool(proxy));
        }
        if (proxy) {
            image_view = proxy->view;
            image_size = proxy->extent;
            from_proxy = true;
            if (frame_dump) {
                const auto to = [&](vk::ImageLayout from, vk::ImageLayout layout) {
                    const vk::ImageMemoryBarrier2 barrier{
                        .srcStageMask = vk::PipelineStageFlagBits2::eAllCommands,
                        .srcAccessMask = vk::AccessFlagBits2::eMemoryWrite,
                        .dstStageMask = vk::PipelineStageFlagBits2::eAllCommands,
                        .dstAccessMask = vk::AccessFlagBits2::eMemoryRead,
                        .oldLayout = from,
                        .newLayout = layout,
                        .image = proxy->image,
                        .subresourceRange = {vk::ImageAspectFlagBits::eColor, 0, 1, 0, 1},
                    };
                    cmdbuf.pipelineBarrier2(
                        {.imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &barrier});
                };
                to(proxy->layout, vk::ImageLayout::eTransferSrcOptimal);
                DumpRaw(instance, draw_scheduler, cmdbuf, proxy->image,
                        vk::ImageLayout::eTransferSrcOptimal, image_size.width, image_size.height,
                        "display_proxy", frame_dump_index);
                to(vk::ImageLayout::eTransferSrcOptimal, proxy->layout);
            }
            static bool logged = false;
            if (!logged) {
                logged = true;
                std::printf("Presenter: display buffer %ux%u shown at its render size %ux%u\n",
                            image.info.size.width, image.info.size.height, image_size.width,
                            image_size.height);
            }
        } else {
            image_view = *image.FindView(view_info).image_view;
            image_size = vk::Extent2D{image.info.size.width, image.info.size.height};
            runtime.Transit(&image, vk::ImageLayout::eShaderReadOnlyOptimal,
                            vk::PipelineStageFlagBits2::eFragmentShader,
                            vk::AccessFlagBits2::eShaderRead);
        }
        runtime.FlushBarriers();
    }
    expected_ratio = static_cast<float>(image_size.width) / static_cast<float>(image_size.height);

    // sanctuary: FSR 1, RCAS and its strength come from the in-game menu, every frame.
    const auto& graphics = SanctuarySettings::Get();
    fsr_settings.enable = graphics.fsr1;
    // One sharpening: FSR 3 / FSR 4 already sharpened the picture (UpscalerSharpens).
    fsr_settings.use_rcas =
        graphics.rcas && !SanctuarySettings::UpscalerSharpens(graphics.upscaler.load());
    fsr_settings.rcas_attenuation = SanctuaryGraphics::RcasAttenuation(graphics.rcas_strength);
    SanctuarySettings::Get().image_width = int(image_size.width);
    SanctuarySettings::Get().image_height = int(image_size.height);
    SanctuarySettings::Get().window_width = int(frame->width);
    SanctuarySettings::Get().window_height = int(frame->height);
    SanctuarySettings::Get().rcas_applied =
        fsr_settings.use_rcas &&
        SanctuaryGraphics::FsrPassRuns(fsr_settings.enable, true, int(image_size.width), int(image_size.height),
                                  int(frame->width), int(frame->height));
    // sanctuary: frame generation: the HUD-less copy of this frame through the same passes.
    auto& frame_gen = rasterizer->GetFrameGeneration();
    frame->generated = nullptr;
    Frame* hudless_frame = nullptr;
    if (frame_gen.Enabled() && !frame->is_hdr) {
        vk::ImageView hudless_view{};
        vk::Extent2D hudless_size{};
        if (frame_gen.HudlessSource(cpu_address, view_info.format, hudless_view, hudless_size) &&
            hudless_size == image_size) {
            hudless_frame = frame_gen.HudlessFrame(frame->width, frame->height, frame->format);
        }
        if (hudless_frame) {
            const vk::ImageMemoryBarrier2 to_attachment{
                .srcStageMask = vk::PipelineStageFlagBits2::eAllCommands,
                .srcAccessMask = vk::AccessFlagBits2::eMemoryRead,
                .dstStageMask = vk::PipelineStageFlagBits2::eColorAttachmentOutput,
                .dstAccessMask = vk::AccessFlagBits2::eColorAttachmentWrite,
                .oldLayout = vk::ImageLayout::eUndefined,
                .newLayout = vk::ImageLayout::eColorAttachmentOptimal,
                .image = hudless_frame->image,
                .subresourceRange{frame_subresources},
            };
            cmdbuf.pipelineBarrier2({.imageMemoryBarrierCount = 1,
                                     .pImageMemoryBarriers = &to_attachment});
            const auto view = fsr_pass.Render(cmdbuf, hudless_view, image_size,
                                              {frame->width, frame->height}, fsr_settings, false);
            auto hudless_pp = pp_settings;
            hudless_pp.srgb_input =
                attribute.attrib.pixel_format == Libraries::VideoOut::PixelFormat::A2R10G10B10Srgb;
            hudless_pp.picture = MovieBars::Cutscenes().Bars(image_size.width, image_size.height,
                                                             MovieBars::NowMs());
            pp_pass.Render(cmdbuf, view, image_size, *hudless_frame, hudless_pp);
        } else {
            frame_gen.Skip(cpu_address);
        }
    }
    image_view = fsr_pass.Render(cmdbuf, image_view, image_size, {frame->width, frame->height},
                                 fsr_settings, frame->is_hdr);

    // Vulkan has no sRGB variant of the 10-bit format, so an A2R10G10B10Srgb buffer reaches
    // the post process pass still sRGB encoded and has to be decoded there instead.
    pp_settings.srgb_input =
        attribute.attrib.pixel_format == Libraries::VideoOut::PixelFormat::A2R10G10B10Srgb;
    // sanctuary: SANCTUARY_GAMMA=<value> brightens (above 1) or darkens (below 1) the picture
    // shown, for games or screens that look too dark. 1 leaves it as the game made it.
    static const float output_gamma = [] {
        const char* env = std::getenv("SANCTUARY_GAMMA");
        const float value = env ? std::strtof(env, nullptr) : 1.0f;
        const float gamma = value >= 0.5f && value <= 2.0f ? value : 1.0f;
        if (env) std::printf("Presenter: output gamma %.2f\n", gamma);
        return gamma;
    }();
    pp_settings.gamma = output_gamma;
    // sanctuary: black bars around a cutscene when the render resolution is not 16:9 (movie_bars.h).
    pp_settings.picture = MovieBars::Cutscenes().Bars(image_size.width, image_size.height,
                                                      MovieBars::NowMs());
    pp_pass.Render(cmdbuf, image_view, image_size, *frame, pp_settings);
    // sanctuary: SANCTUARY_BLACK_FRAMES=1 logs presented frames that are (almost) black: 64
    // pixels of every frame are read back (diagnostics for black flashes).
    static const bool black_frames = [] {
        const char* v = std::getenv("SANCTUARY_BLACK_FRAMES");
        return v && v[0] == '1';
    }();
    if (black_frames && (frame->format == vk::Format::eB8G8R8A8Unorm ||
                         frame->format == vk::Format::eB8G8R8A8Srgb ||
                         frame->format == vk::Format::eR8G8B8A8Unorm ||
                         frame->format == vk::Format::eR8G8B8A8Srgb)) {
        constexpr u32 grid = 8;
        const VkBufferCreateInfo buffer_ci{.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
                                           .size = grid * grid * 4,
                                           .usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT};
        const VmaAllocationCreateInfo alloc_ci{
            .flags = VMA_ALLOCATION_CREATE_MAPPED_BIT |
                     VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT,
            .usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST};
        VkBuffer buffer{};
        VmaAllocation allocation{};
        VmaAllocationInfo info{};
        if (vmaCreateBuffer(instance.GetAllocator(), &buffer_ci, &alloc_ci, &buffer, &allocation,
                            &info) == VK_SUCCESS) {
            const vk::MemoryBarrier2 done{.srcStageMask = vk::PipelineStageFlagBits2::eAllCommands,
                                          .srcAccessMask = vk::AccessFlagBits2::eMemoryWrite,
                                          .dstStageMask = vk::PipelineStageFlagBits2::eTransfer,
                                          .dstAccessMask = vk::AccessFlagBits2::eTransferRead};
            cmdbuf.pipelineBarrier2({.memoryBarrierCount = 1, .pMemoryBarriers = &done});
            std::array<vk::BufferImageCopy, grid * grid> regions{};
            for (u32 y = 0; y < grid; ++y) {
                for (u32 x = 0; x < grid; ++x) {
                    regions[y * grid + x] = vk::BufferImageCopy{
                        .bufferOffset = (y * grid + x) * 4,
                        .imageSubresource = {vk::ImageAspectFlagBits::eColor, 0, 0, 1},
                        .imageOffset = {s32((x * 2 + 1) * frame->width / (grid * 2)),
                                        s32((y * 2 + 1) * frame->height / (grid * 2)), 0},
                        .imageExtent = {1, 1, 1}};
                }
            }
            cmdbuf.copyImageToBuffer(frame->image, vk::ImageLayout::eGeneral, buffer, regions);
            static u64 probe_frame = 0;
            const u64 number = ++probe_frame;
            draw_scheduler.DeferPriorityOperation([allocator = instance.GetAllocator(), buffer,
                                                   allocation, info, number, from_proxy,
                                                   w = image_size.width, h = image_size.height,
                                                   upscaled, addr = cpu_address] {
                vmaInvalidateAllocation(allocator, allocation, 0, VK_WHOLE_SIZE);
                const auto* px = static_cast<const u8*>(info.pMappedData);
                u32 sum = 0;
                for (u32 i = 0; i < grid * grid; ++i) {
                    sum += px[i * 4] + px[i * 4 + 1] + px[i * 4 + 2];
                }
                const float mean = float(sum) / (grid * grid * 3);
                // Every presented frame: brightness and time since the previous one, so that
                // a flicker shows as alternating values (compare "Upscaler frame" lines).
                static auto last_time = std::chrono::steady_clock::now();
                const auto now_time = std::chrono::steady_clock::now();
                const float ms = std::chrono::duration<float, std::milli>(now_time - last_time).count();
                last_time = now_time;
                static float previous = 0.0f;
                std::printf("Present %llu buf %llx: mean %.1f%s, %.1f ms, source %ux%u%s%s\n",
                            (unsigned long long)number, (unsigned long long)addr, mean,
                            previous > 8.0f && (mean < previous * 0.8f || mean > previous * 1.25f)
                                ? " JUMP" : "",
                            ms, w, h, from_proxy ? " (render-size proxy)" : "",
                            upscaled ? " (upscaler display)" : "");
                previous = mean;
                vmaDestroyBuffer(allocator, buffer, allocation);
            });
        }
    }
    if (frame_dump) {
        // The presented image as the swapchain blit reads it (General after the pass).
        const vk::MemoryBarrier2 done{.srcStageMask = vk::PipelineStageFlagBits2::eAllCommands,
                                      .srcAccessMask = vk::AccessFlagBits2::eMemoryWrite,
                                      .dstStageMask = vk::PipelineStageFlagBits2::eTransfer,
                                      .dstAccessMask = vk::AccessFlagBits2::eTransferRead};
        cmdbuf.pipelineBarrier2({.memoryBarrierCount = 1, .pMemoryBarriers = &done});
        DumpRaw(instance, draw_scheduler, cmdbuf, frame->image, vk::ImageLayout::eGeneral,
                frame->width, frame->height, "output", frame_dump_index);
        ++frame_dump_index;
    }

    // sanctuary: the frame between the previous real frame and this one.
    if (hudless_frame) {
        // Its own label: it used to count as "GPU idle" (what follows the frame's last pass).
        auto* const profiler = GpuProfiler::Get();
        if (profiler) {
            profiler->Mark(0xF6E4ull, [] { return std::string{"frame generation"}; });
            draw_scheduler.SyncRecording();
        }
        frame->generated = frame_gen.Generate(cmdbuf, *frame, cpu_address);
        if (frame_dump) {
            // With "output" of the same number: the real frame, shown after "generated".
            const int index = frame_dump_index - 1;
            const vk::MemoryBarrier2 done{.srcStageMask = vk::PipelineStageFlagBits2::eAllCommands,
                                          .srcAccessMask = vk::AccessFlagBits2::eMemoryWrite,
                                          .dstStageMask = vk::PipelineStageFlagBits2::eTransfer,
                                          .dstAccessMask = vk::AccessFlagBits2::eTransferRead};
            cmdbuf.pipelineBarrier2({.memoryBarrierCount = 1, .pMemoryBarriers = &done});
            DumpRaw(instance, draw_scheduler, cmdbuf, hudless_frame->image,
                    vk::ImageLayout::eGeneral, hudless_frame->width, hudless_frame->height,
                    "hudless", index);
            if (frame->generated) {
                DumpRaw(instance, draw_scheduler, cmdbuf, frame->generated->image,
                        vk::ImageLayout::eGeneral, frame->generated->width,
                        frame->generated->height, "generated", index);
            }
        }
    }

    // Flush frame creation commands.
    frame->ready_semaphore = draw_scheduler.GetWorkSemaphore()->Handle();
    frame->ready_tick = draw_scheduler.CurrentTick();
    if (trace) {
        frame->trace = trace->FrameEnd(draw_scheduler.CommandBuffer());
    }
    if (frame->generated) {
        frame->generated->trace = frame->trace;
        frame->generated->ready_semaphore = frame->ready_semaphore;
        frame->generated->ready_tick = frame->ready_tick;
    }
    SubmitInfo info{};
    draw_scheduler.Flush(info);

    // sanctuary: the GPU command thread runs at most SANCTUARY_FRAMES_AHEAD (default 1) guest frames
    // ahead of the GPU: it waits here for the frame that many flips back. When the GPU is the
    // bottleneck it finishes frames at an even rate; without this bound the command thread ran
    // ahead and then blocked wherever a resource ran out, so flips (and the guest's frame
    // timing) came in bursts: 12.5/25 ms alternation at 80 FPS. 0 turns it off.
    // The in-game menu changes it live (SanctuarySettings::frames_queued; SANCTUARY_FRAMES_AHEAD at start).
    const u32 frames_ahead = u32(std::max(0, SanctuarySettings::Get().frames_queued.load()));
    if (!frames_ahead) {
        recent_frame_ticks.clear();
    } else {
        recent_frame_ticks.push_back(frame->ready_tick);
        while (recent_frame_ticks.size() > frames_ahead) {
            const u64 tick = recent_frame_ticks.front();
            recent_frame_ticks.pop_front();
            if (recent_frame_ticks.size() == frames_ahead) {
                const auto waited = std::chrono::steady_clock::now();
                draw_scheduler.Wait(tick);
                if (g_present_stats.on) {
                    g_present_stats.ahead_wait_ns += PresentStats::Since(waited);
                }
            }
        }
    }
    return frame;
}

Frame* Presenter::PrepareBlankFrame(bool present_thread) {
    // Request a free presentation frame.
    Frame* frame = GetRenderFrame();
    frame->trace = 0;

    auto& scheduler = present_thread ? present_scheduler : draw_scheduler;
    scheduler.EndRendering();

    const auto cmdbuf = scheduler.CommandBuffer();

    constexpr vk::ImageSubresourceRange simple_subresource = {
        .aspectMask = vk::ImageAspectFlagBits::eColor,
        .levelCount = 1,
        .layerCount = 1,
    };
    const auto pre_barrier = vk::ImageMemoryBarrier2{
        .srcStageMask = vk::PipelineStageFlagBits2::eColorAttachmentOutput,
        .srcAccessMask = vk::AccessFlagBits2::eColorAttachmentRead,
        .dstStageMask = vk::PipelineStageFlagBits2::eColorAttachmentOutput,
        .dstAccessMask = vk::AccessFlagBits2::eColorAttachmentWrite,
        .oldLayout = vk::ImageLayout::eUndefined,
        .newLayout = vk::ImageLayout::eColorAttachmentOptimal,
        .image = frame->image,
        .subresourceRange = simple_subresource,
    };

    const auto post_barrier = vk::ImageMemoryBarrier2{
        .srcStageMask = vk::PipelineStageFlagBits2::eColorAttachmentOutput,
        .srcAccessMask = vk::AccessFlagBits2::eColorAttachmentWrite,
        .dstStageMask = vk::PipelineStageFlagBits2::eFragmentShader,
        .dstAccessMask = vk::AccessFlagBits2::eShaderRead,
        .oldLayout = vk::ImageLayout::eColorAttachmentOptimal,
        .newLayout = vk::ImageLayout::eGeneral,
        .image = frame->image,
        .subresourceRange = simple_subresource,
    };

    const vk::RenderingAttachmentInfo attachment = {
        .imageView = frame->image_view,
        .imageLayout = vk::ImageLayout::eColorAttachmentOptimal,
        .loadOp = vk::AttachmentLoadOp::eClear,
        .storeOp = vk::AttachmentStoreOp::eStore,
    };
    const vk::RenderingInfo rendering_info = {
        .renderArea =
            {
                .extent = {frame->width, frame->height},
            },
        .layerCount = 1,
        .colorAttachmentCount = 1u,
        .pColorAttachments = &attachment,
    };

    cmdbuf.pipelineBarrier2(vk::DependencyInfo{
        .imageMemoryBarrierCount = 1,
        .pImageMemoryBarriers = &pre_barrier,
    });

    cmdbuf.beginRendering(rendering_info);
    cmdbuf.endRendering();

    cmdbuf.pipelineBarrier2(vk::DependencyInfo{
        .imageMemoryBarrierCount = 1,
        .pImageMemoryBarriers = &post_barrier,
    });

    // Flush frame creation commands.
    frame->ready_semaphore = scheduler.GetWorkSemaphore()->Handle();
    frame->ready_tick = scheduler.CurrentTick();
    SubmitInfo info{};
    scheduler.Flush(info);
    return frame;
}

void Presenter::PresentLoadingFrame() {
    if (window.GetWidth() == 0 || window.GetHeight() == 0) {
        return;
    }
    swapchain.UpdateVsync();
    if ((swapchain.NeedsRecreation() || window.GetWidth() != swapchain.GetWidth() ||
         window.GetHeight() != swapchain.GetHeight()) &&
        !swapchain.Recreate(window.GetWidth(), window.GetHeight())) {
        return;
    }
    if (!swapchain.AcquireNextImage()) {
        return;
    }
    const vk::Image image = swapchain.Image();
    const vk::Extent2D extent = swapchain.GetExtent();
    const auto cmdbuf = present_scheduler.CommandBuffer();
    const vk::ImageSubresourceRange range{
        .aspectMask = vk::ImageAspectFlagBits::eColor,
        .levelCount = 1,
        .layerCount = VK_REMAINING_ARRAY_LAYERS,
    };
    const auto barrier = [&](vk::ImageLayout from, vk::ImageLayout to, vk::AccessFlags src,
                             vk::AccessFlags dst) {
        cmdbuf.pipelineBarrier(vk::PipelineStageFlagBits::eAllCommands,
                               vk::PipelineStageFlagBits::eAllCommands, {}, {}, {},
                               vk::ImageMemoryBarrier{
                                   .srcAccessMask = src,
                                   .dstAccessMask = dst,
                                   .oldLayout = from,
                                   .newLayout = to,
                                   .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                                   .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                                   .image = image,
                                   .subresourceRange = range,
                               });
    };
    barrier(vk::ImageLayout::eUndefined, vk::ImageLayout::eTransferDstOptimal, {},
            vk::AccessFlagBits::eTransferWrite);
    cmdbuf.clearColorImage(image, vk::ImageLayout::eTransferDstOptimal,
                           vk::ClearColorValue{std::array<float, 4>{0.0f, 0.0f, 0.0f, 1.0f}},
                           range);
    barrier(vk::ImageLayout::eTransferDstOptimal, vk::ImageLayout::eColorAttachmentOptimal,
            vk::AccessFlagBits::eTransferWrite, vk::AccessFlagBits::eColorAttachmentWrite);
    SanctuaryOverlay::Render(cmdbuf, swapchain.ImageView(), extent);
    barrier(vk::ImageLayout::eColorAttachmentOptimal, vk::ImageLayout::ePresentSrcKHR,
            vk::AccessFlagBits::eColorAttachmentWrite, {});
    SubmitInfo info{};
    info.AddWait(swapchain.GetImageAcquiredSemaphore());
    info.AddSignal(swapchain.GetPresentReadySemaphore());
    present_scheduler.Flush(info);
    {
        std::scoped_lock present_lock{PresentQueueMutex(instance, swapchain)};
        swapchain.Present();
    }
    // A few frames a second during start-up: waiting keeps semaphores and the swapchain simple.
    present_scheduler.Finish();
}

std::chrono::steady_clock::time_point Presenter::NextGeneratedSlot(const Frame& frame) {
    using Clock = std::chrono::steady_clock;
    using Ms = std::chrono::duration<double, std::milli>;
    const auto ticks = [](double ms) { return std::chrono::duration_cast<Clock::duration>(Ms(ms)); };
    // Both pictures are ready once the GPU finished the frame. Timed from the hand-over alone,
    // the generated frame waited for the GPU and the real one followed right behind it.
    auto ready = frame.queued_at;
    const auto device = instance.GetDevice();
    const vk::SemaphoreWaitInfo wait{
        .semaphoreCount = 1,
        .pSemaphores = &frame.ready_semaphore,
        .pValues = &frame.ready_tick,
    };
    if (device.waitSemaphores(wait, 0) != vk::Result::eSuccess) {
        Checkpoints::Check(device.waitSemaphores(wait, std::numeric_limits<u64>::max()),
                           "wait for a generated frame");
        ready = Clock::now();
    }
    const double ms = Ms(ready - last_ready).count();
    const bool steady = ms > 4.0 && ms < 100.0;
    if (steady) {
        real_interval_ms += (ms - real_interval_ms) * 0.1;
    }
    last_ready = ready;
    // An even beat that follows the frames slowly, and is never more than `slack` behind them:
    // it takes up their jitter but cannot hold the game back.
    const double slack = std::clamp(real_interval_ms * 0.2, 1.0, 4.0);
    const auto aim = ready + ticks(slack * 0.5);
    auto slot = aim;
    if (steady) {
        slot = last_slot + ticks(real_interval_ms);
        slot += ticks(Ms(aim - slot).count() * 0.1);
    }
    last_slot = std::clamp(slot, ready, ready + ticks(slack));
    return last_slot;
}

void Presenter::Present(Frame* frame, bool is_reusing_frame, bool is_game_frame) {
    // sanctuary: frame generation: the interpolated frame first, the real one half a real
    // frame interval later (the display needs twice the game's frame rate for this to help).
    using Clock = std::chrono::steady_clock;
    if (!presenting_generated) {
        present_due = Clock::now();
        present_queued = frame->queued_at;
    }
    if (Frame* generated = std::exchange(frame->generated, nullptr); generated) {
        const auto slot = NextGeneratedSlot(*frame);
        // From the slot, not from now: a late generated frame does not push the real one back.
        const auto half = std::chrono::duration<double, std::milli>(
            std::clamp(real_interval_ms * 0.5, 2.0, 25.0));
        SleepUntil(slot);
        present_due = slot;
        presenting_generated = true;
        Present(generated, true, false);
        presenting_generated = false;
        rasterizer->GetFrameGeneration().OnPresented(generated, true);
        present_due = slot + std::chrono::duration_cast<Clock::duration>(half);
        SleepUntil(present_due);
    }
    // Free the frame for reuse
    const auto free_frame = [&] {
        if (!is_reusing_frame) {
            last_submit_frame = frame;
            std::scoped_lock fl{free_mutex};
            free_queue.push(frame);
            free_cv.notify_one();
        }
    };

    // sanctuary: a minimized window has no pixels on Windows (0x0); keep the swapchain and skip
    // presenting until the window is restored.
    if (window.GetWidth() == 0 || window.GetHeight() == 0) {
        free_frame();
        return;
    }

    // Recreate the swapchain if the window was resized.
    swapchain.UpdateVsync();
    if ((swapchain.NeedsRecreation() || window.GetWidth() != swapchain.GetWidth() ||
         window.GetHeight() != swapchain.GetHeight()) &&
        !swapchain.Recreate(window.GetWidth(), window.GetHeight())) {
        free_frame();
        return;
    }

    const bool blit_pending = g_present_stats.on && !(swapchain.ComputePresent() ? compute_scheduler : present_scheduler)
                                                         .IsFree(last_present_tick);
    const auto acquire_start = std::chrono::steady_clock::now();
    if (!swapchain.AcquireNextImage()) {
        if (!swapchain.Recreate(window.GetWidth(), window.GetHeight()) ||
            !swapchain.AcquireNextImage()) {
            // User resizes the window too fast and GPU can't keep up. Skip this frame.
            LOG_WARNING(Render_Vulkan, "Skipping frame!");
            free_frame();
            return;
        }
    }

    const auto acquire_end = std::chrono::steady_clock::now();
    if (g_present_stats.on && acquire_end - acquire_start > std::chrono::milliseconds(1)) {
        ++g_present_stats.slow_acquires[blit_pending];
        g_present_stats.slow_acquire_ns[blit_pending] += u64(
            std::chrono::duration_cast<std::chrono::nanoseconds>(acquire_end - acquire_start).count());
    }

    // Reset fence for queue submission. Do it here instead of GetRenderFrame() because we may
    // skip frame because of slow swapchain recreation. If a frame skip occurs, we skip signal
    // the frame's present fence and future GetRenderFrame() call will hang waiting for this frame.
    const auto reset_result = instance.GetDevice().resetFences(frame->present_done);
    ASSERT_MSG(reset_result == vk::Result::eSuccess,
               "Unexpected error resetting present done fence: {}", vk::to_string(reset_result));

    // sanctuary: the game frame is blitted (letterboxed) straight into the swapchain image.
    const vk::Image swapchain_image = swapchain.Image();
    const bool compute = swapchain.ComputePresent();
    auto& scheduler = compute ? compute_scheduler : present_scheduler;
    const auto* overlay_layer =
        compute ? present_pass.UpdateOverlay(present_scheduler, compute_scheduler,
                                             swapchain.GetExtent())
                : nullptr;
    const auto cmdbuf = scheduler.CommandBuffer();
    if (trace && (presenting_generated || (is_game_frame && !is_reusing_frame))) {
        trace->BlitBegin(cmdbuf);
    }

    if (EmulatorSettings.IsVkHostMarkersEnabled()) {
        cmdbuf.beginDebugUtilsLabelEXT(vk::DebugUtilsLabelEXT{
            .pLabelName = "Present",
        });
    }

    {
        const vk::Extent2D extent = swapchain.GetExtent();
        // sanctuary: frame generation needs frames at least the scene's render size (FSR 3
        // interpolates at the frame size from render-size depth and vectors). A smaller window
        // keeps frames at the image size; the blit below scales them into the window. A window
        // between the two gets frames of its own size: interpolating a 2560x1440 image for a
        // 1920x1080 window cost 1.8 times the pixels, and none of them were shown.
        s32 frame_w = s32(extent.width), frame_h = s32(extent.height);
        if (rasterizer->GetFrameGeneration().Enabled()) {
            const s32 image_w = SanctuarySettings::Get().image_width;
            const s32 image_h = SanctuarySettings::Get().image_height;
            const auto [scene_w, scene_h] = rasterizer->GetFrameGeneration().MinimumFrameSize();
            // The frame inside the window has the picture's shape: compare its fitted size.
            const double fit = image_w > 0 && image_h > 0
                                   ? std::min(double(frame_w) / image_w, double(frame_h) / image_h)
                                   : 1.0;
            const bool too_small = !scene_w || image_w * fit < scene_w + 1.0 ||
                                   image_h * fit < scene_h + 1.0;
            if (image_w > 0 && image_h > 0 && fit < 1.0 && too_small) {
                frame_w = image_w;
                frame_h = image_h;
            }
        }
        SetExpectedGameSize(frame_w, frame_h);
        // SANCTUARY_FG_SHOT_GENERATED=1 (debugging): screenshots show the generated frames.
        static const bool shot_generated = std::getenv("SANCTUARY_FG_SHOT_GENERATED") != nullptr;
        const bool screenshot = presenting_generated == shot_generated &&
                                VideoCore::ConsumeGameOnlyScreenshotRequests() != 0;
        const vk::ImageSubresourceRange color_range{
            .aspectMask = vk::ImageAspectFlagBits::eColor,
            .baseMipLevel = 0,
            .levelCount = 1,
            .baseArrayLayer = 0,
            .layerCount = VK_REMAINING_ARRAY_LAYERS,
        };
        if (compute) {
            const auto barrier = [&](vk::Image image, vk::ImageLayout from, vk::ImageLayout to,
                                     vk::AccessFlags src, vk::AccessFlags dst) {
                const auto all = vk::PipelineStageFlagBits::eAllCommands;
                cmdbuf.pipelineBarrier(all, all, {}, {}, {},
                                       vk::ImageMemoryBarrier{
                                           .srcAccessMask = src,
                                           .dstAccessMask = dst,
                                           .oldLayout = from,
                                           .newLayout = to,
                                           .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                                           .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                                           .image = image,
                                           .subresourceRange = color_range,
                                       });
            };
            const auto general = vk::ImageLayout::eGeneral;
            const auto transfer = vk::ImageLayout::eTransferSrcOptimal;
            if (screenshot) {
                barrier(frame->image, general, transfer, {}, vk::AccessFlagBits::eTransferRead);
                CaptureScreenshot(instance, scheduler, cmdbuf, *frame);
                barrier(frame->image, transfer, general, {}, vk::AccessFlagBits::eShaderRead);
            }
            barrier(swapchain_image, vk::ImageLayout::eUndefined, general, {},
                    vk::AccessFlagBits::eShaderWrite);
            present_pass.Render(cmdbuf, frame->image_view,
                                FitImage(frame->width, frame->height, extent.width, extent.height),
                                overlay_layer, swapchain.ImageView(), extent);
            barrier(swapchain_image, general, vk::ImageLayout::ePresentSrcKHR,
                    vk::AccessFlagBits::eShaderWrite, {});
        } else {
        const std::array pre_barriers{
            vk::ImageMemoryBarrier{
                .srcAccessMask = vk::AccessFlagBits::eNone,
                .dstAccessMask = vk::AccessFlagBits::eTransferWrite,
                .oldLayout = vk::ImageLayout::eUndefined,
                .newLayout = vk::ImageLayout::eTransferDstOptimal,
                .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .image = swapchain_image,
                .subresourceRange = color_range,
            },
            vk::ImageMemoryBarrier{
                .srcAccessMask = vk::AccessFlagBits::eColorAttachmentWrite,
                .dstAccessMask = vk::AccessFlagBits::eTransferRead,
                .oldLayout = vk::ImageLayout::eGeneral,
                .newLayout = vk::ImageLayout::eTransferSrcOptimal,
                .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .image = frame->image,
                .subresourceRange = color_range,
            },
        };
        cmdbuf.pipelineBarrier(vk::PipelineStageFlagBits::eAllCommands,
                               vk::PipelineStageFlagBits::eTransfer, vk::DependencyFlagBits::eByRegion,
                               {}, {}, pre_barriers);
        const vk::ClearColorValue black{std::array<float, 4>{0.0f, 0.0f, 0.0f, 1.0f}};
        cmdbuf.clearColorImage(swapchain_image, vk::ImageLayout::eTransferDstOptimal, black, color_range);
        const vk::MemoryBarrier clear_done{
            .srcAccessMask = vk::AccessFlagBits::eTransferWrite,
            .dstAccessMask = vk::AccessFlagBits::eTransferWrite,
        };
        cmdbuf.pipelineBarrier(vk::PipelineStageFlagBits::eTransfer, vk::PipelineStageFlagBits::eTransfer,
                               vk::DependencyFlagBits::eByRegion, clear_done, {}, {});
        cmdbuf.blitImage(frame->image, vk::ImageLayout::eTransferSrcOptimal, swapchain_image,
                         vk::ImageLayout::eTransferDstOptimal,
                         MakeImageBlitFit(frame->width, frame->height, extent.width, extent.height),
                         vk::Filter::eLinear);
        if (screenshot) {
            CaptureScreenshot(instance, scheduler, cmdbuf, *frame);
        }
        // sanctuary: the settings menu / FPS counter over the frame, at display resolution.
        const bool overlay = SanctuaryOverlay::Visible();
        const std::array post_barriers{
            vk::ImageMemoryBarrier{
                .srcAccessMask = vk::AccessFlagBits::eTransferWrite,
                .dstAccessMask = overlay ? vk::AccessFlagBits::eColorAttachmentRead |
                                               vk::AccessFlagBits::eColorAttachmentWrite
                                         : vk::AccessFlagBits::eNone,
                .oldLayout = vk::ImageLayout::eTransferDstOptimal,
                .newLayout = overlay ? vk::ImageLayout::eColorAttachmentOptimal
                                     : vk::ImageLayout::ePresentSrcKHR,
                .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .image = swapchain_image,
                .subresourceRange = color_range,
            },
            vk::ImageMemoryBarrier{
                .srcAccessMask = vk::AccessFlagBits::eTransferRead,
                .dstAccessMask = vk::AccessFlagBits::eColorAttachmentWrite,
                .oldLayout = vk::ImageLayout::eTransferSrcOptimal,
                .newLayout = vk::ImageLayout::eGeneral,
                .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .image = frame->image,
                .subresourceRange = color_range,
            },
        };
        cmdbuf.pipelineBarrier(vk::PipelineStageFlagBits::eTransfer,
                               vk::PipelineStageFlagBits::eAllCommands,
                               vk::DependencyFlagBits::eByRegion, {}, {}, post_barriers);
        if (overlay) {
            SanctuaryOverlay::Render(cmdbuf, swapchain.ImageView(), extent);
            const vk::ImageMemoryBarrier to_present{
                .srcAccessMask = vk::AccessFlagBits::eColorAttachmentWrite,
                .dstAccessMask = vk::AccessFlagBits::eNone,
                .oldLayout = vk::ImageLayout::eColorAttachmentOptimal,
                .newLayout = vk::ImageLayout::ePresentSrcKHR,
                .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                .image = swapchain_image,
                .subresourceRange = color_range,
            };
            cmdbuf.pipelineBarrier(vk::PipelineStageFlagBits::eColorAttachmentOutput,
                                   vk::PipelineStageFlagBits::eBottomOfPipe,
                                   vk::DependencyFlagBits::eByRegion, {}, {}, to_present);
        }
        } // !compute
    }
    if (EmulatorSettings.IsVkHostMarkersEnabled()) {
        cmdbuf.endDebugUtilsLabelEXT();
    }

    // Flush vulkan commands.

    SubmitInfo info{};
    info.AddWait(swapchain.GetImageAcquiredSemaphore());
    info.AddWait(frame->ready_semaphore, frame->ready_tick);
    info.AddSignal(swapchain.GetPresentReadySemaphore());
    info.AddSignal(frame->present_done);
    last_present_tick = scheduler.CurrentTick();
    const bool traced = trace && (presenting_generated || (is_game_frame && !is_reusing_frame));
    PresentTrace::Row row{};
    if (traced) {
        trace->BlitEnd(cmdbuf);
        row = {
            .frame = frame->trace,
            .generated = presenting_generated,
            .early = swapchain.LastAcquire().early,
            .image = swapchain.GetImageIndex(),
            .queued = present_queued,
            .due = present_due,
            .acquire = acquire_start,
            .called = swapchain.LastAcquire().called,
            .got = acquire_end,
            .submit = std::chrono::steady_clock::now(),
        };
    }
    if (overlay_layer) {
        present_pass.OverlayRead(last_present_tick);
    }
    scheduler.Flush(info);

    // Present to swapchain.
    const auto present_start = std::chrono::steady_clock::now();
    {
        std::scoped_lock present_lock{PresentQueueMutex(instance, swapchain)};
        if (!swapchain.Present() && window.GetWidth() != 0 && window.GetHeight() != 0) {
            swapchain.Recreate(window.GetWidth(), window.GetHeight());
        }
    }
    if (traced) {
        row.presented = std::chrono::steady_clock::now();
        trace->Add(row);
    }
    if (g_present_stats.on && (presenting_generated || (is_game_frame && !is_reusing_frame))) {
        g_pair_stats.Shown(presenting_generated);
    }
    if (g_present_stats.on && presenting_generated) {
        g_present_stats.generated_acquire_ns += u64(
            std::chrono::duration_cast<std::chrono::nanoseconds>(acquire_end - acquire_start).count());
    }
    if (g_present_stats.on && is_game_frame) {
        g_present_stats.Shown(u64(std::chrono::duration_cast<std::chrono::nanoseconds>(
                                      acquire_end - acquire_start).count()),
                              PresentStats::Since(present_start));
    }

    free_frame();
    if (!is_reusing_frame && is_game_frame) {
        DebugState.IncFlipFrameNum();
    }
}

Frame* Presenter::GetRenderFrame() {
    // Wait for free presentation frames
    Frame* frame;
    const auto waited = std::chrono::steady_clock::now();
    {
        std::unique_lock lock{free_mutex};
        free_cv.wait(lock, [this] { return !free_queue.empty(); });
        LOG_DEBUG(Render_Vulkan, "Got render frame, remaining {}", free_queue.size() - 1);

        // Take the frame from the queue
        frame = free_queue.front();
        free_queue.pop();
    }

    const vk::Device device = instance.GetDevice();
    vk::Result result{};

    const auto wait = [&]() {
        result = device.waitForFences(frame->present_done, false, std::numeric_limits<u64>::max());
        return result;
    };

    // Wait for the presentation to be finished so all frame resources are free
    while (wait() != vk::Result::eSuccess) {
        Checkpoints::Check(result, "wait for a frame");
        ASSERT_MSG(result != vk::Result::eErrorDeviceLost,
                   "Device lost during waiting for a frame");
        // Retry if the waiting times out
        if (result == vk::Result::eTimeout) {
            continue;
        }
    }
    if (g_present_stats.on) {
        g_present_stats.frame_wait_ns += PresentStats::Since(waited);
    }

    if (frame->width != expected_frame_width || frame->height != expected_frame_height ||
        frame->is_hdr != swapchain.GetHDR()) {
        RecreateFrame(frame, expected_frame_width, expected_frame_height);
    }

    return frame;
}

void Presenter::SetExpectedGameSize(s32 width, s32 height) {
    if (width <= 0 || height <= 0) {
        return; // no surface (minimized window): keep the last frame size
    }
    const float ratio = (float)width / (float)height;

    expected_frame_height = height;
    expected_frame_width = width;
    if (ratio > expected_ratio) {
        expected_frame_width = static_cast<s32>(height * expected_ratio);
    } else {
        expected_frame_height = static_cast<s32>(width / expected_ratio);
    }
}

} // namespace Vulkan
