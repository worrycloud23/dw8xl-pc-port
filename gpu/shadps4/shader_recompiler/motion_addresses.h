// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary: fills this session's buffer addresses into a vertex shader with object motion
// (runtime_info.h, MotionVectors). The shader cache keeps the code with the placeholders, so these
// shaders load at the next start like the others instead of being compiled again, which left the
// characters using them out of the first frames.
#pragma once

#include <optional>
#include <span>
#include <vector>
#include "common/types.h"
#include "shader_recompiler/runtime_info.h"

namespace Shader {

/// The code with the addresses filled in; nothing if it holds no placeholder.
inline std::optional<std::vector<u32>> ResolveMotionAddresses(std::span<const u32> code) {
    constexpr u32 OpConstant = 43, OpFunction = 54, HeaderWords = 5, ParamBytes = 32;
    std::optional<std::vector<u32>> resolved;
    for (size_t i = HeaderWords; i < code.size();) {
        const u32 op = code[i] & 0xffff, words = code[i] >> 16;
        if (words == 0 || words > code.size() - i || op == OpFunction) {
            break; // constants come before the first function
        }
        if (op == OpConstant && words == 5) {
            const u64 value = code[i + 3] | u64(code[i + 4]) << 32;
            u64 address = 0;
            if (value - MotionVectors::ParamsPlaceholder < ParamBytes) {
                address = MotionVectors::params_address + (value - MotionVectors::ParamsPlaceholder);
            } else if (value == MotionVectors::PositionsPlaceholder) {
                address = MotionVectors::positions_address;
            }
            if (address) {
                if (!resolved) {
                    resolved.emplace(code.begin(), code.end());
                }
                (*resolved)[i + 3] = u32(address);
                (*resolved)[i + 4] = u32(address >> 32);
            }
        }
        i += words;
    }
    return resolved;
}

} // namespace Shader
