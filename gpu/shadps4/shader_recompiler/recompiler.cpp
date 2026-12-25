// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include "common/logging/classes.h"
#include "shader_recompiler/frontend/control_flow_graph.h"
#include "shader_recompiler/frontend/decode.h"
#include "shader_recompiler/frontend/structured_control_flow.h"
#include "shader_recompiler/frontend/translate/translate.h"
#include "shader_recompiler/ir/passes/ir_passes.h"
#include "shader_recompiler/ir/post_order.h"
#include "shader_recompiler/ir/program.h"
#include "shader_recompiler/profile.h"
#include "shader_recompiler/recompiler.h"

namespace Shader {

// sanctuary: s_setvskip SCC, 0 sets the vector-skip mode: while it is on, vector instructions do
// nothing and scalar ones still run; s_setvskip 0, 0 turns it off. DW8XL's compute shaders guard
// out-of-range buffer accesses this way (s_cmp_ge_u32; s_setvskip scc, 0; buffer_store;
// s_setvskip 0, 0). Ignoring it let every store through, which overwrote the data next to the
// buffers (black faces, red hands). Each enabling instruction becomes a branch on SCC over the
// vector instructions right after it; a disabling one becomes a no-op. Vector instructions after
// a scalar one inside a skip region cannot be expressed this way; those are reported.
static void LowerVectorSkip(std::vector<Gcn::GcnInst>& insts) {
    using namespace Gcn;
    const auto is_vector = [](const GcnInst& inst) {
        return inst.category != InstCategory::ScalarALU &&
               inst.category != InstCategory::ScalarMemory &&
               inst.category != InstCategory::FlowControl &&
               inst.category != InstCategory::Undefined;
    };
    bool skip_on = false;
    for (size_t i = 0; i < insts.size(); ++i) {
        GcnInst& inst = insts[i];
        if (inst.opcode != Opcode::S_SETVSKIP) {
            if (skip_on && is_vector(inst)) {
                LOG_ERROR(Render_Recompiler,
                          "S_SETVSKIP: vector instruction after a scalar one in a skip region");
                skip_on = false;
            }
            continue;
        }
        const bool off = inst.src[0].field == OperandField::ConstZero;
        const bool on_scc = inst.src[0].field == OperandField::Scc &&
                            inst.src[1].field == OperandField::ConstZero && inst.length == 4;
        if (off || !on_scc) {
            if (!off) {
                LOG_ERROR(Render_Recompiler, "S_SETVSKIP with an unsupported condition ignored");
            }
            skip_on = false;
            inst.opcode = Opcode::S_NOP;
            continue;
        }
        size_t end = i + 1;
        u32 skipped_bytes = 0;
        const auto skippable = [&](const GcnInst& next) {
            return is_vector(next) || next.opcode == Opcode::S_WAITCNT ||
                   next.opcode == Opcode::S_NOP;
        };
        while (end < insts.size() && skippable(insts[end])) {
            skipped_bytes += insts[end].length;
            ++end;
        }
        // Branch from here over the vector run: target = pc + 4 + simm * 4.
        inst.opcode = Opcode::S_CBRANCH_SCC1;
        inst.encoding = InstEncoding::SOPP;
        inst.inst_class = InstClass::ScalarProgFlow;
        inst.category = InstCategory::FlowControl;
        inst.src_count = 0;
        inst.dst_count = 0;
        inst.control.sopp.simm = static_cast<s16>(skipped_bytes / 4);
        skip_on = true;
        i = end - 1;
    }
}

IR::BlockList GenerateBlocks(const IR::AbstractSyntaxList& syntax_list) {
    size_t num_syntax_blocks{};
    for (const auto& [_, type] : syntax_list) {
        if (type == IR::AbstractSyntaxNode::Type::Block) {
            ++num_syntax_blocks;
        }
    }
    IR::BlockList blocks{};
    blocks.reserve(num_syntax_blocks);
    for (const auto& [data, type] : syntax_list) {
        if (type == IR::AbstractSyntaxNode::Type::Block) {
            blocks.push_back(data.block);
        }
    }
    return blocks;
}

// sanctuary (GitHub #15): SANCTUARY_DUMP_GCN=1 prints one line per shader that uses an instruction
// whose PS4 semantics differ from a plain IEEE translation (legacy multiply, clamp/legacy
// transcendentals, the half-float pack, the trinary min/max). An AMD report of the scene color's
// Inf names the pixel shaders of the pass; this says which of them can produce Inf at all. Shaders
// without one print nothing.
static void DumpGcnHistogram(const IR::Program& program) {
    using namespace Gcn;
    static const bool enabled = [] {
        const char* v = std::getenv("SANCTUARY_DUMP_GCN");
        return v && *v == '1';
    }();
    if (!enabled) {
        return;
    }
    struct Op {
        Opcode opcode;
        const char* name;
    };
    static constexpr std::array ops{
        Op{Opcode::V_MUL_LEGACY_F32, "mul_legacy"},   Op{Opcode::V_MAC_LEGACY_F32, "mac_legacy"},
        Op{Opcode::V_MAD_LEGACY_F32, "mad_legacy"},   Op{Opcode::V_MIN_LEGACY_F32, "min_legacy"},
        Op{Opcode::V_MAX_LEGACY_F32, "max_legacy"},   Op{Opcode::V_RCP_LEGACY_F32, "rcp_legacy"},
        Op{Opcode::V_RCP_CLAMP_F32, "rcp_clamp"},     Op{Opcode::V_RCP_IFLAG_F32, "rcp_iflag"},
        Op{Opcode::V_RSQ_CLAMP_F32, "rsq_clamp"},     Op{Opcode::V_RSQ_LEGACY_F32, "rsq_legacy"},
        Op{Opcode::V_LOG_CLAMP_F32, "log_clamp"},     Op{Opcode::V_LOG_F32, "log"},
        Op{Opcode::V_EXP_F32, "exp"},                 Op{Opcode::V_CVT_PKRTZ_F16_F32, "pkrtz"},
        Op{Opcode::V_CVT_F16_F32, "cvt_f16"},         Op{Opcode::V_MAX3_F32, "max3"},
        Op{Opcode::V_MIN3_F32, "min3"},               Op{Opcode::V_MED3_F32, "med3"},
    };
    std::array<u32, ops.size()> counts{};
    u32 hits = 0;
    for (const auto& inst : program.ins_list) {
        for (size_t i = 0; i < ops.size(); ++i) {
            if (inst.opcode == ops[i].opcode) {
                ++counts[i];
                ++hits;
            }
        }
    }
    if (hits == 0) {
        return;
    }
    std::string line = fmt::format("GCN {} {:#018x}: {} of {} instructions", program.info.hw_stage,
                                   program.info.pgm_hash, hits, program.ins_list.size());
    for (size_t i = 0; i < ops.size(); ++i) {
        if (counts[i]) {
            line += fmt::format(", {} {}", ops[i].name, counts[i]);
        }
    }
    std::printf("%s\n", line.c_str());
}

void EmitControlFlowGraph(IR::Program& program, Pools& pools, Gcn::CFG& cfg,
                          RuntimeInfo& runtime_info, const Profile& profile) {
    DumpGcnHistogram(program);
    Gcn::Translator translator{program.info, runtime_info, profile};
    for (auto& block : cfg) {
        const u32 start = block.begin_index;
        const u32 size = block.end_index - start + 1;
        auto* ir_block = pools.block_pool.Create(pools.inst_pool);
        ir_block->cfg_block = &block;
        block.ir_block = ir_block;
        translator.Translate(ir_block, block.begin, block.cond,
                             std::span{program.ins_list}.subspan(start, size));
        program.blocks.push_back(ir_block);
    }
    translator.EmitPrologue(program.blocks.front());
    ASSERT_MSG(!program.info.translation_failed, "Shader translation has failed");
    for (auto& block : cfg) {
        auto* ir_block = block.ir_block;
        if (block.branch_true) {
            auto* true_block = block.branch_true->ir_block;
            ir_block->AddBranch(true_block);
        }
        if (block.branch_false) {
            auto* false_block = block.branch_false->ir_block;
            ir_block->AddBranch(false_block);
        }
    }
    program.post_order_blocks = Shader::IR::PostOrder(program.blocks.front());
}

IR::Program TranslateProgram(const std::span<const u32>& code, Pools& pools, Info& info,
                             RuntimeInfo& runtime_info, const Profile& profile) {
    if (code.empty()) {
        UNREACHABLE_MSG("TranslateProgram received an empty instruction stream");
    }

    // Ensure first instruction is expected.
    constexpr u32 token_mov_vcchi = 0xBEEB03FF;
    if (code[0] != token_mov_vcchi) {
        LOG_WARNING(Render_Recompiler, "First instruction is not s_mov_b32 vcc_hi, #imm");
    }

    Gcn::GcnCodeSlice slice(code.data(), code.data() + code.size());
    Gcn::GcnDecodeContext decoder;

    // Decode and save instructions
    IR::Program program{info};
    program.ins_list.reserve(code.size());
    while (!slice.atEnd()) {
        program.ins_list.emplace_back(decoder.decodeInstruction(slice));
    }
    LowerVectorSkip(program.ins_list);

    // Clear any previous pooled data.
    pools.ReleaseContents();

    // Create control flow graph
    Common::ObjectPool<Gcn::Block> gcn_block_pool{64};
    Gcn::CFG cfg{gcn_block_pool, program.ins_list};
    EmitControlFlowGraph(program, pools, cfg, runtime_info, profile);

    // On NVIDIA GPUs HW interpolation of clip distance values seems broken, and we need to emulate
    // it with expensive discard in PS.
    Shader::InjectClipDistanceAttributes(program, runtime_info);

    // Run optimization passes on unstructured graph
    if (!profile.support_float64) {
        Shader::Optimization::LowerFp64ToFp32(program);
    }
    Shader::Optimization::SsaRewritePass(program);
    Shader::Optimization::ConstantPropagationPass(program.post_order_blocks);
    if (info.sw_stage == SwStage::TessellationControl) {
        Shader::Optimization::TessellationPreprocess(program, runtime_info);
        Shader::Optimization::HullShaderTransform(program, runtime_info);
    } else if (info.sw_stage == SwStage::TessellationEval) {
        Shader::Optimization::TessellationPreprocess(program, runtime_info);
        Shader::Optimization::DomainShaderTransform(program, runtime_info);
    }
    Shader::Optimization::RingAccessElimination(program, runtime_info);
    Shader::Optimization::ReadLaneEliminationPass(program);
    Shader::IR::DumpProgram(program, info, "pre-res-discover.");
    auto resources = Shader::Optimization::ResourceDiscoverPass(program, profile);
    Shader::Optimization::FlattenExtendedUserdataPass(program);
    Shader::IR::DumpProgram(program, info, "pre-res-patch.");
    Shader::Optimization::ResourcePatchingPass(program.info, resources, profile);
    Shader::Optimization::LowerBufferFormatToRaw(program);
    Shader::Optimization::SharedMemorySimplifyPass(program, profile);
    Shader::Optimization::SharedMemoryToStoragePass(program, runtime_info, profile);
    Shader::Optimization::LowerUserClipPlanes(program, runtime_info);
    Shader::Optimization::PhiSimplificationPass(program);
    Shader::Optimization::InverseBallotEliminationPass(program);
    Shader::Optimization::LowerHardwareIntrinsics(program);
    Shader::IR::DumpProgram(program, info, "pre-lower-phi.");

    // Prepare for structurization by clearing flow graph and lowering phis
    for (auto* ir_block : program.blocks) {
        ir_block->imm_predecessors.clear();
        ir_block->imm_successors.clear();
        ir_block->ssa_state.Reset();
    }
    Shader::Optimization::LowerPhisToRegsPass(program);

    // Structurize control flow graph and create program.
    program.syntax_list = Shader::Gcn::BuildASL(pools, cfg, info);
    program.blocks = GenerateBlocks(program.syntax_list);
    program.post_order_blocks = Shader::IR::PostOrder(program.syntax_list.front().data.block);

    // Run optimization passes on structured graph
    Shader::Optimization::SsaRepairPass(program);
    Shader::Optimization::SsaRewritePass(program);
    Shader::Optimization::SharedMemoryBarrierPass(program, runtime_info, profile);
    Shader::Optimization::DeadCodeEliminationPass(program);
    Shader::Optimization::LowerWave64BallotPass(program, runtime_info, profile);
    Shader::Optimization::ConstantPropagationPass(program.post_order_blocks);
    Shader::Optimization::DeadCodeEliminationPass(program);
    if (info.sw_stage == SwStage::Fragment && profile.needs_integer_interpolation_fix) {
        Shader::Optimization::InterpolatedIntegerPass(program);
    }
    if (info.sw_stage == SwStage::Fragment && profile.fragcoord_dither_raw) {
        Shader::Optimization::FragCoordDitherPass(program);
    }
    if (info.sw_stage == SwStage::Fragment && profile.dw8_ao_noise != 0) {
        Shader::Optimization::Dw8AoNoisePass(program, profile.dw8_ao_noise);
    }
    if (info.sw_stage == SwStage::Fragment && profile.dw8_ao_edge) {
        Shader::Optimization::Dw8AoEdgePass(program);
    }
    if (info.sw_stage == SwStage::Fragment) {
        Shader::Optimization::Dw8LightShadowPass(program);
    }
    if (info.sw_stage == SwStage::Fragment && profile.dw8_dof_no_halo != 0) {
        Shader::Optimization::Dw8DofHaloPass(program);
    }
    Shader::Optimization::CollectShaderInfoPass(program, profile);
    Shader::IR::DumpProgram(program, info);

    return program;
}

} // namespace Shader
