// SPDX-FileCopyrightText: Copyright 2026 bbport contributors
// SPDX-License-Identifier: GPL-2.0-or-later

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <mutex>
#include <vector>
#include "video_core/renderer_vulkan/vk_checkpoints.h"
#include "video_core/renderer_vulkan/vk_frame_capture.h"
#include "video_core/renderer_vulkan/vk_instance.h"

#include <vk_mem_alloc.h>

namespace Vulkan::Checkpoints {

namespace {

enum class Mode { Off, Nvidia, Amd };

/// What the last markers stand for (slot: id % RingSize); a heavy frame has about 3000.
constexpr u32 RingSize = 16384;
struct Entry {
    std::atomic<u32> id{0};
    const char* what{};
    u64 frame{}, a{}, b{}, c{};
};
Entry ring[RingSize];

/// NVIDIA: the marker after the work is the id with this bit.
constexpr u32 AfterBit = 0x80000000u;

Mode mode = Mode::Off;
bool periodic = false;
vk::Queue graphics_queue;
std::atomic<u32> next_id{0};
VkBuffer marker_buffer{};
VmaAllocation marker_allocation{};
/// AMD: [0] the last work that started, [1] the last that finished. Readable after the loss.
volatile u32* markers = nullptr;
std::once_flag reported;

void Dump() {
    u32 started = 0, finished = 0;
    if (mode == Mode::Nvidia) {
        u32 count = 0;
        VULKAN_HPP_DEFAULT_DISPATCHER.vkGetQueueCheckpointDataNV(graphics_queue, &count, nullptr);
        std::vector<VkCheckpointDataNV> data(
            count, VkCheckpointDataNV{.sType = VK_STRUCTURE_TYPE_CHECKPOINT_DATA_NV});
        VULKAN_HPP_DEFAULT_DISPATCHER.vkGetQueueCheckpointDataNV(graphics_queue, &count,
                                                                 data.data());
        for (u32 i = 0; i < count; ++i) {
            const auto marker =
                static_cast<u32>(reinterpret_cast<uintptr_t>(data[i].pCheckpointMarker));
            const u32 id = marker & ~AfterBit;
            const bool after = (marker & AfterBit) != 0;
            std::printf("GPU checkpoints: stage %s reached %s #%u\n",
                        vk::to_string(vk::PipelineStageFlagBits(data[i].stage)).c_str(),
                        after ? "the end of" : "the start of", id);
            if (id == 0) {
                continue;
            }
            started = std::max(started, id);
            if (data[i].stage & VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT) {
                finished = std::max(finished, after ? id : id - 1);
            }
        }
    } else {
        started = markers[0];
        finished = markers[1];
    }
    const u32 last = next_id.load(std::memory_order_relaxed);
    std::printf("GPU checkpoints: started #%u, finished #%u, recorded #%u%s\n", started, finished,
                last,
                started == finished ? " (nothing of the game's own was running: a copy, an "
                                      "upscaling or a present pass, or the driver)"
                                    : "");
    const u32 from = finished > 4 ? finished - 4 : 1;
    const u32 to = std::min(last, std::max(started, finished) + 4);
    u32 lines = 0;
    for (u32 id = from; id <= to && lines < 48; ++id) {
        const Entry& entry = ring[id % RingSize];
        if (entry.id.load(std::memory_order_acquire) != id) {
            continue;
        }
        ++lines;
        std::printf("GPU checkpoints: %s #%u frame %llu %s %016llx %016llx %llu\n",
                    id <= finished  ? "done   "
                    : id <= started ? "RUNNING"
                                    : "queued ",
                    id, static_cast<unsigned long long>(entry.frame), entry.what,
                    static_cast<unsigned long long>(entry.a),
                    static_cast<unsigned long long>(entry.b),
                    static_cast<unsigned long long>(entry.c));
    }
    std::fflush(stdout);
}

} // namespace

bool Wanted() {
    static const bool wanted = [] {
        const char* value = std::getenv("SANCTUARY_GPU_CHECKPOINTS");
        return value && (value[0] == '1' || value[0] == '2');
    }();
    return wanted;
}

void Init(const Instance& instance, bool nvidia, bool amd) {
    if (!Wanted()) {
        return;
    }
    periodic = std::getenv("SANCTUARY_GPU_CHECKPOINTS")[0] == '2';
    graphics_queue = instance.GetGraphicsQueue();
    if (nvidia) {
        mode = Mode::Nvidia;
        std::printf("GPU checkpoints: on (NVIDIA diagnostic checkpoints)\n");
        return;
    }
    if (amd) {
        const VkBufferCreateInfo buffer_ci{.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
                                           .size = 64,
                                           .usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT};
        const VmaAllocationCreateInfo alloc_ci{
            .flags =
                VMA_ALLOCATION_CREATE_MAPPED_BIT | VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT,
            .usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST,
            .requiredFlags =
                VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT};
        VmaAllocationInfo info{};
        if (vmaCreateBuffer(instance.GetAllocator(), &buffer_ci, &alloc_ci, &marker_buffer,
                            &marker_allocation, &info) == VK_SUCCESS &&
            info.pMappedData) {
            markers = static_cast<volatile u32*>(info.pMappedData);
            markers[0] = markers[1] = 0;
            mode = Mode::Amd;
            std::printf("GPU checkpoints: on (AMD buffer markers)\n");
            return;
        }
    }
    std::printf("GPU checkpoints: unavailable (the driver has neither "
                "VK_NV_device_diagnostic_checkpoints nor VK_AMD_buffer_marker)\n");
}

u32 Note(const char* what, u64 a, u64 b, u64 c) {
    if (mode == Mode::Off) [[likely]] {
        return 0;
    }
    const u64 frame = FrameCapture::Flips();
    if (periodic) {
        static std::atomic<u64> last_dump{0};
        u64 before = last_dump.load(std::memory_order_relaxed);
        if (frame >= before + 600 && last_dump.compare_exchange_strong(before, frame)) {
            Dump();
        }
    }
    const u32 id = next_id.fetch_add(1, std::memory_order_relaxed) + 1;
    Entry& entry = ring[id % RingSize];
    entry.id.store(0, std::memory_order_relaxed);
    entry.what = what;
    entry.frame = frame;
    entry.a = a;
    entry.b = b;
    entry.c = c;
    entry.id.store(id, std::memory_order_release);
    return id;
}

static void Mark(vk::CommandBuffer cmdbuf, u32 id, bool after) {
    if (mode == Mode::Nvidia) {
        cmdbuf.setCheckpointNV(
            reinterpret_cast<const void*>(static_cast<uintptr_t>(after ? id | AfterBit : id)));
    } else if (mode == Mode::Amd) {
        VULKAN_HPP_DEFAULT_DISPATCHER.vkCmdWriteBufferMarkerAMD(
            cmdbuf,
            after ? VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT : VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
            marker_buffer, after ? 4 : 0, id);
    }
}

void Start(vk::CommandBuffer cmdbuf, u32 id) {
    if (id != 0) [[unlikely]] {
        Mark(cmdbuf, id, false);
    }
}

void Finish(vk::CommandBuffer cmdbuf, u32 id) {
    if (id != 0) [[unlikely]] {
        Mark(cmdbuf, id, true);
    }
}

void Check(vk::Result result, const char* where) {
    if (result != vk::Result::eErrorDeviceLost) [[likely]] {
        return;
    }
    std::call_once(reported, [where] {
        std::printf("GPU: Device lost, seen by: %s (frame %llu)\n", where,
                    static_cast<unsigned long long>(FrameCapture::Flips()));
        if (mode == Mode::Off) {
            std::printf("GPU checkpoints: off; with \"GPU crash details\" (launcher, Advanced "
                        "page) the log names the work the GPU was doing\n");
            std::fflush(stdout);
            return;
        }
        Dump();
    });
}

} // namespace Vulkan::Checkpoints
