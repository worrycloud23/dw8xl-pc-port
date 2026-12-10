// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary (GitHub #17): which step of a rare long stall took the time. Battles stall for 0.2 to
// 1.2 s with all of it in stage B's "begin rendering" bucket, no image created or uploaded. The
// laps of one call on this thread are kept; End() prints them only when the whole call took longer
// than its threshold, so a normal call costs a few TSC reads, and nothing without
// SANCTUARY_FRAME_STATS.

#pragma once

#include <array>
#include <cstdio>
#include <string>

#include <fmt/format.h>

#include "common/types.h"
#include "video_core/renderer_vulkan/vk_cpu_profile.h"

namespace Vulkan {

class SlowLaps {
public:
    static void Start() {
        if (!CpuProfile::Enabled()) {
            return;
        }
        auto& s = State();
        s.start = s.last = __rdtsc();
        s.count = 0;
    }

    /// Charges the time since Start or the previous lap to `name`; `address` (a guest image
    /// address, 0 for none) is printed with it.
    static void Lap(const char* name, u64 address = 0) {
        auto& s = State();
        if (!s.start) {
            return;
        }
        const u64 now = __rdtsc();
        if (s.count < s.laps.size()) {
            s.laps[s.count++] = {name, address, now - s.last};
        }
        s.last = now;
    }

    /// Prints the laps of at least 0.5 ms when the call took `threshold_ms` or more (100 lines at
    /// most per thread).
    static void End(const char* what, double threshold_ms) {
        auto& s = State();
        if (!s.start) {
            return;
        }
        const double cycles_per_ms = CpuProfile::CyclesPerMs();
        const double total = double(__rdtsc() - s.start) / cycles_per_ms;
        s.start = 0;
        if (total < threshold_ms || s.printed >= 100) {
            return;
        }
        ++s.printed;
        std::string line = fmt::format("Slow {}: {:.1f} ms;", what, total);
        for (u32 i = 0; i < s.count; ++i) {
            const double ms = double(s.laps[i].cycles) / cycles_per_ms;
            if (ms < 0.5) {
                continue;
            }
            line += fmt::format(" {} {:.1f}", s.laps[i].name, ms);
            if (s.laps[i].address) {
                line += fmt::format(" ({:#x})", s.laps[i].address);
            }
            line += ',';
        }
        line.back() = '\n';
        std::fputs(line.c_str(), stdout);
    }

private:
    struct Entry {
        const char* name;
        u64 address;
        u64 cycles;
    };
    struct ThreadState {
        u64 start = 0;
        u64 last = 0;
        u32 count = 0;
        u32 printed = 0;
        std::array<Entry, 32> laps{};
    };
    static ThreadState& State() {
        static thread_local ThreadState state;
        return state;
    }
};

} // namespace Vulkan
