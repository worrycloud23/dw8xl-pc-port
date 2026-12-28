// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary (SANCTUARY_SHARED_CHECK=1, diagnostics only): does the game rewrite memory shared with
// the GPU (SANCTUARY_SHARED_BUFFERS) before the GPU has finished the submission that reads it?
// Guest fences are written when they are recorded, so nothing stops it. Read-only bindings the GPU
// reads in place are sampled when bound; a thread compares them again until the GPU is done.
// Ranges the GPU writes too are left out (the game is not the only writer there), and ranges over
// 256 KiB are counted apart: a ring holds several frames, a change may be outside what is drawn.
// Ranges a shader writes (the particles) are watched only until the GPU can have started on them:
// a change before that is the game's, and the GPU then works on the wrong data.
#pragma once

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <mutex>
#include <thread>
#include <unordered_map>
#include <vector>
#include <xxhash.h>
#include "common/types.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"

namespace VideoCore {

class SharedCheck {
public:
    static bool Enabled() {
        static const bool enabled = [] {
            const char* env = std::getenv("SANCTUARY_SHARED_CHECK");
            return env && env[0] == '1';
        }();
        return enabled;
    }

    explicit SharedCheck(Vulkan::Scheduler& scheduler_) : scheduler{scheduler_} {
        std::printf("Shared check: on\n");
        thread = std::jthread([this](std::stop_token stop) { Run(stop); });
    }

    enum class Use {
        Copied,  ///< a copy taken when bound: safe
        Read,    ///< read in place
        Written, ///< written by a shader
    };

    /// The recording thread: a binding of shared memory. `host`: its untracked view.
    /// `gpu_pending`: an earlier GPU write into it is not done yet.
    void Note(VAddr address, const u8* host, u64 size, Use use, bool gpu_pending) {
        std::scoped_lock lock{mutex};
        ++uses;
        if (use == Use::Copied) {
            ++copies;
            copied_bytes += size;
            largest_copy = std::max(largest_copy, size);
            return;
        }
        if (use == Use::Written) {
            const u64 tick = scheduler.CurrentTick();
            if (host && size != 0 && !gpu_pending && tick > 2 && samples.size() < MaxSamples) {
                samples.push_back({address, host, size, Hash(host, size), tick, true});
            }
            if (gpu_writes.size() >= 4096) {
                gpu_writes.clear();
            }
            auto& known = gpu_writes[address];
            known = std::max(known, size);
            return;
        }
        ++bindings;
        after_gpu += gpu_pending;
        if (!host || size == 0 || (bindings & 3) != 0 || samples.size() >= MaxSamples) {
            return;
        }
        samples.push_back({address, host, size, Hash(host, size), scheduler.CurrentTick(), false});
    }

private:
    static constexpr size_t MaxSamples = 2048;
    static constexpr u64 LargeRange = 256 * 1024;
    struct Sample {
        VAddr address;
        const u8* host;
        u64 size;
        u64 hash;
        u64 tick;
        bool written;
    };
    struct Count {
        u64 checked{}, rewritten{};
    };

    /// Up to 1 KiB each at the start, the middle and the end.
    static u64 Hash(const u8* host, u64 size) {
        constexpr u64 Part = 1024;
        if (size <= 3 * Part) {
            return XXH3_64bits(host, size);
        }
        const u64 parts[3] = {XXH3_64bits(host, Part), XXH3_64bits(host + size / 2, Part),
                              XXH3_64bits(host + size - Part, Part)};
        return XXH3_64bits(parts, sizeof(parts));
    }

    bool GpuWrites(const Sample& s) const {
        return std::ranges::any_of(gpu_writes, [&](const auto& w) {
            return w.first < s.address + s.size && s.address < w.first + w.second;
        });
    }

    void Run(std::stop_token stop) {
        std::vector<Sample> open;
        auto window = std::chrono::steady_clock::now();
        while (!stop.stop_requested()) {
            {
                std::scoped_lock lock{mutex};
                open.insert(open.end(), samples.begin(), samples.end());
                samples.clear();
            }
            std::erase_if(open, [&](const Sample& s) {
                const bool changed = Hash(s.host, s.size) != s.hash;
                if (s.written) {
                    // The submission before still runs: this one has hardly started; two before:
                    // it has not.
                    const bool started = scheduler.IsFree(s.tick - 1);
                    if (!changed && !started) {
                        return false;
                    }
                    const bool certain = !scheduler.IsFree(s.tick - 2);
                    std::scoped_lock lock{mutex};
                    ++written.checked;
                    if (changed && !started) {
                        ++(certain ? written.rewritten : written_likely);
                    }
                    return true;
                }
                // Asked after the look: not done now means not done when it was read.
                const bool done = scheduler.IsFree(s.tick);
                if (!changed && !done) {
                    return false;
                }
                std::scoped_lock lock{mutex};
                if (GpuWrites(s)) {
                    ++gpu_written;
                    return true;
                }
                Count& count = counts[s.size > LargeRange];
                ++count.checked;
                if (changed && !done) {
                    ++count.rewritten;
                    ++offenders[s.address & ~VAddr{0xffff}];
                }
                return true;
            });
            if (const auto now = std::chrono::steady_clock::now();
                now - window >= std::chrono::seconds(5)) {
                window = now;
                Print();
            }
            std::this_thread::sleep_for(std::chrono::microseconds(500));
        }
    }

    void Print() {
        std::scoped_lock lock{mutex};
        if (uses == 0) {
            return;
        }
        std::printf("Shared use (5 s): %llu bindings; %llu copied (%.1f MB, largest %llu KiB), %llu "
                    "read in place, %llu of them after a GPU write; written by shaders: the game "
                    "refilled %llu of %llu before the GPU started, %llu more likely\n",
                    ull(uses), ull(copies), copied_bytes / 1e6, ull(largest_copy >> 10),
                    ull(bindings), ull(after_gpu), ull(written.rewritten), ull(written.checked),
                    ull(written_likely));
        std::printf("Shared check (5 s): %llu read bindings; rewritten before the GPU was done: "
                    "%llu of %llu samples, over 256 KiB %llu of %llu; %llu also written by the GPU",
                    ull(bindings), ull(counts[0].rewritten), ull(counts[0].checked),
                    ull(counts[1].rewritten), ull(counts[1].checked), ull(gpu_written));
        std::vector<std::pair<VAddr, u64>> top(offenders.begin(), offenders.end());
        std::ranges::sort(top, [](const auto& a, const auto& b) { return a.second > b.second; });
        for (size_t i = 0; i < std::min<size_t>(top.size(), 4); ++i) {
            std::printf("%s %#llx (%llu)", i ? "," : "; most at", ull(top[i].first),
                        ull(top[i].second));
        }
        std::printf("\n");
        uses = copies = copied_bytes = largest_copy = after_gpu = written_likely = 0;
        written = {};
        bindings = gpu_written = 0;
        counts = {};
        offenders.clear();
    }

    static unsigned long long ull(u64 value) {
        return static_cast<unsigned long long>(value);
    }

    Vulkan::Scheduler& scheduler;
    std::mutex mutex; ///< everything below
    std::vector<Sample> samples;
    std::unordered_map<VAddr, u64> gpu_writes; ///< binding start -> size
    std::array<Count, 2> counts{};             ///< up to 256 KiB, over it
    std::unordered_map<VAddr, u64> offenders;  ///< by 64 KiB
    u64 bindings{}, gpu_written{}; ///< reads in place; samples dropped for a GPU write
    u64 uses{}, copies{}, copied_bytes{}, largest_copy{}, after_gpu{};
    Count written;                 ///< ranges shaders write
    u64 written_likely{};
    std::jthread thread; ///< last: ends before the rest
};

} // namespace VideoCore
