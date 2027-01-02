// SPDX-License-Identifier: GPL-2.0-or-later

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <vector>

#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_platform.h"
#include "video_core/renderer_vulkan/vk_present_trace.h"

#ifdef _WIN32
#include <windows.h>
#endif

namespace Vulkan {

namespace {
double Ms(PresentTrace::Clock::time_point t) {
    return std::chrono::duration<double, std::milli>(t.time_since_epoch()).count();
}

/// p50 / p95 / max of `v`.
void Print(const char* name, std::vector<double>& v) {
    if (v.empty()) {
        return;
    }
    std::sort(v.begin(), v.end());
    std::printf(" %s %.1f/%.1f/%.1f;", name, v[v.size() / 2], v[v.size() * 19 / 20], v.back());
}
} // namespace

std::unique_ptr<PresentTrace> PresentTrace::Create(const Instance& instance) {
#ifdef _WIN32
    if (!std::getenv("SANCTUARY_FRAME_STATS") || !instance.HasCalibratedTimestamps()) {
        return nullptr;
    }
    const auto gpu = instance.GetPhysicalDevice();
    const auto [result, domains] = gpu.getCalibrateableTimeDomainsEXT();
    const auto has = [&](vk::TimeDomainEXT domain) {
        return std::find(domains.begin(), domains.end(), domain) != domains.end();
    };
    const auto families = gpu.getQueueFamilyProperties();
    if (result != vk::Result::eSuccess || !has(vk::TimeDomainEXT::eDevice) ||
        !has(vk::TimeDomainEXT::eQueryPerformanceCounter) ||
        families[instance.GetGraphicsQueueFamilyIndex()].timestampValidBits != 64 ||
        families[instance.GetComputePresentFamilyIndex()].timestampValidBits != 64) {
        std::printf("Present trace: the GPU's clock cannot be compared with the CPU's\n");
        return nullptr;
    }
    return std::unique_ptr<PresentTrace>(new PresentTrace(instance));
#else
    return nullptr;
#endif
}

PresentTrace::PresentTrace(const Instance& instance_)
    : instance{instance_}, device{instance.GetDevice()} {
    const auto make = [&](u32 count) {
        auto pool = Check<"create present trace pool">(device.createQueryPoolUnique(
            {.queryType = vk::QueryType::eTimestamp, .queryCount = count}));
        device.resetQueryPool(*pool, 0, count);
        return pool;
    };
    frame_pool = make(Size);
    blit_pool = make(Size * 2);
    period_ns = instance.GetPhysicalDevice().getProperties().limits.timestampPeriod;
}

u64 PresentTrace::FrameEnd(vk::CommandBuffer cmdbuf) {
    const u64 number = next_frame.fetch_add(1);
    const u32 query = u32(number % Size);
    device.resetQueryPool(*frame_pool, query, 1);
    cmdbuf.writeTimestamp2(vk::PipelineStageFlagBits2::eAllCommands, *frame_pool, query);
    return number;
}

void PresentTrace::BlitBegin(vk::CommandBuffer cmdbuf) {
    const u32 query = u32(next_row % Size) * 2;
    device.resetQueryPool(*blit_pool, query, 2);
    cmdbuf.writeTimestamp2(vk::PipelineStageFlagBits2::eTopOfPipe, *blit_pool, query);
}

void PresentTrace::BlitEnd(vk::CommandBuffer cmdbuf) {
    cmdbuf.writeTimestamp2(vk::PipelineStageFlagBits2::eAllCommands, *blit_pool,
                           u32(next_row % Size) * 2 + 1);
}

void PresentTrace::Add(const Row& row) {
    rows[next_row++ % Size] = row;
    // Also well before the queries are used again.
    if (row.presented - last_report >= std::chrono::seconds(5) || next_row - reported > Size / 2) {
        Report();
        last_report = row.presented;
    }
}

double PresentTrace::GpuMs(vk::QueryPool pool, u32 query) const {
    u64 ticks = 0;
    if (device.getQueryPoolResults(pool, query, 1, sizeof(ticks), &ticks, sizeof(ticks),
                                   vk::QueryResultFlagBits::e64) != vk::Result::eSuccess) {
        return -1.0;
    }
    return base_cpu_ms + double(s64(ticks - base_gpu)) * period_ns / 1e6;
}

void PresentTrace::Report() {
    // The last few may still be on the GPU: they are left for the next report.
    constexpr u64 Pending = 8;
    if (next_row < reported + Pending + 2) {
        return;
    }
    u64 deviation = 0;
#ifdef _WIN32
    // Anew every report: the two clocks drift apart.
    const std::array<vk::CalibratedTimestampInfoEXT, 2> infos{
        vk::CalibratedTimestampInfoEXT{.timeDomain = vk::TimeDomainEXT::eDevice},
        vk::CalibratedTimestampInfoEXT{.timeDomain = vk::TimeDomainEXT::eQueryPerformanceCounter},
    };
    std::array<u64, 2> now{};
    if (device.getCalibratedTimestampsEXT(u32(infos.size()), infos.data(), now.data(),
                                          &deviation) != vk::Result::eSuccess) {
        return;
    }
    // steady_clock counts from the same zero on Windows (libc++ reads this counter), but take
    // the difference instead of relying on it.
    LARGE_INTEGER frequency{}, counter{};
    QueryPerformanceFrequency(&frequency);
    QueryPerformanceCounter(&counter);
    const double steady = Ms(Clock::now());
    base_gpu = now[0];
    base_cpu_ms =
        steady - double(counter.QuadPart - s64(now[1])) * 1000.0 / double(frequency.QuadPart);
#endif

    struct Times {
        const Row* row;
        double done, begin, end; ///< frame finished, blit started and finished, on the GPU
    };
    std::vector<Times> t;
    for (u64 i = reported; i < next_row - Pending; ++i) {
        const Row& row = rows[i % Size];
        const u32 query = u32(i % Size) * 2;
        t.push_back({&row, row.frame ? GpuMs(*frame_pool, u32(row.frame % Size)) : -1.0,
                     GpuMs(*blit_pool, query), GpuMs(*blit_pool, query + 1)});
    }
    reported = next_row - Pending;

    std::vector<double> frame_gap, to_acquire, call, fence, blit_wait, blit, late, held, after_blit;
    u32 early = 0, slow = 0, slow_early = 0;
    double slow_before_blit = 0.0, slow_after_blit = 0.0, slow_call = 0.0, slow_fence = 0.0;
    size_t worst = 0;
    double worst_ms = -1.0;
    std::array<double, 16> presented{};
    for (size_t i = 0; i < t.size(); ++i) {
        const Row& row = *t[i].row;
        const double acquire = Ms(row.acquire), called = Ms(row.called), got = Ms(row.got);
        const double wait = got - acquire;
        early += row.early;
        call.push_back(called - acquire);
        fence.push_back(got - called);
        late.push_back(Ms(row.submit) - Ms(row.due));
        if (t[i].begin >= 0.0 && t[i].end >= 0.0 && t[i].done >= 0.0) {
            // Not before the frame is finished and the blit submitted: the rest is queueing.
            blit_wait.push_back(t[i].begin - std::max(Ms(row.submit), t[i].done));
            blit.push_back(t[i].end - t[i].begin);
        }
        if (row.generated && t[i].done >= 0.0) {
            to_acquire.push_back(acquire - t[i].done);
        }
        double& image = presented[row.image % presented.size()];
        if (image > 0.0) {
            held.push_back(got - image);
        }
        image = Ms(row.presented);
        if (i && t[i - 1].end >= 0.0) {
            if (wait > 1.0) {
                ++slow;
                slow_early += row.early;
                slow_call += called - acquire;
                slow_fence += got - called;
                const double before = std::clamp(t[i - 1].end - acquire, 0.0, wait);
                slow_before_blit += before;
                slow_after_blit += wait - before;
                after_blit.push_back(got - t[i - 1].end);
            }
        }
        if (i && row.frame && t[i].done >= 0.0 && t[i - 1].done >= 0.0 &&
            row.frame == t[i - 1].row->frame + 1) {
            frame_gap.push_back(t[i].done - t[i - 1].done);
        }
        if (wait > worst_ms) {
            worst_ms = wait;
            worst = i;
        }
    }
    std::printf("Present trace: %zu presents, clocks within %.3f ms; ms p50/p95/max:", t.size(),
                double(deviation) / 1e6);
    Print("GPU frame to frame", frame_gap);
    Print("GPU done to acquire", to_acquire);
    Print("acquire call", call);
    Print("acquire fence", fence);
    Print("submit after due", late);
    Print("blit queued on GPU", blit_wait);
    Print("blit", blit);
    Print("image back after its present", held);
    std::printf("\n");
    std::printf("Present trace: %u of %zu acquired early; %u waits over 1 ms (%u of them acquired "
                "early): %.0f ms in the call, %.0f ms on the fence; %.0f ms before the previous "
                "blit finished, %.0f ms after it;",
                early, t.size(), slow, slow_early, slow_call, slow_fence, slow_before_blit,
                slow_after_blit);
    Print("got the image after that blit", after_blit);
    std::printf("\n");
    if (worst_ms < 4.0) {
        return;
    }
    const size_t first = worst > 6 ? worst - 6 : 0;
    const double zero = Ms(t[first].row->acquire);
    std::printf("Present trace: around the longest wait, ms from the first line's acquire:\n"
                "  frame kind image |  queued GPU-done     due | acquire  called     got | submit "
                "presented | blit-on blit-off\n");
    for (size_t i = first; i < std::min(t.size(), worst + 6); ++i) {
        const Row& row = *t[i].row;
        const auto at = [&](double ms) { return ms < 0.0 ? -999.9 : ms - zero; };
        std::printf("  %5llu %s %u%s | %7.1f %7.1f %7.1f | %7.1f %7.1f %7.1f | %7.1f %7.1f | %7.1f "
                    "%7.1f%s\n",
                    static_cast<unsigned long long>(row.frame), row.generated ? "gen " : "real",
                    row.image, row.early ? " early" : "      ", at(Ms(row.queued)), at(t[i].done),
                    at(Ms(row.due)), at(Ms(row.acquire)), at(Ms(row.called)), at(Ms(row.got)),
                    at(Ms(row.submit)), at(Ms(row.presented)), at(t[i].begin), at(t[i].end),
                    i == worst ? "  <<" : "");
    }
}

} // namespace Vulkan
