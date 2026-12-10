// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary: where the CPU time of the GPU-side threads goes (SANCTUARY_FRAME_STATS=1).
//
// Each thread has a role (stage A: the GPU command thread; stage B: the draw recording thread,
// vk_draw_pipe.h; the texture bind helper; the Vulkan recording thread) and per role a set of
// cycle counters (TSC). Code in a draw is split by laps: Begin() starts one on the calling
// thread, Mark(bucket) charges the time since the previous Begin()/Mark() to `bucket`, so
// consecutive steps cost one TSC read each. Scope charges a nested section on its own (two
// reads, the lap is not touched). Counters are written by one thread at a time (relaxed load
// and store, no locked instruction); driver.cpp reads them once per flip and prints them in
// each "Stall:" block and every 5 s next to "Frame stats:".
#pragma once
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <initializer_list>
#include <numeric>
#include <x86intrin.h>

namespace Vulkan {
class CpuProfile {
public:
    /// Prep: the draw-preparation scanner and workers. They walk the same pipeline code as
    /// stage A (RefreshGraphicsKey, GetProgram, StageSpecialization); without their own role
    /// their time landed in the StageA counters and inflated every per-lookup number there.
    enum Role : uint32_t { StageA, StageB, Helper, Recorder, Prep, NumRoles };
    enum Bucket : uint32_t {
        // Stage A only.
        Idle,            ///< waiting for guest submissions
        PipelineLookup,  ///< GetGraphicsPipeline / GetComputePipeline (key, hash, lookup)
        PacketBuild,     ///< PostDraw: register blocks, user data, constant ring copies
        DrainWait,       ///< waiting for stage B to run dry (all sites)
        DrainWaitSubmit, ///< of which at the submission end (OnSubmit)
        SubmitWork,      ///< OnSubmit after the drain: fault buffer, downloads, GC, TickFrame
        Submit,          ///< Rasterizer::Flush (vkQueueSubmit path, recorder sync)
        VoWait,          ///< WaitRegMem on a video out label
        // Stage A packet loop (liverpool.cpp): a finer split of "PM4 decode + other".
        Pm4Header,   ///< header read, NextPacket, loop glue
        Pm4Regs,     ///< ApplyGraphicsRegisterPacket: memcpy, dirty blocks, checksum
        Pm4Events,   ///< EventWrite / EventWriteEop / EventWriteEos and their fences
        Pm4MemOps,   ///< WriteData, DmaData, CopyData, MemSemaphore, Rewind, WaitRegMem
        Pm4Dispatch, ///< dispatch packets handled on this thread
        Pm4Indirect, ///< nested indirect buffers and the CE buffers (parsed on this thread)
        Pm4Commands, ///< guest commands (ProcessCommands)
        Pm4Drain,    ///< draining the draw pipe + deferred signals in the loop (see DrainWait)
        Pm4Yield,    ///< the packet task is suspended: the thread ran another task or slept
        Pm4Lock,     ///< of Pm4Commands: waiting for the submit lock (a sub-bucket, not summed)
        // sanctuary: the fine split of one draw on stage A (SANCTUARY_PERF_DIAG=1, "Stage A
        // detail:"). All of these are nested (CpuProfile::Scope / Stamp pairs), so the parent
        // buckets above still hold the whole step.
        KeyRegs,         ///< RefreshGraphicsKey: the key from the registers (no shaders)
        StageGet,        ///< GetProgram: program cache, StageSpecialization, permutation search
        SpecCtor,        ///< of which StageSpecialization (descriptor reads, fetch shader parse)
        SpecMatch,       ///< of which finding the matching permutation (operator==)
        KeyHash,         ///< GetGraphicsPipeline: the graphics_pipelines hash lookup
        RegCopy,         ///< PostDraw: the changed register blocks
        UserCopy,        ///< PostDraw: user data and flattened user data
        RingCopy,        ///< PostDraw: CollectRingBindings (descriptor reads, constant ring writes)
        PipeQueue,       ///< PostDraw: draw_pipe Begin/Commit
        // Draw recording (stage B, or stage A for draws it records itself).
        Unpack,          ///< packet decode into stage B's register copy, ring stamps
        PendingOps,      ///< FrameCapture::Poll + PopPendingOperations
        FrameHooks,      ///< DrawRecord before PrepareRenderState, upscaler/frame hooks after
        RenderState,     ///< PrepareRenderState (render targets, memo)
        Buffers,         ///< BindBuffers (buffer cache, uploads, constant ring), DMA sync
        Textures,        ///< BindTextures on this thread (texture cache, views, transitions)
        HelperWait,      ///< waiting for the texture helper (Join)
        DrawInputs,      ///< vertex and index buffers (resolve and bind)
        BeginRendering,  ///< BeginRendering, MarkPass, scheduler.BeginRendering
        Barriers,        ///< runtime.FlushBarriers
        Motion,          ///< object motion vectors
        Descriptors,     ///< pipeline->BindResources (descriptor writes, push constants)
        DynamicState,    ///< UpdateDynamicState
        Record,          ///< scheduler.Record of the draw, KickRecording
        Split,           ///< MaybeSplitSubmission (split submits)
        Dispatch,        ///< dispatches (direct and indirect) outside the binding buckets
        Indirect,        ///< indirect draws outside the binding buckets
        Special,         ///< FilterDraw packets (clears, resolves, depth copies)
        Tasks,           ///< ordered tasks (WriteData, fences, DMA, ...)
        Other,           ///< the rest of the draw (frame capture, GTAO, ResetBindings)
        // Counts, not cycles.
        Draws,           ///< direct draws recorded
        Lookups,         ///< pipeline lookups (stage A)
        CmdCount,        ///< guest commands run by ProcessCommands (flips, flushes, resolves)
        // Bytes, not cycles (stage A, per draw packet).
        PacketBytes,     ///< the whole packet committed to the draw pipeline
        RegBytes,        ///< of which the register blocks
        UserBytes,       ///< of which user data + flattened user data
        RingBytes,       ///< of which the constant ring bindings
        NumBuckets,
    };
    using Snapshot = std::array<std::array<uint64_t, NumBuckets>, NumRoles>;

    static bool Enabled() {
        static const bool enabled = [] {
            Calibration(); // starts the TSC calibration
            return std::getenv("SANCTUARY_FRAME_STATS") != nullptr;
        }();
        return enabled;
    }

    static void SetRole(Role r) {
        role = r;
    }

    /// Starts a lap on this thread.
    static void Begin() {
        if (Enabled()) {
            last = __rdtsc();
        }
    }

    /// Charges the time since the previous Begin()/Mark() on this thread to `bucket`.
    static void Mark(Bucket bucket) {
        if (Enabled()) {
            const uint64_t now = __rdtsc();
            Add(bucket, now - last);
            last = now;
        }
    }

    /// TSC now, or 0 when profiling is off. For a section that cannot be a Scope (it ends in the
    /// middle of a function): `const u64 t = Stamp(); ... Add(bucket, __rdtsc() - t);`
    static uint64_t Stamp() {
        return Enabled() ? __rdtsc() : 0;
    }

    static void Count(Bucket bucket) {
        if (Enabled()) {
            Add(bucket, 1);
        }
    }

    static void Add(Bucket bucket, uint64_t value) {
        auto& counter = data[role][bucket];
        counter.store(counter.load(std::memory_order_relaxed) + value,
                      std::memory_order_relaxed);
    }

    /// Charges its lifetime to `bucket` (does not touch the lap).
    class Scope {
    public:
        explicit Scope(Bucket bucket_) : bucket{bucket_}, start{Enabled() ? __rdtsc() : 0} {}
        ~Scope() {
            if (start) {
                Add(bucket, __rdtsc() - start);
            }
        }
        Scope(const Scope&) = delete;
        Scope& operator=(const Scope&) = delete;

    private:
        Bucket bucket;
        uint64_t start;
    };

    /// A TSC reading for timing a wait by hand, 0 when profiling is off.
    static uint64_t Now() {
        return Enabled() ? __rdtsc() : 0;
    }

    /// Charges the time since `start` (from Now()) to `bucket`; ignores the 0 of a disabled build.
    static void WaitSince(Bucket bucket, uint64_t start) {
        if (start) {
            Add(bucket, __rdtsc() - start);
        }
    }

    /// A deferred Mark: everything since the previous Begin()/Mark()/Section, plus this region, is
    /// charged to `bucket` at the end of the scope, so a region left through `continue` or `break`
    /// still lands where it belongs. The lap is left running from the end of the region.
    class Section {
    public:
        explicit Section(Bucket bucket_) : bucket{bucket_}, start{Enabled() ? __rdtsc() : 0} {
            if (start) {
                if (last != 0) {
                    Add(bucket, start - last);
                }
                last = start;
            }
        }
        ~Section() {
            if (start) {
                const uint64_t now = __rdtsc();
                Add(bucket, now - start);
                last = now;
            }
        }
        Section(const Section&) = delete;
        Section& operator=(const Section&) = delete;

    private:
        Bucket bucket;
        uint64_t start;
    };

    static Snapshot Take() {
        Snapshot result;
        for (uint32_t r = 0; r < NumRoles; ++r) {
            for (uint32_t b = 0; b < NumBuckets; ++b) {
                result[r][b] = data[r][b].load(std::memory_order_relaxed);
            }
        }
        return result;
    }

    static Snapshot Delta(const Snapshot& now, const Snapshot& before) {
        Snapshot result;
        for (uint32_t r = 0; r < NumRoles; ++r) {
            for (uint32_t b = 0; b < NumBuckets; ++b) {
                result[r][b] = now[r][b] - before[r][b];
            }
        }
        return result;
    }

    /// TSC cycles per millisecond, measured against steady_clock since the first call.
    static double CyclesPerMs() {
        const auto& start = Calibration();
        const double ms = std::chrono::duration<double, std::milli>(
                              std::chrono::steady_clock::now() - start.time)
                              .count();
        return ms > 100.0 ? double(__rdtsc() - start.tsc) / ms : 3.0e6;
    }

    /// Prints the split of `delta` (`frames` flips, `wall` TSC cycles) with `indent`.
    /// `per_draw`: adds the microseconds per draw of the largest recording buckets.
    static void Print(const char* indent, const Snapshot& delta, double frames, uint64_t wall,
                      bool per_draw) {
        const double cpm = CyclesPerMs();
        const double f = std::max(frames, 1.0);
        const auto ms = [&](uint64_t cycles) { return cycles / cpm / f; };
        const auto& a = delta[StageA];
        const auto& b = delta[StageB];
        uint64_t a_recording = 0, b_busy = 0;
        for (uint32_t i = Unpack; i <= Other; ++i) {
            a_recording += a[i];
            b_busy += b[i];
        }
        const uint64_t a_known = a[Idle] + a[PipelineLookup] + a[PacketBuild] + a[DrainWait] +
                                 a[SubmitWork] + a[Submit] + a[VoWait] + a_recording;
        const uint64_t a_active = wall > a[Idle] ? wall - a[Idle] : 0;
        const uint64_t a_rest = wall > a_known ? wall - a_known : 0;
        const char* unit = frames > 1.0 ? " ms/frame" : " ms";
        std::printf("%sCPU stage A (GPU thread)%s: active %.1f; pipeline lookup %.1f (%.0f), "
                    "draw packets %.1f, waits for stage B %.1f (at submission end %.1f), "
                    "submission end work %.1f, submits %.1f, VO label waits %.1f, recording "
                    "%.1f, PM4 decode + other %.1f\n",
                    indent, unit, ms(a_active), ms(a[PipelineLookup]), a[Lookups] / f,
                    ms(a[PacketBuild]), ms(a[DrainWait]), ms(a[DrainWaitSubmit]),
                    ms(a[SubmitWork]), ms(a[Submit]), ms(a[VoWait]), ms(a_recording),
                    ms(a_rest));
        // The split of "PM4 decode + other": the packet loop of liverpool.cpp, bucket by bucket.
        // `unexplained` is what is left of the rest (wall minus everything above).
        //
        // Pm4Header is the lap around a whole packet, so it also holds the Scopes that do not
        // touch the lap (PacketBuild = "draw packets", PipelineLookup): charge only the glue,
        // otherwise the two are summed twice and `unexplained` silently clamps to 0.
        const uint64_t pm4_nested = a[PacketBuild] + a[PipelineLookup];
        const uint64_t pm4_glue = a[Pm4Header] > pm4_nested ? a[Pm4Header] - pm4_nested : 0;
        static constexpr Bucket pm4[] = {Pm4Regs,   Pm4Events, Pm4MemOps, Pm4Dispatch,
                                         Pm4Indirect, Pm4Commands, Pm4Drain, Pm4Yield};
        uint64_t pm4_sum = pm4_glue;
        for (const Bucket bucket : pm4) {
            pm4_sum += a[bucket];
        }
        const uint64_t pm4_rest = a_rest > pm4_sum ? a_rest - pm4_sum : 0;
        std::printf("%sCPU stage A detail%s: glue %.1f, regs %.1f, events %.1f, mem ops "
                    "%.1f, dispatch %.1f, nested %.1f, commands %.1f (submit lock %.1f), "
                    "drains %.1f, suspended %.1f; unexplained %.1f\n",
                    indent, unit, ms(pm4_glue), ms(a[Pm4Regs]), ms(a[Pm4Events]),
                    ms(a[Pm4MemOps]), ms(a[Pm4Dispatch]), ms(a[Pm4Indirect]), ms(a[Pm4Commands]),
                    ms(a[Pm4Lock]), ms(a[Pm4Drain]), ms(a[Pm4Yield]), ms(pm4_rest));
        // Where the draw packets went (PacketBuild): the copies stage A makes into the ring,
        // and the rest (dirty block scan, packet header, draw_pipe Begin/Commit). When one
        // frame holds tens of ms here while the thread was not on the CPU, this line says which
        // copy (or the queue) was blocking. `guest commands` = ProcessCommands callbacks, the
        // flips, buffer flushes and texture resolves the guest threads handed to this thread.
        const uint64_t copies = a[RegCopy] + a[UserCopy] + a[RingCopy] + a[PipeQueue];
        const uint64_t packet_rest = a[PacketBuild] > copies ? a[PacketBuild] - copies : 0;
        std::printf("%sCPU stage A packets%s: reg copy %.2f, user data %.2f, ring %.2f, "
                    "queue %.2f, other %.2f; %.0f guest commands (%.1f ms each)\n",
                    indent, unit, ms(a[RegCopy]), ms(a[UserCopy]), ms(a[RingCopy]),
                    ms(a[PipeQueue]), ms(packet_rest), a[CmdCount] / f,
                    a[CmdCount] ? ms(a[Pm4Commands]) * f / double(a[CmdCount]) : 0.0);
        static constexpr const char* names[] = {
            "unpack",     "pending ops",   "frame hooks", "render state", "buffers",
            "textures",   "helper wait",   "vertex/index", "begin rendering", "barriers",
            "motion",     "descriptors",   "dynamic state", "record",     "split submits",
            "dispatches", "indirect draws", "special",     "tasks",        "other"};
        static_assert(std::size(names) == Other - Unpack + 1);
        std::printf("%sCPU stage B (draw recording)%s: busy %.1f, %.0f draws (%.2f us/draw);",
                    indent, unit, ms(b_busy), b[Draws] / f,
                    b[Draws] ? b_busy / cpm * 1000.0 / b[Draws] : 0.0);
        for (uint32_t i = Unpack; i <= Other; ++i) {
            std::printf(" %s %.2f", names[i - Unpack], ms(b[i]));
        }
        std::printf("; helper textures %.1f, Vulkan recorder %.1f\n", ms(delta[Helper][Textures]),
                    ms(delta[Recorder][Record]));
        if (per_draw && b[Draws]) {
            std::array<uint32_t, Other - Unpack + 1> order;
            for (uint32_t i = 0; i < order.size(); ++i) {
                order[i] = Unpack + i;
            }
            std::sort(order.begin(), order.end(),
                      [&](uint32_t x, uint32_t y) { return b[x] > b[y]; });
            std::printf("%sCPU stage B us/draw:", indent);
            for (uint32_t i = 0; i < 8 && b[order[i]]; ++i) {
                std::printf(" %s %.2f", names[order[i] - Unpack],
                            b[order[i]] / cpm * 1000.0 / b[Draws]);
            }
            std::printf("; stage A pipeline lookup %.2f us/lookup, draw packet %.2f us/draw\n",
                        a[Lookups] ? a[PipelineLookup] / cpm * 1000.0 / a[Lookups] : 0.0,
                        a[Lookups] ? a[PacketBuild] / cpm * 1000.0 / a[Lookups] : 0.0);
        }
    }

    /// sanctuary: the fine split of one draw on stage A, from the detail buckets above.
    /// SANCTUARY_PERF_DIAG=1 (with SANCTUARY_FRAME_STATS=1). Per pipeline lookup = per draw.
    static void PrintStageADetail(const char* indent, const Snapshot& delta, double frames) {
        static const bool enabled = [] {
            const char* value = std::getenv("SANCTUARY_PERF_DIAG");
            return value != nullptr && value[0] != '0';
        }();
        if (!enabled) {
            return;
        }
        const double cpm = CyclesPerMs();
        const auto& a = delta[StageA];
        const double lookups = double(a[Lookups]);
        const auto us = [&](Bucket b) {
            return lookups > 0.0 ? double(a[b]) / cpm * 1000.0 / lookups : 0.0;
        };
        const auto per_lookup = [&](Bucket b) {
            return lookups > 0.0 ? double(a[b]) / lookups : 0.0;
        };
        // What the detail buckets do not cover of the parent step (the two should stay small;
        // a negative value means the parent lost time to a nested lap - a measurement bug).
        const auto rest = [&](Bucket parent, std::initializer_list<Bucket> children) {
            const double sum = std::accumulate(children.begin(), children.end(), 0.0,
                                               [&](double acc, Bucket b) { return acc + us(b); });
            return us(parent) - sum;
        };
        (void)frames;
        std::printf("%sStage A detail: key regs %.2f, stage get %.2f (spec ctor %.2f, spec match "
                    "%.2f), key hash %.2f, lookup other %.2f us/lookup (%.0f lookups); reg copy "
                    "%.2f, user data %.2f, ring %.2f, queue %.2f, packet other %.2f us/packet "
                    "(packet %.2f); bytes/packet packet %.0f, regs %.0f, user %.0f, ring %.0f\n",
                    indent, us(KeyRegs), us(StageGet), us(SpecCtor), us(SpecMatch), us(KeyHash),
                    rest(PipelineLookup, {KeyRegs, StageGet, KeyHash}), lookups, us(RegCopy),
                    us(UserCopy), us(RingCopy), us(PipeQueue),
                    rest(PacketBuild, {RegCopy, UserCopy, RingCopy, PipeQueue}),
                    us(PacketBuild), per_lookup(PacketBytes), per_lookup(RegBytes),
                    per_lookup(UserBytes), per_lookup(RingBytes));
        // The preparation threads: their work is thrown away when the profile turns the prepared
        // draws off (SanctuaryToggle::DrawPreparation), and it used to be charged to stage A.
        const auto& p = delta[Prep];
        const auto pms = [&](Bucket b) { return double(p[b]) / cpm; };
        if (pms(StageGet) > 0.0 || pms(KeyRegs) > 0.0) {
            std::printf("%sPrep threads (not stage A): key regs %.1f, stage get %.1f (spec ctor "
                        "%.1f, spec match %.1f), key hash %.1f ms in this window\n",
                        indent, pms(KeyRegs), pms(StageGet), pms(SpecCtor), pms(SpecMatch),
                        pms(KeyHash));
        }
    }

private:
    struct Start {
        uint64_t tsc;
        std::chrono::steady_clock::time_point time;
    };
    static const Start& Calibration() {
        static const Start start{__rdtsc(), std::chrono::steady_clock::now()};
        return start;
    }

    static inline thread_local Role role = StageA;
    static inline thread_local uint64_t last = 0;
    static inline std::array<std::array<std::atomic<uint64_t>, NumBuckets>, NumRoles> data{};
};
} // namespace Vulkan
