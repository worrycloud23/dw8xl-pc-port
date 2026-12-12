// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary: other programs on this computer that the runtime adapts to.
#pragma once

namespace SanctuaryHost {
/// RivaTuner Statistics Server (also the on-screen display of MSI Afterburner) is running. Its
/// overlay, drawn when a frame is presented, showed on only some frames while presents went to a
/// second queue of the graphics family: Vulkan::Instance presents on the graphics queue then.
bool RtssRunning();
/// ReShade's Vulkan layer is loaded in this process (installed for all Vulkan programs, it loads
/// with the Vulkan instance). It crashed in the NVIDIA driver on the first present while presents
/// went to a second queue (GitHub #28): Vulkan::Instance presents on the graphics queue then.
bool ReshadeLoaded();
} // namespace SanctuaryHost
