// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include "sanctuary_copy.h"

#include <atomic>
#include <chrono>
#include <deque>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <unordered_map>
#include <unordered_set>
#include <boost/container/small_vector.hpp>

#include "common/interval_set.h"
#include "common/types.h"
#include "video_core/buffer_cache/buffer.h"
#include "video_core/buffer_cache/fault_manager.h"
#include "video_core/buffer_cache/range_set.h"
#include "video_core/buffer_cache/shared_writes.h"
#include "video_core/renderer_vulkan/vk_semaphore.h"

namespace AmdGpu {
struct Liverpool;
}

namespace Core {
class MemoryManager;
}

namespace Vulkan {
class GraphicsPipeline;
struct SubmitInfo;
class Runtime;
class StagingBufferPool;
} // namespace Vulkan

namespace VideoCore {

class TextureCache;
class MemoryTracker;
class PageManager;

/// SANCTUARY_PERF_DIAG: the code address of a CPU write fault, for the write-hit report.
void NoteWriteFaultSite(VAddr address, u64 code, u64 caller);
bool WriteFaultSitesWanted();
/// SANCTUARY_PERF_DIAG: who the next GPU-written bindings on this thread are for (shader hash,
/// or 1 = DMA fill, 2 = DMA copy; 0 = unknown), for the write-hit report.
void SetGpuWriterTag(u64 tag);

class SharedCheck;

class BufferCache {
    static constexpr u64 ADDRESS_SPACE_BITS = 40;
    // sanctuary: arena pages are 4 GiB unless the driver's buffer size limit is lower (AMD's
    // Windows driver: 2 GiB); an arena spans up to two pages, so they shrink to half the limit.
    static constexpr u64 MAX_ARENA_PAGE_BITS = 32;
    static constexpr u64 MIN_ARENA_PAGE_BITS = 30;
    static constexpr u64 MAX_ARENA_PAGES = u64{1} << (ADDRESS_SPACE_BITS - MIN_ARENA_PAGE_BITS);
    static constexpr u64 MIN_BLOCK_SIZE = 16_KB;

public:
    /// Read-only bindings up to this size are copied into a stream buffer (sanctuary: public for
    /// the draw pipeline's constant ring).
    static constexpr u64 STREAM_THRESHOLD = 16_KB;

    explicit BufferCache(const Vulkan::Instance& instance, Vulkan::Scheduler& scheduler,
                         Vulkan::Runtime& runtime, AmdGpu::Liverpool* liverpool,
                         TextureCache& texture_cache, PageManager& tracker);
    ~BufferCache();

    /// Returns a pointer to GDS device local buffer.
    [[nodiscard]] const Buffer* GetGdsBuffer() const noexcept {
        return &gds_buffer;
    }

    /// Retrieves the device local DBA page table buffer.
    [[nodiscard]] Buffer* GetBdaPageTableBuffer() noexcept {
        return bda_pagetable_buffer.get();
    }

    /// sanctuary: bytes of guest memory made resident in the buffer arenas, and the size of the
    /// BDA page table (VRAM report).
    [[nodiscard]] u64 ResidentBytes() const noexcept {
        return resident_bytes;
    }
    [[nodiscard]] u64 BdaPageTableBytes() const noexcept {
        return bda_pagetable_blocks * sizeof(vk::DeviceAddress);
    }

    /// Retrieves the fault buffer.
    [[nodiscard]] Buffer* GetFaultBuffer() noexcept {
        return fault_manager->GetFaultBuffer();
    }

    /// Retrieves the stream buffer.
    StreamBuffer& GetStreamBuffer() noexcept {
        return stream_buffer;
    }

    /// Returns minimum granularity of a sparse memory bind.
    u32 GetSparsePageShift() const noexcept {
        return block_shift;
    }

    /// Invalidates any buffer in the logical page range.
    void InvalidateMemory(VAddr device_addr, u64 size, bool assume_locks = false);

    /// sanctuary: a guest write fault at `device_addr` was handled; unprotect its neighbourhood.
    void ExtendWriteFault(VAddr device_addr);

    /// Flushes any GPU modified buffer in the logical page range back to CPU memory.
    void ReadMemory(VAddr device_addr, u64 size, bool is_write = false, bool assume_locks = false);

    /// Finds a buffer for the specified region.
    [[nodiscard]] std::pair<const Buffer*, u64> ObtainBuffer(VAddr device_addr, u32 size,
                                                             bool is_written,
                                                             bool is_texel_buffer = false);

    /// Attempts to obtain a buffer without modifying the cache contents.
    [[nodiscard]] std::pair<const Buffer*, u64> ObtainBufferForImage(VAddr device_addr, u32 size);

    /// Return true when a region is modified from the CPU
    [[nodiscard]] bool IsRegionCpuModified(VAddr addr, size_t size);

    /// Return true when a region is modified from the GPU
    [[nodiscard]] bool IsRegionGpuModified(VAddr addr, size_t size);

    /// sanctuary: the GPU still has to write into the region, in memory shared with it
    /// (IsRegionGpuModified does not cover that memory). Any thread.
    [[nodiscard]] bool SharedWritePending(VAddr device_addr, u64 size);

    /// knack_pc diagnostic: the GPU's copy of a region (waits for the GPU; outside rendering).
    [[nodiscard]] std::vector<u8> DebugRead(VAddr device_addr, u32 size);

    /// Processes the fault buffer.
    void ProcessFaultBuffer();

    /// Synchronizes all buffers needed for DMA.
    void SynchronizeDmaBuffers();

    /// sanctuary: copies the GPU-written buffer ranges the CPU keeps writing ("hot") back to guest
    /// memory without waiting for the GPU (TextureCache's deferred readbacks). Runs where images
    /// are read back (before a fence the guest sees), on the GPU thread.
    void RecordHotReadbacks();

    /// sanctuary: the guest unmaps [device_addr, device_addr + size): shared regions there end.
    void UnmapMemory(VAddr device_addr, u64 size);

    /// Commits pending sparse buffer memory binds. Must be called before every scheduler submit.
    void SubmitPendingArenaBinds(Vulkan::SubmitInfo& info);

private:
    struct ArenaBinds {
        const Buffer* arena;
        boost::container::small_vector<vk::SparseMemoryBind, 32> binds;
    };

    ArenaBinds* BindsForArena(const Buffer* arena) {
        auto it = std::ranges::find(pending_binds, arena, &ArenaBinds::arena);
        if (it != pending_binds.end()) {
            return std::addressof(*it);
        }
        return &pending_binds.emplace_back(arena);
    }

    const Buffer* GetArena(u64 first_block, u64 last_block);

    void EnsureResident(const Buffer* arena, u64 first_block, u64 last_block);

    /// sanctuary: grows the BDA page table so that it covers blocks below `end_block`.
    void GrowBdaPageTable(u64 end_block);

    /// Bytes downloaded (0: nothing in the range was GPU-modified).
    u64 DownloadMemory(const Buffer* arena, VAddr device_addr, u64 size);

    bool SynchronizeMemory(const Buffer* arena, VAddr device_addr, u32 size, bool is_written,
                           bool is_texel_buffer);

    /// sanctuary: batched small copies on the copy threads (SanctuaryCopy::QueueCopy).
    static void RunGuestCopy(const SanctuaryCopy::Item& item);
    void SmallGuestCopy(const SanctuaryCopy::Item& item);

    const Buffer* UploadCopies(const Buffer* arena, std::span<vk::BufferCopy> copies,
                               size_t total_size_bytes);

    bool SynchronizeMemoryFromImage(const Buffer* arena, VAddr device_addr, u32 size);

    const Vulkan::Instance& instance;
    Vulkan::Scheduler& scheduler;
    // sanctuary: texel buffer ranges known not to alias an image, per image registry generation.
    struct ImageMiss {
        VAddr address = 0;
        u32 size = 0;
        u64 generation = ~0ULL;
    };
    std::array<ImageMiss, 256> image_miss_cache{};
    Vulkan::Runtime& runtime;
    Vulkan::StagingBufferPool& staging_pool;
    AmdGpu::Liverpool* liverpool;
    Core::MemoryManager* memory;
    TextureCache& texture_cache;
    std::unique_ptr<MemoryTracker> memory_tracker;

    StreamBuffer stream_buffer;
    Buffer gds_buffer;
    RangeSet gpu_modified_ranges;

    /// sanctuary (RecordHotReadbacks): a CPU write that had to wait for the GPU and download makes
    /// the GPU-written binding around it hot for a few seconds; each time a shader writes a hot
    /// range again, the next readback point copies it back in the background. DW8XL's fire event
    /// (Changshan): ~40 particle buffers a compute shader writes and the CPU refills every frame,
    /// each a full GPU wait before (half the GPU thread's time). SANCTUARY_BUFFER_READBACK=0: off.
    struct HotRange {
        u64 size{};
        std::chrono::steady_clock::time_point until{};
        bool written{};
    };
    void NoteGpuWrite(VAddr address, u64 size);
    void NoteHotCpuWrite(VAddr address);
    bool hot_readbacks{};
    std::mutex hot_mutex;
    std::unordered_map<VAddr, u64> recent_gpu_writes; ///< binding start -> size
    std::unordered_map<VAddr, HotRange> hot_ranges;
    std::atomic<bool> has_hot_ranges{false};

    /// sanctuary (SANCTUARY_SHARED_BUFFERS=1): the hot ranges as the PS4 has them, one memory for
    /// the CPU and the GPU. Their blocks are guest memory imported for the GPU
    /// (VK_EXT_external_memory_host, through the untracked second view of guest memory): bindings
    /// there use that buffer and the BDA page table points there; the pages stay unprotected, so
    /// CPU writes neither fault nor wait, and nothing is uploaded or downloaded. Ordering is the
    /// game's own (its fences), as on the PS4.
    struct SharedRegion {
        VAddr end{};
        std::shared_ptr<Buffer> buffer; ///< starts at its own cpu_addr, at or before the region
    };
    /// Guest memory imported around the shared regions, once per 32 MB window. A region that
    /// grows in small steps used to be imported again at each step, over 40 times in a few
    /// seconds (GitHub #42). Only the regions' blocks are bound through an import; the rest of the
    /// window stays in the arena.
    struct SharedImport {
        std::shared_ptr<Buffer> buffer;
        u8* host;
    };
    std::vector<SharedImport> shared_imports; ///< under shared_mutex
    std::shared_ptr<Buffer> ImportShared(VAddr start, VAddr end, u8* host);
    bool shared_buffers{};
    std::mutex shared_mutex;
    std::map<VAddr, SharedRegion> shared_regions;      ///< by start, block-aligned
    std::atomic<bool> has_shared{false};
    std::vector<std::pair<VAddr, u64>> share_requests; ///< under hot_mutex
    std::unordered_set<VAddr> share_refused;           ///< region starts not to share again
    u64 shared_bytes{};
    std::optional<std::pair<const Buffer*, u64>> SharedBinding(VAddr device_addr, u64 size);
    void PublishSharedSnapshotLocked();
    struct SharedFastEntry {
        VAddr start{};
        VAddr end{};
        VAddr buffer_cpu_addr{};
        const Buffer* buffer{};
    };
    static constexpr size_t MaxFastSharedRegions = 64;
    std::array<SharedFastEntry, MaxFastSharedRegions> shared_fast{};
    std::atomic<u32> shared_fast_count{0}; // > MaxFastSharedRegions falls back to shared_mutex
    std::atomic<u64> shared_seq{0};        // seqlock: odd while updating, even when stable
    bool OverlapsShared(VAddr device_addr, u64 size);
    bool MakeShared(VAddr device_addr, u64 size);
    void DropShared(VAddr start, VAddr end);
    void WriteBdaEntries(VAddr start, VAddr end, const Buffer* shared);
    /// A read of shared memory that only the CPU wrote gets a copy (SANCTUARY_SHARED_COPY=0: off).
    bool shared_copies{};
    u64 shared_copy_tick{}, shared_copy_bytes{}; ///< bytes copied for this submission
    bool TakeSharedCopy(u64 size, u64 tick);
    std::pair<const Buffer*, u64> StreamGuestData(VAddr device_addr, u32 size,
                                                  u64 alignment);
    SharedWrites shared_writes;
    std::unique_ptr<SharedCheck> shared_check; ///< SANCTUARY_SHARED_CHECK=1 (shared_check.h)

    std::unique_ptr<FaultManager> fault_manager;
    std::unique_ptr<Buffer> bda_pagetable_buffer;
    // sanctuary: the table covers the guest blocks below this one (it grows on demand; shaders
    // read past its end as zero, which is a fault, as for a block that is not resident).
    u64 bda_pagetable_blocks{};
    u64 bda_pagetable_max_blocks{};

    std::array<const Buffer*, MAX_ARENA_PAGES> address_space{};
    u64 arena_page_bits{MAX_ARENA_PAGE_BITS};
    u64 arena_page_size{u64{1} << MAX_ARENA_PAGE_BITS};
    u64 num_arena_pages{u64{1} << (ADDRESS_SPACE_BITS - MAX_ARENA_PAGE_BITS)};
    std::deque<Buffer> arenas;
    std::vector<ArenaBinds> pending_binds;
    Vulkan::Semaphore memory_semaphore;

    struct Backing : public Interval {
        vk::DeviceMemory memory;
        u64 offset;
        constexpr bool CanMergeWith(const Backing& other) const noexcept {
            return memory == other.memory && offset + (end - start) == other.offset;
        }
        constexpr Backing SubRange(u64 a, u64 b) const noexcept {
            return {{a, b}, memory, offset + (a - start)};
        }
    };
    IntervalList<Backing> resident_ranges;

    u64 resident_bytes{};
    u32 arena_memory_type_index{};
    std::optional<u32> arena_fallback_memory_type_index{};
    u32 block_size{};
    u32 block_shift{};
    u32 blocks_per_arena_page{};
    u32 blocks_per_arena_page_shift{};
};

} // namespace VideoCore
