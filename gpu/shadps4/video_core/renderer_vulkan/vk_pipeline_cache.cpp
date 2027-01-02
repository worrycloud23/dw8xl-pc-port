// SPDX-FileCopyrightText: Copyright 2024-2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <unordered_map>
#include <mutex>
#include <ranges>
#include <string>
#include <unordered_set>
#include "sanctuary_threads.h"

#include "common/elf_info.h"
#include "common/hash.h"
#include "common/thread.h"
#include "common/io_file.h"
#include "common/path_util.h"
#include "core/debug_state.h"
#include "core/emulator_settings.h"
#include "shader_recompiler/frontend/decode.h"
#include "shader_recompiler/backend/spirv/emit_spirv.h"
#include "shader_recompiler/info.h"
#include "shader_recompiler/recompiler.h"
#include "shader_recompiler/runtime_info.h"
#include "sanctuary_settings.h"
#include "video_core/amdgpu/liverpool.h"
#include "video_core/cache_storage.h"
#include "video_core/renderer_vulkan/liverpool_to_vk.h"
#include "video_core/renderer_vulkan/vk_cpu_profile.h"
#include "video_core/renderer_vulkan/vk_depth_stencil_state.h"
#include "video_core/renderer_vulkan/motion_history.h"
#include "video_core/renderer_vulkan/vk_camera_motion.h"
#include "video_core/renderer_vulkan/vk_draw_prep.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_lighting_test.h"
#include "video_core/renderer_vulkan/vk_pipeline_serialization.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "video_core/renderer_vulkan/vk_shader_util.h"

namespace Vulkan {

// sanctuary: stream-out the runtime does as transform feedback: stream 0 only, into buffer 0 only
// (DW8XL's fire particles), not with an on-chip GS, and only when the device has it.
static bool StreamOutAsXfb(const Instance& instance, const AmdGpu::Regs& regs) {
    return instance.IsTransformFeedbackSupported() && !regs.vgt_gs_mode.onchip &&
           regs.vgt_strmout_config.raw == 1 && regs.vgt_strmout_buffer_config.stream_0_buf_en == 1 &&
           regs.vgt_strmout_buffer_config.stream_1_buf_en == 0 &&
           regs.vgt_strmout_buffer_config.stream_2_buf_en == 0 &&
           regs.vgt_strmout_buffer_config.stream_3_buf_en == 0 && regs.reg_array[0xA2B5] != 0;
}

using Shader::HwStage;
using Shader::Output;
using Shader::SwStage;

struct AsyncShaderCompilation {
    AsyncJob<std::shared_ptr<AsyncShaderCompilation>> job;
    Shader::Info info;
    Shader::RuntimeInfo runtime{};
    std::vector<u32> code, user_data, geometry_code, binary;
    std::unique_ptr<Shader::Pools> pools;
    CompilerPool<Shader::Pools>* pool_cache{};
    std::optional<Shader::IR::Program> ir;
    Shader::StageSpecialization spec;
    Shader::Gcn::FetchShaderSnapshot fetch;
    Shader::Backend::Bindings binding;
    vk::Device device;
    vk::ShaderModule module{};
    size_t permutation{};
    bool initial{};
    ~AsyncShaderCompilation() {
        ir.reset();
        if (pools) {
            pool_cache->Recycle(std::move(pools));
        }
        if (module) {
            device.destroyShaderModule(module);
        }
    }
};

struct AsyncGraphicsCompilation {
    AsyncJob<std::shared_ptr<AsyncGraphicsCompilation>> job;
    PipelineSelection selection;
    std::array<std::unique_ptr<Shader::Info>, MaxShaderStages> infos;
    std::array<std::vector<u32>, MaxShaderStages> user_data;
    std::array<Shader::Gcn::FetchShaderSnapshot, MaxShaderStages> fetch;
    std::array<const Shader::Info*, MaxShaderStages> live_infos;
    GraphicsPipeline::SerializationSupport data;
    std::unique_ptr<GraphicsPipeline> pipeline;
    bool failure_logged = false;
};

constexpr static auto SpirvVersion1_6 = 0x00010600U;

constexpr static std::array DescriptorHeapSizes = {
    vk::DescriptorPoolSize{vk::DescriptorType::eUniformBuffer, 512},
    vk::DescriptorPoolSize{vk::DescriptorType::eStorageBuffer, 8192},
    vk::DescriptorPoolSize{vk::DescriptorType::eSampledImage, 8192},
    vk::DescriptorPoolSize{vk::DescriptorType::eStorageImage, 1024},
    vk::DescriptorPoolSize{vk::DescriptorType::eSampler, 1024},
};

static u32 MapOutputs(std::span<Shader::OutputMap, 3> outputs, const AmdGpu::VsOutputControl& ctl) {
    u32 num_outputs = 0;

    if (ctl.vs_out_misc_enable) {
        auto& misc_vec = outputs[num_outputs++];
        misc_vec[0] = ctl.use_vtx_point_size ? Output::PointSize : Output::None;
        misc_vec[1] = ctl.use_vtx_edge_flag
                          ? Output::EdgeFlag
                          : (ctl.use_vtx_gs_cut_flag ? Output::GsCutFlag : Output::None);
        misc_vec[2] =
            ctl.use_vtx_kill_flag
                ? Output::KillFlag
                : (ctl.use_vtx_render_target_idx ? Output::RenderTargetIndex : Output::None);
        misc_vec[3] = ctl.use_vtx_viewport_idx ? Output::ViewportIndex : Output::None;
    }

    if (ctl.vs_out_ccdist0_enable) {
        auto& ccdist0 = outputs[num_outputs++];
        ccdist0[0] = ctl.IsClipDistEnabled(0)
                         ? Output::ClipDist0
                         : (ctl.IsCullDistEnabled(0) ? Output::CullDist0 : Output::None);
        ccdist0[1] = ctl.IsClipDistEnabled(1)
                         ? Output::ClipDist1
                         : (ctl.IsCullDistEnabled(1) ? Output::CullDist1 : Output::None);
        ccdist0[2] = ctl.IsClipDistEnabled(2)
                         ? Output::ClipDist2
                         : (ctl.IsCullDistEnabled(2) ? Output::CullDist2 : Output::None);
        ccdist0[3] = ctl.IsClipDistEnabled(3)
                         ? Output::ClipDist3
                         : (ctl.IsCullDistEnabled(3) ? Output::CullDist3 : Output::None);
    }

    if (ctl.vs_out_ccdist1_enable) {
        auto& ccdist1 = outputs[num_outputs++];
        ccdist1[0] = ctl.IsClipDistEnabled(4)
                         ? Output::ClipDist4
                         : (ctl.IsCullDistEnabled(4) ? Output::CullDist4 : Output::None);
        ccdist1[1] = ctl.IsClipDistEnabled(5)
                         ? Output::ClipDist5
                         : (ctl.IsCullDistEnabled(5) ? Output::CullDist5 : Output::None);
        ccdist1[2] = ctl.IsClipDistEnabled(6)
                         ? Output::ClipDist6
                         : (ctl.IsCullDistEnabled(6) ? Output::CullDist6 : Output::None);
        ccdist1[3] = ctl.IsClipDistEnabled(7)
                         ? Output::ClipDist7
                         : (ctl.IsCullDistEnabled(7) ? Output::CullDist7 : Output::None);
    }

    return num_outputs;
}

// sanctuary: DW8XL depth of field. This pixel shader (the post chain's generic full-screen vertex
// shader 64d0a80d25ddb7f7) turns the scene depth into the circle of confusion through a 512x1
// curve and writes it to the HDR scene's alpha only; the half-size blur (973e17d4605ec771) and the
// final composite (479d972ec0dcacc6) read it. 0: as the game; else the strength in percent + 1.
static u8 Dw8DofCocScale(u64 pgm_hash) {
    constexpr u64 Dw8DofCocPs = 0x985da567bf9c1768ULL;
    if (pgm_hash != Dw8DofCocPs) {
        return 0;
    }
    const auto& settings = SanctuarySettings::Get();
    const int strength =
        settings.depth_of_field.load(std::memory_order_relaxed)
            ? std::clamp(settings.dof_strength.load(std::memory_order_relaxed), 0, 100)
            : 0;
    return strength == 100 ? 0 : u8(strength + 1);
}

const Shader::RuntimeInfo& PipelineCache::BuildRuntimeInfo(PipelineSelection& sel, HwStage stage,
                                                             SwStage l_stage) {
    auto& info = sel.runtime_infos[u32(l_stage)];
    const auto& regs = (*sel.regs);
    const auto BuildCommon = [&](const auto& program) {
        info.props.num_user_data = program.settings.num_user_regs;
        info.props.num_input_vgprs = program.settings.vgpr_comp_cnt;
        info.props.num_allocated_vgprs = program.NumVgprs();
        info.props.fp_denorm_mode32 = program.settings.fp_denorm_mode32;
        info.props.fp_denorm_mode16_64 = program.settings.fp_denorm_mode64;
        info.props.fp_round_mode32 = program.settings.fp_round_mode32;
        info.props.fp_round_mode16_64 = program.settings.fp_round_mode64;
        info.props.dx10_clamp = program.settings.dx10_clamp;
    };
    info.Initialize(stage, l_stage);
    switch (stage) {
    case HwStage::Local: {
        BuildCommon(regs.ls_program);
        Shader::TessellationDataConstantBuffer tess_constants{};
        const auto* hull_info = sel.infos[u32(SwStage::TessellationControl)];
        hull_info->ReadTessConstantBuffer(tess_constants);
        info.hw.ls.ls_stride = tess_constants.ls_stride;
        break;
    }
    case HwStage::Hull:
        BuildCommon(regs.hs_program);
        break;
    case HwStage::Export:
        BuildCommon(regs.es_program);
        info.hw.es.vertex_data_size = regs.vgt_esgs_ring_itemsize;
        break;
    case HwStage::Geometry: {
        BuildCommon(regs.gs_program);
        info.hw.gs.num_outputs = MapOutputs(info.hw.gs.outputs, regs.vs_output_control);
        info.hw.gs.output_vertices = regs.vgt_gs_max_vert_out;
        info.hw.gs.num_invocations =
            regs.vgt_gs_instance_cnt.IsEnabled() ? regs.vgt_gs_instance_cnt.count : 1;
        if (regs.stage_enable.raw == AmdGpu::ShaderStageEnable::LsHsEsGs) {
            info.hw.gs.in_primitive = [&]() {
                switch (regs.tess_config.topology) {
                case AmdGpu::TessellationTopology::Point:
                    return AmdGpu::PrimitiveType::PointList;
                case AmdGpu::TessellationTopology::Line:
                    return AmdGpu::PrimitiveType::LineList;
                case AmdGpu::TessellationTopology::TriangleCw:
                case AmdGpu::TessellationTopology::TriangleCcw:
                    return AmdGpu::PrimitiveType::TriangleList;
                default:
                    UNREACHABLE();
                }
            }();
        } else {
            info.hw.gs.in_primitive = regs.primitive_type;
        }
        for (u32 stream_id = 0; stream_id < Shader::GsMaxOutputStreams; ++stream_id) {
            info.hw.gs.out_primitive[stream_id] =
                regs.vgt_gs_out_prim_type.GetPrimitiveType(stream_id);
        }
        info.hw.gs.in_vertex_data_size = regs.vgt_esgs_ring_itemsize;
        info.hw.gs.out_vertex_data_size = regs.vgt_gs_vert_itemsize[0];
        info.hw.gs.mode = regs.vgt_gs_mode.mode;
        const auto params_vc = AmdGpu::GetParams(regs.vs_program);
        info.hw.gs.vs_copy = params_vc.code;
        info.hw.gs.vs_copy_hash = params_vc.hash;
        info.hw.gs.xfb_stride = StreamOutAsXfb(instance, regs) ? regs.reg_array[0xA2B5] * 4 : 0;
        DumpShader(info.hw.gs.vs_copy, info.hw.gs.vs_copy_hash, Shader::HwStage::Vertex, 0,
                   "copy.bin");
        break;
    }
    case HwStage::Vertex: {
        BuildCommon(regs.vs_program);
        info.hw.vs.user_clip_plane_mask = regs.clipper_control.user_clip_plane_enable;
        info.hw.vs.num_outputs = MapOutputs(info.hw.vs.outputs, regs.vs_output_control);
        info.hw.vs.emulate_depth_negative_one_to_one =
            !instance.IsDepthClipControlSupported() &&
            regs.clipper_control.clip_space == AmdGpu::ClipSpace::MinusWToW;
        info.hw.vs.clip_disable = regs.IsClipDisabled();
        info.hw.vs.motion_vectors = sel.motion;
        break;
    }
    case HwStage::Fragment: {
        BuildCommon(regs.ps_program);
        info.hw.fs.en_flags = regs.ps_input_ena;
        info.hw.fs.addr_flags = regs.ps_input_addr;
        info.hw.fs.num_inputs = regs.num_interp;
        info.hw.fs.front_face_all_bits = regs.barycentric_control.front_face_all_bits;
        info.hw.fs.num_samples =
            regs.ps_input_addr.sample_coverage_ena && regs.ps_input_ena.sample_coverage_ena
                ? regs.aa_config.NumSamples()
                : 1;
        info.hw.fs.z_export_format = regs.z_export_format;
        info.hw.fs.motion_vectors = sel.motion;
        u8 stencil_ref_export_enable = regs.depth_shader_control.stencil_op_val_export_enable |
                                       regs.depth_shader_control.stencil_test_val_export_enable;
        info.hw.fs.mrtz_mask = regs.depth_shader_control.z_export_enable |
                               (stencil_ref_export_enable << 1) |
                               (regs.depth_shader_control.mask_export_enable << 2) |
                               (regs.depth_shader_control.coverage_to_mask_enable << 3);
        const auto& cb0_blend = regs.blend_control[0];
        if (cb0_blend.enable) {
            info.hw.fs.dual_source_blending =
                LiverpoolToVK::IsDualSourceBlendFactor(cb0_blend.color_dst_factor) ||
                LiverpoolToVK::IsDualSourceBlendFactor(cb0_blend.color_src_factor);
            if (cb0_blend.separate_alpha_blend) {
                info.hw.fs.dual_source_blending |=
                    LiverpoolToVK::IsDualSourceBlendFactor(cb0_blend.alpha_dst_factor) ||
                    LiverpoolToVK::IsDualSourceBlendFactor(cb0_blend.alpha_src_factor);
            }
        } else {
            info.hw.fs.dual_source_blending = false;
        }
        info.hw.fs.alpha_to_src1 = sel.graphics_key.alpha_to_src1 != 0;
        info.hw.fs.dual_source_blending |= info.hw.fs.alpha_to_src1;
        const auto& ps_inputs = regs.ps_inputs;
        for (u32 i = 0; i < regs.num_interp; i++) {
            info.hw.fs.inputs[i] = {
                .param_index = u8(ps_inputs[i].input_offset),
                .is_default = bool(ps_inputs[i].use_default),
                .is_flat = bool(ps_inputs[i].flat_shade),
                .default_value = u8(ps_inputs[i].default_value),
            };
        }
        for (u32 i = 0; i < Shader::MaxColorBuffers; i++) {
            info.hw.fs.color_buffers[i] = sel.graphics_key.color_buffers[i];
        }
        // Lowered user clip planes ride the same emulation path as guest-exported distances, so
        // the fragment side arms whenever the hardware vertex stage lowers them, keeping its input
        // locations in sync with the shifted vertex outputs.
        const bool lowers_user_clip_planes =
            regs.clipper_control.user_clip_plane_enable &&
            !regs.stage_enable.IsStageEnabled(static_cast<u32>(HwStage::Geometry));
        info.hw.fs.clip_distance_emulation =
            ((regs.vs_output_control.clip_distance_enable &&
              !regs.stage_enable.IsStageEnabled(static_cast<u32>(HwStage::Local))) ||
             lowers_user_clip_planes) &&
            profile.needs_clip_distance_emulation;
        break;
    }
    case HwStage::Compute: {
        const auto& cs_pgm = liverpool->GetCsRegs();
        info.props.num_user_data = cs_pgm.settings.num_user_regs;
        info.props.num_allocated_vgprs = cs_pgm.settings.num_vgprs * 4;
        info.props.fp_denorm_mode32 = cs_pgm.settings.fp_denorm_mode32;
        info.props.fp_denorm_mode16_64 = cs_pgm.settings.fp_denorm_mode64;
        info.props.fp_round_mode32 = cs_pgm.settings.fp_round_mode32;
        info.props.fp_round_mode16_64 = cs_pgm.settings.fp_round_mode64;
        info.props.dx10_clamp = cs_pgm.settings.dx10_clamp;
        info.hw.cs.workgroup_size = {cs_pgm.num_thread_x.full, cs_pgm.num_thread_y.full,
                                     cs_pgm.num_thread_z.full};
        info.hw.cs.tgid_enable = {cs_pgm.IsTgidEnabled(0), cs_pgm.IsTgidEnabled(1),
                                  cs_pgm.IsTgidEnabled(2)};
        info.hw.cs.shared_memory_size = cs_pgm.SharedMemSize();
        break;
    }
    default:
        break;
    }
    switch (l_stage) {
    case SwStage::Vertex:
        info.sw.vs.step_rate_0 = regs.vgt_instance_step_rate_0;
        info.sw.vs.step_rate_1 = regs.vgt_instance_step_rate_1;
        info.sw.vs.vertex_sgpr_offset = sel.draw_indirect_params.vertex_sgpr_offset;
        info.sw.vs.instance_sgpr_offset = sel.draw_indirect_params.instance_sgpr_offset;
        info.sw.vs.tess_emulated_primitive =
            regs.primitive_type == AmdGpu::PrimitiveType::RectList ||
            regs.primitive_type == AmdGpu::PrimitiveType::QuadList;
        break;
    case SwStage::TessellationControl: {
        info.sw.tcs.num_input_control_points = regs.ls_hs_config.hs_input_control_points;
        info.sw.tcs.num_threads = regs.ls_hs_config.hs_output_control_points;
        info.sw.tcs.tess_type = regs.tess_config.type;
        info.sw.tcs.offchip_lds_enable = regs.hs_program.settings.oc_lds_en;
        break;
    }
    case SwStage::TessellationEval: {
        info.sw.tes.tess_type = regs.tess_config.type;
        info.sw.tes.tess_topology = regs.tess_config.topology;
        info.sw.tes.tess_partitioning = regs.tess_config.partitioning;
        break;
    }
    default:
        break;
    }
    return info;
}

PipelineCache::PipelineCache(const Instance& instance_, Scheduler& scheduler_,
                             AmdGpu::Liverpool* liverpool_, u32 sparse_page_shift)
    : instance{instance_}, scheduler{scheduler_}, liverpool{liverpool_},
      desc_heap{instance, scheduler.GetWorkSemaphore(), DescriptorHeapSizes} {
    sel.regs = &liverpool->regs;
    const auto& vk12_props = instance.GetVk12Properties();
    profile = Shader::Profile{
        .max_viewport_width = instance.GetMaxViewportWidth(),
        .max_viewport_height = instance.GetMaxViewportHeight(),
        .max_shared_memory_size = instance.MaxComputeSharedMemorySize(),
        .supported_spirv = SpirvVersion1_6,
        .subgroup_size = instance.SubgroupSize(),
        .sparse_page_shift = sparse_page_shift,
        .support_int8 = instance.IsShaderInt8Supported(),
        .support_int16 = instance.IsShaderInt16Supported(),
        .support_int64 = instance.IsShaderInt64Supported(),
        .support_float16 = instance.IsShaderFloat16Supported(),
        .support_float64 = instance.IsShaderFloat64Supported(),
        .supports_denorm_behavior_independence =
            vk12_props.denormBehaviorIndependence != vk::ShaderFloatControlsIndependence::eNone,
        .supports_rounding_mode_independence =
            vk12_props.roundingModeIndependence != vk::ShaderFloatControlsIndependence::eNone,
        .support_fp16_denorm_preserve = bool(vk12_props.shaderDenormPreserveFloat16),
        .support_fp16_denorm_flush = bool(vk12_props.shaderDenormFlushToZeroFloat16),
        .support_fp16_round_to_zero = bool(vk12_props.shaderRoundingModeRTZFloat16),
        .support_fp32_denorm_preserve = bool(vk12_props.shaderDenormPreserveFloat32),
        .support_fp32_denorm_flush = bool(vk12_props.shaderDenormFlushToZeroFloat32),
        .support_fp32_round_to_zero = bool(vk12_props.shaderRoundingModeRTZFloat32),
        .support_fp64_denorm_preserve = bool(vk12_props.shaderDenormPreserveFloat64),
        .support_fp64_denorm_flush = bool(vk12_props.shaderDenormFlushToZeroFloat64),
        .support_fp64_round_to_zero = bool(vk12_props.shaderRoundingModeRTZFloat64),
        .support_fp16_signed_zero_inf_nan_preserve =
            bool(vk12_props.shaderSignedZeroInfNanPreserveFloat16),
        .support_fp32_signed_zero_inf_nan_preserve =
            bool(vk12_props.shaderSignedZeroInfNanPreserveFloat32),
        .support_fp64_signed_zero_inf_nan_preserve =
            bool(vk12_props.shaderSignedZeroInfNanPreserveFloat64),
        .supports_image_load_store_lod = instance_.IsImageLoadStoreLodSupported(),
        .supports_native_cube_calc = instance_.IsAmdGcnShaderSupported(),
        .supports_trinary_minmax = instance_.IsAmdShaderTrinaryMinMaxSupported(),
        .supports_buffer_fp32_atomic_min_max =
            instance_.IsShaderAtomicFloatBuffer32MinMaxSupported(),
        .supports_image_fp32_atomic_min_max = instance_.IsShaderAtomicFloatImage32MinMaxSupported(),
        .supports_buffer_int64_atomics = instance_.IsBufferInt64AtomicsSupported(),
        .supports_shared_int64_atomics = instance_.IsSharedInt64AtomicsSupported(),
        .supports_workgroup_explicit_memory_layout =
            instance_.IsWorkgroupMemoryExplicitLayoutSupported(),
        .supports_amd_shader_explicit_vertex_parameter =
            instance_.IsAmdShaderExplicitVertexParameterSupported(),
        .supports_fragment_shader_barycentric = instance_.IsFragmentShaderBarycentricSupported(),
        .supports_shader_subgroup_clock = instance_.IsShaderSubgroupClockSupported(),
        // sanctuary: SANCTUARY_MANUAL_INTERP=0/1 overrides the NVIDIA-only manual interpolation.
        .needs_manual_interpolation = [&] {
            const bool supported = instance.IsFragmentShaderBarycentricSupported();
            if (const char* env = std::getenv("SANCTUARY_MANUAL_INTERP")) {
                return supported && env[0] == '1';
            }
            return supported && instance.GetDriverID() == vk::DriverId::eNvidiaProprietary;
        }(),
        // sanctuary: older NVIDIA (Pascal) has no barycentrics; SANCTUARY_INTERP_INT_FIX=0/1 overrides.
        .needs_integer_interpolation_fix = [&] {
            if (const char* env = std::getenv("SANCTUARY_INTERP_INT_FIX")) {
                return env[0] == '1';
            }
            return !instance.IsFragmentShaderBarycentricSupported() &&
                   instance.GetDriverID() == vk::DriverId::eNvidiaProprietary;
        }(),
        .needs_lds_barriers = instance.GetDriverID() == vk::DriverId::eNvidiaProprietary ||
                              instance.GetDriverID() == vk::DriverId::eMesaKosmickrisp,
        .needs_buffer_offsets = instance.StorageMinAlignment() > 4,
        .needs_unorm_fixup = instance.GetDriverID() == vk::DriverId::eMesaKosmickrisp,
        .needs_clip_distance_emulation = instance.GetDriverID() == vk::DriverId::eNvidiaProprietary,
        .supports_shader_stencil_export = instance_.IsShaderStencilExportSupported(),
        .dref_broadcast = LightingTest::Current().dref,
        .strict_log_exp =
            [] {
                const char* v = std::getenv("SANCTUARY_STRICT_LOG_EXP");
                const bool on = v && *v == '1';
                if (on) {
                    std::printf("GPU: strict log2/exp2 (SANCTUARY_STRICT_LOG_EXP)\n");
                }
                return on;
            }(),
        // sanctuary (GitHub #19): SANCTUARY_FRAGCOORD_DITHER=0 disables the raw-raster
        // FragCoord path for dither/parity maths (see Shader::Profile::fragcoord_dither_raw).
        .fragcoord_dither_raw = [] {
            const char* v = std::getenv("SANCTUARY_FRAGCOORD_DITHER");
            const bool on = !v || *v != '0';
            if (v) {
                std::printf("GPU: FragCoord dither on raw raster coords: %s\n",
                            on ? "on" : "off (SANCTUARY_FRAGCOORD_DITHER=0)");
            }
            return on;
        }(),
    };
    // sanctuary (GitHub #41): SANCTUARY_AO_NOISE=0|1|2|3 (Shader::Profile::dw8_ao_noise).
    if (const char* noise = std::getenv("SANCTUARY_AO_NOISE");
        noise && *noise >= '0' && *noise <= '3') {
        profile.dw8_ao_noise = static_cast<u8>(*noise - '0');
        std::printf("GPU: DW8XL AO noise mode %u (SANCTUARY_AO_NOISE)\n", u32(profile.dw8_ao_noise));
    }
    // sanctuary (GitHub #41): SANCTUARY_AO_EDGE=0 (Shader::Profile::dw8_ao_edge).
    if (const char* edge = std::getenv("SANCTUARY_AO_EDGE"); edge && *edge == '0') {
        profile.dw8_ao_edge = false;
        std::printf("GPU: DW8XL AO edge fix off (SANCTUARY_AO_EDGE=0)\n");
    }
    // sanctuary (GitHub #46): SANCTUARY_DOF_HALO=1 (Shader::Profile::dw8_dof_no_halo).
    if (const char* halo = std::getenv("SANCTUARY_DOF_HALO"); halo && *halo == '1') {
        profile.dw8_dof_no_halo = 0;
        std::printf("GPU: DW8XL depth of field glow as in the game (SANCTUARY_DOF_HALO=1)\n");
    }
    // sanctuary (GitHub #15): SANCTUARY_CLAMP_PS=<hex hash>, SANCTUARY_CLAMP_PS_MODE=1|2 (see
    // Shader::Profile::clamp_ps_hash).
    if (const char* clamp = std::getenv("SANCTUARY_CLAMP_PS"); clamp && *clamp) {
        profile.clamp_ps_hash = std::strtoull(clamp, nullptr, 16);
        const char* mode = std::getenv("SANCTUARY_CLAMP_PS_MODE");
        profile.clamp_ps_mode = mode && *mode == '2' ? 2u : 1u;
        std::printf("GPU: clamping the exports of ps %016llx (%s)\n",
                    static_cast<unsigned long long>(profile.clamp_ps_hash),
                    profile.clamp_ps_mode == 2 ? "alpha 0..1, RGB 0..65504" : "alpha 0..1");
    }
    // sanctuary (GitHub #15): the shaders differ between vendors where the profile does: AMD
    // interpolates in hardware and uses its explicit-vertex, GCN (cube) and trinary min/max
    // extensions, NVIDIA interpolates by hand from barycentrics. SANCTUARY_SAME_SPIRV=1 gives an
    // AMD GPU the NVIDIA paths (where it has barycentrics), to tell an AMD-only bug in those paths
    // from one in the driver. Part of the profile: a change rebuilds the cache.
    {
        const char* same = std::getenv("SANCTUARY_SAME_SPIRV");
        const bool same_spirv = same && *same == '1';
        const bool barycentrics = instance.IsFragmentShaderBarycentricSupported();
        if (same_spirv) {
            profile.supports_native_cube_calc = false;
            profile.supports_trinary_minmax = false;
            profile.needs_lds_barriers = true;
            if (barycentrics) {
                profile.supports_amd_shader_explicit_vertex_parameter = false;
                profile.needs_manual_interpolation = true;
            }
        }
        const bool amd_extensions = profile.supports_amd_shader_explicit_vertex_parameter ||
                                    profile.supports_native_cube_calc ||
                                    profile.supports_trinary_minmax;
        std::printf("GPU: shader paths: interpolation %s (barycentrics %s), AMD shader extensions "
                    "%s%s\n",
                    profile.needs_manual_interpolation ? "manual" : "hardware",
                    barycentrics ? "yes" : "no", amd_extensions ? "used" : "not used",
                    same_spirv ? " (SANCTUARY_SAME_SPIRV)" : "");
    }

    LoadDriverPipelineCache();
    // sanctuary: the compiler threads always exist; the in-game menu switches async compilation live
    // (SanctuarySettings::async_shaders, SANCTUARY_ASYNC_SHADERS at start).
    {
        const auto count = std::clamp(SanctuaryThreads::Available() / 2, 1u, 6u);
        const auto capture_count = std::min(2u, std::max(1u, SanctuaryThreads::Available() / 4));
        for (unsigned i = 0; i < count; ++i) {
            auto [result, worker_cache] = instance.GetDevice().createPipelineCacheUnique({});
            ASSERT_MSG(result == vk::Result::eSuccess, "Failed to create compiler pipeline cache");
            worker_pipeline_caches.push_back(std::move(worker_cache));
        }
        capture_compiler = std::make_unique<AsyncCompiler>(capture_count, 8, [](unsigned index) {
            Common::SetCurrentThreadName(("sanctuary:ShaderCapture" + std::to_string(index)).c_str());
            Common::SetCurrentThreadPriority(Common::ThreadPriority::High);
        });
        compiler = std::make_unique<AsyncCompiler>(count, 64, [](unsigned index) {
            Common::SetCurrentThreadName(("sanctuary:ShaderCompile" + std::to_string(index)).c_str());
            Common::SetCurrentThreadPriority(Common::ThreadPriority::Low);
        });
        LOG_INFO(Render_Vulkan, "sanctuary: async graphics compilation ready ({} capture, {} compile workers)",
                 capture_count, count);
    }
}

PipelineCache::~PipelineCache() {
    StopWarmUp();
    FinishCompilations();
    SaveDriverPipelineCache();
}

// sanctuary: shader/pipeline compile time on the GPU thread, reported by SANCTUARY_FRAME_STATS.
std::atomic<u64> g_sanctuary_compile_ns;
std::atomic<u32> g_sanctuary_compiles;
std::atomic<u64> g_sanctuary_capture_ns, g_sanctuary_async_ns, g_sanctuary_compile_wait_ns;
std::atomic<u64> g_sanctuary_snapshot_ns, g_sanctuary_guest_wait_ns;
std::atomic<u32> g_sanctuary_pool_reuses;
std::atomic<u32> g_sanctuary_pending_draws;
namespace {
// sanctuary: the geometry shader draws skipped for stream-out or on-chip GS (DW8XL's fire event),
// with SANCTUARY_DIAG_DIR set (launcher diagnostics): each distinct one once in the log with its
// GS and stream-out registers, and the ES, GS and copy shader binaries written to that folder
// (gs_<hash>_<stage>.bin), for implementing stream-out (VK_EXT_transform_feedback).
void TraceSkippedGeometry(const AmdGpu::Regs& regs) {
    static const char* dir = std::getenv("SANCTUARY_DIAG_DIR");
    if (!dir || !dir[0]) {
        return;
    }
    static std::mutex mutex;
    static std::unordered_set<u64> seen;
    constexpr u32 stages[] = {3, 2, 1}; // ES, GS, VS (copy shader)
    constexpr const char* names[] = {"es", "gs", "vs"};
    u64 hashes[3]{};
    for (u32 i = 0; i < 3; ++i) {
        const auto* pgm = regs.ProgramForStage(stages[i]);
        if (pgm && pgm->Address<u32*>()) {
            const auto found = AmdGpu::TryGetParams(*pgm);
            hashes[i] = found ? found->hash : 0;
        }
    }
    const u64 key = hashes[0] ^ (hashes[1] * 31) ^ (hashes[2] * 1009) ^
                    (u64(regs.vgt_strmout_config.raw) << 48);
    std::scoped_lock lock{mutex};
    if (seen.size() >= 64 || !seen.insert(key).second) {
        return;
    }
    const u32* r = regs.reg_array.data();
    std::printf("GS skip: es %016llx gs %016llx vs %016llx | gs_mode 0x%08x out_prim %u max_vert %u "
                "esgs_item %u gsvs_item %u | strmout_config 0x%08x buffer_config 0x%08x\n",
                (unsigned long long)hashes[0], (unsigned long long)hashes[1],
                (unsigned long long)hashes[2], r[0xA290], r[0xA29B], r[0xA2CE], r[0xA2AB], r[0xA2AC],
                regs.vgt_strmout_config.raw, r[0xA2E6]);
    for (u32 b = 0; b < 4; ++b) {
        const u32* so = r + 0xA2B4 + b * 4; // VGT_STRMOUT_BUFFER_SIZE/VTX_STRIDE/BASE/OFFSET_<b>
        if (so[0] || so[2]) {
            std::printf("GS skip:   buffer %u size %u dw, stride %u dw, base 0x%llx, offset %u dw\n", b,
                        so[0], so[1], (unsigned long long)(u64(so[2]) << 8), so[3]);
        }
    }
    std::printf("GS skip:   draw opaque offset %u, filled size %u, vertex stride %u\n", r[0xA2CA],
                r[0xA2CB], r[0xA2CC]);
    for (u32 i = 0; i < 3; ++i) {
        const auto* pgm = regs.ProgramForStage(stages[i]);
        if (!hashes[i] || !pgm) {
            continue;
        }
        const auto params = AmdGpu::GetParams(*pgm);
        const std::string path =
            fmt::format("{}/gs_{:016x}_{}.bin", dir, hashes[i], names[i]);
        if (FILE* file = std::fopen(path.c_str(), "wb")) {
            std::fwrite(params.code.data(), sizeof(u32), params.code.size(), file);
            std::fclose(file);
        }
        std::printf("GS skip:   %s %zu bytes, user data", names[i], params.code.size() * 4);
        for (u32 u = 0; u < pgm->settings.num_user_regs && u < 16; ++u) {
            std::printf(" %08x", pgm->user_data[u]);
        }
        std::printf("\n");
    }
    std::fflush(stdout);
}

struct PhaseTimer {
    std::atomic<u64>& counter;
    std::chrono::steady_clock::time_point start = std::chrono::steady_clock::now();
    bool active = true;
    void Stop() {
        if (!active) {
            return;
        }
        counter += u64(std::chrono::duration_cast<std::chrono::nanoseconds>(
                           std::chrono::steady_clock::now() - start).count());
        active = false;
    }
    ~PhaseTimer() { Stop(); }
};
struct CompileTimer {
    std::chrono::steady_clock::time_point start = std::chrono::steady_clock::now();
    ~CompileTimer() {
        g_sanctuary_compile_ns += u64(std::chrono::duration_cast<std::chrono::nanoseconds>(
                                   std::chrono::steady_clock::now() - start)
                                   .count());
        ++g_sanctuary_compiles;
    }
};
} // namespace

static constexpr const char* IllegalShaderCode = "shader memory held no code";
// sanctuary (GitHub #33): a program address whose memory holds no shader (TryGetParams); the
// draw or dispatch is skipped. The first few go to the log.
static void ReportMissingShader(const void* address) {
    static std::atomic<u32> reported{0};
    if (reported.fetch_add(1, std::memory_order_relaxed) < 8) {
        LOG_WARNING(Render_Vulkan, "sanctuary: no shader at {} (memory rewritten); draw skipped",
                    address);
    }
}

bool PipelineCache::QueueShader(Program& program, HwStage stage, SwStage l_stage,
                                 const Shader::ShaderParams& params,
                                 Shader::RuntimeInfo runtime_info,
                                 Shader::Backend::Bindings binding, size_t permutation,
                                 bool initial,
                                 std::optional<Shader::StageSpecialization> specialization) {
    if (!compiler->HasCapacity()) {
        return false;
    }
    PhaseTimer snapshot{g_sanctuary_snapshot_ns};
    auto build = std::make_shared<AsyncShaderCompilation>();
    build->device = instance.GetDevice();
    build->code.assign(params.code.begin(), params.code.end());
    build->user_data.assign(params.user_data.begin(), params.user_data.end());
    build->info = Shader::Info(stage, l_stage, params);
    build->info.user_data = build->user_data;
    build->runtime = runtime_info;
    if (stage == HwStage::Geometry && !runtime_info.hw.gs.vs_copy.empty()) {
        build->geometry_code.assign(runtime_info.hw.gs.vs_copy.begin(), runtime_info.hw.gs.vs_copy.end());
        build->runtime.hw.gs.vs_copy = build->geometry_code;
    }
    build->binding = binding;
    build->permutation = permutation;
    build->initial = initial;
    if (specialization) {
        build->spec = *specialization;
    }
    build->pool_cache = &compiler_pools;
    snapshot.Stop();
    AsyncJob<bool> capture_job;
    if (!capture_job.Start(*capture_compiler, [this, build, binding] {
        PhaseTimer capture{g_sanctuary_capture_ns};
        auto [pools, reused] = compiler_pools.Acquire();
        build->pools = std::move(pools);
        if (reused) {
            ++g_sanctuary_pool_reuses;
        }
        // sanctuary: the GPU thread waits until all guest reads and specialization are captured.
        // knack_pc: the key is the runtime info before translation changes it (clip distance
        // emulation adds an input): built from the changed one, no lookup ever matched it and
        // every draw compiled the shader again (unbounded permutations, memory and frame time).
        const Shader::RuntimeInfo key_runtime = build->runtime;
        const u32 illegal_before = Shader::Gcn::IllegalInstructionCount();
        build->ir.emplace(Shader::TranslateProgram(build->code, *build->pools, build->info,
                                                   build->runtime, profile));
        if (Shader::Gcn::IllegalInstructionCount() != illegal_before) {
            Shader::Gcn::IllegalInstructionCount() = illegal_before;
            throw std::runtime_error(IllegalShaderCode);
        }
        build->spec = Shader::StageSpecialization(build->info, key_runtime, profile, binding);
        build->fetch.Capture(build->info);
        return true;
    })) {
        return false;
    }
    {
        PhaseTimer waiting{g_sanctuary_guest_wait_ns};
        capture_job.Wait();
    }
    if (!capture_job.Poll()) {
        // sanctuary (GitHub #32): the shader's memory held no code when it was read (the game
        // rewrites shaders in its pools). That draw is skipped and the shader read again on the
        // next one, instead of caching a cut-off program for good; given up on after many tries.
        if (capture_job.Error() == IllegalShaderCode) {
            static std::mutex retries_mutex;
            static std::unordered_map<u64, u32> retries;
            static u32 reported = 0;
            std::unique_lock retries_lock{retries_mutex};
            if (++retries[params.hash] <= 600) {
                if (reported++ < 8) {
                    LOG_WARNING(Render_Vulkan, "sanctuary: shader {:#x} read while its memory held no "
                                "code; draw skipped, read again next time", params.hash);
                }
                return false;
            }
        }
        if (initial) {
            program.compilation_failed = true;
        } else {
            specialization->info = &program.info;
            program.failed_permutations.push_back(std::move(*specialization));
        }
        LOG_ERROR(Render_Vulkan, "sanctuary: shader {:#x}/{} capture failed: {}", params.hash,
                  permutation, capture_job.Error());
        return false;
    }
    const bool queued = build->job.Start(*compiler, [this, build] {
        PhaseTimer compile{g_sanctuary_async_ns};
        Shader::Gcn::ScopedFetchShaderSnapshot snapshot{build->fetch};
        auto spv = Shader::Backend::SPIRV::EmitSPIRV(profile, build->runtime, *build->ir,
                                                    build->binding);
        DumpShader(build->code, build->info.pgm_hash, build->info.hw_stage, build->permutation, "bin");
        DumpShader(spv, build->info.pgm_hash, build->info.hw_stage, build->permutation, "spv");
        auto patch = GetShaderPatch(build->info.pgm_hash, build->info.hw_stage,
                                    build->permutation, "spv");
        build->module = CompileSPV(patch && EmulatorSettings.IsPatchShaders() ? *patch : spv,
                                    instance.GetDevice());
        build->binary = std::move(spv);
        build->ir.reset();
        compiler_pools.Recycle(std::move(build->pools));
        return build;
    }, true);
    if (queued) {
        program.pending = std::move(build);
        pending_programs.push_back(&program);
    }
    return queued;
}

void PipelineCache::PublishShaders(bool wait) {
    for (size_t i = 0; i < pending_programs.size();) {
        auto* program = pending_programs[i];
        const auto hash = program->info.pgm_hash;
        const auto retire = [&] {
            pending_programs[i] = pending_programs.back();
            pending_programs.pop_back();
        };
        auto build = program->pending;
        if (wait) {
            build->job.Wait();
        }
        auto result = build->job.Poll();
        if (!result) {
            if (build->job.Failed()) {
                if (build->initial) {
                    program->compilation_failed = true;
                } else {
                    build->spec.info = &program->info;
                    program->failed_permutations.push_back(std::move(build->spec));
                }
                program->pending.reset();
                LOG_ERROR(Render_Vulkan, "sanctuary: shader {:#x}/{} compilation failed: {}", hash,
                          build->permutation, build->job.Error());
                retire();
            } else {
                ++i;
            }
            continue;
        }
        const auto perm_hash = HashCombine(hash, build->permutation);
        Vulkan::SetObjectName(instance.GetDevice(), build->module,
                             GetShaderName(build->info.hw_stage, hash, build->permutation));
        RegisterShaderBinary(std::move(build->binary), hash, build->permutation);
        {
            std::unique_lock lock{programs_mutex};
            if (build->initial) {
                program->info = std::move(build->info);
                // user_data is refreshed on the next lookup; no pointer into a completed job survives.
                program->info.user_data = {};
                program->info_template = std::make_unique<Shader::Info>(program->info);
            }
            build->spec.info = &program->info;
            RegisterShaderMeta(program->info, build->spec.fetch_shader_data, build->spec,
                               perm_hash, build->permutation);
            program->AddPermut(build->module, std::move(build->spec));
            build->module = nullptr;
            program->pending.reset();
        }
        retire();
    }
}

void PipelineCache::PublishGraphics(bool wait) {
    for (auto it = pending_graphics.begin(); it != pending_graphics.end();) {
        auto build = it.value();
        if (wait) {
            build->job.Wait();
        }
        auto result = build->job.Poll();
        if (!result) {
            if (build->job.Failed() && !build->failure_logged) {
                LOG_ERROR(Render_Vulkan, "sanctuary: pipeline {:#x} compilation failed: {}",
                          std::hash<GraphicsPipelineKey>{}(it.key()), build->job.Error());
                build->failure_logged = true;
            }
            ++it;
            continue;
        }
        const auto key = it.key();
        build->pipeline->PublishStages(build->live_infos);
        RegisterPipelineData(key, std::hash<GraphicsPipelineKey>{}(key), build->data);
        graphics_pipelines.emplace(key, std::move(build->pipeline));
        ++num_new_pipelines;
        it = pending_graphics.erase(it);
    }
}

void PipelineCache::FinishCompilations() {
    if (compiler) {
        capture_compiler->Stop();
        compiler->Stop();
        PublishShaders(true);
        PublishGraphics(true);
        std::vector<vk::PipelineCache> sources;
        for (const auto& cache : worker_pipeline_caches) {
            sources.push_back(*cache);
        }
        const auto result = instance.GetDevice().mergePipelineCaches(*pipeline_cache, sources);
        if (result != vk::Result::eSuccess) {
            LOG_ERROR(Render_Vulkan, "sanctuary: compiler cache merge failed: {}", vk::to_string(result));
        }
    }
}

// sanctuary (GitHub #20): draws of the frame in progress and of the last one (FrameCaptureFlip).
std::atomic<u32> g_sanctuary_frame_draws{0};
std::atomic<u32> g_sanctuary_last_frame_draws{~0u};

void SanctuaryNoteGpuFlip() {
    g_sanctuary_last_frame_draws.store(g_sanctuary_frame_draws.exchange(0, std::memory_order_relaxed),
                                       std::memory_order_relaxed);
}

bool PipelineCache::AsyncCompilation() const {
    // sanctuary (GitHub #20): an async build skips the draw until the pipeline is ready. A 3D
    // scene draws again next frame, but menus and loading screens render some images once: DW8XL's
    // loading portraits stayed black when their pipeline was not cached yet. Light frames (the
    // last one had under 200 draws) compile in place instead; a hitch there is not seen.
    constexpr u32 LightFrameDraws = 200;
    return compiler && SanctuarySettings::Get().async_shaders.load(std::memory_order_relaxed) &&
           g_sanctuary_last_frame_draws.load(std::memory_order_relaxed) >= LightFrameDraws;
}

namespace {
std::filesystem::path DriverPipelineCachePath() {
    return Common::FS::GetUserPath(Common::FS::PathType::CacheDir) /
           Common::ElfInfo::Instance().GameSerial() / "driver.vkcache";
}
} // namespace

void PipelineCache::LoadDriverPipelineCache() {
    constexpr uintmax_t MaxDriverCacheBytes = 256ull * 1024 * 1024;
    if (EmulatorSettings.IsPipelineCacheEnabled()) {
        std::error_code ec;
        const auto path = DriverPipelineCachePath();
        const auto size = std::filesystem::is_regular_file(path, ec)
                              ? std::filesystem::file_size(path, ec)
                              : 0;
        if (!ec && size > 0 && size <= MaxDriverCacheBytes) {
            std::ifstream in{path, std::ios::binary};
            std::vector<u8> data(static_cast<size_t>(size));
            if (in && in.read(reinterpret_cast<char*>(data.data()),
                              static_cast<std::streamsize>(data.size()))) {
                vk::PipelineCacheCreateInfo info{
                    .initialDataSize = data.size(),
                    .pInitialData = data.data(),
                };
                auto [result, loaded] = instance.GetDevice().createPipelineCacheUnique(info);
                if (result == vk::Result::eSuccess) {
                    pipeline_cache = std::move(loaded);
                    saved_driver_cache_size = data.size();
                    std::printf("GPU: loaded driver pipeline cache (%.2f MB)\n",
                                data.size() / (1024.0 * 1024.0));
                    return;
                }
                LOG_WARNING(Render_Vulkan,
                            "Driver pipeline cache load failed ({}); starting fresh",
                            vk::to_string(result));
            }
        }
    }
    auto [cache_result, cache] = instance.GetDevice().createPipelineCacheUnique({});
    ASSERT_MSG(cache_result == vk::Result::eSuccess, "Failed to create pipeline cache: {}",
               vk::to_string(cache_result));
    pipeline_cache = std::move(cache);
}

void PipelineCache::SaveDriverPipelineCache() {
    if (!EmulatorSettings.IsPipelineCacheEnabled() || !pipeline_cache) {
        return;
    }
    auto [result, data] = instance.GetDevice().getPipelineCacheData(*pipeline_cache);
    if (result != vk::Result::eSuccess || data.empty() || data.size() == saved_driver_cache_size) {
        return;
    }
    const auto path = DriverPipelineCachePath();
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    if (ec) {
        LOG_WARNING(Render_Vulkan, "Failed to create driver cache directory: {}", ec.message());
        return;
    }
    auto tmp = path;
    tmp += ".tmp";
    {
        std::ofstream out{tmp, std::ios::binary | std::ios::trunc};
        if (!out || !out.write(reinterpret_cast<const char*>(data.data()),
                               static_cast<std::streamsize>(data.size()))) {
            LOG_WARNING(Render_Vulkan, "Failed to write driver pipeline cache: {}",
                        tmp.string());
            std::filesystem::remove(tmp, ec);
            return;
        }
        out.flush();
        if (!out) {
            LOG_WARNING(Render_Vulkan, "Failed to flush driver pipeline cache: {}",
                        tmp.string());
            std::filesystem::remove(tmp, ec);
            return;
        }
    }
    std::filesystem::rename(tmp, path, ec);
    if (ec) {
        std::error_code remove_ec;
        std::filesystem::remove(path, remove_ec);
        ec.clear();
        std::filesystem::rename(tmp, path, ec);
    }
    if (ec) {
        LOG_WARNING(Render_Vulkan, "Failed to replace driver pipeline cache: {}", ec.message());
        std::error_code cleanup_ec;
        std::filesystem::remove(tmp, cleanup_ec);
        return;
    }
    saved_driver_cache_size = data.size();
}

void PipelineCache::SeedWorkerCaches() {
    if (!compiler || worker_caches_seeded) {
        return;
    }
    for (const auto& cache : worker_pipeline_caches) {
        const auto result = instance.GetDevice().mergePipelineCaches(*cache, *pipeline_cache);
        ASSERT_MSG(result == vk::Result::eSuccess, "Failed to seed compiler pipeline cache");
    }
    worker_caches_seeded = true;
}

// sanctuary (GitHub #17): why the GPU thread's pipeline lookup took the full path. A prepared draw
// (selection done ahead by a worker) only costs a checksum and a map find.
static std::atomic<u32> g_prep_hit, g_prep_none, g_prep_not_ready, g_prep_regs, g_prep_stage,
    g_prep_userdata, g_prep_no_pipeline;

void PipelineCache::ReportCompilerStats() {
    {
        const u32 hit = g_prep_hit.exchange(0), none = g_prep_none.exchange(0),
                  not_ready = g_prep_not_ready.exchange(0), regs = g_prep_regs.exchange(0),
                  stage = g_prep_stage.exchange(0), ud = g_prep_userdata.exchange(0),
                  nopl = g_prep_no_pipeline.exchange(0);
        const u32 total = hit + none + not_ready + regs + stage + ud + nopl;
        if (total) {
            std::printf("Prepared pipelines: %u lookups, %.0f%% prepared; misses: none %u, not "
                        "ready %u, registers changed %u, program changed %u, user data changed "
                        "%u, pipeline not built %u\n",
                        total, 100.0 * hit / total, none, not_ready, regs, stage, ud, nopl);
        }
    }
    if (compiler) {
        std::printf("Compiler stats: capture queue %zu, compile queue %zu; queue waits: capture "
                    "%.1f ms, compile %.1f ms; pools retained %zu, reused %u\n",
                    capture_compiler->Depth(), compiler->Depth(),
                    capture_compiler->QueueWaitNs() / 1e6, compiler->QueueWaitNs() / 1e6,
                    compiler_pools.Retained(), g_sanctuary_pool_reuses.exchange(0));
    }
}

bool PipelineCache::PrepareGraphicsPipeline(PipelineSelection& worker_sel) {
    // Tessellation stages read constant buffers from memory at selection time: not prepared.
    if (worker_sel.regs->stage_enable.hs_en) {
        return false;
    }
    return RefreshGraphicsKey(worker_sel) && !worker_sel.worker->failed;
}

const GraphicsPipeline* PipelineCache::TryPreparedPipeline(const PreparedDraw& prepared) {
    if (prepared.state.load(std::memory_order_acquire) != PreparedDraw::Ready) {
        ++g_prep_not_ready;
        return nullptr;
    }
    if (prepared.reg_checksum != liverpool->gfx_reg_checksum) {
        ++g_prep_regs;
        return nullptr;
    }
    // Same registers; the stage programs and their flattened user data (which also covers
    // everything read from guest memory for the specialization) must match as well. This is
    // the per-stage work GetProgram does on the regular path.
    const auto& regs = liverpool->regs;
    for (u32 i = 0; i < prepared.num_stages; ++i) {
        const auto& stage = prepared.stages[i];
        const auto* pgm = regs.ProgramForStage(static_cast<u32>(stage.hw_stage));
        if (!pgm || !pgm->Address<u32*>()) {
            return nullptr;
        }
        const auto found = AmdGpu::TryGetParams(*pgm);
        if (!found) {
            return nullptr; // the regular path skips the draw and reports it
        }
        const auto& params = *found;
        if (params.hash != stage.hash) {
            ++g_prep_stage;
            return nullptr;
        }
        auto& info = const_cast<Program*>(stage.program)->info;
        info.pgm_base = params.Base();
        info.user_data = params.user_data;
        info.RefreshFlatBuf();
        if (info.pgm_base != stage.pgm_base || info.flattened_ud_buf.size() != stage.flat_size ||
            std::memcmp(info.flattened_ud_buf.data(), stage.flat,
                        stage.flat_size * sizeof(u32)) != 0) {
            ++g_prep_userdata;
            return nullptr;
        }
    }
    const auto it = graphics_pipelines.find(prepared.key);
    if (it == graphics_pipelines.end()) {
        ++g_prep_no_pipeline;
        return nullptr;
    }
    ++g_prep_hit;
    return it->second.get();
}

const GraphicsPipeline* PipelineCache::GetGraphicsPipeline(const DrawIndirectParams params,
                                                           const PreparedDraw* prepared) {
    SeedWorkerCaches();
    PublishShaders();
    PublishGraphics();
    PumpWarmUp();
    g_sanctuary_frame_draws.fetch_add(1, std::memory_order_relaxed);
    used_prepared = nullptr;
    if (prepared) {
        if (const auto* pipeline = TryPreparedPipeline(*prepared)) {
            used_prepared = prepared;
            return pipeline;
        }
    } else {
        ++g_prep_none;
    }
    sel.draw_indirect_params = params;
    if (!RefreshGraphicsKey(sel)) {
        if (sel.compilation_pending) {
            ++g_sanctuary_pending_draws;
        }
        return nullptr;
    }
    if (AsyncCompilation() && !sel.regs->stage_enable.hs_en && !EmulatorSettings.IsShaderCollect()) {
        const auto found = [&] {
            CpuProfile::Scope scope{CpuProfile::KeyHash};
            return graphics_pipelines.find(sel.graphics_key);
        }();
        if (found != graphics_pipelines.end()) {
            return found->second.get();
        }
        if (!pending_graphics.contains(sel.graphics_key) && compiler->HasCapacity()) {
            PhaseTimer capture{g_sanctuary_snapshot_ns};
            auto build = std::make_shared<AsyncGraphicsCompilation>();
            build->selection = sel;
            build->selection.regs = nullptr;
            build->live_infos = sel.infos;
            for (u32 i = 0; i < MaxShaderStages; ++i) {
                if (sel.infos[i]) {
                    build->infos[i] = std::make_unique<Shader::Info>(*sel.infos[i]);
                    build->user_data[i].assign(sel.infos[i]->user_data.begin(), sel.infos[i]->user_data.end());
                    build->infos[i]->user_data = build->user_data[i];
                    build->selection.infos[i] = build->infos[i].get();
                    build->fetch[i].Capture(*build->infos[i]);
                }
            }
            const bool queued = build->job.Start(*compiler, [this, build] {
                // Only the vertex stage uses fetch-shader guest pointers during pipeline construction.
                Shader::Gcn::ScopedFetchShaderSnapshot snapshot{build->fetch[u32(SwStage::Vertex)]};
                PhaseTimer compile{g_sanctuary_async_ns};
                auto& s = build->selection;
                build->pipeline = std::make_unique<GraphicsPipeline>(
                    instance, scheduler, desc_heap, profile, s.graphics_key,
                    *worker_pipeline_caches[AsyncCompiler::WorkerIndex()],
                    s.infos, s.runtime_infos, s.fetch_shader, s.modules, build->data, false);
                return build;
            });
            if (queued) {
                pending_graphics.emplace(sel.graphics_key, std::move(build));
            }
        }
        ++g_sanctuary_pending_draws;
        return nullptr;
    }
    const auto [it, is_new] = [&] {
        CpuProfile::Scope scope{CpuProfile::KeyHash};
        return graphics_pipelines.try_emplace(sel.graphics_key);
    }();
    if (is_new) {
        const auto pipeline_hash = std::hash<GraphicsPipelineKey>{}(sel.graphics_key);
        LOG_INFO(Render_Vulkan, "Compiling graphics pipeline {:#x}", pipeline_hash);
        CompileTimer timer;

        GraphicsPipeline::SerializationSupport sdata{};
        it.value() = std::make_unique<GraphicsPipeline>(
            instance, scheduler, desc_heap, profile, sel.graphics_key, *pipeline_cache, sel.infos,
            sel.runtime_infos, sel.fetch_shader, sel.modules, sdata, false);

        RegisterPipelineData(sel.graphics_key, pipeline_hash, sdata);
        ++num_new_pipelines;

        if (EmulatorSettings.IsShaderCollect()) {
            for (auto stage = 0; stage < MaxShaderStages; ++stage) {
                if (sel.infos[stage]) {
                    auto& m = sel.modules[stage];
                    module_related_pipelines[m].emplace_back(sel.graphics_key);
                }
            }
        }
        sel.fetch_shader.reset();
    }
    return it->second.get();
}

const ComputePipeline* PipelineCache::GetComputePipeline() {
    PublishShaders();
    PublishGraphics();
    PumpWarmUp();
    if (!RefreshComputeKey()) {
        return nullptr;
    }
    const auto [it, is_new] = compute_pipelines.try_emplace(compute_key);
    if (is_new) {
        const auto pipeline_hash = std::hash<ComputePipelineKey>{}(compute_key);
        LOG_INFO(Render_Vulkan, "Compiling compute pipeline {:#x}", pipeline_hash);
        CompileTimer timer;

        ComputePipeline::SerializationSupport sdata{};
        it.value() = std::make_unique<ComputePipeline>(instance, scheduler, desc_heap, profile,
                                                       *pipeline_cache, compute_key, *sel.infos[0],
                                                       sel.modules[0], sdata, false);
        RegisterPipelineData(compute_key, sdata);
        ++num_new_pipelines;

        if (EmulatorSettings.IsShaderCollect()) {
            auto& m = sel.modules[0];
            module_related_pipelines[m].emplace_back(compute_key);
        }
    }
    return it->second.get();
}

/// knack_pc: GCN blends before the color buffer's component swap; Vulkan blends the stored
/// components and takes source alpha from the 4th. When a four-component swap stores a color
/// component there (StandardReverse, AlternateReverse), the shader also writes its alpha as
/// the dual-source second output and SrcAlpha factors read that (Src1Alpha). Knack's HDR target
/// is StandardReverse: with red as alpha, 1 - alpha went negative, and the smoke, which samples
/// a copy of that target, grew it to +-65504 within a few frames ("TV static", 2026-10-23).
/// The shader may export only MRT0 (dual-source blending allows one attachment); draws using
/// src1 natively are left alone.
static bool AlphaToSrc1(const AmdGpu::Regs& regs, const Shader::PsColorBuffer& cb0) {
    using Factor = AmdGpu::BlendControl::BlendFactor;
    const auto& control = regs.blend_control[0];
    const auto stored_4th = cb0.swizzle.a;
    if (!regs.color_buffers[0] || !regs.color_target_mask.GetMask(0) || !control.enable ||
        regs.color_buffers[0].info.blend_bypass ||
        (stored_4th != AmdGpu::CompSwizzle::Red && stored_4th != AmdGpu::CompSwizzle::Green &&
         stored_4th != AmdGpu::CompSwizzle::Blue)) {
        return false;
    }
    // The pipeline attaches only the targets the shader exports (mrt_mask), so another bound
    // target counts only when the shader also exports to it.
    for (u32 cb = 1; cb < AmdGpu::NUM_COLOR_BUFFERS; ++cb) {
        if (regs.color_export_format.GetFormat(cb) != AmdGpu::ShaderExportFormat::Zero) {
            return false;
        }
    }
    const auto src_alpha = [](Factor f) {
        return f == Factor::SrcAlpha || f == Factor::OneMinusSrcAlpha;
    };
    bool uses = src_alpha(control.color_src_factor) || src_alpha(control.color_dst_factor);
    bool native = LiverpoolToVK::IsDualSourceBlendFactor(control.color_src_factor) ||
                  LiverpoolToVK::IsDualSourceBlendFactor(control.color_dst_factor);
    if (control.separate_alpha_blend) {
        uses |= src_alpha(control.alpha_src_factor) || src_alpha(control.alpha_dst_factor);
        native |= LiverpoolToVK::IsDualSourceBlendFactor(control.alpha_src_factor) ||
                  LiverpoolToVK::IsDualSourceBlendFactor(control.alpha_dst_factor);
    }
    return uses && !native;
}

bool PipelineCache::RefreshGraphicsKey(PipelineSelection& sel) {
    const u64 key_start = CpuProfile::Stamp(); // sanctuary: KeyRegs, ends before the stages
    std::memset(&sel.graphics_key, 0, sizeof(GraphicsPipelineKey));
    const auto& regs = (*sel.regs);
    auto& key = sel.graphics_key;

    // sanctuary: a depth/stencil buffer that cannot affect the draw is not attached: on the PC a
    // smaller one would crop a full-screen pass (eltutz, vk_depth_stencil_state.h).
    const bool db_enabled = GetEffectiveDepthStencilState(regs).needs_attachment;

    key.z_format = db_enabled && regs.depth_buffer.DepthValid()
                       ? regs.depth_buffer.z_info.format
                       : AmdGpu::DepthBuffer::ZFormat::Invalid;
    key.stencil_format = db_enabled && regs.depth_buffer.StencilValid()
                             ? regs.depth_buffer.stencil_info.format
                             : AmdGpu::DepthBuffer::StencilFormat::Invalid;
    key.depth_clamp_enable = !regs.depth_render_override.disable_viewport_clamp;
    key.depth_clip_enable = regs.clipper_control.ZclipEnable();
    key.clip_space = regs.clipper_control.clip_space;
    key.provoking_vtx_last = regs.polygon_control.provoking_vtx_last;
    key.prim_type = regs.primitive_type;
    key.polygon_mode = regs.polygon_control.PolyMode();
    key.patch_control_points =
        regs.stage_enable.hs_en ? regs.ls_hs_config.hs_input_control_points : 0;
    key.logic_op = regs.color_control.rop3;
    key.depth_samples = db_enabled ? regs.depth_buffer.NumSamples() : 1;
    key.num_samples = key.depth_samples;
    key.cb_shader_mask = regs.color_shader_mask;

    const bool skip_cb_binding =
        regs.color_control.mode == AmdGpu::ColorControl::OperationMode::Disable;

    // Only potentially animated G-buffer draws may use the extra motion attachment. The
    // ordinary stage variant is needed first to inspect the vertex shader's resources.
    bool motion_possible = false;
    {
        u32 bound = 0;
        for (s32 cb = 0; cb < AmdGpu::NUM_COLOR_BUFFERS && !skip_cb_binding; ++cb) {
            bound += (regs.color_buffers[cb] && regs.color_target_mask.GetMask(cb)) ? 1 : 0;
        }
        // The old game's G-buffer (5+ targets, single-sample depth), or Diablo III's lit
        // scene: one 10-bit target with its multisampled scene depth (2 samples, 4 or 8 with
        // Game MSAA; Motion::Diablo3Skinned then keeps the skinned draws).
        const auto& cb0 = regs.color_buffers[0];
        const bool d3_scene = bound == 1 && cb0 && regs.color_target_mask.GetMask(0) &&
                              cb0.GetDataFmt() == AmdGpu::DataFormat::Format2_10_10_10 &&
                              regs.depth_buffer.NumSamples() > 1;
        // DW8XL: its G-buffer has three targets (vk_camera_motion.h).
        const bool dw8_gbuffer = Dw8Layout() && bound == 3 && regs.depth_buffer.NumSamples() == 1;
        motion_possible = Shader::MotionVectors::positions_address != 0 &&
                          (bound >= 5 && regs.depth_buffer.NumSamples() == 1 || d3_scene ||
                           dw8_gbuffer) &&
                          !regs.color_buffers[Shader::MotionVectors::Output] &&
                          regs.depth_buffer.DepthValid() && !regs.IsClipDisabled() &&
                          regs.num_interp < Shader::MotionVectors::FirstFreeLocation &&
                          regs.stage_enable.raw == AmdGpu::ShaderStageEnable::VgtStages::Vs;
    }
    sel.motion = false;

    // First pass to fill render target information needed by shader recompiler
    for (s32 cb = 0; cb < AmdGpu::NUM_COLOR_BUFFERS && !skip_cb_binding; ++cb) {
        const auto& col_buf = regs.color_buffers[cb];
        if (!col_buf || !regs.color_target_mask.GetMask(cb)) {
            // No attachment bound or writing to it is disabled.
            continue;
        }

        // Fill color target information
        auto& color_buffer = key.color_buffers[cb];
        color_buffer.data_format = col_buf.GetDataFmt();
        color_buffer.num_format = col_buf.GetNumberFmt();
        color_buffer.num_conversion = col_buf.GetNumberConversion();
        color_buffer.export_format = regs.color_export_format.GetFormat(cb);
        color_buffer.swizzle = col_buf.Swizzle();

    }
    key.alpha_to_src1 = !skip_cb_binding && AlphaToSrc1(regs, key.color_buffers[0]);

    // SANCTUARY_MOTION_SELECT_LOG=1: each G-buffer vertex shader once, with its buffer sizes
    // and the selection, to find animated models that the size rule leaves out.
    static const bool select_log = [] {
        const char* value = std::getenv("SANCTUARY_MOTION_SELECT_LOG");
        return value && value[0] == '1';
    }();
    // Keep the old broad path available for visual A/B tests.
    static const bool all_motion = [] {
        const char* value = std::getenv("SANCTUARY_OBJECT_MOTION_ALL");
        return value && value[0] == '1';
    }();
    // DW8XL: every G-buffer draw (soldiers and the hero are skinned with buffers of many
    // sizes; the scenery is cheap to keep). Select motion before the first stage lookup
    // so we do not refresh every stage twice per G-buffer draw.
    if (motion_possible && !select_log && (all_motion || Dw8Layout())) {
        sel.motion = true;
    }

    // Compile and bind shader stages
    if (key_start) {
        CpuProfile::Add(CpuProfile::KeyRegs, __rdtsc() - key_start);
    }
    if (!RefreshGraphicsStages(sel)) {
        return false;
    }
    if (motion_possible && !sel.motion) {
        const auto* vs = sel.infos[static_cast<u32>(Shader::SwStage::Vertex)];
        if (vs) {
            // Shaders with a bone palette (motion_history.h). Small skeletons (weapons,
            // props) also include static world pieces: the rasterizer gives those
            // history only while their constants change.
            for (const auto& resource : vs->buffers) {
                if (resource.IsSpecial()) continue;
                const auto buffer = resource.GetSharp(*vs);
                if (buffer.Valid() && buffer.GetStride() == 16 &&
                    Motion::ClassifyBuffer(buffer.GetSize()) != Motion::BufferRole::Other) {
                    sel.motion = true;
                    break;
                }
            }
        }
        if (select_log && vs) {
            std::string sizes;
            for (const auto& resource : vs->buffers) {
                if (resource.IsSpecial()) continue;
                const auto buffer = resource.GetSharp(*vs);
                sizes += fmt::format(" {}/{}", buffer.GetSize(), buffer.GetStride());
            }
            static std::mutex log_mutex;
            static std::unordered_set<u64> logged;
            std::scoped_lock lock{log_mutex};
            if (logged.insert(vs->pgm_hash ^ std::hash<std::string>{}(sizes)).second) {
                std::printf("Motion select: vs %016llx %s, buffers (size/stride):%s\n",
                            static_cast<unsigned long long>(vs->pgm_hash),
                            sel.motion ? "ON " : "off", sizes.c_str());
            }
        }
        if (all_motion || Dw8Layout()) {
            sel.motion = true;
        }
        if (sel.motion && !RefreshGraphicsStages(sel)) {
            return false;
        }
    }

    // Second pass to mask out render targets not written by shader and fill remaining info
    u8 color_samples = 0;
    bool all_color_samples_same = true;
    for (s32 cb = 0; cb < key.num_color_attachments && !skip_cb_binding; ++cb) {
        const auto& col_buf = regs.color_buffers[cb];
        const u32 target_mask = regs.color_target_mask.GetMask(cb);
        if (!col_buf || !target_mask) {
            continue;
        }
        if ((key.mrt_mask & (1u << cb)) == 0) {
            std::memset(&key.color_buffers[cb], 0, sizeof(Shader::PsColorBuffer));
            continue;
        }

        // Fill color blending information
        if (regs.blend_control[cb].enable && !col_buf.info.blend_bypass) {
            key.blend_controls[cb] = regs.blend_control[cb];
        }

        // Apply swizzle to target mask
        key.write_masks[cb] =
            vk::ColorComponentFlags{key.color_buffers[cb].swizzle.ApplyMask(target_mask)};

        // Fill color samples
        const u8 prev_color_samples = std::exchange(color_samples, col_buf.NumSamples());
        all_color_samples_same &= color_samples == prev_color_samples || prev_color_samples == 0;
        key.color_samples[cb] = color_samples;
        key.num_samples = std::max(key.num_samples, color_samples);
    }

    if (sel.motion) {
        constexpr u32 mv = Shader::MotionVectors::Output;
        key.motion_vectors = 1;
        key.mrt_mask |= 1u << mv;
        key.num_color_attachments = mv + 1;
        auto& color_buffer = key.color_buffers[mv];
        color_buffer.data_format = AmdGpu::DataFormat::Format32_32_32_32;
        color_buffer.num_format = AmdGpu::NumberFormat::Float;
        color_buffer.swizzle = AmdGpu::IdentityMapping;
        key.write_masks[mv] = vk::ColorComponentFlagBits::eR | vk::ColorComponentFlagBits::eG |
                              vk::ColorComponentFlagBits::eB | vk::ColorComponentFlagBits::eA;
        // Same sample count as the scene (Diablo III: 2); ObjectMotion resolves it.
        key.color_samples[mv] = std::max(key.num_samples, key.depth_samples);
    }

    // Force all color samples to match depth samples to avoid unsupported MSAA configuration
    if (color_samples != 0) {
        const bool depth_mismatch = db_enabled && color_samples != key.depth_samples;
        if (!all_color_samples_same && !instance.IsMixedAnySamplesSupported() ||
            all_color_samples_same && depth_mismatch && !instance.IsMixedDepthSamplesSupported()) {
            key.color_samples.fill(key.depth_samples);
            key.num_samples = key.depth_samples;
        }
    }

    return true;
}

bool PipelineCache::RefreshGraphicsStages(PipelineSelection& sel) {
    const auto& regs = (*sel.regs);
    auto& key = sel.graphics_key;
    sel.fetch_shader = std::nullopt;
    sel.compilation_pending = false;

    Shader::Backend::Bindings binding{};
    const auto bind_stage = [&](HwStage stage_in, SwStage stage_out) -> bool {
        const auto stage_in_idx = static_cast<u32>(stage_in);
        const auto stage_out_idx = static_cast<u32>(stage_out);
        if (!regs.stage_enable.IsStageEnabled(stage_in_idx)) {
            key.stage_hashes[stage_out_idx] = 0;
            sel.infos[stage_out_idx] = nullptr;
            return false;
        }

        const auto* pgm = regs.ProgramForStage(stage_in_idx);
        if (!pgm || !pgm->Address<u32*>()) {
            key.stage_hashes[stage_out_idx] = 0;
            sel.infos[stage_out_idx] = nullptr;
            return false;
        }

        const auto found = AmdGpu::TryGetParams(*pgm);
        if (!found) {
            ReportMissingShader(pgm->Address<const void*>());
            key.stage_hashes[stage_out_idx] = 0;
            sel.infos[stage_out_idx] = nullptr;
            return false;
        }
        const auto& params = *found;
        std::optional<Shader::Gcn::FetchShaderData> fetch_shader_;
        std::tie(sel.infos[stage_out_idx], sel.modules[stage_out_idx], fetch_shader_,
                 key.stage_hashes[stage_out_idx]) = [&] {
            CpuProfile::Scope scope{CpuProfile::StageGet};
            return GetProgram(sel, stage_in, stage_out, params, binding);
        }();
        if (!sel.infos[stage_out_idx]) {
            sel.compilation_pending = true;
            return false;
        }
        if (fetch_shader_) {
            sel.fetch_shader = fetch_shader_;
        }
        return true;
    };

    sel.infos.fill(nullptr);
    sel.modules.fill(nullptr);

    bind_stage(HwStage::Fragment, SwStage::Fragment);
    if (sel.compilation_pending) {
        return false;
    }

    const auto* fs_info = sel.infos[static_cast<u32>(SwStage::Fragment)];
    key.mrt_mask = fs_info ? fs_info->mrt_mask : 0u;
    key.num_color_attachments = std::bit_width(key.mrt_mask);

    switch (regs.stage_enable.raw) {
    case AmdGpu::ShaderStageEnable::VgtStages::EsGs:
        if (!instance.IsGeometryStageSupported()) {
            LOG_WARNING(Render_Vulkan, "Geometry shader stage unsupported, skipping");
            return false;
        }
        if (regs.vgt_gs_mode.onchip ||
            (regs.vgt_strmout_config.raw && !StreamOutAsXfb(instance, regs))) {
            // sanctuary: logged once: DW8XL skips ~10k of these draws a second (stream-out off).
            static bool logged = false;
            if (!std::exchange(logged, true)) {
                LOG_WARNING(Render_Vulkan, "Geometry shader features unsupported, skipping");
            }
            TraceSkippedGeometry(regs);
            return false;
        }
        if (!bind_stage(HwStage::Export, SwStage::Vertex)) {
            return false;
        }
        if (!bind_stage(HwStage::Geometry, SwStage::Geometry)) {
            return false;
        }
        break;
    case AmdGpu::ShaderStageEnable::VgtStages::LsHs:
        if (!instance.IsTessellationSupported()) {
            return false;
        }
        if (!bind_stage(HwStage::Hull, SwStage::TessellationControl)) {
            return false;
        }
        if (!bind_stage(HwStage::Vertex, SwStage::TessellationEval)) {
            return false;
        }
        if (!bind_stage(HwStage::Local, SwStage::Vertex)) {
            return false;
        }
        break;
    case AmdGpu::ShaderStageEnable::VgtStages::LsHsEsGs:
        if (!instance.IsTessellationSupported()) {
            return false;
        }
        if (!instance.IsGeometryStageSupported()) {
            LOG_WARNING(Render_Vulkan, "Geometry shader stage unsupported, skipping");
            return false;
        }
        if (regs.vgt_gs_mode.onchip || regs.vgt_strmout_config.raw) {
            LOG_WARNING(Render_Vulkan, "Geometry shader features unsupported, skipping");
            TraceSkippedGeometry(regs);
            return false;
        }
        if (!bind_stage(HwStage::Hull, SwStage::TessellationControl)) {
            return false;
        }
        if (!bind_stage(HwStage::Export, SwStage::TessellationEval)) {
            return false;
        }
        if (!bind_stage(HwStage::Local, SwStage::Vertex)) {
            return false;
        }
        if (!bind_stage(HwStage::Geometry, SwStage::Geometry)) {
            return false;
        }
        break;
    case AmdGpu::ShaderStageEnable::VgtStages::Vs:
        bind_stage(HwStage::Vertex, SwStage::Vertex);
        if (sel.compilation_pending) {
            return false;
        }
        break;
    default:
        LOG_WARNING(Render_Vulkan, "unimplemented shader stage {}", (u32)regs.stage_enable.raw);
        return false;
    }

    const auto* vs_info = sel.infos[static_cast<u32>(SwStage::Vertex)];
    if (vs_info && sel.fetch_shader && !instance.IsVertexInputDynamicState()) {
        // Without vertex input dynamic state, the pipeline needs to specialize on format.
        // Stride will still be handled outside the pipeline using dynamic state.
        u32 vertex_binding = 0;
        for (const auto& attrib : sel.fetch_shader->attributes) {
            const auto& buffer = attrib.GetSharp(*vs_info);
            ASSERT_MSG(vertex_binding < MaxVertexBufferCount,
                       "Vertex attribute binding count exceeded limit: {} >= {}", vertex_binding,
                       MaxVertexBufferCount);
            key.vertex_buffer_formats[vertex_binding++] =
                Vulkan::LiverpoolToVK::SurfaceFormat(buffer.GetDataFmt(), buffer.GetNumberFmt());
        }
    }

    return true;
}

bool PipelineCache::RefreshComputeKey() {
    Shader::Backend::Bindings binding{};
    const auto& cs_pgm = liverpool->GetCsRegs();
    const auto cs_found = AmdGpu::TryGetParams(cs_pgm);
    if (!cs_found) {
        ReportMissingShader(cs_pgm.Address<const void*>());
        return false;
    }
    const auto& cs_params = *cs_found;
    // sanctuary: a compute shader of hundreds of KB (DW8XL's Shu stages dispatch one of 732 KB,
    // with long jumps across it) becomes ~10 MB of SPIR-V; the driver then compiles it for many
    // minutes while using over 13 GB, and the game looks hung. Such dispatches are skipped.
    // SANCTUARY_MAX_COMPUTE_SHADER_KB sets the limit (default 256, 0: no limit).
    static const size_t max_bytes = [] {
        const char* env = std::getenv("SANCTUARY_MAX_COMPUTE_SHADER_KB");
        return (env ? std::strtoull(env, nullptr, 10) : 256ull) * 1024ull;
    }();
    if (max_bytes != 0 && cs_params.code.size_bytes() > max_bytes) {
        static std::mutex skipped_mutex;
        static std::unordered_set<u64> skipped;
        std::scoped_lock lock{skipped_mutex};
        if (skipped.insert(cs_params.hash).second) {
            std::printf("Compute shader %#llx (%zu KB) skipped: above SANCTUARY_MAX_COMPUTE_SHADER_KB\n",
                        (unsigned long long)cs_params.hash, cs_params.code.size_bytes() / 1024);
        }
        return false;
    }
    // sanctuary: DW8XL turns each fire emitter's stream-out filled size into the arguments of the
    // indirect draw that renders its particles (~100 one-thread dispatches a frame, ~0.7 ms of GPU
    // time in barriers). Without stream-out (vk_stream_out.h) the particles are never simulated
    // and the result is always no vertices: the dispatch is skipped (the arguments stay 0).
    if (cs_params.hash == 0xc998b695a26b90a0ull && !instance.IsTransformFeedbackSupported()) {
        return false;
    }
    std::tie(sel.infos[0], sel.modules[0], sel.fetch_shader, compute_key.value) =
        GetProgram(sel, HwStage::Compute, SwStage::Compute, cs_params, binding);
    return sel.infos[0] != nullptr;
}

vk::ShaderModule PipelineCache::CompileModule(Shader::Info& info, const Shader::RuntimeInfo& key_runtime_info,
                                              const std::span<const u32>& code, size_t perm_idx,
                                              Shader::Backend::Bindings& binding) {
    // knack_pc: translation changes its runtime info (the clip distance pass adds an input); the
    // caller's copy stays the permutation key, or no later lookup would find this permutation.
    Shader::RuntimeInfo runtime_info = key_runtime_info;
    LOG_INFO(Render_Vulkan, "Compiling {} shader {:#x} {}", info.hw_stage, info.pgm_hash,
             perm_idx != 0 ? "(permutation)" : "");
    DumpShader(code, info.pgm_hash, info.hw_stage, perm_idx, "bin");
    CompileTimer timer;

    const auto ir_program = Shader::TranslateProgram(code, pools, info, runtime_info, profile);
    auto spv = Shader::Backend::SPIRV::EmitSPIRV(profile, runtime_info, ir_program, binding);
    DumpShader(spv, info.pgm_hash, info.hw_stage, perm_idx, "spv");

    vk::ShaderModule module;

    auto patch = GetShaderPatch(info.pgm_hash, info.hw_stage, perm_idx, "spv");
    const bool is_patched = patch && EmulatorSettings.IsPatchShaders();
    if (is_patched) {
        LOG_INFO(Loader, "Loaded patch for {} shader {:#x}", info.hw_stage, info.pgm_hash);
        module = CompileSPV(*patch, instance.GetDevice());
    } else {
        module = CompileSPV(spv, instance.GetDevice());
    }

    RegisterShaderBinary(std::move(spv), info.pgm_hash, perm_idx);

    const auto name = GetShaderName(info.hw_stage, info.pgm_hash, perm_idx);
    Vulkan::SetObjectName(instance.GetDevice(), module, name);
    if (EmulatorSettings.IsShaderCollect()) {
        DebugState.CollectShader(name, info.sw_stage, module, spv, code,
                                 patch ? *patch : std::span<const u32>{}, is_patched);
    }
    return module;
}

PipelineCache::Result PipelineCache::GetProgram(PipelineSelection& sel, HwStage hw_stage,
                                                SwStage sw_stage,
                                                const Shader::ShaderParams& params,
                                                Shader::Backend::Bindings& binding) {
    BuildRuntimeInfo(sel, hw_stage, sw_stage);
    if (hw_stage == HwStage::Fragment) {
        // Kept in the selection too: the pipeline's serialized runtime infos must match the module.
        const u8 coc_scale = Dw8DofCocScale(params.hash);
        sel.runtime_infos[u32(sw_stage)].hw.fs.coc_scale = coc_scale;
        // In the pipeline key as well, so a cached pipeline never pairs with another strength.
        sel.graphics_key.coc_scale = coc_scale;
    }
    auto runtime_info = sel.runtime_infos[u32(sw_stage)];
    if (sel.worker) {
        // sanctuary: draw-preparation worker: look up only, with the worker's own Info copy.
        auto& worker = *sel.worker;
        std::shared_lock lk{programs_mutex};
        const auto found_program = program_cache.find(params.hash);
        if (found_program == program_cache.end() || !found_program->second->info_template) {
            worker.failed = true;
            return {};
        }
        const Program* program = found_program->second.get();
        auto [it_info, new_info] = worker.infos.try_emplace(program, *program->info_template);
        auto& info = it_info->second;
        info.pgm_base = params.Base();
        info.user_data = params.user_data;
        // The walk of resource tables and the fetch shader parse read guest memory through
        // pointers in the registers; ahead of the GPU thread that memory may already be
        // reused. A fault returns here (runtime_fault_recover) and the draw is left to the GPU
        // thread. A jump out of the specialization leaks its partial allocations (rare).
        sigjmp_buf recover;
        if (sigsetjmp(recover, 0)) {
            worker.failed = true;
            return {};
        }
        runtime_fault_recover = &recover;
        info.RefreshFlatBuf();
        auto spec = Shader::StageSpecialization(info, runtime_info, profile, binding);
        runtime_fault_recover = nullptr;
        const auto it = std::ranges::find(program->modules, spec, &Program::Module::spec);
        if (it == program->modules.end()) {
            worker.failed = true;
            return {};
        }
        info.AddBindings(binding);
        const size_t perm_idx = std::distance(program->modules.begin(), it);
        worker.stages.push_back(
            {program, params.hash, hw_stage, info.pgm_base, &info.flattened_ud_buf});
        return std::make_tuple(&info, it->module, it->spec.fetch_shader_data,
                               HashCombine(params.hash, perm_idx));
    }

    auto it_pgm = program_cache.find(params.hash); // this thread is the only writer
    const bool compile_async = AsyncCompilation() && hw_stage != HwStage::Compute &&
                               !sel.regs->stage_enable.hs_en &&
                               !EmulatorSettings.IsShaderCollect();
    if (!compile_async && it_pgm != program_cache.end() && it_pgm->second->pending) {
        {
            PhaseTimer waiting{g_sanctuary_compile_wait_ns};
            it_pgm->second->pending->job.Wait();
        }
        PublishShaders();
    }
    if (!compile_async && it_pgm != program_cache.end() && it_pgm->second->modules.empty() &&
        !it_pgm->second->compilation_failed) {
        std::unique_lock lock{programs_mutex};
        program_cache.erase(it_pgm);
        it_pgm = program_cache.end();
    }
    if (it_pgm == program_cache.end()) {
        auto new_program = std::make_unique<Program>(hw_stage, sw_stage, params);
        if (compile_async) {
            QueueShader(*new_program, hw_stage, sw_stage, params, runtime_info, binding, 0, true);
            std::unique_lock lock{programs_mutex};
            program_cache.emplace(params.hash, std::move(new_program));
            return {};
        }
        auto start = binding;
        const auto module =
            CompileModule(new_program->info, runtime_info, params.code, 0, binding);
        auto spec = Shader::StageSpecialization(new_program->info, runtime_info, profile, start);
        const auto perm_hash = HashCombine(params.hash, 0);

        RegisterShaderMeta(new_program->info, spec.fetch_shader_data, spec, perm_hash, 0);
        new_program->AddPermut(module, std::move(spec));
        new_program->info_template = std::make_unique<Shader::Info>(new_program->info);
        Program* program = new_program.get();
        {
            std::unique_lock lk{programs_mutex};
            program_cache.emplace(params.hash, std::move(new_program));
        }
        return std::make_tuple(&program->info, module, program->modules[0].spec.fetch_shader_data,
                               perm_hash);
    }

    auto& program = it_pgm.value();
    if (program->compilation_failed || (program->modules.empty() && program->pending)) {
        return {};
    }
    if (program->modules.empty() && compile_async) {
        QueueShader(*program, hw_stage, sw_stage, params, runtime_info, binding, 0, true);
        return {};
    }
    if (!program->info_template) {
        // Programs loaded by the pipeline cache warm-up get their template on first use.
        std::unique_lock lk{programs_mutex};
        program->info_template = std::make_unique<Shader::Info>(program->info);
    }
    auto& info = program->info;
    info.pgm_base = params.Base(); // Needs to be actualized for inline cbuffer address fixup
    info.user_data = params.user_data;
    info.RefreshFlatBuf();
    auto spec = [&] {
        CpuProfile::Scope scope{CpuProfile::SpecCtor};
        return Shader::StageSpecialization(info, runtime_info, profile, binding);
    }();

    size_t perm_idx = program->modules.size();
    u64 perm_hash = HashCombine(params.hash, perm_idx);

    vk::ShaderModule module{};

    // sanctuary: consecutive draws of a program almost always use the same permutation.
    auto it = [&] {
        CpuProfile::Scope scope{CpuProfile::SpecMatch};
        return program->last_used < program->modules.size() &&
                       program->modules[program->last_used].spec == spec
                   ? program->modules.begin() + program->last_used
                   : std::ranges::find(program->modules, spec, &Program::Module::spec);
    }();
    if (it != program->modules.end()) {
        program->last_used = std::distance(program->modules.begin(), it);
    }
    if (it == program->modules.end()) {
        if (program->pending || std::ranges::find(program->failed_permutations, spec) !=
                                    program->failed_permutations.end()) {
            return {};
        }
        // knack_pc: SANCTUARY_PERM_LOG=1 names what makes a program's permutations keep growing.
        static const bool perm_log = std::getenv("SANCTUARY_PERM_LOG") != nullptr;
        if (perm_log && (program->modules.size() == 8 || program->modules.size() == 64 ||
                         program->modules.size() == 512)) {
            // The stored permutation closest to the new key, and what still differs.
            const auto differences = [&spec](const Shader::StageSpecialization& last) {
                std::string what;
                if (spec.vs_attribs != last.vs_attribs) what += " vs_attribs";
                if (spec.runtime_info != last.runtime_info) {
                    what += " runtime_info";
                    const auto &a = spec.runtime_info, &b = last.runtime_info;
                    if (!(a.props == b.props)) what += " props";
                    if (a.hw_stage == Shader::HwStage::Fragment) {
                        const auto &x = a.hw.fs, &y = b.hw.fs;
                        for (u32 c = 0; c < Shader::MaxColorBuffers; ++c)
                            if (!(x.color_buffers[c] == y.color_buffers[c]))
                                what += fmt::format(" cb{}(fmt {}/{} num {}/{} conv {}/{} export {}/{})", c,
                                                    u32(x.color_buffers[c].data_format), u32(y.color_buffers[c].data_format),
                                                    u32(x.color_buffers[c].num_format), u32(y.color_buffers[c].num_format),
                                                    u32(x.color_buffers[c].num_conversion), u32(y.color_buffers[c].num_conversion),
                                                    u32(x.color_buffers[c].export_format), u32(y.color_buffers[c].export_format));
                        if (!(x.en_flags == y.en_flags)) what += " en_flags";
                        if (!(x.addr_flags == y.addr_flags)) what += " addr_flags";
                        if (x.num_inputs != y.num_inputs) what += fmt::format(" num_inputs {}/{}", x.num_inputs, y.num_inputs);
                        if (x.z_export_format != y.z_export_format) what += " z_export";
                        if (x.num_samples != y.num_samples) what += fmt::format(" samples {}/{}", x.num_samples, y.num_samples);
                        if (x.mrtz_mask != y.mrtz_mask) what += " mrtz_mask";
                        if (x.front_face_all_bits != y.front_face_all_bits) what += " front_face";
                        if (x.dual_source_blending != y.dual_source_blending) what += " dual_source";
                        if (x.clip_distance_emulation != y.clip_distance_emulation) what += " clip_distance";
                        if (x.motion_vectors != y.motion_vectors) what += " motion_vectors";
                        if (!std::ranges::equal(x.inputs, y.inputs)) what += " inputs";
                    }
                }
                if (spec.fetch_shader_data != last.fetch_shader_data) what += " fetch_shader_data";
                if (spec.fmasks != last.fmasks) {
                    what += " fmasks";
                    for (size_t f = 0; f < spec.fmasks.size() && f < last.fmasks.size(); ++f)
                        what += fmt::format("[{}]{}x{}/{}x{}", f, spec.fmasks[f].width, spec.fmasks[f].height,
                                            last.fmasks[f].width, last.fmasks[f].height);
                }
                if (spec.start != last.start) what += " start";
                for (u32 b = 0; b < spec.buffers.size() && b < last.buffers.size(); ++b)
                    if (!(spec.buffers[b] == last.buffers[b])) what += fmt::format(" buffer{}", b);
                for (u32 i = 0; i < spec.images.size() && i < last.images.size(); ++i)
                    if (!(spec.images[i] == last.images[i])) what += fmt::format(" image{}", i);
                for (u32 s = 0; s < spec.samplers.size() && s < last.samplers.size(); ++s)
                    if (!(spec.samplers[s] == last.samplers[s])) what += fmt::format(" sampler{}", s);
                return what;
            };
            std::string what = "?";
            size_t same = 0;
            for (const auto& m : program->modules) {
                auto d = differences(m.spec);
                if (d.empty()) ++same;
                else if (what == "?" || d.size() < what.size()) what = std::move(d);
            }
            if (same) what += fmt::format(" ({} stored keys show no difference)", same);
            LOG_WARNING(Render_Vulkan, "program {:#x} stage {} has {} permutations; new one differs in:{}",
                        params.hash, u32(hw_stage), program->modules.size(), what);
        }
        if (compile_async) {
            QueueShader(*program, hw_stage, sw_stage, params, runtime_info, binding, perm_idx, false,
                        std::move(spec));
            return {};
        }
        auto new_info = Shader::Info(hw_stage, sw_stage, params);
        module = CompileModule(new_info, runtime_info, params.code, perm_idx, binding);

        RegisterShaderMeta(info, spec.fetch_shader_data, spec, perm_hash, perm_idx);
        std::unique_lock lk{programs_mutex};
        program->AddPermut(module, std::move(spec));
    } else {
        info.AddBindings(binding);
        module = it->module;
        perm_idx = std::distance(program->modules.begin(), it);
        perm_hash = HashCombine(params.hash, perm_idx);
    }
    return std::make_tuple(&program->info, module,
                           program->modules[perm_idx].spec.fetch_shader_data, perm_hash);
}

std::optional<vk::ShaderModule> PipelineCache::ReplaceShader(vk::ShaderModule module,
                                                             std::span<const u32> spv_code) {
    PublishShaders(true);
    PublishGraphics(true);
    std::optional<vk::ShaderModule> new_module{};
    for (const auto& [_, program] : program_cache) {
        for (auto& m : program->modules) {
            if (m.module == module) {
                const auto& d = instance.GetDevice();
                d.destroyShaderModule(m.module);
                m.module = CompileSPV(spv_code, d);
                new_module = m.module;
            }
        }
    }
    if (module_related_pipelines.contains(module)) {
        auto& pipeline_keys = module_related_pipelines[module];
        for (auto& key : pipeline_keys) {
            if (std::holds_alternative<GraphicsPipelineKey>(key)) {
                auto& graphics_key = std::get<GraphicsPipelineKey>(key);
                graphics_pipelines.erase(graphics_key);
            } else if (std::holds_alternative<ComputePipelineKey>(key)) {
                auto& compute_key = std::get<ComputePipelineKey>(key);
                compute_pipelines.erase(compute_key);
            }
        }
    }
    return new_module;
}

std::string PipelineCache::GetShaderName(Shader::HwStage stage, u64 hash,
                                         std::optional<size_t> perm) {
    if (perm) {
        return fmt::format("{}_{:#018x}_{}", stage, hash, *perm);
    }
    return fmt::format("{}_{:#018x}", stage, hash);
}

void PipelineCache::DumpShader(std::span<const u32> code, u64 hash, Shader::HwStage stage,
                               size_t perm_idx, std::string_view ext) {
    if (!EmulatorSettings.IsDumpShaders()) {
        return;
    }

    using namespace Common::FS;
    const auto dump_dir = GetUserPath(PathType::ShaderDir) / "dumps";
    if (!std::filesystem::exists(dump_dir)) {
        std::filesystem::create_directories(dump_dir);
    }
    const auto filename = fmt::format("{}.{}", GetShaderName(stage, hash, perm_idx), ext);
    const auto file = IOFile{dump_dir / filename, FileAccessMode::Create};
    file.WriteSpan(code);
}

std::optional<std::vector<u32>> PipelineCache::GetShaderPatch(u64 hash, Shader::HwStage stage,
                                                              size_t perm_idx,
                                                              std::string_view ext) {

    using namespace Common::FS;
    const auto patch_dir = GetUserPath(PathType::ShaderDir) / "patch";
    if (!std::filesystem::exists(patch_dir)) {
        std::filesystem::create_directories(patch_dir);
    }
    const auto filename = fmt::format("{}.{}", GetShaderName(stage, hash, perm_idx), ext);
    const auto filepath = patch_dir / filename;
    if (!std::filesystem::exists(filepath)) {
        return {};
    }
    const auto file = IOFile{patch_dir / filename, FileAccessMode::Read};
    std::vector<u32> code(file.GetSize() / sizeof(u32));
    file.Read(code);
    return code;
}
} // namespace Vulkan
