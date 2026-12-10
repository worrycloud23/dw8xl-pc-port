// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary: SANCTUARY_AMD_PATHS_OFF=mixed,shaderext (or `all`). Runs the shared core without the device
// extensions only AMD drivers expose, so a tester on an RDNA2 card (#65) can tell an AMD-only
// code path of the port from the driver itself:
//   mixed      VK_AMD_mixed_attachment_samples is not enabled: passes whose colour and depth
//              sample counts differ get equal counts, as on Intel (vk_pipeline_cache.cpp)
//   shaderext  VK_AMD_shader_explicit_vertex_parameter, VK_AMD_gcn_shader and
//              VK_AMD_shader_trinary_minmax are not enabled: fragment shaders use
//              VK_KHR_fragment_shader_barycentric and the generic cube and min/max code
//              (changes the SPIR-V; folded into the shader binary cache version)
//
// GitHub #15 (AMD-only blocky musou effects) test switches, read where vk_instance.cpp enables
// device extensions, so the shader profile and every path follow:
//   SANCTUARY_NO_AMD_EXT=<list>|all  treats the listed device extensions as unavailable. Tokens
//              are full names (VK_AMD_gcn_shader) or their tail (gcn_shader); `all` is every
//              extension AMD exposes and NVIDIA does not (AmdOnlyExtensions). Shader-relevant
//              ones get their own shader binary cache version (NoAmdExtSalt).
//   SANCTUARY_FORCE_GENERAL_FEEDBACK=1  treats VK_EXT_attachment_feedback_loop_dynamic_state as
//              unavailable, which also drops VK_EXT_attachment_feedback_loop_layout: AMD's path
//              (images without the feedback usage, feedback loops in eGeneral) on NVIDIA.
//   SANCTUARY_FEEDBACK_LAYOUT_ONLY=1  keeps VK_EXT_attachment_feedback_loop_layout without the
//              dynamic state extension: NVIDIA's path (feedback usage, the feedback loop layout)
//              on AMD.

#pragma once

#include <array>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <string_view>
#include <vector>

namespace Vulkan::AmdPathsOff {

struct Flags {
    bool mixed{};
    bool shaderext{};

    bool Any() const {
        return mixed || shaderext;
    }
    bool operator==(const Flags&) const = default;
};

/// Tokens separated by commas or spaces, case-insensitive; `all` or `1` turn both on, unknown
/// tokens are ignored.
inline Flags Parse(const char* text) {
    Flags flags;
    if (!text) {
        return flags;
    }
    std::string_view rest{text};
    while (!rest.empty()) {
        const auto end = rest.find_first_of(", ");
        std::string token{rest.substr(0, end)};
        rest = end == std::string_view::npos ? std::string_view{} : rest.substr(end + 1);
        for (auto& c : token) {
            c = char(std::tolower(static_cast<unsigned char>(c)));
        }
        if (token == "all" || token == "1") {
            flags = Flags{.mixed = true, .shaderext = true};
        } else if (token == "mixed") {
            flags.mixed = true;
        } else if (token == "shaderext") {
            flags.shaderext = true;
        }
    }
    return flags;
}

/// The line a tester's last_run.log must contain; empty when nothing is on.
inline std::string Marker(Flags flags) {
    if (!flags.Any()) {
        return {};
    }
    std::string line = "GPU: amd paths off:";
    if (flags.mixed) {
        line += " mixed";
    }
    if (flags.shaderext) {
        line += " shaderext";
    }
    return line;
}

/// SANCTUARY_AMD_PATHS_OFF, read once; the marker goes to stdout (last_run.log) the first time.
inline Flags Current() {
    static const Flags flags = [] {
        const Flags parsed = Parse(std::getenv("SANCTUARY_AMD_PATHS_OFF"));
        if (parsed.Any()) {
            std::printf("%s\n", Marker(parsed).c_str());
        }
        return parsed;
    }();
    return flags;
}

/// Present on AMD (RX 7650 GRE, Z1E) and not on NVIDIA (RTX 4070 SUPER), GitHub #15 logs.
inline constexpr std::array<std::string_view, 7> AmdOnlyExtensions = {
    "VK_AMD_shader_explicit_vertex_parameter", "VK_EXT_shader_stencil_export",
    "VK_AMD_shader_image_load_store_lod",      "VK_AMD_gcn_shader",
    "VK_AMD_shader_trinary_minmax",            "VK_AMD_mixed_attachment_samples",
    "VK_EXT_shader_atomic_float2",
};

namespace Detail {
inline std::string Lower(std::string_view text) {
    std::string out{text};
    for (auto& c : out) {
        c = char(std::tolower(static_cast<unsigned char>(c)));
    }
    return out;
}
inline bool EnvOn(const char* name) {
    const char* value = std::getenv(name);
    return value && value[0] == '1';
}
/// SANCTUARY_NO_AMD_EXT as lower-case tokens; the marker line goes to stdout once.
inline const std::vector<std::string>& NoAmdExtTokens() {
    static const std::vector<std::string> tokens = [] {
        std::vector<std::string> result;
        const char* text = std::getenv("SANCTUARY_NO_AMD_EXT");
        std::string_view rest{text ? text : ""};
        while (!rest.empty()) {
            const auto end = rest.find_first_of(", ;");
            auto token = Lower(rest.substr(0, end));
            rest = end == std::string_view::npos ? std::string_view{} : rest.substr(end + 1);
            if (token == "all" || token == "1") {
                for (const auto name : AmdOnlyExtensions) {
                    result.push_back(Lower(name));
                }
            } else if (!token.empty()) {
                result.push_back(std::move(token));
            }
        }
        if (!result.empty()) {
            std::string line = "GPU: SANCTUARY_NO_AMD_EXT treats as unavailable:";
            for (const auto& token : result) {
                line += " " + token;
            }
            std::printf("%s\n", line.c_str());
        }
        return result;
    }();
    return tokens;
}
} // namespace Detail

/// SANCTUARY_NO_AMD_EXT lists `extension` (full name or a tail after '_').
inline bool NoAmdExtBlocks(std::string_view extension) {
    const auto name = Detail::Lower(extension);
    for (const auto& token : Detail::NoAmdExtTokens()) {
        if (name == token || (name.size() > token.size() &&
                              name.compare(name.size() - token.size(), token.size(), token) == 0 &&
                              name[name.size() - token.size() - 1] == '_')) {
            return true;
        }
    }
    return false;
}

/// SANCTUARY_FORCE_GENERAL_FEEDBACK=1 (see above).
inline bool ForceGeneralFeedback() {
    static const bool on = [] {
        const bool value = Detail::EnvOn("SANCTUARY_FORCE_GENERAL_FEEDBACK");
        if (value) {
            std::printf("GPU: SANCTUARY_FORCE_GENERAL_FEEDBACK: no attachment feedback loop "
                        "layout (eGeneral feedback loops, as on AMD)\n");
        }
        return value;
    }();
    return on;
}

/// SANCTUARY_FEEDBACK_LAYOUT_ONLY=1 (see above).
inline bool FeedbackLayoutOnly() {
    static const bool on = Detail::EnvOn("SANCTUARY_FEEDBACK_LAYOUT_ONLY");
    return on;
}

/// GitHub #15: a colour target a draw also samples is read from a copy taken once per pass
/// (TextureCache::FeedbackCopy). On by default without the attachment feedback loop layout
/// (`feedback_layout`: Instance::IsAttachmentFeedbackLoopLayoutSupported(); AMD's driver lacks the
/// dynamic state): there the target is sampled in eGeneral while it is drawn, and DW8XL's heat
/// haze (ps f7cec8557a910366) read garbage from it, black and coloured blocks. Read from the copy,
/// the scene stayed clean on the reporter's AMD GPU. SANCTUARY_FEEDBACK_COPY=1/0 forces it.
inline bool FeedbackCopy(bool feedback_layout) {
    static const bool on = [feedback_layout] {
        const char* v = std::getenv("SANCTUARY_FEEDBACK_COPY");
        const bool value = v && *v ? *v == '1' : !feedback_layout;
        std::printf("GPU: sampled render targets are read from %s\n",
                    value ? "a copy (SANCTUARY_FEEDBACK_COPY)" : "the target itself");
        return value;
    }();
    return on;
}

/// Whether vk_instance.cpp must treat `extension` as unavailable.
inline bool ExtensionBlocked(std::string_view extension) {
    if (extension == "VK_EXT_attachment_feedback_loop_dynamic_state" && ForceGeneralFeedback()) {
        return true;
    }
    return NoAmdExtBlocks(extension);
}

/// Shader binary cache salt of SANCTUARY_NO_AMD_EXT: a bit per AMD-only extension it blocks, and
/// one for anything else it lists (the profile may follow any extension).
inline std::uint32_t NoAmdExtSalt() {
    std::uint32_t salt = 0;
    for (std::uint32_t i = 0; i < AmdOnlyExtensions.size(); ++i) {
        if (NoAmdExtBlocks(AmdOnlyExtensions[i])) {
            salt |= 1u << i;
        }
    }
    for (const auto& token : Detail::NoAmdExtTokens()) {
        bool known = false;
        for (const auto name : AmdOnlyExtensions) {
            known |= NoAmdExtBlocks(name) && Detail::Lower(name).ends_with(token);
        }
        if (!known) {
            salt |= 1u << AmdOnlyExtensions.size();
        }
    }
    return salt;
}

} // namespace Vulkan::AmdPathsOff
