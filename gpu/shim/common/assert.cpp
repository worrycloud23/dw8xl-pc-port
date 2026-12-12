// sanctuary: GPU-side assertion failures stop the port with exit code 23.
#include <cstdio>
#include <cstdlib>
#include <stdexcept>
#include "common/assert.h"
#include "common/logging/log.h"
#ifdef _WIN32
#include <windows.h>
#endif

void assert_fail_impl() {
    std::fflush(stdout);
    std::fputs("STOP: GPU library assertion failed (see GPU log above)\n", stderr);
#ifdef _WIN32
    // The assertion's caller (GitHub #32: which thread decoded which shader): offsets into the
    // runtime, for llvm-symbolizer with the same build.
    void* frames[24];
    const USHORT count = RtlCaptureStackBackTrace(1, 24, frames, nullptr);
    const auto base = reinterpret_cast<uintptr_t>(GetModuleHandleA(nullptr));
    std::fprintf(stderr, "  thread %lu\n", GetCurrentThreadId());
    for (USHORT i = 0; i < count; ++i) {
        const auto at = reinterpret_cast<uintptr_t>(frames[i]);
        HMODULE module = nullptr;
        GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                               GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           reinterpret_cast<LPCSTR>(at), &module);
        if (module == GetModuleHandleA(nullptr)) {
            std::fprintf(stderr, "  #%u dw8xl-runtime.exe+%#llx\n", i,
                         static_cast<unsigned long long>(at - base));
        } else {
            std::fprintf(stderr, "  #%u %p\n", i, frames[i]);
        }
    }
    std::fflush(stderr);
#endif
    std::_Exit(23);
}

[[noreturn]] void unreachable_impl() {
    assert_fail_impl();
    throw std::runtime_error("Unreachable code");
}

void assert_fail_debug_msg(const char* msg) {
    LOG_CRITICAL(Debug, "Assertion Failed!\n{}", msg);
    assert_fail_impl();
}
