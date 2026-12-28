// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary (SANCTUARY_SHARED_BUFFERS): the GPU's writes into memory it shares with the CPU, by
// range, with the submission (timeline tick) that makes them. Until the GPU is past that tick the
// memory does not hold the data yet: the CPU must neither copy nor fill it.
#pragma once

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <iterator>
#include <map>
#include <mutex>
#include "common/types.h"

namespace VideoCore {

class SharedWrites {
public:
    /// The recording thread: work of submission `tick` writes the range. `gpu_tick`: the last
    /// submission known to be done.
    void Note(VAddr begin, u64 size, u64 tick, u64 gpu_tick) {
        if (size == 0) {
            return;
        }
        const VAddr end = begin + size;
        std::scoped_lock lock{mutex};
        if (writes.size() >= 512) {
            std::erase_if(writes, [&](const auto& w) { return w.second.tick <= gpu_tick; });
        }
        // The ranges never overlap: the newest write replaces the older ones under it.
        auto it = FirstOver(begin);
        while (it != writes.end() && it->first < end) {
            const VAddr old_begin = it->first;
            const Write old = it->second;
            it = writes.erase(it);
            if (old_begin < begin) {
                writes.emplace(old_begin, Write{begin, old.tick});
            }
            if (old.end > end) {
                writes.emplace(end, Write{old.end, old.tick});
                break;
            }
        }
        writes.emplace(begin, Write{end, tick});
        lowest.store(std::min(lowest.load(std::memory_order_relaxed), begin),
                     std::memory_order_relaxed);
        highest.store(std::max(highest.load(std::memory_order_relaxed), end),
                      std::memory_order_relaxed);
    }

    /// Any thread: whether a write into the range is recorded and may not be done.
    [[nodiscard]] bool Pending(VAddr begin, u64 size, u64 gpu_tick) {
        const VAddr end = begin + size;
        if (end <= lowest.load(std::memory_order_relaxed) ||
            begin >= highest.load(std::memory_order_relaxed)) {
            return false; // most bindings: no lock
        }
        std::scoped_lock lock{mutex};
        for (auto it = FirstOver(begin); it != writes.end() && it->first < end; ++it) {
            if (it->second.tick > gpu_tick) {
                return true;
            }
        }
        return false;
    }

    [[nodiscard]] std::size_t Size() {
        std::scoped_lock lock{mutex};
        return writes.size();
    }

private:
    struct Write {
        VAddr end;
        u64 tick;
    };

    /// The first range that ends after `address`.
    std::map<VAddr, Write>::iterator FirstOver(VAddr address) {
        auto it = writes.upper_bound(address);
        if (it != writes.begin() && std::prev(it)->second.end > address) {
            --it;
        }
        return it;
    }

    std::mutex mutex;
    std::map<VAddr, Write> writes; ///< by start
    std::atomic<VAddr> lowest{~VAddr{0}}, highest{0}; ///< of all ranges ever noted
};

} // namespace VideoCore
