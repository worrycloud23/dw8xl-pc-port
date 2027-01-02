// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <chrono>
#include <array>
#include <map>
#include <mutex>
#include <unordered_map>
#include <algorithm>
#include <bit>
#include <cstdio>
#include <cstdlib>
#include <magic_enum/magic_enum.hpp>
#include "sanctuary_copy.h"
#include "sanctuary_settings.h"
#include "sanctuary_toggles.h"
#include "common/alignment.h"
#include "core/memory.h"
#include "video_core/amdgpu/liverpool.h"
#include "video_core/buffer_cache/buffer.h"
#include "video_core/buffer_cache/buffer_cache.h"
#include "video_core/buffer_cache/shared_check.h"
#include "video_core/buffer_cache/memory_tracker.h"
#include "video_core/renderer_vulkan/vk_checkpoints.h"
#include "video_core/renderer_vulkan/vk_graphics_pipeline.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_runtime.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "video_core/renderer_vulkan/vk_wait_diagnostics.h"
#include "video_core/texture_cache/texture_cache.h"

#include <vk_mem_alloc.h>

namespace VideoCore {

static constexpr size_t GDS_BUFFER_SIZE = 64_KB;
static constexpr size_t STREAM_BUFFER_SIZE = 128_MB;
static constexpr size_t LOW_VRAM_STREAM_BUFFER_SIZE = 64_MB;

static size_t InitialStreamBufferSize(const Vulkan::Instance& instance) {
    constexpr u64 LowVramAutoThreshold = 4600ull << 20;
    const int lv = SanctuarySettings::Get().low_vram.load(std::memory_order_relaxed);
    const u64 budget = instance.GetTotalMemoryBudget();
    const bool is_low_vram = (lv == 2) || (lv == 0 && budget > 0 && budget <= LowVramAutoThreshold);
    if (is_low_vram) {
        std::printf("GPU: using reduced 64 MiB stream buffer for low-VRAM mode\n");
        return LOW_VRAM_STREAM_BUFFER_SIZE;
    }
    return STREAM_BUFFER_SIZE;
}

static constexpr auto ARENA_USAGE =
    vk::BufferUsageFlagBits::eTransferSrc | vk::BufferUsageFlagBits::eTransferDst |
    vk::BufferUsageFlagBits::eUniformBuffer | vk::BufferUsageFlagBits::eStorageBuffer |
    vk::BufferUsageFlagBits::eIndexBuffer | vk::BufferUsageFlagBits::eVertexBuffer |
    vk::BufferUsageFlagBits::eIndirectBuffer | vk::BufferUsageFlagBits::eShaderDeviceAddress;

std::optional<u32> FindMemoryType(const vk::PhysicalDeviceMemoryProperties& properties,
                                  vk::MemoryPropertyFlags wanted, u32 memory_type_bits) {
    for (u32 i = 0; i < properties.memoryTypeCount; ++i) {
        if (((memory_type_bits >> i) & 1) == 0) {
            continue;
        }
        const auto flags = properties.memoryTypes[i].propertyFlags;
        if ((flags & wanted) == wanted) {
            return i;
        }
    }
    return std::nullopt;
}

BufferCache::BufferCache(const Vulkan::Instance& instance_, Vulkan::Scheduler& scheduler_,
                         Vulkan::Runtime& runtime_, AmdGpu::Liverpool* liverpool_,
                         TextureCache& texture_cache_, PageManager& tracker)
    : instance{instance_}, scheduler{scheduler_}, runtime{runtime_},
      staging_pool{runtime_.GetStagingPool()}, liverpool{liverpool_},
      memory{Core::Memory::Instance()}, texture_cache{texture_cache_},
      memory_tracker{std::make_unique<MemoryTracker>(tracker)},
      stream_buffer{instance, scheduler, MemoryType::Stream, InitialStreamBufferSize(instance)},
      gds_buffer{instance, 0, GDS_BUFFER_SIZE, MemoryType::Stream, "GDS Buffer"},
      memory_semaphore{instance} {
    // Read here, not from texture_cache: the Rasterizer constructs this cache first.
    hot_readbacks = [] {
        const char* deferred = std::getenv("SANCTUARY_DEFERRED_READBACK");
        const char* v = std::getenv("SANCTUARY_BUFFER_READBACK");
        return deferred && deferred[0] == '1' && (!v || v[0] != '0');
    }();
    shared_buffers = [this] {
        const char* v = std::getenv("SANCTUARY_SHARED_BUFFERS");
        if (!v || v[0] != '1') {
            return false;
        }
        if (!instance.IsExternalMemoryHostSupported()) {
            std::printf("GPU: shared buffers off: VK_EXT_external_memory_host unavailable\n");
            return false;
        }
        std::printf("GPU: shared buffers on\n");
        return true;
    }();
    shared_copies = [] {
        const char* v = std::getenv("SANCTUARY_SHARED_COPY");
        const bool on = !v || v[0] != '0';
        if (!on) {
            std::printf("GPU: shared memory read in place (SANCTUARY_SHARED_COPY=0)\n");
        }
        return on;
    }();
    while (arena_page_bits > MIN_ARENA_PAGE_BITS &&
           (u64{2} << arena_page_bits) > instance.GetMaxBufferSize()) {
        --arena_page_bits;
    }
    arena_page_size = u64{1} << arena_page_bits;
    num_arena_pages = u64{1} << (ADDRESS_SPACE_BITS - arena_page_bits);
    if (arena_page_bits != MAX_ARENA_PAGE_BITS) {
        LOG_INFO(Render_Vulkan, "Buffer arenas of {} MiB (driver buffer limit {} MiB)",
                 arena_page_size >> 20, instance.GetMaxBufferSize() >> 20);
    }
    const vk::BufferCreateInfo probe_ci = {
        .flags =
            vk::BufferCreateFlagBits::eSparseBinding | vk::BufferCreateFlagBits::eSparseResidency,
        .size = arena_page_size,
        .usage = ARENA_USAGE | (GuestBufferUsage(instance) & ~AllFlags),
        .sharingMode = vk::SharingMode::eExclusive,
    };
    const vk::DeviceBufferMemoryRequirements req_info = {
        .pCreateInfo = &probe_ci,
    };
    const auto device = instance.GetDevice();
    const auto reqs = device.getBufferMemoryRequirements(req_info).memoryRequirements;
    block_size = Common::AlignUp(std::max<u64>(reqs.alignment, MIN_BLOCK_SIZE), reqs.alignment);
    ASSERT_MSG(std::popcount(block_size) == 1, "Sparse block size {} is not a power of 2",
               block_size);
    block_shift = std::bit_width(block_size) - 1;
    blocks_per_arena_page = arena_page_size / block_size;
    blocks_per_arena_page_shift = arena_page_bits - block_shift;
    arena_memory_type_index =
        FindMemoryType(instance.GetMemoryProperties(), vk::MemoryPropertyFlagBits::eDeviceLocal,
                       reqs.memoryTypeBits)
            .value();
    {
        const auto& props = instance.GetMemoryProperties();
        for (u32 i = 0; i < props.memoryTypeCount; ++i) {
            const auto heap = props.memoryTypes[i].heapIndex;
            if (((reqs.memoryTypeBits >> i) & 1) &&
                !(props.memoryHeaps[heap].flags & vk::MemoryHeapFlagBits::eDeviceLocal)) {
                arena_fallback_memory_type_index = i;
                break;
            }
        }
    }
    // sanctuary (GitHub #61): SANCTUARY_ARENA_SYSTEM_MEMORY=1 keeps the buffer arenas (guest
    // memory the GPU reads, ~400 MiB in the world, never freed) in system memory, for cards with
    // little VRAM. Not the default: on a discrete card every vertex, index and constant read then
    // crosses the bus. Measured only on an integrated GPU, where both are the same RAM.
    if (const char* env = std::getenv("SANCTUARY_ARENA_SYSTEM_MEMORY"); env && *env == '1') {
        if (arena_fallback_memory_type_index.has_value()) {
            arena_memory_type_index = *arena_fallback_memory_type_index;
            arena_fallback_memory_type_index.reset();
            std::printf("GPU: buffer arenas in system memory (memory type %u)\n",
                        arena_memory_type_index);
        }
    }

    bda_pagetable_max_blocks = blocks_per_arena_page * num_arena_pages;
    fault_manager = std::make_unique<FaultManager>(instance, scheduler, *this, block_shift,
                                                   bda_pagetable_max_blocks);
    // sanctuary (GitHub #61): the table used to cover the whole 40-bit space from the start
    // (128 MiB of VRAM with 64 KiB blocks, 512 MiB with 16 KiB ones). It now starts with one arena
    // page and grows to the highest block the game makes resident (EnsureResident).
    GrowBdaPageTable(blocks_per_arena_page);
}

void BufferCache::GrowBdaPageTable(u64 end_block) {
    if (end_block <= bda_pagetable_blocks) {
        return;
    }
    // Whole arena pages, and at least half again the current size: few regrowths.
    u64 blocks = Common::AlignUp(end_block, u64{blocks_per_arena_page});
    blocks = std::max(blocks, bda_pagetable_blocks + bda_pagetable_blocks / 2);
    blocks = std::min(Common::AlignUp(blocks, u64{blocks_per_arena_page}), bda_pagetable_max_blocks);
    ASSERT(blocks >= end_block);
    const u64 old_size = bda_pagetable_blocks * sizeof(vk::DeviceAddress);
    const u64 new_size = blocks * sizeof(vk::DeviceAddress);
    auto table = std::make_unique<Buffer>(instance, 0, new_size, MemoryType::DeviceLocal,
                                          "BDA Page Table Buffer");
    if (old_size != 0) {
        const vk::BufferCopy copy{0, 0, old_size};
        runtime.CopyBuffer(bda_pagetable_buffer.get(), table.get(), {&copy, 1});
    }
    runtime.FillBuffer(table.get(), old_size, new_size - old_size, 0u);
    if (bda_pagetable_buffer) {
        // Command buffers not yet executed still bind the old table.
        scheduler.DeferOperation([old = std::move(bda_pagetable_buffer)] {});
    }
    bda_pagetable_buffer = std::move(table);
    bda_pagetable_blocks = blocks;
    LOG_INFO(Render_Vulkan, "BDA page table: {} KiB, guest memory below {:#x}", new_size >> 10,
             blocks << block_shift);
}

BufferCache::~BufferCache() = default;

void BufferCache::InvalidateMemory(VAddr device_addr, u64 size, bool assume_locks) {
    memory_tracker->InvalidateRegion(device_addr, size, [this, device_addr, size, assume_locks] {
        ReadMemory(device_addr, size, true, assume_locks);
    });
}

// sanctuary: the game fills its per-frame buffers (constants, skinning output) sequentially and
// every 4 KiB page cost a protection fault (~110k/s in the test scene, a fifth of each
// render worker's time in the kernel). A fault unprotects the aligned window around it instead;
// pages marked CPU-modified without being written only cost an upload when bound.
// Item: context = BufferCache, source = guest address, destination = host pointer, size,
// extra = the Buffer whose mapping holds the destination (flushed after the copy).
void BufferCache::RunGuestCopy(const SanctuaryCopy::Item& item) {
    auto* cache = static_cast<BufferCache*>(item.context);
    auto* dst = reinterpret_cast<u8*>(item.destination);
    cache->memory->CopySparseMemory(item.source, dst, item.size);
    auto* buffer = reinterpret_cast<Buffer*>(item.extra);
    buffer->Flush(dst - buffer->mapped_data.data(), item.size);
}

// Small guest copies run on the recording thread (it spins for work: no wakeup, and it is
// idle most of the time); PoolSmallCopies (toggle 524288) batches them for the copy threads.
void BufferCache::SmallGuestCopy(const SanctuaryCopy::Item& item) {
    if (scheduler.IsRecordingDeferred() && !SanctuaryToggle::Disabled(SanctuaryToggle::PoolSmallCopies)) {
        scheduler.RecordHostCopy([item] { item.run(item); });
        return;
    }
    SanctuaryCopy::QueueCopy(item);
}

// Window size: 64 KiB. Each page the window unprotects counts as CPU-modified, so every binding
// over it re-uploads it and stage B re-protects it (mprotect, TLB shootdown). Uncapped 480p walk
// in New Tristram (2026-11-16): 64 KiB 136-137 FPS, 32 KiB 133, 128 KiB 131, 256 KiB 118-123:
// more faults (~23k/s vs ~18k/s) but far less re-upload and re-protect work on stage B.
void BufferCache::ExtendWriteFault(VAddr device_addr) {
    static const u64 window = [] {
        const char* env = std::getenv("SANCTUARY_FAULT_WINDOW");
        const u64 kib = env ? std::strtoull(env, nullptr, 10) : 64;
        return std::bit_ceil(std::clamp<u64>(kib, 4, 1024)) * 1024;
    }();
    if (window <= TRACKER_BYTES_PER_PAGE || SanctuaryToggle::Disabled(SanctuaryToggle::FaultWindow)) {
        return;
    }
    memory_tracker->ExtendWriteFault(Common::AlignDown(device_addr, window), window);
}

namespace {
// sanctuary (SANCTUARY_PERF_DIAG): CPU writes that hit GPU-written buffer memory. Each one waits
// for the GPU and downloads the window around it (ReadMemory), so a game that keeps writing
// next to a shader's output stalls every frame (DW8XL's fire event: ~80 a frame, 4 FPS).
// Every 5 s: the busiest written pages, and the GPU-written bindings that cover them.
struct GpuWriteHits {
    struct Hit {
        u64 count{}, bytes{};
    };
    struct Binding {
        u64 size{}, binds{}, writer{};
    };
    std::mutex mutex;
    std::unordered_map<VAddr, Hit> pages;          // 4 KiB page of the CPU write
    std::unordered_map<VAddr, Binding> bindings;   // GPU-written binding, by start address
    struct Site {
        u64 code{}, count{};
    };
    std::unordered_map<VAddr, std::unordered_map<u64, Site>> sites; // page -> caller -> code, count
    std::chrono::steady_clock::time_point window = std::chrono::steady_clock::now();
};
GpuWriteHits& WriteHits() {
    static GpuWriteHits hits;
    return hits;
}
void ReportWriteHits() {
    auto& h = WriteHits();
    const auto now = std::chrono::steady_clock::now();
    if (now - h.window < std::chrono::seconds(5)) {
        return;
    }
    h.window = now;
    if (h.pages.empty()) {
        h.bindings.clear();
        h.sites.clear();
        return;
    }
    std::vector<std::pair<VAddr, GpuWriteHits::Hit>> pages(h.pages.begin(), h.pages.end());
    std::ranges::sort(pages, std::greater{}, [](const auto& p) { return p.second.count; });
    u64 total = 0, bytes = 0;
    for (const auto& [page, hit] : pages) {
        total += hit.count;
        bytes += hit.bytes;
    }
    std::printf("CPU writes on GPU-written buffers: %llu in 5 s, %.1f MB downloaded\n",
                static_cast<unsigned long long>(total), bytes / 1e6);
    for (size_t i = 0; i < pages.size() && i < 8; ++i) {
        const auto& [page, hit] = pages[i];
        std::printf("  page %#llx: %llu writes, %.1f MB", static_cast<unsigned long long>(page),
                    static_cast<unsigned long long>(hit.count), hit.bytes / 1e6);
        int shown = 0;
        for (const auto& [start, binding] : h.bindings) {
            if (start < page + 0x1000 && page < start + binding.size && shown++ < 2) {
                std::printf("; in GPU-written binding %#llx +%#llx (%llu binds, by %s %#llx)",
                            static_cast<unsigned long long>(start),
                            static_cast<unsigned long long>(binding.size),
                            static_cast<unsigned long long>(binding.binds),
                            binding.writer == 1 ? "DMA fill" : binding.writer == 2 ? "DMA copy" : "shader",
                            static_cast<unsigned long long>(binding.writer));
            }
        }
        if (!shown) {
            std::printf("; no GPU-written binding in these 5 s");
        }
        if (const auto it = h.sites.find(page); it != h.sites.end()) {
            std::vector<std::pair<u64, GpuWriteHits::Site>> sites(it->second.begin(), it->second.end());
            std::ranges::sort(sites, std::greater{}, [](const auto& s) { return s.second.count; });
            std::printf("; written by");
            for (size_t j = 0; j < sites.size() && j < 3; ++j) {
                std::printf(" %#llx <- %#llx (%llu)", static_cast<unsigned long long>(sites[j].second.code),
                            static_cast<unsigned long long>(sites[j].first),
                            static_cast<unsigned long long>(sites[j].second.count));
            }
        }
        std::printf("\n");
    }
    std::fflush(stdout);
    h.pages.clear();
    h.bindings.clear();
    h.sites.clear();
}
thread_local u64 gpu_writer_tag = 0;
void NoteGpuWrittenBinding(VAddr address, u64 size) {
    auto& h = WriteHits();
    std::scoped_lock lock{h.mutex};
    auto& binding = h.bindings[address];
    binding.size = std::max(binding.size, size);
    ++binding.binds;
    if (gpu_writer_tag) {
        binding.writer = gpu_writer_tag;
    }
}
void NoteCpuWriteHit(VAddr address, u64 downloaded) {
    auto& h = WriteHits();
    std::scoped_lock lock{h.mutex};
    auto& hit = h.pages[address & ~VAddr{0xfff}];
    ++hit.count;
    hit.bytes += downloaded;
    ReportWriteHits();
}
} // namespace

void SetGpuWriterTag(u64 tag) {
    gpu_writer_tag = tag;
}

bool WriteFaultSitesWanted() {
    return Vulkan::WaitDiagnostics::Enabled();
}

void NoteWriteFaultSite(VAddr address, u64 code, u64 caller) {
    auto& h = WriteHits();
    std::scoped_lock lock{h.mutex};
    auto& site = h.sites[address & ~VAddr{0xfff}][caller];
    site.code = code;
    ++site.count;
}

void BufferCache::ReadMemory(VAddr device_addr, u64 size, bool is_write, bool assume_locks) {
    const auto flush_request = [this, device_addr, size, is_write] {
        const u32 first_block = device_addr >> block_shift;
        const u32 last_block = (device_addr + size - 1) >> block_shift;
        const auto* arena = GetArena(first_block, last_block);

        // GPU-modified ranges come as many small scattered islands,
        // so the download is widened to a window around the request.
        // sanctuary: SANCTUARY_FAULT_DOWNLOAD_KB sets the window (default 512 KiB). Each such
        // download waits for the GPU; DW8XL's fire event refills ~40 particle buffers a frame
        // that a compute shader wrote, spread over ~12 MiB: one wide download instead of a
        // GPU wait per buffer (only GPU-modified bytes are copied, whatever the window).
        static const u64 WindowSize = [] {
            const char* env = std::getenv("SANCTUARY_FAULT_DOWNLOAD_KB");
            const u64 kib = env ? std::strtoull(env, nullptr, 10) : 512;
            return std::bit_ceil(std::clamp<u64>(kib, 64, 256 * 1024)) * 1024;
        }();
        const VAddr arena_end = arena->cpu_addr + arena->size_bytes;
        const VAddr window_start =
            std::max<VAddr>(Common::AlignDown(device_addr, WindowSize), arena->cpu_addr);
        const VAddr window_end = std::min<VAddr>(
            std::max<VAddr>(window_start + WindowSize, device_addr + size), arena_end);
        const u64 downloaded = DownloadMemory(arena, window_start, window_end - window_start);
        if (is_write && downloaded && Vulkan::WaitDiagnostics::Enabled()) {
            NoteCpuWriteHit(device_addr, downloaded);
        }
        if (is_write && downloaded && (hot_readbacks || shared_buffers)) {
            NoteHotCpuWrite(device_addr);
        }
        if (is_write) {
            memory_tracker->MarkRegionAsCpuModified(device_addr, size);
        }
    };
    if (assume_locks) {
        flush_request();
    } else {
        liverpool->SendCommand<true>(std::move(flush_request));
    }
}

void BufferCache::NoteGpuWrite(VAddr address, u64 size) {
    if (size > 4_MB) {
        return;
    }
    std::scoped_lock lock{hot_mutex};
    if (recent_gpu_writes.size() >= 8192) {
        recent_gpu_writes.clear();
    }
    auto& known = recent_gpu_writes[address];
    known = std::max(known, size);
    if (has_hot_ranges.load(std::memory_order_relaxed)) {
        if (const auto it = hot_ranges.find(address); it != hot_ranges.end()) {
            it->second.written = true;
            it->second.size = std::max(it->second.size, size);
        }
    }
}

void BufferCache::NoteHotCpuWrite(VAddr address) {
    std::scoped_lock lock{hot_mutex};
    const auto until = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    // Page granularity, as the tracking: the write often lands just before the binding.
    const VAddr page = address & ~VAddr{0xfff};
    for (const auto& [start, size] : recent_gpu_writes) {
        if (start < page + 0x1000 && page < start + size) {
            if (shared_buffers) {
                share_requests.emplace_back(start, size);
                continue;
            }
            auto& hot = hot_ranges[start];
            hot.size = std::max(hot.size, size);
            hot.until = until;
        }
    }
    has_hot_ranges.store(!hot_ranges.empty() || !share_requests.empty(),
                         std::memory_order_relaxed);
}

void BufferCache::RecordHotReadbacks() {
    if (!has_hot_ranges.load(std::memory_order_relaxed)) {
        return;
    }
    if (shared_buffers) {
        std::vector<std::pair<VAddr, u64>> requests;
        {
            std::scoped_lock lock{hot_mutex};
            requests.swap(share_requests);
        }
        for (const auto& [address, size] : requests) {
            if (!SharedBinding(address, size)) {
                MakeShared(address, size);
            }
        }
    }
    boost::container::small_vector<std::pair<VAddr, u64>, 64> ranges;
    {
        std::scoped_lock lock{hot_mutex};
        const auto now = std::chrono::steady_clock::now();
        for (auto it = hot_ranges.begin(); it != hot_ranges.end();) {
            if (now > it->second.until) {
                it = hot_ranges.erase(it);
                continue;
            }
            if (it->second.written) {
                it->second.written = false;
                ranges.emplace_back(it->first, it->second.size);
            }
            ++it;
        }
        has_hot_ranges.store(!hot_ranges.empty() || !share_requests.empty(),
                             std::memory_order_relaxed);
    }
    bool queued = false;
    for (const auto& [address, size] : ranges) {
        if (!IsRegionGpuModified(address, size)) {
            continue;
        }
        const auto* arena = GetArena(address >> block_shift, (address + size - 1) >> block_shift);
        const auto staging = staging_pool.Request(size, MemoryType::HostCached, 16, true);
        const vk::BufferCopy copy{
            .srcOffset = address - arena->cpu_addr,
            .dstOffset = staging.offset,
            .size = size,
        };
        runtime.CopyBuffer(arena, staging.buffer, std::span{&copy, 1});
        // Watched (write-protected) from here until the copy is in guest memory: a CPU write
        // before that waits for this copy only (TextureCache::ResolveReadbacks), then goes on.
        if (!texture_cache.QueueBufferReadback(address, size, staging)) {
            staging_pool.FreeDeferred(staging);
            continue;
        }
        gpu_modified_ranges.Subtract(address, size);
        memory_tracker->UnmarkRegionAsGpuModified(address, size);
        queued = true;
        if (Vulkan::WaitDiagnostics::Enabled()) {
            static u64 count = 0, bytes = 0;
            static auto window = std::chrono::steady_clock::now();
            ++count;
            bytes += size;
            if (const auto now = std::chrono::steady_clock::now();
                now - window >= std::chrono::seconds(5)) {
                std::printf("Buffer readbacks: %llu in 5 s, %.1f MB, %zu hot ranges\n",
                            static_cast<unsigned long long>(count), bytes / 1e6, hot_ranges.size());
                count = bytes = 0;
                window = now;
            }
        }
    }
    // Submitted now: a copy completes with the work before it, not with the rest of the frame
    // recorded after it (the CPU's next write would wait for that). SANCTUARY_BUFFER_READBACK_FLUSH=0: off.
    static const bool flush = [] {
        const char* v = std::getenv("SANCTUARY_BUFFER_READBACK_FLUSH");
        return !v || v[0] != '0';
    }();
    if (queued && flush) {
        scheduler.Flush();
    }
}

std::vector<u8> BufferCache::DebugRead(VAddr device_addr, u32 size) {
    const auto [buffer, offset] = ObtainBuffer(device_addr, size, false);
    const auto staging = staging_pool.Request(size, VideoCore::MemoryType::HostCached);
    const vk::BufferCopy copy{.srcOffset = offset, .dstOffset = staging.offset, .size = size};
    runtime.CopyBuffer(buffer, staging.buffer, std::span{&copy, 1});
    scheduler.Finish();
    staging.buffer->Invalidate(staging.offset, size);
    return {staging.mapped, staging.mapped + size};
}

u64 BufferCache::DownloadMemory(const Buffer* arena, VAddr device_addr, u64 size) {
    boost::container::small_vector<vk::BufferCopy, 1> copies;
    u64 total_size_bytes = 0;
    const VAddr arena_base = arena->cpu_addr;
    memory_tracker->ForEachDownloadRange<false>(device_addr, size, [&](u64 address, u64 size) {
        const auto add_download = [&](VAddr start, VAddr end) {
            const u64 new_offset = start - arena_base;
            const u64 new_size = end - start;
            copies.push_back(vk::BufferCopy{
                .srcOffset = new_offset,
                .dstOffset = total_size_bytes,
                .size = new_size,
            });
            // Align up to avoid cache conflicts
            constexpr u64 align = 64ULL;
            constexpr u64 mask = ~(align - 1ULL);
            total_size_bytes += (new_size + align - 1) & mask;
        };
        gpu_modified_ranges.ForEachInRange(address, size, add_download);
        gpu_modified_ranges.Subtract(address, size);
    });
    if (total_size_bytes == 0) {
        return 0;
    }
    const auto download = staging_pool.Request(total_size_bytes, VideoCore::MemoryType::HostCached);
    for (auto& copy : copies) {
        copy.dstOffset += download.offset;
    }
    runtime.CopyBuffer(arena, download.buffer, copies);
    scheduler.Finish();

    download.buffer->Invalidate(download.offset, download.size);
    for (const auto& copy : copies) {
        auto* dst_addr = std::bit_cast<u8*>(arena_base + copy.srcOffset);
        memory->TryWriteBacking(dst_addr, download.mapped + (copy.dstOffset - download.offset),
                                copy.size);
    }
    memory_tracker->UnmarkRegionAsGpuModified(device_addr, size);
    return total_size_bytes;
}

namespace {
// sanctuary: SANCTUARY_BUFFER_STATS=1 — how buffer bindings reach the GPU, by guest region (256 MiB),
// printed every 5 s: small read-only copies into the stream buffer, arena bindings, and the
// bytes those re-upload after CPU writes. Input for engine-level short paths.
struct BufferStats {
    struct Region {
        u64 stream_count{}, stream_bytes{}, arena_count{}, arena_bytes{}, upload_bytes{};
    };
    std::map<u64, Region> regions;
    /// Hot window: frame of the last binding per 64 KiB block, and the distribution of the
    /// frames between uses (1, 2, 3, 4, 5-8, 9-16, 17+): the ring's reuse distance.
    std::unordered_map<u64, u64> last_use;
    std::array<u64, 7> reuse{};
    std::chrono::steady_clock::time_point window = std::chrono::steady_clock::now();
    u64 calls = 0;
};
/// 256 MiB regions; 1 MiB inside the hot 0x104xxxxxxx window (the engine's frame data).
BufferStats& Stats();
void NoteHotUse(VAddr address, u32 size) {
    if ((address >> 28) != 0x104) {
        return;
    }
    auto& st = Stats();
    const u64 frame = SanctuaryStats::gpu_frames.load(std::memory_order_relaxed);
    for (u64 block = address >> 16; block <= (address + size - 1) >> 16; ++block) {
        auto [it, inserted] = st.last_use.try_emplace(block, frame);
        if (!inserted && it->second != frame) {
            const u64 d = frame - it->second;
            ++st.reuse[d <= 4 ? d - 1 : d <= 8 ? 4 : d <= 16 ? 5 : 6];
            it->second = frame;
        }
    }
}
u64 RegionKey(VAddr address) {
    return (address >> 28) == 0x104 ? (address >> 20) | (1ull << 40) : address >> 28;
}
bool BufferStatsEnabled() {
    static const bool enabled = [] {
        const char* value = std::getenv("SANCTUARY_BUFFER_STATS");
        return value && value[0] == '1';
    }();
    return enabled;
}
BufferStats& Stats() {
    static BufferStats stats;
    return stats;
}
void PrintBufferStats() {
    auto& st = Stats();
    if ((++st.calls & 4095) != 0) {
        return;
    }
    const auto now = std::chrono::steady_clock::now();
    const double seconds = std::chrono::duration<double>(now - st.window).count();
    if (seconds < 5.0) {
        return;
    }
    std::printf("Buffer stats (%.1f s, per second): region, stream copies/bytes, arena bindings, "
                "re-uploaded bytes\n", seconds);
    std::printf("  hot window reuse distance in frames (1,2,3,4,5-8,9-16,17+): %llu %llu %llu %llu "
                "%llu %llu %llu\n",
                (unsigned long long)st.reuse[0], (unsigned long long)st.reuse[1],
                (unsigned long long)st.reuse[2], (unsigned long long)st.reuse[3],
                (unsigned long long)st.reuse[4], (unsigned long long)st.reuse[5],
                (unsigned long long)st.reuse[6]);
    st.reuse = {};
    for (const auto& [region, r] : st.regions) {
        const u64 base = (region >> 40) ? (region & ((1ull << 40) - 1)) << 20 : region << 28;
        if ((region >> 40) && r.stream_bytes + r.upload_bytes < 1e6 * seconds) {
            continue; // quiet MiB of the hot window
        }
        std::printf("  %#012llx: %8.0f copies %8.2f MB, %8.0f arena %8.2f MB bound, %8.2f MB uploads\n",
                    static_cast<unsigned long long>(base), r.stream_count / seconds,
                    r.stream_bytes / seconds / 1e6, r.arena_count / seconds,
                    r.arena_bytes / seconds / 1e6,
                    r.upload_bytes / seconds / 1e6);
    }
    st.regions.clear();
    st.window = now;
}
} // namespace

std::pair<const Buffer*, u64> BufferCache::ObtainBuffer(VAddr device_addr, u32 size,
                                                        bool is_written, bool is_texel_buffer) {
    texture_cache.ResolveReadbacks(device_addr, size, true, ReadbackSource::BufferObtain);
    if (has_shared.load(std::memory_order_relaxed)) {
        if (const auto shared = SharedBinding(device_addr, size)) {
            const u64 tick = scheduler.CurrentTick();
            const bool gpu_pending = SharedWritePending(device_addr, size);
            // The game's fences are written before the GPU runs the work, so the game may refill
            // this memory while the GPU still has to read it (4.5% of the reads in a fire battle).
            // What only the CPU wrote is copied now, as for memory that is not shared.
            const bool copied = !is_written && !gpu_pending && TakeSharedCopy(size, tick);
            if (SharedCheck::Enabled()) [[unlikely]] {
                if (!shared_check) {
                    shared_check = std::make_unique<SharedCheck>(scheduler);
                }
                shared_check->Note(device_addr, memory->BackingPointer(device_addr, size), size,
                                   is_written ? SharedCheck::Use::Written
                                   : copied   ? SharedCheck::Use::Copied
                                              : SharedCheck::Use::Read,
                                   gpu_pending);
            }
            if (copied) {
                // Any use, texture uploads included (16-byte blocks).
                return StreamGuestData(device_addr, size,
                                       std::max<u64>({instance.UniformMinAlignment(),
                                                      instance.StorageMinAlignment(), 64}));
            }
            if (is_written) {
                shared_writes.Note(device_addr, size, tick,
                                   scheduler.GetWorkSemaphore()->KnownGpuTick());
            }
            return *shared;
        }
    }
    const bool stats = BufferStatsEnabled();
    if (stats) {
        PrintBufferStats();
        NoteHotUse(device_addr, size);
    }
    // For read-only buffers use device local stream buffer to reduce renderpass breaks.
    if (!is_written && size <= STREAM_THRESHOLD && !IsRegionGpuModified(device_addr, size)) {
        if (stats) {
            auto& region = Stats().regions[RegionKey(device_addr)];
            ++region.stream_count;
            region.stream_bytes += size;
        }
        return StreamGuestData(device_addr, size, instance.UniformMinAlignment());
    }
    const u64 first_block = device_addr >> block_shift;
    const u64 last_block = (device_addr + size - 1) >> block_shift;
    const auto* arena = GetArena(first_block, last_block);
    EnsureResident(arena, first_block, last_block);
    const u64 uploaded_before = SanctuaryStats::buffer_upload_bytes.load(std::memory_order_relaxed);
    SynchronizeMemory(arena, device_addr, size, is_written, is_texel_buffer);
    if (stats) {
        auto& region = Stats().regions[RegionKey(device_addr)];
        ++region.arena_count;
        region.arena_bytes += size;
        region.upload_bytes +=
            SanctuaryStats::buffer_upload_bytes.load(std::memory_order_relaxed) - uploaded_before;
    }
    if (is_written) {
        gpu_modified_ranges.Add(device_addr, size);
        if (Vulkan::WaitDiagnostics::Enabled()) {
            NoteGpuWrittenBinding(device_addr, size);
        }
        if (hot_readbacks || shared_buffers) {
            NoteGpuWrite(device_addr, size);
        }
    }
    return {arena, arena->Offset(device_addr)};
}

std::pair<const Buffer*, u64> BufferCache::StreamGuestData(VAddr device_addr, u32 size,
                                                           u64 alignment) {
    // sanctuary: the guest data is copied on a copy thread, started now; submission and
    // guest-visible fences wait for it (Scheduler::WaitHostCopies).
    if (!stream_buffer.mapped_data.empty() &&
        !SanctuaryToggle::Disabled(SanctuaryToggle::DeferredStreamCopies)) {
        if (const auto offset = stream_buffer.Reserve(size, alignment)) {
            SmallGuestCopy({
                .run = &RunGuestCopy,
                .context = this,
                .source = device_addr,
                .destination = reinterpret_cast<u64>(stream_buffer.mapped_data.data() + *offset),
                .size = size,
                .extra = reinterpret_cast<u64>(static_cast<Buffer*>(&stream_buffer)),
            });
            return {&stream_buffer, *offset};
        }
    }
    const auto [data, offset] = stream_buffer.Map(size, alignment);
    memory->CopySparseMemory(device_addr, data, size);
    stream_buffer.Commit();
    return {&stream_buffer, offset};
}

bool BufferCache::TakeSharedCopy(u64 size, u64 tick) {
    // The limits keep the copies far below the stream buffer's 128 MB, whatever a game binds;
    // past them the GPU reads the shared memory itself.
    static constexpr u64 MaxSize = 256_KB;
    static constexpr u64 MaxPerSubmission = 8_MB;
    if (!shared_copies || size > MaxSize) {
        return false;
    }
    if (tick != shared_copy_tick) {
        shared_copy_tick = tick;
        shared_copy_bytes = 0;
    }
    if (shared_copy_bytes + size > MaxPerSubmission) {
        return false;
    }
    shared_copy_bytes += size;
    return true;
}

bool BufferCache::SharedWritePending(VAddr device_addr, u64 size) {
    return has_shared.load(std::memory_order_relaxed) &&
           shared_writes.Pending(device_addr, size, scheduler.GetWorkSemaphore()->KnownGpuTick());
}

std::pair<const Buffer*, u64> BufferCache::ObtainBufferForImage(VAddr device_addr, u32 size) {
    texture_cache.ResolveReadbacks(device_addr, size, true, ReadbackSource::BufferForImage);
    // Shared memory may still be written by GPU work not yet run: copied on the GPU, in order.
    if (IsRegionGpuModified(device_addr, size) || SharedWritePending(device_addr, size) ||
        (!shared_copies && has_shared.load(std::memory_order_relaxed) &&
         OverlapsShared(device_addr, size))) {
        return ObtainBuffer(device_addr, size, false);
    }
    const auto staging = staging_pool.Request(size, VideoCore::MemoryType::HostUncached,
                                              instance.StorageMinAlignment());
    if (!SanctuaryToggle::Disabled(SanctuaryToggle::DeferredUploads)) {
        // sanctuary: texture data is copied on the copy threads (streaming: 100+ MB per frame);
        // the upload reads the staging only after submission, which waits for the copies.
        constexpr u64 Chunk = 1_MB;
        for (u64 offset = 0; offset < staging.size; offset += Chunk) {
            const SanctuaryCopy::Item item{
                .run = &RunGuestCopy,
                .context = this,
                .source = device_addr + offset,
                .destination = reinterpret_cast<u64>(staging.mapped + offset),
                .size = std::min(Chunk, staging.size - offset),
                .extra = reinterpret_cast<u64>(staging.buffer),
            };
            if (staging.size < Chunk) {
                SmallGuestCopy(item);
            } else {
                SanctuaryCopy::Async([item] { item.run(item); });
            }
        }
        return {staging.buffer, staging.offset};
    }
    memory->CopySparseMemory(device_addr, staging.mapped, staging.size);
    staging.Flush();
    return {staging.buffer, staging.offset};
}

bool BufferCache::IsRegionCpuModified(VAddr addr, size_t size) {
    return memory_tracker->IsRegionCpuModified(addr, size);
}

bool BufferCache::IsRegionGpuModified(VAddr addr, size_t size) {
    return memory_tracker->IsRegionGpuModified(addr, size);
}

void BufferCache::ProcessFaultBuffer() {
    fault_manager->ProcessFaultBuffer();
}

void BufferCache::SynchronizeDmaBuffers() {
    for (const auto& range : resident_ranges) {
        const u64 page = range.start >> (arena_page_bits - block_shift);
        const VAddr device_addr = range.start << block_shift;
        const u64 size = (range.end - range.start) << block_shift;
        if (!has_shared.load(std::memory_order_relaxed)) {
            SynchronizeMemory(address_space[page], device_addr, size, false, false);
            continue;
        }
        std::vector<std::pair<VAddr, VAddr>> shared;
        {
            std::scoped_lock lock{shared_mutex};
            for (const auto& [start, region] : shared_regions) {
                shared.emplace_back(start, region.end);
            }
        }
        VAddr at = device_addr;
        const VAddr end = device_addr + size;
        for (const auto& [start, stop] : shared) {
            if (stop <= at || start >= end) {
                continue;
            }
            if (start > at) {
                SynchronizeMemory(address_space[page], at, start - at, false, false);
            }
            at = std::max(at, stop);
        }
        if (at < end) {
            SynchronizeMemory(address_space[page], at, end - at, false, false);
        }
    }
}

bool BufferCache::OverlapsShared(VAddr device_addr, u64 size) {
    std::scoped_lock lock{shared_mutex};
    auto it = shared_regions.upper_bound(device_addr);
    if (it != shared_regions.begin() && device_addr < std::prev(it)->second.end) {
        return true;
    }
    return it != shared_regions.end() && it->first < device_addr + size;
}

void BufferCache::PublishSharedSnapshotLocked() {
    shared_seq.fetch_add(1, std::memory_order_acq_rel);
    if (shared_regions.size() <= MaxFastSharedRegions) {
        u32 n = 0;
        for (const auto& [start, region] : shared_regions) {
            shared_fast[n++] = {
                .start = start,
                .end = region.end,
                .buffer_cpu_addr = region.buffer->cpu_addr,
                .buffer = region.buffer.get(),
            };
        }
        shared_fast_count.store(n, std::memory_order_relaxed);
    } else {
        shared_fast_count.store(static_cast<u32>(MaxFastSharedRegions + 1),
                                std::memory_order_relaxed);
    }
    shared_seq.fetch_add(1, std::memory_order_release);
}

std::optional<std::pair<const Buffer*, u64>> BufferCache::SharedBinding(VAddr device_addr,
                                                                       u64 size) {
    // Lock-free seqlock fast path: never dereferences `entry.buffer` before verifying seq.
    {
        const u64 seq1 = shared_seq.load(std::memory_order_acquire);
        if ((seq1 & 1) == 0) {
            const u32 count = shared_fast_count.load(std::memory_order_relaxed);
            if (count <= MaxFastSharedRegions) {
                const Buffer* hit_buf = nullptr;
                u64 hit_off = 0;
                bool partial = false;
                const VAddr end = device_addr + size;
                for (u32 i = 0; i < count; ++i) {
                    const auto& e = shared_fast[i];
                    if (end <= e.start) {
                        break;
                    }
                    if (device_addr >= e.start && end <= e.end) {
                        hit_buf = e.buffer;
                        hit_off = device_addr - e.buffer_cpu_addr;
                        break;
                    }
                    if (device_addr < e.end && e.start < end) {
                        partial = true;
                        break;
                    }
                }
                std::atomic_thread_fence(std::memory_order_acquire);
                if (shared_seq.load(std::memory_order_relaxed) == seq1) {
                    if (hit_buf) {
                        return std::pair<const Buffer*, u64>{hit_buf, hit_off};
                    }
                    if (!partial) {
                        return std::nullopt;
                    }
                }
            }
        }
    }
    for (int attempt = 0; attempt < 2; ++attempt) {
        bool partial = false;
        {
            std::scoped_lock lock{shared_mutex};
            auto it = shared_regions.upper_bound(device_addr);
            if (it != shared_regions.begin()) {
                const auto prev = std::prev(it);
                if (device_addr < prev->second.end) {
                    if (device_addr + size <= prev->second.end) {
                        const Buffer* buffer = prev->second.buffer.get();
                        return std::pair<const Buffer*, u64>{buffer,
                                                             device_addr - buffer->cpu_addr};
                    }
                    partial = true;
                }
            }
            partial |= it != shared_regions.end() && it->first < device_addr + size;
        }
        if (!partial) {
            return std::nullopt;
        }
        // A binding over a shared region's edge: the region grows over it, or ends.
        if (attempt == 0 && MakeShared(device_addr, size)) {
            continue;
        }
        DropShared(device_addr, device_addr + size);
        return std::nullopt;
    }
    return std::nullopt;
}

// A buffer over [start, end) of guest memory, which `host` maps: a window imported before, a new
// one, or (across a window's edge, or where the window is not one mapping) just the range.
std::shared_ptr<Buffer> BufferCache::ImportShared(VAddr start, VAddr end, u8* host) {
    static constexpr u64 Window = 32_MB;
    const VAddr base = Common::AlignDown(start, Window);
    // Looked up before the lock: it takes the guest memory table's own lock.
    u8* const window_host =
        end <= base + Window ? memory->BackingPointer(base, Window) : nullptr;
    std::scoped_lock lock{shared_mutex};
    std::erase_if(shared_imports, [&](const SharedImport& import) {
        const VAddr first = import.buffer->cpu_addr;
        // The guest mapped other memory there since: not this range's memory any more.
        return first <= start && end <= first + import.buffer->SizeBytes() &&
               import.host + (start - first) != host;
    });
    for (const auto& import : shared_imports) {
        const VAddr first = import.buffer->cpu_addr;
        if (first <= start && end <= first + import.buffer->SizeBytes()) {
            return import.buffer;
        }
    }
    if (window_host) {
        auto buffer = std::make_shared<Buffer>(instance, base, Window, window_host);
        if (buffer->Handle()) {
            std::printf("GPU: guest memory %#llx +%#llx imported for sharing\n",
                        static_cast<unsigned long long>(base),
                        static_cast<unsigned long long>(Window));
            shared_imports.push_back({buffer, window_host});
            return buffer;
        }
    }
    return std::make_shared<Buffer>(instance, start, end - start, host);
}

bool BufferCache::MakeShared(VAddr device_addr, u64 size) {
    static constexpr u64 MaxRegion = 32_MB;
    VAddr start = Common::AlignDown(device_addr, u64{block_size});
    VAddr end = Common::AlignUp(device_addr + size, u64{block_size});
    std::vector<VAddr> merged;
    {
        std::scoped_lock lock{shared_mutex};
        // Overlapping regions join the new one.
        for (auto it = shared_regions.begin(); it != shared_regions.end(); ++it) {
            if (it->first < end && start < it->second.end) {
                start = std::min(start, it->first);
                end = std::max(end, it->second.end);
                merged.push_back(it->first);
            }
        }
        if (share_refused.contains(start) || end - start > MaxRegion) {
            share_refused.insert(start);
            return false;
        }
    }
    const auto refuse = [&](const char* why) {
        std::scoped_lock lock{shared_mutex};
        share_refused.insert(start);
        std::printf("GPU: guest memory %#llx +%#llx not shared: %s\n",
                    static_cast<unsigned long long>(start),
                    static_cast<unsigned long long>(end - start), why);
        return false;
    };
    u8* host = memory->BackingPointer(start, end - start);
    if (!host) {
        return refuse("not one mapping");
    }
    // The GPU's data in the range reaches guest memory once, before both use it directly.
    texture_cache.ResolveReadbacks(start, end - start, true, ReadbackSource::BufferObtain);
    const u64 first_block = start >> block_shift;
    const u64 last_block = (end - 1) >> block_shift;
    const auto* arena = GetArena(first_block, last_block);
    EnsureResident(arena, first_block, last_block); // its page table entries are set here
    if (memory_tracker->IsRegionGpuModified(start, end - start)) {
        DownloadMemory(arena, start, end - start);
    }
    auto buffer = ImportShared(start, end, host);
    if (!buffer->Handle()) {
        return refuse("import failed");
    }
    // The pages stay CPU-modified (unprotected): nothing uploads or downloads them from now on.
    memory_tracker->MarkRegionAsCpuModified(start, end - start);
    gpu_modified_ranges.Subtract(start, end - start);
    WriteBdaEntries(start, end, buffer.get());
    // Work recorded before through the arena or a merged region's buffer: done with this memory
    // before work through the new buffer (the barrier tracker tells buffers apart).
    scheduler.EndRendering();
    Vulkan::Scheduler::RecordFullBarrier(scheduler.CommandBuffer());
    {
        std::scoped_lock lock{shared_mutex};
        for (const VAddr old : merged) {
            auto node = shared_regions.extract(old);
            shared_bytes -= node.mapped().end - old;
            scheduler.DeferOperation([old_buffer = std::move(node.mapped().buffer)] {});
        }
        shared_regions[start] = SharedRegion{end, std::move(buffer)};
        shared_bytes += end - start;
        has_shared.store(true, std::memory_order_relaxed);
        PublishSharedSnapshotLocked();
    }
    {
        std::scoped_lock lock{hot_mutex};
        std::erase_if(hot_ranges, [&](const auto& hot) {
            return hot.first < end && start < hot.first + hot.second.size;
        });
    }
    std::printf("GPU: guest memory %#llx +%#llx shared with the GPU (%zu regions, %.1f MB)\n",
                static_cast<unsigned long long>(start), static_cast<unsigned long long>(end - start),
                shared_regions.size(), shared_bytes / 1e6);
    std::fflush(stdout);
    return true;
}

void BufferCache::DropShared(VAddr start, VAddr end) {
    std::vector<std::pair<VAddr, SharedRegion>> dropped;
    {
        std::scoped_lock lock{shared_mutex};
        for (auto it = shared_regions.begin(); it != shared_regions.end();) {
            if (it->first < end && start < it->second.end) {
                shared_bytes -= it->second.end - it->first;
                share_refused.insert(it->first);
                dropped.emplace_back(it->first, std::move(it->second));
                it = shared_regions.erase(it);
            } else {
                ++it;
            }
        }
        has_shared.store(!shared_regions.empty(), std::memory_order_relaxed);
        PublishSharedSnapshotLocked();
    }
    if (dropped.empty()) {
        return;
    }
    // GPU writes recorded into the shared memory reach it before the arena copies it again.
    scheduler.Finish();
    for (auto& [region_start, region] : dropped) {
        memory_tracker->MarkRegionAsCpuModified(region_start, region.end - region_start);
        WriteBdaEntries(region_start, region.end, nullptr);
        std::printf("GPU: guest memory %#llx +%#llx no longer shared\n",
                    static_cast<unsigned long long>(region_start),
                    static_cast<unsigned long long>(region.end - region_start));
        scheduler.DeferOperation([old_buffer = std::move(region.buffer)] {});
    }
    std::fflush(stdout);
}

void BufferCache::UnmapMemory(VAddr device_addr, u64 size) {
    if (has_shared.load(std::memory_order_relaxed) && OverlapsShared(device_addr, size)) {
        DropShared(device_addr, device_addr + size);
    }
}

// BDA page table entries of [start, end): the shared buffer's memory, or the arena's again.
void BufferCache::WriteBdaEntries(VAddr start, VAddr end, const Buffer* shared) {
    const u64 first = start >> block_shift;
    const u64 count = (end - start) >> block_shift;
    GrowBdaPageTable(first + count);
    const auto staging =
        staging_pool.Request(count * sizeof(vk::DeviceAddress), MemoryType::HostUncached);
    auto* addresses = reinterpret_cast<vk::DeviceAddress*>(staging.mapped);
    for (u64 i = 0; i < count; ++i) {
        const VAddr block_addr = (first + i) << block_shift;
        if (shared) {
            addresses[i] = shared->BufferDeviceAddress() + (block_addr - shared->cpu_addr);
        } else {
            const auto* arena = address_space[(first + i) >> blocks_per_arena_page_shift];
            addresses[i] = arena->BufferDeviceAddress() + (block_addr - arena->cpu_addr);
        }
    }
    staging.Flush();
    const vk::BufferCopy copy{
        .srcOffset = staging.offset,
        .dstOffset = first * sizeof(vk::DeviceAddress),
        .size = count * sizeof(vk::DeviceAddress),
    };
    runtime.CopyBuffer(staging.buffer, bda_pagetable_buffer.get(), std::span{&copy, 1});
}

const Buffer* BufferCache::GetArena(u64 first_block, u64 last_block) {
    const u64 first_page = first_block >> blocks_per_arena_page_shift;
    const u64 last_page = last_block >> blocks_per_arena_page_shift;
    ASSERT_MSG(last_page - first_page <= 1,
               "Buffer request cannot span more than two VA arena pages");

    const auto* first_arena = address_space[first_page];
    const auto* last_arena = address_space[last_page];
    if (first_arena == last_arena) {
        if (!first_arena) {
            const u64 base_block = Common::AlignDownPow2<u64>(first_block, blocks_per_arena_page);
            const u64 num_pages = last_page - first_page + 1;
            const auto* new_arena =
                &arenas.emplace_back(instance, base_block << block_shift,
                                     num_pages << arena_page_bits, MemoryType::Sparse);
            address_space[first_page] = new_arena;
            address_space[last_page] = new_arena;
        }
        return address_space[first_page];
    }

    LOG_WARNING(Render, "Migrating arena");

    const u64 first_addr = first_arena ? first_arena->cpu_addr : (first_page << arena_page_bits);
    const u64 first_size = first_arena ? first_arena->size_bytes : arena_page_size;
    const u64 last_size = last_arena ? last_arena->size_bytes : arena_page_size;

    const u64 base_block = first_addr >> block_shift;
    const u64 total_size = first_size + last_size;
    const u64 end_block = (first_addr + total_size) >> block_shift;
    auto* new_arena = &arenas.emplace_back(instance, first_addr, total_size, MemoryType::Sparse);
    auto* bind = BindsForArena(new_arena);
    resident_ranges.ForEachInRange(base_block, end_block, [&](const Backing& backing) {
        const u64 start = std::max(base_block, backing.start);
        const u64 end = std::min(end_block, backing.end);
        bind->binds.push_back(vk::SparseMemoryBind{
            .resourceOffset = (start - base_block) << block_shift,
            .size = (end - start) << block_shift,
            .memory = backing.memory,
            .memoryOffset = backing.offset + ((start - backing.start) << block_shift),
        });
    });

    u64 base_page = first_addr >> arena_page_bits;
    for (u32 page = 0; page < (first_size >> arena_page_bits); ++page) {
        address_space[base_page + page] = new_arena;
    }
    base_page = last_page;
    for (u32 page = 0; page < (last_size >> arena_page_bits); ++page) {
        address_space[base_page + page] = new_arena;
    }
    return new_arena;
}

void BufferCache::EnsureResident(const Buffer* arena, u64 first_block, u64 last_block) {
    u32 resident_blocks{};
    IntervalList bind_ranges;
    resident_ranges.ForEachGap(first_block, last_block + 1, [&](u64 start, u64 end) {
        resident_blocks += end - start;
        bind_ranges.Add({start, end});
    });

    if (bind_ranges.Empty()) {
        return;
    }
    SanctuaryStats::Timer timer{SanctuaryStats::t_resident};

    vk::MemoryAllocateInfo alloc_info = {
        .allocationSize = resident_blocks << block_shift,
        .memoryTypeIndex = arena_memory_type_index,
    };
    auto alloc_res = instance.GetDevice().allocateMemory(alloc_info);
    if ((alloc_res.result == vk::Result::eErrorOutOfDeviceMemory ||
         alloc_res.result == vk::Result::eErrorOutOfHostMemory) &&
        arena_fallback_memory_type_index.has_value()) {
        static bool logged_arena_fallback = false;
        if (!logged_arena_fallback) {
            logged_arena_fallback = true;
            LOG_WARNING(Render_Vulkan,
                        "VRAM exhausted during sparse arena allocation ({} bytes); falling back "
                        "to system memory (type {})",
                        alloc_info.allocationSize, *arena_fallback_memory_type_index);
        }
        alloc_info.memoryTypeIndex = *arena_fallback_memory_type_index;
        alloc_res = instance.GetDevice().allocateMemory(alloc_info);
    }
    const auto device_memory = Vulkan::Check(alloc_res);
    resident_bytes += alloc_info.allocationSize;
    GrowBdaPageTable(last_block + 1);

    boost::container::small_vector<vk::BufferCopy, 8> copies;
    const auto staging =
        staging_pool.Request(resident_blocks * sizeof(vk::DeviceAddress), MemoryType::HostUncached);

    u64 memory_offset{};
    ArenaBinds* binds = BindsForArena(arena);
    auto* bda_addrs = reinterpret_cast<vk::DeviceAddress*>(staging.mapped);
    u64 offset = staging.offset;
    for (const auto& range : bind_ranges) {
        Backing backing;
        backing.start = range.start;
        backing.end = range.end;
        backing.memory = device_memory;
        backing.offset = memory_offset;
        resident_ranges.Add(backing);

        LOG_INFO(Render, "Making range start={}, end={} resident", backing.start, backing.end);

        const auto& bind = binds->binds.emplace_back(vk::SparseMemoryBind{
            .resourceOffset = (range.start << block_shift) - arena->cpu_addr,
            .size = (range.end - range.start) << block_shift,
            .memory = device_memory,
            .memoryOffset = memory_offset,
        });
        memory_offset += bind.size;

        for (u32 block = 0; block < bind.size; block += block_size) {
            *(bda_addrs++) = arena->BufferDeviceAddress() + bind.resourceOffset + block;
        }
        const u64 copy_size = (backing.end - backing.start) * sizeof(vk::DeviceAddress);
        copies.emplace_back(offset, backing.start * sizeof(vk::DeviceAddress), copy_size);
        offset += copy_size;
    }

    staging.Flush();
    runtime.CopyBuffer(staging.buffer, bda_pagetable_buffer.get(), copies);
    // knack_pc test (SANCTUARY_ZERO_RESIDENT=1): new backing memory starts as zeros, not whatever the
    // allocation held.
    static const bool zero = [] {
        const char* v = std::getenv("SANCTUARY_ZERO_RESIDENT");
        return v && *v == '1';
    }();
    if (zero) {
        for (const auto& range : bind_ranges) {
            runtime.FillBuffer(arena, (range.start << block_shift) - arena->cpu_addr,
                               (range.end - range.start) << block_shift, 0);
        }
    }
}

bool BufferCache::SynchronizeMemory(const Buffer* arena, VAddr device_addr, u32 size,
                                    bool is_written, bool is_texel_buffer) {
    boost::container::small_vector<vk::BufferCopy, 4> copies;
    size_t total_size_bytes{};
    const Buffer* src_buffer{};
    memory_tracker->ForEachUploadRange(
        device_addr, size, is_written,
        [&](u64 addr, u64 size) {
            copies.emplace_back(total_size_bytes, addr, size);
            total_size_bytes += size;
        },
        [&] { src_buffer = UploadCopies(arena, copies, total_size_bytes); });

    if (src_buffer) {
        runtime.CopyBuffer(src_buffer, arena, copies);
    }
    if (is_texel_buffer && !is_written) {
        return SynchronizeMemoryFromImage(arena, device_addr, size);
    }
    return false;
}

const Buffer* BufferCache::UploadCopies(const Buffer* arena, std::span<vk::BufferCopy> copies,
                                        size_t total_size_bytes) {
    if (copies.empty()) {
        return nullptr;
    }
    // Resolve before launching host copies: a copy-thread fault could deadlock submission.
    for (const auto& copy : copies) {
        texture_cache.ResolveReadbacks(copy.dstOffset, copy.size, true, ReadbackSource::BufferUpload);
    }
    SanctuaryStats::buffer_upload_bytes.fetch_add(total_size_bytes, std::memory_order_relaxed);
    const auto staging = staging_pool.Request(total_size_bytes, MemoryType::HostUncached);
    // sanctuary: the guest memory is copied into staging on the copy threads, started now in
    // groups of about 1 MiB; submission and guest-visible fences wait for them
    // (Scheduler::WaitHostCopies).
    if (!SanctuaryToggle::Disabled(SanctuaryToggle::DeferredUploads) && total_size_bytes < 1_MB) {
        // Small uploads join the calling thread's batch.
        for (auto& copy : copies) {
            SmallGuestCopy({
                .run = &RunGuestCopy,
                .context = this,
                .source = copy.dstOffset,
                .destination = reinterpret_cast<u64>(staging.mapped + copy.srcOffset),
                .size = copy.size,
                .extra = reinterpret_cast<u64>(staging.buffer),
            });
            copy.srcOffset += staging.offset;
            copy.dstOffset -= arena->cpu_addr;
        }
        return staging.buffer;
    }
    if (!SanctuaryToggle::Disabled(SanctuaryToggle::DeferredUploads)) {
        struct HostCopy {
            VAddr source;
            u8* destination;
            u64 size;
        };
        using Group = boost::container::small_vector<HostCopy, 8>;
        auto group = std::make_shared<Group>();
        u64 group_bytes = 0;
        const auto launch = [&] {
            SanctuaryCopy::Async([group, memory = memory, staging] {
                for (const auto& copy : *group) {
                    memory->CopySparseMemory(copy.source, copy.destination, copy.size);
                }
                staging.Flush();
            });
        };
        for (auto& copy : copies) {
            group->push_back({copy.dstOffset, staging.mapped + copy.srcOffset, copy.size});
            group_bytes += copy.size;
            copy.srcOffset += staging.offset;
            copy.dstOffset -= arena->cpu_addr;
            if (group_bytes >= 1_MB) {
                launch();
                group = std::make_shared<Group>();
                group_bytes = 0;
            }
        }
        if (!group->empty()) {
            launch();
        }
        return staging.buffer;
    }
    const auto copy = [&](std::size_t i) {
        memory->CopySparseMemory(copies[i].dstOffset, staging.mapped + copies[i].srcOffset,
                                 copies[i].size);
    };
    if (total_size_bytes >= 2_MB && copies.size() > 1) {
        SanctuaryCopy::ParallelFor(copies.size(), copy);
    } else {
        for (std::size_t i = 0; i < copies.size(); ++i) {
            copy(i);
        }
    }
    for (auto& copy : copies) {
        copy.srcOffset += staging.offset;
        copy.dstOffset -= arena->cpu_addr;
    }
    staging.Flush();
    return staging.buffer;
}

bool BufferCache::SynchronizeMemoryFromImage(const Buffer* arena, VAddr device_addr, u32 size) {
    if (auto type = texture_cache.IsMeta(device_addr)) {
        if (*type == TextureCache::MetaType::HTile) {
            static constexpr u32 ZmaskUncompressed = 0xf;
            runtime.FillBuffer(arena, arena->Offset(device_addr), size, ZmaskUncompressed);
            return true;
        } else {
            LOG_WARNING(Render_Vulkan, "Unhandled metadata type {}", magic_enum::enum_name(*type));
        }
    }
    // sanctuary: most texel buffers alias no image; remember misses until images change.
    const u64 generation = texture_cache.RegistryGeneration();
    auto& miss = image_miss_cache[((device_addr >> 6) ^ size * 0x9E3779B1u) % image_miss_cache.size()];
    if (miss.address == device_addr && miss.size == size && miss.generation == generation &&
        !SanctuaryToggle::Disabled(SanctuaryToggle::TextureBindingMemo)) {
        return false;
    }
    const ImageId image_id = texture_cache.FindImageFromRange(device_addr, size);
    if (!image_id) {
        miss = {device_addr, size, generation};
        return false;
    }
    // sanctuary: the lookups above only read what the texture binding helper leaves alone; the
    // copy below changes image state, so the helper finishes first.
    runtime.BeforeImageAccess();
    Image& image = texture_cache.GetImage(image_id);
    ASSERT_MSG(device_addr == image.info.guest_address,
               "Texel buffer aliases image subresources {:x} : {:x}", device_addr,
               image.info.guest_address);
    const u64 arena_offset = arena->Offset(device_addr);
    boost::container::small_vector<vk::BufferImageCopy, 8> buffer_copies;
    for (u32 mip = 0; mip < image.info.resources.levels; mip++) {
        const auto& mip_info = image.info.mips_layout[mip];
        const u32 width = std::max(image.info.size.width >> mip, 1u);
        const u32 height = std::max(image.info.size.height >> mip, 1u);
        const u32 depth = std::max(image.info.size.depth >> mip, 1u);
        if (arena_offset + mip_info.offset + mip_info.size > arena->size_bytes) {
            break;
        }
        buffer_copies.push_back(vk::BufferImageCopy{
            .bufferOffset = mip_info.offset,
            .bufferRowLength = mip_info.pitch,
            .bufferImageHeight = mip_info.height,
            .imageSubresource{
                .aspectMask = image.aspect_mask & ~vk::ImageAspectFlagBits::eStencil,
                .mipLevel = mip,
                .baseArrayLayer = 0,
                .layerCount = image.info.resources.layers,
            },
            .imageOffset = {0, 0, 0},
            .imageExtent = {width, height, depth},
        });
    }
    if (buffer_copies.empty()) {
        return false;
    }
    auto& tile_manager = texture_cache.GetTileManager();
    tile_manager.TileImage(image, buffer_copies, arena, arena_offset);
    return true;
}

void BufferCache::SubmitPendingArenaBinds(Vulkan::SubmitInfo& info) {
    if (pending_binds.empty()) {
        return;
    }

    std::vector<vk::SparseBufferMemoryBindInfo> buffer_binds;
    buffer_binds.reserve(pending_binds.size());

    for (const auto& binds : pending_binds) {
        buffer_binds.emplace_back(vk::SparseBufferMemoryBindInfo{
            .buffer = binds.arena->Handle(),
            .bindCount = static_cast<u32>(binds.binds.size()),
            .pBinds = binds.binds.data(),
        });
    }

    const u64 signal_tick = memory_semaphore.NextTick();
    const auto signal_sema = memory_semaphore.Handle();

    const vk::TimelineSemaphoreSubmitInfo timeline_si = {
        .signalSemaphoreValueCount = 1u,
        .pSignalSemaphoreValues = &signal_tick,
    };

    const vk::BindSparseInfo sparse_info = {
        .pNext = &timeline_si,
        .bufferBindCount = static_cast<u32>(buffer_binds.size()),
        .pBufferBinds = buffer_binds.data(),
        .signalSemaphoreCount = 1u,
        .pSignalSemaphores = &signal_sema,
    };

    info.AddWait(signal_sema, signal_tick);
    auto submit_result = instance.GetSparseQueue().bindSparse(sparse_info);
    Vulkan::Checkpoints::Check(submit_result, "sparse bind");
    ASSERT_MSG(submit_result != vk::Result::eErrorDeviceLost, "Device lost during submit");

    pending_binds.clear();
}

} // namespace VideoCore
