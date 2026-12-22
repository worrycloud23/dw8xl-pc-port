// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary: helper thread sizing. Counts follow the hardware threads this process may run on
// (the affinity mask, so `taskset` can emulate a Steam Deck), and speculative helpers run as
// SCHED_IDLE: they use cores the game leaves idle and never take time from its threads.

#pragma once

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <thread>
#ifdef _WIN32
#include <bit>
#include <vector>
#include <windows.h>
#else
#include <sched.h>
#include <sys/resource.h>
#include <unistd.h>
#endif

namespace SanctuaryThreads {
#ifdef _WIN32
/// Hardware threads available to the process (its affinity mask).
inline unsigned Available() {
    DWORD_PTR process = 0, system = 0;
    if (GetProcessAffinityMask(GetCurrentProcess(), &process, &system) && process) {
        return std::max(1, std::popcount(static_cast<unsigned long long>(process)));
    }
    return std::max(1u, std::thread::hardware_concurrency());
}

/// The calling thread only runs when cores are otherwise idle (lowest Windows priority).
inline void MakeBackground() {
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_IDLE);
}

/// CPU set ids of the performance cores of a hybrid CPU (Intel P and E cores); empty when all
/// cores are of one class or Windows does not tell. The functions are looked up at run time:
/// Windows before 10 lacks them.
inline const std::vector<ULONG>& PerformanceCpuSets() {
    static const std::vector<ULONG> sets = [] {
        std::vector<ULONG> ids;
        using GetInfo = BOOL(WINAPI*)(PSYSTEM_CPU_SET_INFORMATION, ULONG, PULONG, HANDLE, ULONG);
        const auto get_info = reinterpret_cast<GetInfo>(reinterpret_cast<void*>(
            GetProcAddress(GetModuleHandleA("kernel32.dll"), "GetSystemCpuSetInformation")));
        ULONG size = 0;
        if (!get_info) {
            return ids;
        }
        get_info(nullptr, 0, &size, GetCurrentProcess(), 0);
        std::vector<unsigned char> buffer(size);
        if (!size || !get_info(reinterpret_cast<PSYSTEM_CPU_SET_INFORMATION>(buffer.data()), size,
                               &size, GetCurrentProcess(), 0)) {
            return ids;
        }
        const auto each = [&](auto&& visit) {
            for (ULONG at = 0; at < size;) {
                const auto* info =
                    reinterpret_cast<const SYSTEM_CPU_SET_INFORMATION*>(buffer.data() + at);
                if (!info->Size) {
                    break;
                }
                if (info->Type == CpuSetInformation) {
                    visit(info->CpuSet);
                }
                at += info->Size;
            }
        };
        unsigned lowest = 255, highest = 0;
        each([&](const auto& cpu) {
            lowest = std::min<unsigned>(lowest, cpu.EfficiencyClass);
            highest = std::max<unsigned>(highest, cpu.EfficiencyClass);
        });
        if (lowest < highest) {
            each([&](const auto& cpu) {
                if (cpu.EfficiencyClass == highest) {
                    ids.push_back(cpu.Id);
                }
            });
        }
        return ids;
    }();
    return sets;
}

/// GitHub #42 (testing), SANCTUARY_PREFER_PCORES=1: the calling thread, one that limits the frame
/// rate, prefers the performance cores of a hybrid CPU. A preference (CPU sets), not an affinity
/// mask: Windows may still place it elsewhere.
inline void PreferPerformanceCores(const char* name) {
    static const bool enabled = [] {
        const char* env = std::getenv("SANCTUARY_PREFER_PCORES");
        return env && *env == '1';
    }();
    if (!enabled) {
        return;
    }
    const auto& sets = PerformanceCpuSets();
    if (sets.empty()) {
        std::printf("CPU: %s: no separate performance cores, left to Windows\n", name);
        return;
    }
    using SetSets = BOOL(WINAPI*)(HANDLE, const ULONG*, ULONG);
    const auto set_sets = reinterpret_cast<SetSets>(reinterpret_cast<void*>(
        GetProcAddress(GetModuleHandleA("kernel32.dll"), "SetThreadSelectedCpuSets")));
    const bool ok =
        set_sets && set_sets(GetCurrentThread(), sets.data(), static_cast<ULONG>(sets.size()));
    std::printf("CPU: %s prefers the performance cores (%zu hardware threads)%s\n", name,
                sets.size(), ok ? "" : ": refused by Windows");
}
#else

/// Hardware threads available to the process.
inline unsigned Available() {
    cpu_set_t set;
    CPU_ZERO(&set);
    if (sched_getaffinity(0, sizeof(set), &set) == 0) {
        return std::max(1, CPU_COUNT(&set));
    }
    return std::max(1u, std::thread::hardware_concurrency());
}

/// The calling thread only runs on otherwise idle cores (falls back to the lowest nice level).
inline void MakeBackground() {
    sched_param param{};
    if (sched_setscheduler(0, SCHED_IDLE, &param) != 0) {
        setpriority(PRIO_PROCESS, static_cast<id_t>(gettid()), 19);
    }
}

/// Windows only (see above).
inline void PreferPerformanceCores(const char*) {}
#endif

} // namespace SanctuaryThreads
