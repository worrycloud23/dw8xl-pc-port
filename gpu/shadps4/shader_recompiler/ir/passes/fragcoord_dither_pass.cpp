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

#include <array>
#include <cstdio>
#include <unordered_map>
#include <unordered_set>
#include <utility>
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

// -1 on even, +1 on odd raster columns (comp 0) or rows (comp 1). Quads start on even pixels.
IR::F32 PixelParity(IR::IREmitter& ir, u32 comp) {
    const IR::F32 coord{ir.GetAttribute(IR::Attribute::FragCoordRaw, comp)};
    const IR::F32 half{ir.FPFract(ir.FPMul(coord, ir.Imm32(0.5f)))}; // 0.25 or 0.75
    return IR::F32{ir.FPSub(ir.FPMul(half, ir.Imm32(4.0f)), ir.Imm32(2.0f))};
}

// 1 / (depth + c), proportional to the distance: the reciprocal in the first block whose argument
// adds a texture sample to a constant.
IR::Inst* FindDistance(IR::Program& program) {
    IR::Inst* found = nullptr;
    for (IR::Inst& inst : program.blocks.front()->Instructions()) {
        if (inst.GetOpcode() != IR::Opcode::FPRecip32) {
            continue;
        }
        const IR::Inst* const sum = inst.Arg(0).TryInst();
        if (!sum || sum->GetOpcode() != IR::Opcode::FPAdd32) {
            continue;
        }
        for (size_t i = 0; i < 2; ++i) {
            const IR::Inst* const extract = sum->Arg(i).TryInst();
            if (!extract || extract->GetOpcode() != IR::Opcode::CompositeExtractF32x4) {
                continue;
            }
            const IR::Inst* const sample = extract->Arg(0).TryInst();
            if (sample && sample->GetOpcode() == IR::Opcode::ImageSampleImplicitLod) {
                if (found) {
                    return nullptr;
                }
                found = &inst;
            }
        }
    }
    return found;
}

// The mean of a value over the 2x2 pixel quad, first across, then down. Neighbours whose distance
// differs by more than 2-4 % (outlines) are left out. strength 0 keeps the pixel's own value.
IR::F32 QuadMean(IR::IREmitter& ir, IR::F32 value, const IR::F32& distance,
                 const IR::F32& strength) {
    const IR::F32 inverse{ir.FPRecip(distance)};
    for (u32 comp = 0; comp < 2; ++comp) {
        const auto deriv = [&](const IR::F32& v) {
            return comp == 0 ? ir.FPDerivXFine(v) : ir.FPDerivYFine(v);
        };
        const IR::F32 change{ir.FPAbs(ir.FPMul(deriv(distance), inverse))};
        const IR::F32 near{
            ir.FPSaturate(ir.FPSub(ir.Imm32(2.0f), ir.FPMul(change, ir.Imm32(50.0f))))};
        const IR::F32 weight{ir.FPMul(ir.FPMul(near, strength), ir.Imm32(0.5f))};
        const IR::F32 step{ir.FPMul(ir.FPMul(deriv(value), PixelParity(ir, comp)), weight)};
        value = IR::F32{ir.FPSub(value, step)};
    }
    return value;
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
    if (mode == 3) {
        // One of four fixed directions per pixel of each 2x2 quad, chosen so that the 4 x 16
        // samples lie evenly around any normal, and the quad's mean AO: no dots, no lean to a side.
        IR::Inst* scale = nullptr;
        u32 scales = 0;
        for (IR::Block* const block : program.blocks) {
            for (IR::Inst& inst : block->Instructions()) {
                if (inst.GetOpcode() == IR::Opcode::FPMul32 &&
                    (is_imm(inst.Arg(0), 0.0625f) || is_imm(inst.Arg(1), 0.0625f))) {
                    scale = &inst; // sum of the 16 samples / 16
                    ++scales;
                }
            }
        }
        IR::Inst* const distance = FindDistance(program);
        std::array<IR::Inst*, 3> axes{};
        for (IR::Inst* const decode : decodes) {
            const u32 axis = decode->Arg(1).TryInst()->Arg(1).U32();
            if (axis < 3) {
                axes[axis] = decode;
            }
        }
        if (scales != 1 || !distance || !axes[0] || !axes[1] || !axes[2]) {
            std::printf("Shader: DW8XL AO quad: shader not as expected (%u scales, distance %d), "
                        "unchanged\n",
                        scales, distance != nullptr);
            return;
        }
        static constexpr float Directions[4][3] = {{0.518f, -0.123f, 0.846f},
                                                   {0.581f, 0.444f, -0.682f},
                                                   {-0.046f, 0.771f, -0.635f},
                                                   {-0.393f, -0.809f, -0.437f}};
        {
            IR::IREmitter ir{*axes[0]->GetParent(),
                             IR::Block::InstructionList::s_iterator_to(*sample)};
            const IR::U1 odd_x{ir.FPGreaterThan(PixelParity(ir, 0), ir.Imm32(0.0f))};
            const IR::U1 odd_y{ir.FPGreaterThan(PixelParity(ir, 1), ir.Imm32(0.0f))};
            for (u32 axis = 0; axis < 3; ++axis) {
                const auto row = [&](u32 first) {
                    return ir.Select(odd_x, ir.Imm32(Directions[first + 1][axis]),
                                     ir.Imm32(Directions[first][axis]));
                };
                const IR::Value even_row{row(0)};
                const IR::Value odd_row{row(2)};
                axes[axis]->ReplaceUsesWith(ir.Select(odd_y, odd_row, even_row));
            }
        }
        auto next = IR::Block::InstructionList::s_iterator_to(*scale);
        ++next;
        std::vector<std::pair<IR::Inst*, size_t>> users;
        for (IR::Inst& inst : scale->GetParent()->Instructions()) {
            for (size_t i = 0; i < inst.NumArgs(); ++i) {
                if (inst.Arg(i).TryInst() == scale) {
                    users.emplace_back(&inst, i);
                }
            }
        }
        IR::IREmitter ir{*scale->GetParent(), next};
        const IR::F32 mean{
            QuadMean(ir, IR::F32{IR::Value{scale}}, IR::F32{IR::Value{distance}}, ir.Imm32(1.0f))};
        for (const auto& [user, arg] : users) {
            user->SetArg(arg, mean);
        }
        std::printf("Shader: DW8XL AO averaged over 2x2 pixels, in %016llx\n",
                    static_cast<unsigned long long>(program.info.pgm_hash));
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

// sanctuary (GitHub #42): DW8XL's shadowed point lights take 9 to 25 shadow samples per pixel and
// only then test whether the light reaches the pixel at all. Everything that decides it is known
// after the position: the range test and the angle to the light (a factor of every colour) move up
// there, and 2x2 quads without a single lit pixel end. They added 0, so the picture is the same;
// whole quads only, as the mean over the quad and the texture derivatives read the neighbours.
static void Dw8LightEarlyOut(IR::Program& program) {
    IR::Block* const front = program.blocks.front();
    // radius^2 > distance^2, the distance^2 also normalises the direction to the light.
    std::vector<IR::Inst*> ranges, angles;
    std::unordered_map<IR::Inst*, IR::Inst*> normalise; // distance^2 -> 1 / distance
    std::unordered_map<IR::Inst*, u32> products;        // factor of this many products
    std::unordered_map<IR::Inst*, u32> uses;
    for (IR::Block* const block : program.blocks) {
        for (IR::Inst& inst : block->Instructions()) {
            if (inst.GetOpcode() == IR::Opcode::FPRecipSqrt32) {
                normalise.emplace(inst.Arg(0).TryInst(), &inst);
            }
            for (size_t i = 0; i < inst.NumArgs(); ++i) {
                if (IR::Inst* const arg = inst.Arg(i).TryInst()) {
                    ++uses[arg];
                    products[arg] += inst.GetOpcode() == IR::Opcode::FPMul32;
                }
            }
        }
    }
    IR::Inst* inverse = nullptr;
    for (IR::Block* const block : program.blocks) {
        for (IR::Inst& inst : block->Instructions()) {
            if (inst.GetOpcode() != IR::Opcode::FPOrdGreaterThan32) {
                continue;
            }
            const auto it = normalise.find(inst.Arg(1).TryInst());
            if (it != normalise.end() && it->first) {
                ranges.push_back(&inst);
                inverse = it->second;
            }
        }
    }
    // What a value needs from outside the first block, operands first; false if it can't move.
    const auto collect = [&](IR::Inst* inst, std::vector<IR::Inst*>& order,
                             std::unordered_set<IR::Inst*>& seen, const auto& self) -> bool {
        if (!seen.insert(inst).second || inst->GetParent() == front) {
            return true;
        }
        if (inst->GetOpcode() == IR::Opcode::Phi || inst->MayHaveSideEffects()) {
            return false;
        }
        for (size_t i = 0; i < inst->NumArgs(); ++i) {
            IR::Inst* const arg = inst->Arg(i).TryInst();
            if (arg && !self(arg, order, seen, self)) {
                return false;
            }
        }
        order.push_back(inst);
        return true;
    };
    // Limited to [0, 1]: which instruction depends on the shader's dx10_clamp.
    const auto is_saturate = [](const IR::Inst& inst) {
        const auto is = [&](size_t arg, float expected) {
            const IR::Value value{inst.Arg(arg)};
            return value.IsImmediate() && value.Type() == IR::Type::F32 && value.F32() == expected;
        };
        return inst.GetOpcode() == IR::Opcode::FPSaturate32 ||
               (inst.GetOpcode() == IR::Opcode::FPClamp32 && is(1, 0.0f) && is(2, 1.0f));
    };
    for (IR::Block* const block : program.blocks) {
        for (IR::Inst& inst : block->Instructions()) {
            // N.L: a factor of the three colours and nothing else.
            if (!inverse || !is_saturate(inst) || uses[&inst] != 3 || products[&inst] != 3) {
                continue;
            }
            std::vector<IR::Inst*> order;
            std::unordered_set<IR::Inst*> seen;
            if (collect(&inst, order, seen, collect) && seen.contains(inverse)) {
                angles.push_back(&inst);
            }
        }
    }
    std::vector<IR::Inst*> order;
    std::unordered_set<IR::Inst*> seen;
    if (ranges.size() != 1 || angles.size() != 1 || ranges[0]->GetParent() == front ||
        !collect(ranges[0], order, seen, collect) || !collect(angles[0], order, seen, collect)) {
        std::printf("Shader: DW8XL light range: shader not as expected (%zu ranges, %zu angles), "
                    "unchanged\n",
                    ranges.size(), angles.size());
        return;
    }
    auto point = front->begin();
    for (auto it = front->begin(); it != front->end(); ++it) {
        if (seen.contains(&*it)) {
            point = it;
            ++point;
        }
    }
    std::unordered_map<IR::Inst*, IR::Inst*> moved;
    for (IR::Inst* const inst : order) {
        IR::Inst& copy = *front->PrependNewInst(point, *inst);
        for (size_t i = 0; i < copy.NumArgs(); ++i) {
            const auto it = moved.find(copy.Arg(i).TryInst());
            if (it != moved.end()) {
                copy.SetArg(i, IR::Value{it->second});
            }
        }
        moved.emplace(inst, &copy);
    }
    IR::IREmitter ir{*front, point};
    const IR::U1 in_range{IR::Value{moved.at(ranges[0])}};
    const IR::F32 angle{IR::Value{moved.at(angles[0])}};
    const IR::U1 lit{ir.LogicalAnd(in_range, ir.FPGreaterThan(angle, ir.Imm32(0.0f)))};
    // 1 or more if any pixel of the quad is lit: first across, then down.
    IR::F32 any{ir.Select(lit, ir.Imm32(1.0f), ir.Imm32(0.0f))};
    any = IR::F32{ir.FPAdd(any, ir.FPAbs(ir.FPDerivXFine(any)))};
    any = IR::F32{ir.FPSaturate(any)};
    any = IR::F32{ir.FPAdd(any, ir.FPAbs(ir.FPDerivYFine(any)))};
    ir.Kill(ir.FPLessThan(any, ir.Imm32(0.5f)));
    // The first block comes before all others, so the rest of the shader reads the moved values.
    for (IR::Inst* const inst : order) {
        inst->ReplaceUsesWith(IR::Value{moved.at(inst)});
    }
    std::printf("Shader: DW8XL light range tested before the shadows (%zu instructions moved), in "
                "%016llx\n",
                order.size(), static_cast<unsigned long long>(program.info.pgm_hash));
}

// sanctuary (GitHub #46): DW8XL's shadowed point lights (fires at night) filter a wide penumbra with
// as few as 2x2 samples, moved by +/-0.25 of a sample step on alternating pixels: bright characters
// show a grid of dots and stripes. The mode (dw8xl.ini light_shadows) comes with the push constants,
// so it switches live: 0 the game's, 1 at least 4x4 samples (the game's own maximum; no longer offered,
// it kept the dots), 2 also the mean
// over each 2x2 pixel quad, which holds all offsets: no dots and the brightness of the game's shadow
// (without the offsets the shadow turned into dark patches). The sites: samples = max(2, min(limit,
// x)) and the shadow term, the only float read from a phi with the integer constant 1.0f.
void Dw8LightShadowPass(IR::Program& program) {
    if (program.info.pgm_hash == Dw8LightShadowPs2) {
        Dw8LightEarlyOut(program);
        return;
    }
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
    std::vector<IR::Inst*> counts, shadows;
    for (IR::Block* const block : program.blocks) {
        for (IR::Inst& inst : block->Instructions()) {
            if (inst.GetOpcode() == IR::Opcode::FPMax32) {
                const IR::Inst* const source = other(inst, 2.0f);
                if (source && source->GetOpcode() == IR::Opcode::FPMin32) {
                    counts.push_back(&inst);
                }
            } else if (inst.GetOpcode() == IR::Opcode::BitCastF32U32) {
                IR::Inst* const phi = inst.Arg(0).TryInst();
                if (!phi || phi->GetOpcode() != IR::Opcode::Phi) {
                    continue;
                }
                for (size_t i = 0; i < phi->NumArgs(); ++i) {
                    const IR::Value value{phi->Arg(i)};
                    if (value.IsImmediate() && value.Type() == IR::Type::U32 &&
                        value.U32() == 0x3f800000u) {
                        shadows.push_back(&inst);
                        break;
                    }
                }
            }
        }
    }
    IR::Inst* const distance = FindDistance(program);
    if (counts.size() != 1 || shadows.size() != 1 || !distance) {
        std::printf("Shader: DW8XL light shadows: shader not as expected (%zu counts, %zu shadows, "
                    "distance %d), unchanged\n",
                    counts.size(), shadows.size(), distance != nullptr);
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
    {
        // Where the branches meet again, so every pixel of the quad gets here.
        IR::Inst* const phi = shadows[0]->Arg(0).TryInst();
        IR::Block* const block = phi->GetParent();
        auto first = block->begin();
        while (first != block->end() && first->GetOpcode() == IR::Opcode::Phi) {
            ++first;
        }
        IR::IREmitter ir{*block, first};
        const IR::F32 mode{ir.GetAttribute(IR::Attribute::Dw8LightShadowMode)};
        const IR::F32 on{ir.FPMax(ir.FPSub(mode, ir.Imm32(1.0f)), ir.Imm32(0.0f))};
        const IR::F32 own{ir.BitCast<IR::F32>(IR::U32{IR::Value{phi}})};
        shadows[0]->ReplaceUsesWith(QuadMean(ir, own, IR::F32{IR::Value{distance}}, on));
    }
    std::printf("Shader: DW8XL light shadows: sample count and 2x2 mean follow the setting, in %016llx\n",
                static_cast<unsigned long long>(program.info.pgm_hash));
    Dw8LightEarlyOut(program);
}

// sanctuary (GitHub #46): DW8XL's depth of field blurs a quarter-size copy of the scene with every
// pixel counted alike and blends it over the background by the mean blur amount, so sharp bright
// characters and weapons leave a glow on the blurred background around them. The blur now weights
// each colour with its own blur amount (alpha: |2a - 1|), so sharp pixels add nothing, and the
// composite adds that weighted colour: scene * (1 - amount) + blur. The passes between the two are
// plain weighted means and the exposure and bloom read the copy before the blur. Both shaders have
// to change together.
// The scene's alpha is not limited to [0, 1]: additive highlights on weapons leave 2 to 5 there, an
// "amount" of 3 to 9. As a weight that multiplied the highlight's colour (far weapons turned solid
// white), so an amount counts as 1 at most.
// The game also doubles samples brighter than 4.2 and spreads them, so a glint on a far blade became
// a solid white blob several times its size. A sample counts with at most Dw8DofHighlight (after
// the exposure), so the blur alone never turns anything white; sharp pixels keep their highlights.
constexpr float Dw8DofHighlight = 1.5f;
static void Dw8DofGather(IR::Program& program) {
    struct Sum {
        IR::Inst* phi;
        IR::Inst* add;     // the value of the next round: term + phi
        IR::Inst* term;    // the sample's share
        IR::Inst* amount;  // |2a - 1| in the alpha sum, else null
        size_t entry;      // the phi operand from before the loop
    };
    // |2a - 1| as a factor of a product.
    const auto find_abs = [](IR::Inst* inst, const auto& self, u32 depth) -> IR::Inst* {
        if (!inst || depth > 3) {
            return nullptr;
        }
        if (inst->GetOpcode() == IR::Opcode::FPAbs32) {
            return inst;
        }
        if (inst->GetOpcode() != IR::Opcode::FPMul32) {
            return nullptr;
        }
        IR::Inst* const a = self(inst->Arg(0).TryInst(), self, depth + 1);
        return a ? a : self(inst->Arg(1).TryInst(), self, depth + 1);
    };
    // Per loop, the sums over the samples: three colours and alpha.
    std::vector<std::vector<Sum>> loops;
    for (IR::Block* const block : program.blocks) {
        std::vector<Sum> sums;
        for (IR::Inst& phi : block->Instructions()) {
            if (phi.GetOpcode() != IR::Opcode::Phi) {
                break;
            }
            if (phi.Type() != IR::Type::F32 || phi.NumArgs() != 2) {
                continue;
            }
            for (size_t i = 0; i < 2; ++i) {
                IR::Inst* const add = phi.Arg(i).TryInst();
                if (!add || add->GetOpcode() != IR::Opcode::FPAdd32) {
                    continue;
                }
                for (size_t j = 0; j < 2; ++j) {
                    IR::Inst* const term = add->Arg(1 - j).TryInst();
                    if (add->Arg(j).TryInst() == &phi && term &&
                        term->GetOpcode() == IR::Opcode::FPMul32) {
                        sums.push_back({&phi, add, term, find_abs(term, find_abs, 0), 1 - i});
                    }
                }
            }
        }
        if (!sums.empty()) {
            loops.push_back(std::move(sums));
        }
    }
    bool expected = loops.size() == 2;
    u32 first_loops = 0;
    std::vector<const Sum*> alphas;
    for (const auto& sums : loops) {
        const Sum* alpha = nullptr;
        u32 count = 0;
        for (const Sum& sum : sums) {
            if (sum.amount) {
                alpha = &sum;
                ++count;
            }
        }
        expected &= sums.size() == 4 && count == 1;
        for (const Sum& sum : sums) {
            expected &= sum.add->GetParent() == sums[0].add->GetParent() &&
                        !sum.phi->Arg(sum.entry).IsImmediate();
        }
        alphas.push_back(alpha);
        if (expected) {
            const IR::Inst* const start = alpha->phi->Arg(alpha->entry).TryInst();
            first_loops += start && start->GetOpcode() != IR::Opcode::Phi;
        }
    }
    if (!expected || first_loops != 1) {
        std::printf("Shader: DW8XL depth of field blur: shader not as expected (%zu loops, %u "
                    "starts), unchanged\n",
                    loops.size(), first_loops);
        return;
    }
    for (size_t loop = 0; loop < loops.size(); ++loop) {
        const Sum& alpha = *alphas[loop];
        IR::IREmitter limit{*alpha.amount->GetParent(),
                            IR::Block::InstructionList::s_iterator_to(*alpha.amount)};
        const IR::F32 amount{limit.FPMin(limit.FPAbs(IR::F32{alpha.amount->Arg(0)}),
                                         limit.Imm32(1.0f))};
        alpha.amount->ReplaceUsesWith(amount);
        const bool first =
            alpha.phi->Arg(alpha.entry).TryInst()->GetOpcode() != IR::Opcode::Phi;
        if (first) {
            IR::IREmitter ir{*alpha.phi->PhiBlock(alpha.entry)};
            alpha.phi->SetArg(alpha.entry, ir.FPMin(IR::F32{alpha.phi->Arg(alpha.entry)},
                                                    ir.Imm32(1.0f)));
        }
        const IR::Value start{alpha.phi->Arg(alpha.entry)};
        std::vector<const Sum*> colors;
        for (const Sum& sum : loops[loop]) {
            if (!sum.amount) {
                colors.push_back(&sum);
            }
        }
        // The factor that limits a colour of this weight. The brightest channel, so the order of the
        // sums doesn't matter and the hue stays.
        const auto limit_of = [&](IR::IREmitter& ir, const std::array<IR::F32, 3>& color,
                                  const IR::F32& weight) {
            const IR::F32 brightest{
                ir.FPMax(ir.FPMax(color[0], color[1]), ir.FPMax(color[2], ir.Imm32(1e-6f)))};
            const IR::F32 most{ir.FPMul(weight, ir.Imm32(Dw8DofHighlight))};
            return IR::F32{ir.FPMin(ir.FPMul(most, ir.FPRecip(brightest)), ir.Imm32(1.0f))};
        };
        if (first) {
            // The centre pixel, before the first ring.
            IR::IREmitter ir{*alpha.phi->PhiBlock(alpha.entry)};
            std::array<IR::F32, 3> color;
            for (size_t i = 0; i < 3; ++i) {
                color[i] = IR::F32{
                    ir.FPMul(IR::F32{colors[i]->phi->Arg(colors[i]->entry)}, IR::F32{start})};
            }
            const IR::F32 factor{limit_of(ir, color, IR::F32{start})};
            for (size_t i = 0; i < 3; ++i) {
                colors[i]->phi->SetArg(colors[i]->entry, ir.FPMul(color[i], factor));
            }
        }
        // After the last of the four sums, where all terms are known.
        IR::Block* const block = alpha.add->GetParent();
        auto next = block->begin();
        for (auto it = block->begin(); it != block->end(); ++it) {
            for (const Sum& sum : loops[loop]) {
                if (&*it == sum.add) {
                    next = it;
                    ++next;
                }
            }
        }
        IR::IREmitter ir{*block, next};
        std::array<IR::F32, 3> color;
        for (size_t i = 0; i < 3; ++i) {
            color[i] = IR::F32{ir.FPMul(IR::F32{IR::Value{colors[i]->term}}, amount)};
        }
        const IR::F32 factor{limit_of(ir, color, IR::F32{IR::Value{alpha.term}})};
        for (size_t i = 0; i < 3; ++i) {
            colors[i]->add->ReplaceUsesWith(ir.FPAdd(ir.FPMul(color[i], factor),
                                                     IR::F32{IR::Value{colors[i]->phi}}));
        }
        // The game leaves out the colour of a sample that is much brighter than the centre (4.2),
        // but counted its amount: the composite then took that share of the scene away and added
        // nothing, a dark area around bright things. Without a colour there is no amount either.
        const IR::F32 most{ir.FPMax(ir.FPMax(color[0], color[1]), color[2])};
        const IR::F32 share{ir.Select(ir.FPGreaterThan(most, ir.Imm32(0.0f)),
                                      IR::F32{IR::Value{alpha.term}}, ir.Imm32(0.0f))};
        alpha.add->ReplaceUsesWith(ir.FPAdd(share, IR::F32{IR::Value{alpha.phi}}));
    }
    std::printf("Shader: DW8XL depth of field blur leaves sharp pixels out, in %016llx\n",
                static_cast<unsigned long long>(program.info.pgm_hash));
}

static void Dw8DofComposite(IR::Program& program) {
    // amount * (blur - scene), three colours, amount = saturate(blur alpha).
    struct Blend {
        IR::Inst* mul;
        size_t amount;
        IR::Value minus_scene;
        IR::Value blur;
    };
    const auto extract_of = [](const IR::Value& value, bool alpha) -> IR::Inst* {
        IR::Inst* const extract = value.TryInst();
        if (!extract || extract->GetOpcode() != IR::Opcode::CompositeExtractF32x4 ||
            (extract->Arg(1).U32() == 3) != alpha) {
            return nullptr;
        }
        IR::Inst* const sample = extract->Arg(0).TryInst();
        return sample && sample->GetOpcode() == IR::Opcode::ImageSampleImplicitLod ? sample
                                                                                  : nullptr;
    };
    const auto amount_of = [&](const IR::Value& value) -> IR::Inst* {
        IR::Inst* inst = value.TryInst();
        if (!inst || (inst->GetOpcode() != IR::Opcode::FPSaturate32 &&
                      inst->GetOpcode() != IR::Opcode::FPClamp32)) {
            return nullptr;
        }
        const IR::Value source{inst->Arg(0)};
        if (IR::Inst* const sample = extract_of(source, true)) {
            return sample;
        }
        IR::Inst* const max = source.TryInst();
        return max && max->GetOpcode() == IR::Opcode::FPMax32 ? extract_of(max->Arg(0), true)
                                                              : nullptr;
    };
    std::vector<Blend> blends;
    for (IR::Block* const block : program.blocks) {
        for (IR::Inst& inst : block->Instructions()) {
            if (inst.GetOpcode() != IR::Opcode::FPMul32) {
                continue;
            }
            for (size_t i = 0; i < 2; ++i) {
                IR::Inst* const sample = amount_of(inst.Arg(i));
                IR::Inst* const difference = inst.Arg(1 - i).TryInst();
                if (!sample || !difference || difference->GetOpcode() != IR::Opcode::FPAdd32) {
                    continue;
                }
                for (size_t j = 0; j < 2; ++j) {
                    const IR::Inst* const scene = difference->Arg(1 - j).TryInst();
                    if (extract_of(difference->Arg(j), false) == sample && scene &&
                        scene->GetOpcode() == IR::Opcode::FPMul32) {
                        blends.push_back({&inst, i, difference->Arg(1 - j), difference->Arg(j)});
                    }
                }
            }
        }
    }
    if (blends.size() != 3) {
        std::printf("Shader: DW8XL depth of field composite: shader not as expected (%zu blends), "
                    "unchanged\n",
                    blends.size());
        return;
    }
    for (const Blend& blend : blends) {
        auto next = IR::Block::InstructionList::s_iterator_to(*blend.mul);
        ++next;
        IR::IREmitter ir{*blend.mul->GetParent(), next};
        const IR::F32 amount{blend.mul->Arg(blend.amount)};
        blend.mul->ReplaceUsesWith(
            ir.FPAdd(ir.FPMul(amount, IR::F32{blend.minus_scene}), IR::F32{blend.blur}));
    }
    std::printf("Shader: DW8XL depth of field composite adds the weighted blur, in %016llx\n",
                static_cast<unsigned long long>(program.info.pgm_hash));
}

void Dw8DofHaloPass(IR::Program& program) {
    constexpr u64 Dw8DofGatherPs = 0x973e17d4605ec771ULL;
    constexpr u64 Dw8DofCompositePs = 0x479d972ec0dcacc6ULL;
    if (program.info.pgm_hash == Dw8DofGatherPs) {
        Dw8DofGather(program);
    } else if (program.info.pgm_hash == Dw8DofCompositePs) {
        Dw8DofComposite(program);
    }
}

} // namespace Shader::Optimization
