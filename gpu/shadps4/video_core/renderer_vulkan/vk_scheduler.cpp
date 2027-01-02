// SPDX-FileCopyrightText: Copyright 2025 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <thread>
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <unordered_map>
#ifndef _WIN32
#include <dlfcn.h>
#include <execinfo.h>
#include <pthread.h>
#endif
#include <functional>

#include "sanctuary_copy.h"
#include "video_core/renderer_vulkan/vk_checkpoints.h"
#include "video_core/renderer_vulkan/vk_cpu_profile.h"
#include "video_core/renderer_vulkan/vk_gpu_profiler.h"
#include "sanctuary_toggles.h"
#include "video_core/renderer_vulkan/vk_wait_diagnostics.h"
#include "video_core/renderer_vulkan/vk_pass_stats.h"
#include "common/assert.h"
#include "common/debug.h"
#include "common/thread.h"
#include "imgui/renderer/texture_manager.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "sanctuary_threads.h"

namespace Vulkan {

std::mutex Scheduler::submit_mutex;
std::mutex Scheduler::compute_present_mutex;

std::mutex& Scheduler::PresentQueueMutex(const Instance& instance) {
    static std::mutex present_mutex;
    return instance.HasSeparatePresentQueue() ? present_mutex : submit_mutex;
}

Scheduler::Scheduler(const Instance& instance, bool threaded_recording, Target target_)
    : instance{instance},
      target{target_ == Target::ComputePresent && !instance.GetComputePresentQueue()
                 ? Target::Present
                 : target_},
      work_semaphore{instance},
      command_pool{instance, &work_semaphore,
                   target == Target::ComputePresent ? instance.GetComputePresentFamilyIndex()
                                                    : instance.GetGraphicsQueueFamilyIndex()} {
    // sanctuary: SANCTUARY_VK_RECORD_THREAD=0 records on the calling thread.
    const char* env = std::getenv("SANCTUARY_VK_RECORD_THREAD");
    if (threaded_recording && !(env && env[0] == '0')) {
        record_chunk = AcquireChunk();
        recorder_thread = std::jthread(std::bind_front(&Scheduler::RecorderThread, this));
        recording_threaded = true;
    }
#if TRACY_GPU_ENABLED
    profiler_scope = reinterpret_cast<tracy::VkCtxScope*>(std::malloc(sizeof(tracy::VkCtxScope)));
#endif
    AllocateWorkerCommandBuffers();
    priority_pending_ops_thread =
        std::jthread(std::bind_front(&Scheduler::PriorityPendingOpsThread, this));
}

Scheduler::~Scheduler() {
    if (recorder_thread.joinable()) {
        SyncRecording();
        recorder_thread.request_stop();
        recorder_cv.notify_all();
        recorder_thread.join();
    }
#if TRACY_GPU_ENABLED
    std::free(profiler_scope);
#endif
}

bool Scheduler::FullBarriers() {
    static const bool enabled = [] {
        const char* env = std::getenv("SANCTUARY_FULL_BARRIERS");
        const bool on = env && env[0] == '1';
        if (on) {
            // In last_run.log whatever the GPU log level, so a tester's log shows the mode.
            std::printf("GPU: full barriers on (SANCTUARY_FULL_BARRIERS=1)\n");
        }
        return on;
    }();
    return enabled;
}

void Scheduler::RecordFullBarrier(vk::CommandBuffer cmdbuf) {
    const vk::MemoryBarrier2 barrier{
        .srcStageMask = vk::PipelineStageFlagBits2::eAllCommands,
        .srcAccessMask = vk::AccessFlagBits2::eMemoryRead | vk::AccessFlagBits2::eMemoryWrite,
        .dstStageMask = vk::PipelineStageFlagBits2::eAllCommands,
        .dstAccessMask = vk::AccessFlagBits2::eMemoryRead | vk::AccessFlagBits2::eMemoryWrite,
    };
    cmdbuf.pipelineBarrier2(vk::DependencyInfo{
        .memoryBarrierCount = 1,
        .pMemoryBarriers = &barrier,
    });
}

void Scheduler::BeginRendering(const RenderState& new_state) {
    if (is_rendering && render_state == new_state) {
        return;
    }
    // sanctuary: the guest changed render targets (PassStats).
    if (is_rendering) {
        PassStats::PassEnded("(new targets)", 0);
    }
    EndRenderingScope();
    is_rendering = true;
    render_state = new_state;
    PassStats::passes_begun.fetch_add(1, std::memory_order_relaxed);

    std::array<vk::RenderingAttachmentInfo, 8> color_attachments;
    for (u32 i = 0; i < render_state.num_color_attachments; ++i) {
        const auto& cb = render_state.color_attachments[i];
        color_attachments[i] = vk::RenderingAttachmentInfo{
            .imageView = cb.image_view,
            .imageLayout = cb.image_layout,
            .loadOp = cb.is_clear ? vk::AttachmentLoadOp::eClear : vk::AttachmentLoadOp::eLoad,
            .storeOp = vk::AttachmentStoreOp::eStore,
            .clearValue = vk::ClearValue{.color = vk::ClearColorValue{.uint32 = cb.clear_value}},
        };
    }

    const auto& db = render_state.depth_stencil_attachment;
    const vk::RenderingAttachmentInfo depth_attachment = {
        .imageView = db.image_view,
        .imageLayout = db.image_layout,
        .loadOp = db.depth_clear ? vk::AttachmentLoadOp::eClear : vk::AttachmentLoadOp::eLoad,
        .storeOp = vk::AttachmentStoreOp::eStore,
        .clearValue =
            vk::ClearValue{.depthStencil = vk::ClearDepthStencilValue{.depth = std::bit_cast<float>(
                                                                          db.clear_value[0])}},
    };
    const vk::RenderingAttachmentInfo stencil_attachment = {
        .imageView = db.image_view,
        .imageLayout = db.image_layout,
        .loadOp = db.stencil_clear ? vk::AttachmentLoadOp::eClear : vk::AttachmentLoadOp::eLoad,
        .storeOp = vk::AttachmentStoreOp::eStore,
        .clearValue = vk::ClearValue{.depthStencil =
                                         vk::ClearDepthStencilValue{.stencil = db.clear_value[1]}},
    };

    const vk::RenderingInfo rendering_info = {
        .renderArea =
            {
                .offset = {0, 0},
                .extent = {render_state.width, render_state.height},
            },
        .layerCount = render_state.num_layers,
        .colorAttachmentCount = render_state.num_color_attachments,
        .pColorAttachments = color_attachments.data(),
        .pDepthAttachment = db.has_depth ? &depth_attachment : nullptr,
        .pStencilAttachment = db.has_stencil ? &stencil_attachment : nullptr,
    };

    if (!recording_threaded) {
        if (FullBarriers()) {
            RecordFullBarrier(current_cmdbuf);
        }
        current_cmdbuf.beginRendering(rendering_info);
        return;
    }
    // The attachment infos live on this stack frame: the recorded closure keeps copies.
    Record([info = rendering_info, color_attachments, depth_attachment,
            stencil_attachment](vk::CommandBuffer cmdbuf) mutable {
        info.pColorAttachments = color_attachments.data();
        if (info.pDepthAttachment) {
            info.pDepthAttachment = &depth_attachment;
        }
        if (info.pStencilAttachment) {
            info.pStencilAttachment = &stencil_attachment;
        }
        if (FullBarriers()) {
            RecordFullBarrier(cmdbuf);
        }
        cmdbuf.beginRendering(info);
    });
}

void Scheduler::EndRendering(std::source_location caller) {
    if (!is_rendering) {
        return;
    }
    PassStats::PassEnded(caller);
    EndRenderingScope();
}

void Scheduler::EndRenderingScope() {
    if (!is_rendering) {
        return;
    }
    is_rendering = false;
    InvalidateBindings();
    Record([](vk::CommandBuffer cmdbuf) {
        cmdbuf.endRendering();
        if (FullBarriers()) {
            RecordFullBarrier(cmdbuf);
        }
    });
}

void Scheduler::TraceDirectRecording(void* caller) {
    static const bool enabled = [] {
        const char* env = std::getenv("SANCTUARY_RECORDER_TRACE");
        return env && env[0] == '1';
    }();
    if (!enabled) {
        return;
    }
    static std::mutex mutex;
    static std::unordered_map<void*, u64> callers;
    static u64 calls;
    std::scoped_lock lk{mutex};
    ++callers[caller];
    if (++calls % 2000) {
        return;
    }
    std::vector<std::pair<u64, void*>> top;
    for (const auto& [address, count] : callers) {
        top.emplace_back(count, address);
    }
    std::ranges::sort(top, std::greater{});
    for (size_t i = 0; i < std::min<size_t>(top.size(), 8); ++i) {
#ifdef _WIN32
        struct { const char* dli_fname; void* dli_fbase; } info{nullptr, nullptr};
#else
        Dl_info info{};
        dladdr(top[i].second, &info);
#endif
        std::printf("Recorder sync caller: %llu x %s+0x%lx\n",
                    static_cast<unsigned long long>(top[i].first),
                    info.dli_fname ? info.dli_fname : "?",
                    static_cast<unsigned long>(reinterpret_cast<uintptr_t>(top[i].second) -
                                               reinterpret_cast<uintptr_t>(info.dli_fbase)));
    }
    callers.clear();
}

std::unique_ptr<RecordChunk> Scheduler::AcquireChunk() {
    std::scoped_lock lk{recorder_mutex};
    if (free_chunks.empty()) {
        return std::make_unique<RecordChunk>();
    }
    auto chunk = std::move(free_chunks.back());
    free_chunks.pop_back();
    return chunk;
}

void Scheduler::SignalAfterHostCopies(std::function<void()> signal) {
    if (!IsRecordingDeferred()) {
        WaitHostCopies();
        signal();
        return;
    }
    SanctuaryCopy::FlushBatch();
    deferred_signals_issued.fetch_add(1, std::memory_order_relaxed);
    Record([signal = std::move(signal), done = deferred_signals_done](vk::CommandBuffer) mutable {
        SanctuaryCopy::AfterCopies([signal = std::move(signal), done = std::move(done)] {
            signal();
            done->fetch_add(1, std::memory_order_release);
        });
    });
    KickRecording(true);
}

void Scheduler::WaitDeferredSignals() {
    const u64 issued = deferred_signals_issued.load(std::memory_order_relaxed);
    if (deferred_signals_done->load(std::memory_order_acquire) >= issued ||
        SanctuaryToggle::Disabled(SanctuaryToggle::OrderedGuestWrites)) {
        return;
    }
    SanctuaryStats::WaitTimer timer{SanctuaryStats::host_copies_wait_ns};
    KickRecording(true);
    while (deferred_signals_done->load(std::memory_order_acquire) < issued) {
        // Helps the copy threads the signals wait for.
        SanctuaryCopy::WaitAsync();
        std::this_thread::yield();
    }
}

void Scheduler::WaitHostCopies() {
    if (host_copies_done.load(std::memory_order_acquire) < host_copies_issued) {
        SanctuaryStats::WaitTimer timer{SanctuaryStats::host_copies_wait_ns};
        SanctuaryStats::host_copy_waits.fetch_add(1, std::memory_order_relaxed);
        KickRecording(true);
        while (host_copies_done.load(std::memory_order_acquire) < host_copies_issued) {
            std::this_thread::yield();
        }
    }
    SanctuaryStats::WaitTimer timer{SanctuaryStats::copy_threads_wait_ns};
    SanctuaryCopy::WaitAsync();
}

void Scheduler::CheckProducerThread(const char* what) {
    if (!recording_threaded || !record_guard || record_guard(record_guard_context)) {
        return;
    }
    void* frames[24];
    int n = 0;
#ifndef _WIN32
    n = backtrace(frames, 24);
#endif
    static std::mutex mutex;
    static std::unordered_map<void*, u64> callers; // by the caller of the scheduler method
    std::scoped_lock lk{mutex};
    void* const key = n > 2 ? frames[2] : nullptr;
    if (callers[key]++ || callers.size() > 64) {
        return;
    }
    char name[32] = "?";
#ifndef _WIN32
    pthread_getname_np(pthread_self(), name, sizeof(name));
#endif
    std::fprintf(stderr, "Record threads: %s from thread '%s' while another thread records\n",
                 what, name);
#ifndef _WIN32
    for (int i = 1; i < n; ++i) {
        Dl_info info{};
        if (dladdr(frames[i], &info) && info.dli_fname) {
            std::fprintf(stderr, "  #%d %s+0x%lx (%s)\n", i, info.dli_fname,
                         static_cast<unsigned long>(reinterpret_cast<uintptr_t>(frames[i]) -
                                                    reinterpret_cast<uintptr_t>(info.dli_fbase)),
                         info.dli_sname ? info.dli_sname : "?");
        }
    }
#endif
    std::fflush(stderr);
}

void Scheduler::KickRecording(bool force) {
    if (!recording_threaded) {
        return;
    }
    if (check_threads) {
        CheckProducerThread("KickRecording");
    }
    // Callers kick where nobody holds the raw command buffer: deferral resumes.
    direct_mode = false;
    // Batches of tens of KiB keep the queue handoff cheap relative to the work it carries.
    if (!force && full_chunks.empty() && record_chunk->Size() < 32 * 1024) {
        return;
    }
    if (full_chunks.empty() && record_chunk->Empty()) {
        return;
    }
    bool wake;
    {
        std::scoped_lock lk{recorder_mutex};
        for (auto& chunk : full_chunks) {
            recorder_queue.push_back(std::move(chunk));
        }
        if (!record_chunk->Empty()) {
            recorder_queue.push_back(std::move(record_chunk));
        }
        wake = recorder_sleeping;
        queued_chunks.store(recorder_queue.size(), std::memory_order_release);
    }
    full_chunks.clear();
    // A busy recorder picks the new chunks up by itself: waking it is a syscall per draw.
    if (wake) {
        recorder_cv.notify_one();
    }
    if (!record_chunk) {
        record_chunk = AcquireChunk();
    }
}

void Scheduler::SyncRecording() {
    if (!recording_threaded) {
        return;
    }
    KickRecording(true);
    SanctuaryStats::WaitTimer timer{SanctuaryStats::sync_recording_ns};
    std::unique_lock lk{recorder_mutex};
    recorder_idle_cv.wait(lk, [this] { return recorder_queue.empty() && !recorder_busy; });
}

void Scheduler::RecorderThread(std::stop_token stoken) {
    Common::SetCurrentThreadName("sanctuary:VkRecorder");
    SanctuaryThreads::PreferPerformanceCores("Vulkan recorder");
    CpuProfile::SetRole(CpuProfile::Recorder);
    while (true) {
        // Spin briefly before sleeping: the next chunk usually follows within microseconds,
        // and a sleeping recorder costs the GPU thread a wake-up syscall per kick.
        // 20 us everywhere (was 200 with 12+ hardware threads): Diablo III walking in New
        // Tristram at 60 FPS, the whole game 121% of a core instead of 128-129% (this thread 14%
        // instead of 22%), and the same 129-142 FPS uncapped (2026-11-16, two runs each).
        // SANCTUARY_RECORDER_SPIN_US sets it.
        static const auto spin_time = std::chrono::microseconds([] {
            if (const char* env = std::getenv("SANCTUARY_RECORDER_SPIN_US")) {
                return std::strtol(env, nullptr, 10);
            }
            return 20L;
        }());
        const auto spin_until = std::chrono::steady_clock::now() + spin_time;
        for (u32 spins = 1; queued_chunks.load(std::memory_order_acquire) == 0; ++spins) {
            __builtin_ia32_pause();
            // The clock is read every 256 pauses, not per iteration.
            if (!(spins & 255) &&
                (stoken.stop_requested() || std::chrono::steady_clock::now() >= spin_until)) {
                break;
            }
        }
        std::unique_ptr<RecordChunk> chunk;
        {
            std::unique_lock lk{recorder_mutex};
            recorder_sleeping = true;
            recorder_cv.wait(lk, stoken, [this] { return !recorder_queue.empty(); });
            recorder_sleeping = false;
            if (recorder_queue.empty()) {
                return; // stop requested
            }
            chunk = std::move(recorder_queue.front());
            recorder_queue.pop_front();
            queued_chunks.store(recorder_queue.size(), std::memory_order_release);
            recorder_busy = true;
        }
        // current_cmdbuf only changes after SyncRecording(), which waits for this thread.
        {
            const CpuProfile::Scope busy{CpuProfile::Record};
            chunk->Execute(current_cmdbuf);
        }
        {
            std::scoped_lock lk{recorder_mutex};
            free_chunks.push_back(std::move(chunk));
            recorder_busy = false;
            if (recorder_queue.empty()) {
                recorder_idle_cv.notify_all();
            }
        }
    }
}

void Scheduler::Flush(SubmitInfo& info) {
    // When flushing, we only send data to the driver; no waiting is necessary.
    SubmitExecution(info);
}

void Scheduler::Flush() {
    SubmitInfo info{};
    Flush(info);
}

void Scheduler::Finish(std::source_location caller) {
    // When finishing, we need to wait for the submission to have executed on the device.
    const u64 presubmit_tick = CurrentTick();
    const bool diagnose = WaitDiagnostics::Enabled();
    const auto start = diagnose ? std::chrono::steady_clock::now() : std::chrono::steady_clock::time_point{};
    SubmitInfo info{};
    SubmitExecution(info);
    const u64 submit_ns = diagnose ? std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now() - start).count() : 0;
    Wait(presubmit_tick, caller, submit_ns);
}

void Scheduler::WaitSubmitted(std::source_location caller) {
    const u64 tick = CurrentTick();
    if (tick > 1) {
        Wait(tick - 1, caller);
    }
}

void Scheduler::Wait(u64 tick, std::source_location caller, u64 submit_ns) {
    const bool diagnose = WaitDiagnostics::Enabled();
    auto start = diagnose ? std::chrono::steady_clock::now() : std::chrono::steady_clock::time_point{};
    if (tick >= work_semaphore.CurrentTick()) {
        // Make sure we are not waiting for the current tick without signalling
        SubmitInfo info{};
        Flush(info);
    }
    SanctuaryStats::WaitTimer timer{SanctuaryStats::tick_wait_ns};
    const auto submitted = diagnose ? std::chrono::steady_clock::now() : start;
    work_semaphore.Wait(tick);
    if (diagnose) {
        const auto completed = std::chrono::steady_clock::now();
        WaitDiagnostics::Get().Add(caller.file_name(), caller.line(),
            submit_ns + std::chrono::duration_cast<std::chrono::nanoseconds>(submitted - start).count(),
            std::chrono::duration_cast<std::chrono::nanoseconds>(completed - submitted).count());
    }
}

void Scheduler::PopPendingOperations() {
    if (num_pending_ops.load(std::memory_order_acquire) == 0) {
        return; // every draw comes here
    }
    std::unique_lock lk(pending_ops_mutex);
    // sanctuary: this runs on every draw and dispatch. Querying the timeline semaphore is an
    // ioctl, so it is skipped when nothing waits and done once per 32 calls (~0.3 ms; reading
    // the clock per draw instead was itself a hot spot).
    if (pending_ops.empty()) {
        return;
    }
    if (!work_semaphore.IsFree(pending_ops.front().gpu_tick)) {
        if ((++pending_polls & 31) != 0 && !SanctuaryToggle::Disabled(SanctuaryToggle::PendingPollLimit)) {
            return;
        }
        work_semaphore.Refresh();
    }
    while (!pending_ops.empty() && work_semaphore.IsFree(pending_ops.front().gpu_tick)) {
        pending_ops.front().callback();
        pending_ops.pop();
        num_pending_ops.fetch_sub(1, std::memory_order_release);
    }
}

void Scheduler::AllocateWorkerCommandBuffers() {
    const vk::CommandBufferBeginInfo begin_info = {
        .flags = vk::CommandBufferUsageFlagBits::eOneTimeSubmit,
    };

    current_cmdbuf = command_pool.Commit();
    Check(current_cmdbuf.begin(begin_info));

    // Invalidate dynamic state so it gets applied to the new command buffer.
    dynamic_state.Invalidate();
    InvalidateBindings();

#if TRACY_GPU_ENABLED
    auto* profiler_ctx = instance.GetProfilerContext();
    if (profiler_ctx) {
        static const auto scope_loc =
            GPU_SCOPE_LOCATION("Guest Frame", MarkersPalette::GpuMarkerColor);
        new (profiler_scope) tracy::VkCtxScope{profiler_ctx, &scope_loc, current_cmdbuf, true};
    }
#endif
}

void Scheduler::SubmitExecution(SubmitInfo& info) {
    // sanctuary (SANCTUARY_FRAME_STATS): a submission taking 8 ms or more prints where the time
    // went (one in-battle frame spent 47 ms in a split submission on the recording thread).
    using SlowClock = std::chrono::steady_clock;
    std::array<SlowClock::time_point, 10> steps{};
    u32 num_steps = 0;
    const auto step = [&] {
        if (SanctuaryStats::enabled) {
            steps[num_steps++] = SlowClock::now();
        }
    };
    step();
    std::scoped_lock lk{target == Target::ComputePresent ? compute_present_mutex
                        : target == Target::Present      ? PresentQueueMutex(instance)
                                                         : submit_mutex};
    step(); // 1: submit mutex (shared by the game's schedulers; the presenter's queue use too,
            //    unless presents have a queue of their own)
    const u64 signal_value = work_semaphore.NextTick();

#if TRACY_GPU_ENABLED
    auto* profiler_ctx = instance.GetProfilerContext();
    if (profiler_ctx) {
        profiler_scope->~VkCtxScope();
        TracyVkCollect(profiler_ctx, current_cmdbuf);
    }
#endif

    if (on_submit) {
        on_submit(info);
    }
    step(); // 2: on_submit (Rasterizer::OnSubmit)

    EndRendering();
    if (auto* profiler = GpuProfiler::Get(); profiler && profiler->Records(this)) {
        // Until the next submission's first timestamp: mostly the GPU waiting for it.
        profiler->Mark(0x5B317ull, [] { return std::string{"(between submissions: GPU idle)"}; });
    }
    SyncRecording();
    step(); // 3: recorder drain
    // Guest memory copies into staging read by this submission (copy threads).
    WaitHostCopies();
    step(); // 4: host copies
    if (before_end) {
        before_end(vk::CommandBuffer{current_cmdbuf});
    }
    Check(current_cmdbuf.end());
    step(); // 5: before_end + vkEndCommandBuffer

    const vk::Semaphore timeline = work_semaphore.Handle();
    info.AddSignal(timeline, signal_value);

    // A compute queue has no color output stage.
    const std::array<vk::PipelineStageFlags, 2> wait_stage_masks = {
        vk::PipelineStageFlagBits::eAllCommands,
        target == Target::ComputePresent ? vk::PipelineStageFlagBits::eAllCommands
                                         : vk::PipelineStageFlagBits::eColorAttachmentOutput,
    };

    const vk::TimelineSemaphoreSubmitInfo timeline_si = {
        .waitSemaphoreValueCount = info.num_wait_semas,
        .pWaitSemaphoreValues = info.wait_ticks.data(),
        .signalSemaphoreValueCount = info.num_signal_semas,
        .pSignalSemaphoreValues = info.signal_ticks.data(),
    };

    const vk::SubmitInfo submit_info = {
        .pNext = &timeline_si,
        .waitSemaphoreCount = info.num_wait_semas,
        .pWaitSemaphores = info.wait_semas.data(),
        .pWaitDstStageMask = wait_stage_masks.data(),
        .commandBufferCount = 1U,
        .pCommandBuffers = &current_cmdbuf,
        .signalSemaphoreCount = info.num_signal_semas,
        .pSignalSemaphores = info.signal_semas.data(),
    };

    ImGui::Core::TextureManager::Submit();
    const vk::Queue queue =
        target == Target::ComputePresent ? instance.GetComputePresentQueue()
        : target == Target::Present      ? instance.GetPresentQueue()
                                         : instance.GetGraphicsQueue();
    auto submit_result = queue.submit(submit_info, info.fence);
    Checkpoints::Check(submit_result, "submit");
    ASSERT_MSG(submit_result != vk::Result::eErrorDeviceLost, "Device lost during submit");
    step(); // 6: vkQueueSubmit

    work_semaphore.Refresh();
    AllocateWorkerCommandBuffers();
    if (after_begin) {
        after_begin(vk::CommandBuffer{current_cmdbuf});
    }
    step(); // 7: semaphore refresh, command buffer begin, after_begin

    // Apply pending operations
    PopPendingOperations();
    step(); // 8: pending operations
    if (SanctuaryStats::enabled && num_steps == 9) {
        const auto ms = [&](u32 i) {
            return std::chrono::duration<double, std::milli>(steps[i] - steps[i - 1]).count();
        };
        const double total =
            std::chrono::duration<double, std::milli>(steps[8] - steps[0]).count();
        if (total >= 8.0) {
            std::printf("Slow submit: %.1f ms (tick %llu): submit lock %.1f, on_submit %.1f, "
                        "recorder drain %.1f, host copies %.1f, end %.1f, vkQueueSubmit %.1f, "
                        "begin %.1f, pending ops %.1f\n",
                        total, static_cast<unsigned long long>(signal_value), ms(1), ms(2), ms(3),
                        ms(4), ms(5), ms(6), ms(7), ms(8));
        }
    }
}

void Scheduler::PriorityPendingOpsThread(std::stop_token stoken) {
    Common::SetCurrentThreadName("shadPS4:GpuSchedPriorityPendingOpsRunner");

    while (!stoken.stop_requested()) {
        PendingOp op;
        {
            std::unique_lock lk(priority_pending_ops_mutex);
            priority_pending_ops_cv.wait(lk, stoken,
                                         [this] { return !priority_pending_ops.empty(); });
            if (stoken.stop_requested()) {
                break;
            }

            op = std::move(priority_pending_ops.front());
            priority_pending_ops.pop();
        }

        work_semaphore.Wait(op.gpu_tick);
        if (stoken.stop_requested()) {
            break;
        }

        op.callback();
    }
}

void DynamicState::Commit(const Instance& instance, const vk::CommandBuffer& cmdbuf) {
    // A null command buffer only updates the dirty flags, exactly as recording would.
    CommitWith(instance.IsDepthBoundsSupported(), instance.IsDynamicColorWriteMaskSupported(),
               instance.IsAttachmentFeedbackLoopDynamicStateSupported(), [&](auto&& command) {
                   if (cmdbuf) {
                       command(cmdbuf);
                   }
               });
}

} // namespace Vulkan
