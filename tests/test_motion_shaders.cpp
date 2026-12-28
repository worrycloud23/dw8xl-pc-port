// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the actual SPIR-V backend without opening a window or loading the game.
// Output is validated by spirv-val (see docs/upscaler.md).
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <setjmp.h>
#include "shader_recompiler/backend/spirv/emit_spirv.h"
#include "shader_recompiler/ir/ir_emitter.h"
#include "shader_recompiler/motion_addresses.h"


int main(int argc, char** argv) {
    using namespace Shader;
    const std::filesystem::path dir = argc > 1 ? argv[1] : ".";
    std::filesystem::create_directories(dir);
    MotionVectors::params_address = 0x11c400000;
    MotionVectors::positions_address = 0xde8200000;
    for (bool vertex : {true, false}) {
        for (bool motion : {false, true}) {
            Info info{};
            info.hw_stage = vertex ? HwStage::Vertex : HwStage::Fragment;
            info.sw_stage = vertex ? SwStage::Vertex : SwStage::Fragment;
            RuntimeInfo runtime{};
            runtime.Initialize(info.hw_stage, info.sw_stage);
            if (vertex) {
                runtime.hw.vs.motion_vectors = motion;
            } else {
                runtime.hw.fs.motion_vectors = motion;
                runtime.hw.fs.color_buffers[0].num_format = AmdGpu::NumberFormat::Float;
            }
            Common::ObjectPool<IR::Inst> pool;
            IR::Block block(pool);
            IR::IREmitter ir(block);
            const auto output = vertex ? IR::Attribute::Position0 : IR::Attribute::RenderTarget0;
            for (u32 component = 0; component < 4; ++component) {
                info.stores.Set(output, component);
                if (!vertex && component < 2) {
                    info.loads.Set(IR::Attribute::FragCoord, component);
                    ir.SetAttribute(output, ir.GetAttribute(IR::Attribute::FragCoord, component), component);
                } else {
                    ir.SetAttribute(output, ir.Imm32(component == 3 ? 1.0f : 0.0f), component);
                }
            }
            ir.Epilogue();
            IR::Program program(info);
            program.blocks.push_back(&block);
            program.syntax_list.push_back({.data = {.block = &block},
                                           .type = IR::AbstractSyntaxNode::Type::Block});
            program.syntax_list.push_back({.type = IR::AbstractSyntaxNode::Type::Return});
            Profile profile{};
            profile.supported_spirv = 0x00010600;
            profile.support_int64 = true;
            Backend::Bindings bindings{};
            auto code = Backend::SPIRV::EmitSPIRV(profile, runtime, program, bindings);
            // The cached code must not depend on the session; only the resolved one holds addresses.
            const auto count = [](const std::vector<u32>& words, u64 value) {
                size_t found = 0;
                for (size_t i = 0; i + 1 < words.size(); ++i) {
                    found += words[i] == u32(value) && words[i + 1] == u32(value >> 32);
                }
                return found;
            };
            const auto holds = [&](const std::vector<u32>& words, u64 params, u64 positions) {
                return count(words, params) == 1 && count(words, params + 16) == 1 &&
                       count(words, positions) == 1;
            };
            const auto resolved = ResolveMotionAddresses(code);
            if (resolved.has_value() != (vertex && motion)) { return 2; }
            if (resolved) {
                if (!holds(code, MotionVectors::ParamsPlaceholder,
                           MotionVectors::PositionsPlaceholder) ||
                    !holds(*resolved, MotionVectors::params_address,
                           MotionVectors::positions_address) ||
                    count(*resolved, MotionVectors::ParamsPlaceholder) ||
                    count(*resolved, MotionVectors::PositionsPlaceholder) ||
                    resolved->size() != code.size() || ResolveMotionAddresses(*resolved)) {
                    return 3;
                }
                size_t changed = 0;
                for (size_t i = 0; i < code.size(); ++i) {
                    changed += code[i] != (*resolved)[i];
                }
                if (changed != 6) { return 4; } // three 64-bit constants
                code = *resolved;
            }
            const auto path = dir / (std::string(vertex ? "vertex" : "fragment") +
                                      (motion ? "-motion.spv" : "-plain.spv"));
            std::ofstream out(path, std::ios::binary);
            out.write(reinterpret_cast<const char*>(code.data()), code.size() * sizeof(u32));
            if (!out) { return 1; }
        }
    }
}
