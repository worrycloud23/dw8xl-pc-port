// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <array>
#include <chrono>
#include <memory>
#include <atomic>
#include "common/types.h"
#include "video_core/renderer_vulkan/vk_common.h"

namespace Vulkan {

class Instance;

/// sanctuary: SANCTUARY_FRAME_STATS=1: where each shown frame spent its time, CPU and GPU on one
/// clock: the GPU finishing the frame, the wait for the window's image, the blit on the GPU, the
/// present. Every 5 seconds a summary and the frames around the longest wait.
class PresentTrace {
public:
    using Clock = std::chrono::steady_clock;

    struct Row { // present thread
        u64 frame = 0; ///< FrameEnd's number, 0 without one
        bool generated = false;
        bool early = false; ///< the image was acquired right after the previous present
        u32 image = 0;
        Clock::time_point queued{}, due{}, acquire{}, called{}, got{}, submit{}, presented{};
    };

    /// Null when the statistics are off or the GPU's clock cannot be compared with the CPU's.
    static std::unique_ptr<PresentTrace> Create(const Instance& instance);

    /// GPU command thread: the end of a frame's commands. Returns the number for Row::frame.
    u64 FrameEnd(vk::CommandBuffer cmdbuf);

    /// Present thread: around the commands that copy a frame to the window, then the finished row.
    void BlitBegin(vk::CommandBuffer cmdbuf);
    void BlitEnd(vk::CommandBuffer cmdbuf);
    void Add(const Row& row);

private:
    static constexpr u32 Size = 1024; ///< frames, and presents; over 4 seconds of either

    explicit PresentTrace(const Instance& instance);
    void Report();
    /// Milliseconds on the CPU clock, or a negative number while the GPU has not written it.
    double GpuMs(vk::QueryPool pool, u32 query) const;

    const Instance& instance;
    vk::Device device;
    vk::UniqueQueryPool frame_pool, blit_pool;
    double period_ns = 1.0;
    u64 base_gpu = 0;  ///< GPU ticks at `base_cpu_ms`
    double base_cpu_ms = 0.0;
    std::atomic<u64> next_frame{1};
    u64 next_row = 0;
    std::array<Row, Size> rows{};
    u64 reported = 0;
    Clock::time_point last_report = Clock::now();
};

} // namespace Vulkan
