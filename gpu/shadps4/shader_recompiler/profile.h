// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include "common/types.h"

namespace Shader {

struct Profile {
    u32 max_viewport_width{};
    u32 max_viewport_height{};
    u32 max_shared_memory_size{};
    u32 supported_spirv{0x00010000};
    u32 subgroup_size{};
    u32 sparse_page_shift{};
    bool support_int8{};
    bool support_int16{};
    bool support_int64{};
    bool support_float16{};
    bool support_float64{};
    bool supports_denorm_behavior_independence{};
    bool supports_rounding_mode_independence{};
    bool support_fp16_denorm_preserve{};
    bool support_fp16_denorm_flush{};
    bool support_fp16_round_to_zero{};
    bool support_fp32_denorm_preserve{};
    bool support_fp32_denorm_flush{};
    bool support_fp32_round_to_zero{};
    bool support_fp64_denorm_preserve{};
    bool support_fp64_denorm_flush{};
    bool support_fp64_round_to_zero{};
    bool support_fp16_signed_zero_inf_nan_preserve{};
    bool support_fp32_signed_zero_inf_nan_preserve{};
    bool support_fp64_signed_zero_inf_nan_preserve{};
    bool supports_image_load_store_lod{};
    bool supports_native_cube_calc{};
    bool supports_trinary_minmax{};
    bool supports_buffer_fp32_atomic_min_max{};
    bool supports_image_fp32_atomic_min_max{};
    bool supports_buffer_int64_atomics{};
    bool supports_shared_int64_atomics{};
    bool supports_workgroup_explicit_memory_layout{};
    bool supports_amd_shader_explicit_vertex_parameter{};
    bool supports_fragment_shader_barycentric{};
    bool supports_shader_subgroup_clock{};
    bool has_broken_spirv_clamp{};
    bool lower_left_origin_mode{};
    bool needs_manual_interpolation{};
    /// sanctuary: NVIDIA without fragment shader barycentrics (Pascal and older).
    bool needs_integer_interpolation_fix{};
    bool needs_lds_barriers{};
    bool needs_buffer_offsets{};
    bool needs_unorm_fixup{};
    bool needs_clip_distance_emulation{};
    bool supports_shader_stencil_export{};
    /// sanctuary: SANCTUARY_LIGHTING_TEST=dref (vk_lighting_test.h): depth comparisons return the result
    /// in all four channels instead of (v, 0, 0, 0).
    bool dref_broadcast{};
    /// sanctuary (GitHub #15): SANCTUARY_STRICT_LOG_EXP=1: V_LOG_F32 / V_EXP_F32 give GCN's results
    /// for the inputs SPIR-V leaves undefined (log2 of zero, denormals, negatives; exp2 of
    /// infinities) instead of the driver's. Part of the profile: a change rebuilds the cache.
    bool strict_log_exp{};
    /// sanctuary (GitHub #15): SANCTUARY_CLAMP_PS=<hash>: that pixel shader's colour exports are
    /// clamped (NaN to 0): mode 1 alpha to [0, 1]; mode 2 also RGB to [0, 65504].
    u64 clamp_ps_hash{};
    u32 clamp_ps_mode{};
    /// sanctuary (GitHub #19): SANCTUARY_FRAGCOORD_DITHER=0 restores the old scaling of
    /// FragCoord for dither/parity maths (fract/floor/trunc/float-to-int). On by default: such
    /// uses ran on the guest-scaled coordinate and beat against the raster grid at non-integer
    /// scales (vertical stripes). Part of the profile: a change rebuilds the cache.
    bool fragcoord_dither_raw{true};
    /// sanctuary (GitHub #41): 3 (default): DW8XL's AO uses four fixed rotations in each 2x2 pixel
    /// quad and their mean. SANCTUARY_AO_NOISE=1 repeats the game's 4x4 rotation texture every 4
    /// pixels instead (a fine grid of dots); 2 also decodes it as 2n-1 instead of 0.5n-1; 0 is the
    /// game's stretched texture, which left a faint shifted copy of each character. Part of the
    /// profile: a change rebuilds the cache.
    u8 dw8_ao_noise{3};
    /// sanctuary (GitHub #41): DW8XL's AO counts samples past the screen edge as open instead of
    /// reading the edge row (a dark band along the bottom). SANCTUARY_AO_EDGE=0 restores the game's
    /// behaviour. Part of the profile: a change rebuilds the cache.
    bool dw8_ao_edge{true};
    /// sanctuary (GitHub #46): DW8XL's depth of field keeps sharp characters out of the blurred
    /// background (no glow around them). SANCTUARY_DOF_HALO=1 restores the game's behaviour (0 here).
    /// The value is the version of the change: 2 limits the blur amount to 1, 3 also the highlights,
    /// 4 counts no amount for the samples whose colour the game leaves out.
    /// Part of the profile: a change rebuilds the cache.
    u8 dw8_dof_no_halo{4};

    bool operator==(const Profile&) const = default;
};

} // namespace Shader
