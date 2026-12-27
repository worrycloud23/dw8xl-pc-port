// SPDX-FileCopyrightText: Copyright 2026 bbport contributors
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include "common/types.h"
#include "video_core/renderer_vulkan/vk_common.h"

namespace Vulkan {
class Instance;
}

/// sanctuary: GPU checkpoints (SANCTUARY_GPU_CHECKPOINTS=1), after vk_checkpoints of
/// github.com/Supermedo/bloodborne_pc (17b8264, GPL-2.0-or-later). Every draw and dispatch of the
/// game leaves a numbered marker in the command stream before and after it (NVIDIA:
/// VK_NV_device_diagnostic_checkpoints, AMD: VK_AMD_buffer_marker). After a device loss the log
/// names the last work the GPU started and finished, with the game's shader hashes. Off, a marker
/// costs a branch.
namespace Vulkan::Checkpoints {

/// Whether SANCTUARY_GPU_CHECKPOINTS asks for them; the extensions are enabled only then.
/// 2: the markers are printed every 600 frames as well (a check without a device loss).
bool Wanted();

/// After the device and its allocator were made. `nvidia` / `amd`: the extension that is enabled.
void Init(const Instance& instance, bool nvidia, bool amd);

/// A new marker for work about to be recorded, in the order of the commands; 0 when off.
/// `what` must be a literal. Draws: vertex and pixel shader, indices; dispatches: shader, 0, groups.
u32 Note(const char* what, u64 a, u64 b, u64 c);

/// In the command buffer, before and after the work `Note` returned `id` for.
void Start(vk::CommandBuffer cmdbuf, u32 id);
void Finish(vk::CommandBuffer cmdbuf, u32 id);

/// Every place that sees the result of a wait, submission or present, before it gives up: on a
/// device loss, writes the report once. Other threads wait for it, so none ends the process first.
void Check(vk::Result result, const char* where);

} // namespace Vulkan::Checkpoints
