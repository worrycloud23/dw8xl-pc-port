// SPDX-FileCopyrightText: Copyright 2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary (GitHub #19): some pixel shaders build a per-pixel 2x2 parity/dither mask from
// FragCoord, e.g. fract(fma(0.5, FragCoord.x, -0.25)) -> bitcast -> bitwise and 0x7fffffff,
// which gives +/-0.25 on alternating columns/rows. The backend emits FragCoord scaled by
// native (1920/1080) / scene size so that screen-space UVs and texelFetch stay in guest pixels.
// At a non-integer scale (1920 -> 2560, ratio 0.75) the parity/quantisation beats against the
// raster grid: 2-pixel columns become a 2.667-pixel sawtooth (visible stripes on the horse and
// other character surfaces).
// When a FragCoord component flows through float arithmetic into fract, that chain is switched
// to the unscaled raster coordinate (FragCoordRaw): the dither stays a crisp 2x2 raster pattern at any resolution, while
// UV/texelFetch arithmetic keeps using the scaled coordinate.
// SANCTUARY_FRAGCOORD_DITHER=0 restores the old behaviour (Profile::fragcoord_dither_raw).

#include <cstdio>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include "shader_recompiler/ir/basic_block.h"
#include "shader_recompiler/ir/ir_emitter.h"
#include "shader_recompiler/ir/passes/ir_passes.h"
#include "shader_recompiler/ir/program.h"

namespace Shader::Optimization {

namespace {

bool IsQuantize(IR::Opcode op) {
    switch (op) {
    // Only fract: floor/trunc/float-to-int of FragCoord usually address guest-sized textures
    // (texelFetch), which must keep the scaled coordinate.
    case IR::Opcode::FPFract32:
        return true;
    default:
        return false;
    }
}

bool IsCoordinateArithmetic(IR::Opcode op) {
    switch (op) {
    case IR::Opcode::FPFma32:
    case IR::Opcode::FPAdd32:
    case IR::Opcode::FPSub32:
    case IR::Opcode::FPMul32:
    case IR::Opcode::FPDiv32:
    case IR::Opcode::FPNeg32:
    case IR::Opcode::FPAbs32:
    case IR::Opcode::FPMin32:
    case IR::Opcode::FPMax32:
    case IR::Opcode::FPClamp32:
    case IR::Opcode::FPSaturate32:
    case IR::Opcode::SelectF32:
        return true;
    default:
        return false;
    }
}

bool IsFragCoord(IR::Inst* inst) {
    return inst->GetOpcode() == IR::Opcode::GetAttribute &&
           inst->Arg(0).Attribute() == IR::Attribute::FragCoord && inst->Arg(1).U32() < 2;
}

} // namespace

void FragCoordDitherPass(IR::Program& program) {
    if (program.info.sw_stage != SwStage::Fragment) {
        return;
    }
    struct Edge {
        IR::Inst* user;
        u32 arg;
        IR::Inst* root;
    };
    std::vector<Edge> edges;
    std::unordered_set<IR::Inst*> visited;
    std::vector<IR::Inst*> work;
    for (IR::Block* const block : program.blocks) {
        for (IR::Inst& inst : block->Instructions()) {
            if (IsQuantize(inst.GetOpcode()) && visited.insert(&inst).second) {
                work.push_back(&inst);
            }
        }
    }
    // Walk backwards from each fract through float arithmetic; a GetAttribute FragCoord (x or y)
    // reached this way feeds a dither/parity use.
    while (!work.empty()) {
        IR::Inst* user = work.back();
        work.pop_back();
        for (size_t arg = 0; arg < user->NumArgs(); ++arg) {
            const IR::Value value{user->Arg(arg)};
            if (value.IsImmediate()) {
                continue;
            }
            IR::Inst* src = value.TryInst();
            if (!src) {
                continue;
            }
            if (IsFragCoord(src)) {
                edges.push_back({user, static_cast<u32>(arg), src});
                continue;
            }
            if (IsCoordinateArithmetic(src->GetOpcode()) && visited.insert(src).second) {
                work.push_back(src);
            }
        }
    }
    if (edges.empty()) {
        return;
    }
    // Give each FragCoord root an unscaled twin and use it only on the dither edges, so the
    // same attribute can still feed scaled screen-space UVs elsewhere in the shader.
    std::unordered_map<IR::Inst*, IR::Value> raw_of;
    for (const Edge& edge : edges) {
        IR::Inst* root = edge.root;
        auto it = raw_of.find(root);
        if (it == raw_of.end()) {
            auto it_next = IR::Block::InstructionList::s_iterator_to(*root);
            ++it_next;
            IR::IREmitter ir{*root->GetParent(), it_next};
            const IR::Value raw{ir.GetAttribute(IR::Attribute::FragCoordRaw, root->Arg(1).U32())};
            it = raw_of.emplace(root, raw).first;
        }
        edge.user->SetArg(edge.arg, it->second);
    }
    static u32 logged = 0;
    if (logged++ < 64) {
        std::printf("Shader: fragcoord dither on raw raster coords, %u attribute(s), %u use(s) "
                    "in %016llx\n",
                    static_cast<u32>(raw_of.size()), static_cast<u32>(edges.size()),
                    static_cast<unsigned long long>(program.info.pgm_hash));
    }
}

// sanctuary (GitHub #41): DW8XL's AO (vk_rasterizer.cpp Dw8GameAoDraw) samples a 4x4
// rotation texture once with full-screen UVs, so neighbouring pixels share a direction and the AO
// holds shifted copies of each outline. The sample is recognised by its decode, 0.5 * n - 1 on
// three components, which nothing else in that shader has.
void Dw8AoNoisePass(IR::Program& program, u32 mode) {
    constexpr u64 Dw8AoPs = 0xc72f698ef944621fULL;
    if (program.info.pgm_hash != Dw8AoPs) {
        return;
    }
    const auto is_imm = [](const IR::Value& value, float expected) {
        return value.IsImmediate() && value.Type() == IR::Type::F32 && value.F32() == expected;
    };
    std::vector<IR::Inst*> decodes;
    IR::Inst* sample = nullptr;
    bool single = true;
    for (IR::Block* const block : program.blocks) {
        for (IR::Inst& inst : block->Instructions()) {
            if (inst.GetOpcode() != IR::Opcode::FPFma32 || !is_imm(inst.Arg(0), 0.5f) ||
                !is_imm(inst.Arg(2), -1.0f) || inst.Arg(1).IsImmediate()) {
                continue;
            }
            IR::Inst* const extract = inst.Arg(1).TryInst();
            if (!extract || extract->GetOpcode() != IR::Opcode::CompositeExtractF32x4) {
                continue;
            }
            IR::Inst* const source = extract->Arg(0).TryInst();
            if (!source || source->GetOpcode() != IR::Opcode::ImageSampleImplicitLod) {
                continue;
            }
            single &= !sample || sample == source;
            sample = source;
            decodes.push_back(&inst);
        }
    }
    if (!sample || !single || decodes.size() != 3) {
        std::printf("Shader: DW8XL AO noise: shader not as expected (%zu decodes), unchanged\n",
                    decodes.size());
        return;
    }
    // Pixel centres divided by 4 are the texel centres of the 4x4 texture.
    IR::IREmitter ir{*sample->GetParent(), IR::Block::InstructionList::s_iterator_to(*sample)};
    const auto tiled = [&](u32 comp) {
        const IR::F32 coord{ir.GetAttribute(IR::Attribute::FragCoordRaw, comp)};
        return ir.FPFract(ir.FPMul(coord, ir.Imm32(0.25f)));
    };
    const IR::Value x{tiled(0)};
    const IR::Value y{tiled(1)};
    sample->SetArg(1, ir.CompositeConstruct(x, y));
    if (mode == 2) {
        for (IR::Inst* const decode : decodes) {
            decode->SetArg(0, ir.Imm32(2.0f));
        }
    }
    std::printf("Shader: DW8XL AO noise per pixel, mode %u, in %016llx\n", mode,
                static_cast<unsigned long long>(program.info.pgm_hash));
}

// sanctuary (GitHub #41): DW8XL's AO clamps each sample position to the screen and only then tests
// whether it is on the screen, so the test never fails: samples past the bottom edge read the last
// row and count as occluders wherever its depth is within the AO's range. That darkens a band of
// about 57 of 1080 rows along the bottom of the picture. The tests get the position before the
// clamp: samples off the screen count as open, which the shader already does when a test fails.
void Dw8AoEdgePass(IR::Program& program) {
    constexpr u64 Dw8AoPs = 0xc72f698ef944621fULL;
    if (program.info.pgm_hash != Dw8AoPs) {
        return;
    }
    const auto is_bound = [](const IR::Value& value) {
        return value.IsImmediate() && value.Type() == IR::Type::F32 &&
               (value.F32() == 0.0f || value.F32() == 1.0f);
    };
    struct Test {
        IR::Inst* compare;
        size_t arg;
        IR::Value position;
    };
    std::vector<Test> tests;
    for (IR::Block* const block : program.blocks) {
        for (IR::Inst& inst : block->Instructions()) {
            if (inst.GetOpcode() != IR::Opcode::FPOrdGreaterThanEqual32 &&
                inst.GetOpcode() != IR::Opcode::FPOrdLessThanEqual32) {
                continue;
            }
            for (size_t i = 0; i < 2; ++i) {
                if (!is_bound(inst.Arg(1 - i)) || inst.Arg(i).IsImmediate()) {
                    continue;
                }
                const IR::Inst* const clamp = inst.Arg(i).TryInst();
                if (clamp && (clamp->GetOpcode() == IR::Opcode::FPSaturate32 ||
                              (clamp->GetOpcode() == IR::Opcode::FPClamp32 &&
                               is_bound(clamp->Arg(1)) && is_bound(clamp->Arg(2))))) {
                    tests.push_back({&inst, i, clamp->Arg(0)});
                }
            }
        }
    }
    // 16 samples, x and y, each against 0 and 1.
    if (tests.size() != 64) {
        std::printf("Shader: DW8XL AO edge: shader not as expected (%zu tests), unchanged\n",
                    tests.size());
        return;
    }
    for (const Test& test : tests) {
        test.compare->SetArg(test.arg, test.position);
    }
    std::printf("Shader: DW8XL AO ignores samples off the screen, in %016llx\n",
                static_cast<unsigned long long>(program.info.pgm_hash));
}

// sanctuary (GitHub #46): DW8XL's shadowed point lights (fires at night) filter a wide penumbra with
// as few as 2x2 samples, moved by +/-0.25 of a sample step on alternating pixels: bright characters
// show a grid of dots and stripes. The mode (dw8xl.ini light_shadows) comes with the push constants,
// so it switches live: 0 the game's, 1 at least 4x4 samples (the game's own maximum), 2 also without
// the per-pixel offset. The sites: samples = max(2, min(limit, x)) and the two "abs(fract) - 0.25".
void Dw8LightShadowPass(IR::Program& program) {
    if (program.info.pgm_hash != Dw8LightShadowPs) {
        return;
    }
    const auto is_imm = [](const IR::Value& value, float expected) {
        return value.IsImmediate() && value.Type() == IR::Type::F32 && value.F32() == expected;
    };
    // The other operand of a commutative instruction with this constant.
    const auto other = [&](const IR::Inst& inst, float constant) -> IR::Inst* {
        for (size_t i = 0; i < 2; ++i) {
            if (is_imm(inst.Arg(i), constant) && !inst.Arg(1 - i).IsImmediate()) {
                return inst.Arg(1 - i).TryInst();
            }
        }
        return nullptr;
    };
    const auto from_fract = [](IR::Inst* inst) {
        for (u32 depth = 0; inst && depth < 6; ++depth) {
            switch (inst->GetOpcode()) {
            case IR::Opcode::FPFract32:
                return true;
            case IR::Opcode::FPAbs32:
            case IR::Opcode::BitCastF32U32:
            case IR::Opcode::BitCastU32F32:
                inst = inst->Arg(0).TryInst();
                break;
            case IR::Opcode::BitwiseAnd32:
                inst = inst->Arg(inst->Arg(0).IsImmediate() ? 1 : 0).TryInst();
                break;
            default:
                return false;
            }
        }
        return false;
    };
    std::vector<IR::Inst*> counts, dithers;
    for (IR::Block* const block : program.blocks) {
        for (IR::Inst& inst : block->Instructions()) {
            if (inst.GetOpcode() == IR::Opcode::FPMax32) {
                const IR::Inst* const source = other(inst, 2.0f);
                if (source && source->GetOpcode() == IR::Opcode::FPMin32) {
                    counts.push_back(&inst);
                }
            } else if (inst.GetOpcode() == IR::Opcode::FPAdd32) {
                if (from_fract(other(inst, -0.25f))) {
                    dithers.push_back(&inst);
                }
            }
        }
    }
    if (counts.size() != 1 || dithers.size() != 2) {
        std::printf("Shader: DW8XL light shadows: shader not as expected (%zu counts, %zu dithers), "
                    "unchanged\n",
                    counts.size(), dithers.size());
        return;
    }
    {
        IR::Inst* const count = counts[0];
        IR::IREmitter ir{*count->GetParent(), IR::Block::InstructionList::s_iterator_to(*count)};
        const IR::F32 mode{ir.GetAttribute(IR::Attribute::Dw8LightShadowMode)};
        const IR::F32 on{ir.FPMin(mode, ir.Imm32(1.0f))};
        const IR::F32 least{ir.FPAdd(ir.Imm32(2.0f), ir.FPMul(ir.Imm32(2.0f), on))};
        count->SetArg(is_imm(count->Arg(0), 2.0f) ? 0 : 1, least);
    }
    for (IR::Inst* const dither : dithers) {
        // (abs(fract) - 0.25) * scale: both operands are scaled, so the users stay as they are.
        IR::IREmitter ir{*dither->GetParent(), IR::Block::InstructionList::s_iterator_to(*dither)};
        const IR::F32 mode{ir.GetAttribute(IR::Attribute::Dw8LightShadowMode)};
        const IR::F32 off{ir.FPMax(ir.FPSub(mode, ir.Imm32(1.0f)), ir.Imm32(0.0f))};
        const IR::F32 scale{ir.FPSub(ir.Imm32(1.0f), off)};
        const IR::F32 a{dither->Arg(0)}, b{dither->Arg(1)};
        dither->SetArg(0, ir.FPMul(a, scale));
        dither->SetArg(1, ir.FPMul(b, scale));
    }
    std::printf("Shader: DW8XL light shadows: sample count and dither follow the setting, in %016llx\n",
                static_cast<unsigned long long>(program.info.pgm_hash));
}

} // namespace Shader::Optimization
