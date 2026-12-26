// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include "shader_recompiler/ir/basic_block.h"
#include "shader_recompiler/ir/passes/resource_pass.h"
#include "shader_recompiler/ir/program.h"

namespace Shader {
struct Profile;
void InjectClipDistanceAttributes(IR::Program& program, RuntimeInfo& runtime_info);
} // namespace Shader

namespace Shader::Optimization {

void SsaRewritePass(IR::Program& program);
void SsaRepairPass(IR::Program& program);
void PhiSimplificationPass(IR::Program& program);
void InverseBallotEliminationPass(IR::Program& program);
void LowerWave64BallotPass(IR::Program& program, const RuntimeInfo& runtime_info,
                           const Profile& profile);
void LowerHardwareIntrinsics(IR::Program& program);
void LowerPhisToRegsPass(IR::Program& program);
void DeadCodeEliminationPass(IR::Program& program);
/// sanctuary: exact integers from interpolated float varyings on GPUs without manual interpolation.
void InterpolatedIntegerPass(IR::Program& program);
/// sanctuary (GitHub #19): let FragCoord dither/parity maths use the raw raster coordinate.
void FragCoordDitherPass(IR::Program& program);
/// sanctuary (GitHub #41): DW8XL's AO rotation texture per pixel (Profile::dw8_ao_noise).
void Dw8AoNoisePass(IR::Program& program, u32 mode);
/// sanctuary (GitHub #41): DW8XL's AO without the dark band at the bottom (Profile::dw8_ao_edge).
void Dw8AoEdgePass(IR::Program& program);
/// sanctuary (GitHub #46): DW8XL's point light shadows with more samples / averaged over 2x2 pixels, live.
constexpr u64 Dw8LightShadowPs = 0xe191a2c1a113173eULL;
/// The same light with another shadow filter: only ends early where it adds nothing (GitHub #42).
constexpr u64 Dw8LightShadowPs2 = 0xf7e773b567c225f1ULL;
void Dw8LightShadowPass(IR::Program& program);
/// sanctuary (GitHub #46): DW8XL's depth of field without the glow around sharp characters
/// (Profile::dw8_dof_no_halo).
void Dw8DofHaloPass(IR::Program& program);
void ConstantPropagationPass(IR::BlockList& program);
void FlattenExtendedUserdataPass(IR::Program& program);
void ReadLaneEliminationPass(IR::Program& program);
ResourceDiscoveryList ResourceDiscoverPass(IR::Program& program, const Profile& profile);
void ResourcePatchingPass(Shader::Info& info, const ResourceDiscoveryList& sharp_usages,
                          const Profile& profile);
void CollectShaderInfoPass(IR::Program& program, const Profile& profile);
void LowerBufferFormatToRaw(IR::Program& program);
void LowerUserClipPlanes(IR::Program& program, const RuntimeInfo& runtime_info);
void LowerFp64ToFp32(IR::Program& program);
void RingAccessElimination(const IR::Program& program, const RuntimeInfo& runtime_info);
void TessellationPreprocess(IR::Program& program, RuntimeInfo& runtime_info);
void HullShaderTransform(IR::Program& program, const RuntimeInfo& runtime_info);
void DomainShaderTransform(const IR::Program& program, const RuntimeInfo& runtime_info);
void SharedMemoryBarrierPass(IR::Program& program, const RuntimeInfo& runtime_info,
                             const Profile& profile);
void SharedMemorySimplifyPass(IR::Program& program, const Profile& profile);
void SharedMemoryToStoragePass(IR::Program& program, const RuntimeInfo& runtime_info,
                               const Profile& profile);

} // namespace Shader::Optimization
