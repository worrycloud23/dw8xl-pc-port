// SPDX-License-Identifier: GPL-2.0-or-later
#include "sanctuary_host.h"
#ifdef _WIN32
#include <windows.h>
#endif

namespace SanctuaryHost {
bool RtssRunning() {
#ifdef _WIN32
    // The shared memory RTSS publishes while it runs (what monitoring tools look for).
    if (HANDLE memory = OpenFileMappingA(FILE_MAP_READ, FALSE, "RTSSSharedMemoryV2")) {
        CloseHandle(memory);
        return true;
    }
#endif
    return false;
}
bool ReshadeLoaded() {
#ifdef _WIN32
    return GetModuleHandleW(L"ReShade64.dll") != nullptr || GetModuleHandleW(L"ReShade.dll") != nullptr;
#else
    return false;
#endif
}
} // namespace SanctuaryHost
