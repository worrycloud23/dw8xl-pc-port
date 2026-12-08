// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary: frame analyzer. Creating the file named by SANCTUARY_CAPTURE_TRIGGER records the next full
// frame: every render pass (targets, depth, draw count, shaders, sampled textures) and compute
// dispatch, in order, plus the buffer that was presented. Input for placing a temporal
// upscaler (scene color, depth, motion vectors, UI) in the game's frame.

#pragma once

#include <atomic>
#include <cstdio>
#include <string>
#include <vector>

#include "common/types.h"
#include "video_core/renderer_vulkan/vk_common.h"

namespace VideoCore {
struct ImageInfo;
}

namespace Vulkan {

class FrameCapture {
public:
    /// VideoOut thread, per flip: frame boundary, presented buffer, trigger file check.
    static void OnFlip(VAddr presented_address);
    /// GPU thread, when the command stream submits a flip. With SANCTUARY_CAPTURE_BY_FLIP=1 a
    /// recording runs from one submitted flip to the next (games whose HUD writes the display
    /// buffer in many passes; counting display passes cut those frames short).
    static void OnGpuFlip();

    /// VideoOut: a display buffer the game registered. A pass drawing into one starts a frame
    /// in the GPU command stream (the flip itself runs a frame behind).
    static void AddDisplayBuffer(VAddr address);
    static bool IsDisplayBuffer(VAddr address);

    /// GPU thread: whether passes are being looked at (armed or recording; cheap).
    static bool Active() {
        return state.load(std::memory_order_relaxed) != Idle;
    }
    /// Flips so far (a frame number).
    static u64 Flips() {
        return flips.load(std::memory_order_relaxed);
    }
    /// GPU thread: whether a frame is being recorded right now.
    static bool IsRecording() {
        return state.load(std::memory_order_relaxed) == Recording;
    }
    /// GPU thread: the pass being recorded: its number in the pass list of the capture file (the
    /// `#N` lines of frame_*.txt), `~0u` when no pass is open.
    /// sanctuary (GitHub #15): a SANCTUARY_DIAG_STATS line names it, so a NaN in run.log is found in
    /// the pass list without counting passes by hand.
    static u32 CurrentPassIndex();
    /// GPU thread: whether pass `index` (its `#N`, or `~0u` for the pass being recorded) was opened
    /// and, if so, the hash of the shader that last drew in it (pixel shader, or `compute`).
    static bool PassInfo(u32 index, u64* shader, bool* compute);
    /// GPU thread, at every draw/dispatch: starts or ends a recording at frame boundaries.
    static void Poll();

    /// `state`: the pass's census line (vk_pass_census.h), kept with the first pipeline that
    /// opened the pass.
    static void BeginPass(const VideoCore::ImageInfo* const* colors, u32 num_colors,
                          const VideoCore::ImageInfo* depth, std::string census);
    static void Draw(u64 vs_hash, u64 ps_hash, u32 num_indices, u32 num_instances);
    static void Dispatch(u64 cs_hash, u32 x, u32 y, u32 z);
    static void Sampled(const VideoCore::ImageInfo& info, bool storage,
                        vk::Format view_format = vk::Format::eUndefined);
    /// GPU thread: a line kept with the next draw's dumped constants.
    static void Text(std::string text);
    /// Contents of a bound buffer (first 1 KiB), kept for small passes and a pass's first draw.
    static void Buffer(u64 stage_hash, u32 slot, VAddr address, const void* data, u64 size);
    static void Note(const char* text);

    /// In-game menu: records the next full frame (as the trigger file does).
    static void Request();
    /// What the last request did, for the menu: empty, "Capturing...", the file or an error.
    static std::string LastResult();

private:
    enum : u32 { Idle, Armed, Recording };
    static inline std::atomic<u32> state{Idle};
    static inline std::atomic<u64> flips{0};
    static inline std::atomic<VAddr> last_presented{0};
    static inline std::atomic<bool> requested{false};
};

} // namespace Vulkan
