// SPDX-License-Identifier: GPL-2.0-or-later
#include <cassert>
#include <cstdint>
#include <string>
#include <vector>
#include "common/serdes.h"
#include "video_core/amdgpu/pixel_format.h"

static void test_serdes_valid_and_corrupt() {
    Serialization::Archive write_ar{};
    Serialization::Writer writer{write_ar};
    const u32 magic = 0x12345678u;
    const std::vector<u16> items = {10, 20, 30};
    const std::string text = "dw8xl";
    writer.Write(magic);
    writer.Write(items);
    writer.Write(text);

    auto bytes = write_ar.TakeOff();
    Serialization::Archive read_ar{std::move(bytes)};
    Serialization::Reader reader{read_ar};
    u32 out_magic = 0;
    std::vector<u16> out_items;
    std::string out_text;
    reader.Read(out_magic);
    reader.Read(out_items);
    reader.Read(out_text);
    assert(out_magic == magic);
    assert(out_items == items);
    assert(out_text == text);
    assert(read_ar.IsEoS());

    // Truncated read throws CorruptedArchive instead of asserting/aborting.
    {
        std::vector<u8> short_buf = {1, 2, 3};
        Serialization::Archive ar{std::move(short_buf)};
        Serialization::Reader r{ar};
        u32 v = 0;
        bool threw = false;
        try {
            r.Read(v);
        } catch (const Serialization::CorruptedArchive&) {
            threw = true;
        }
        assert(threw);
    }

    // Advance past end throws CorruptedArchive.
    {
        std::vector<u8> buf = {1, 2};
        Serialization::Archive ar{std::move(buf)};
        bool threw = false;
        try {
            ar.Advance(10);
        } catch (const Serialization::CorruptedArchive&) {
            threw = true;
        }
        assert(threw);
    }

    // Bogus vector element count throws without allocating.
    {
        Serialization::Archive w{};
        Serialization::Writer wr{w};
        wr.Write(size_t{0x10000000u});
        Serialization::Archive r_ar{w.TakeOff()};
        Serialization::Reader r{r_ar};
        std::vector<u32> out;
        bool threw = false;
        try {
            r.Read(out);
        } catch (const Serialization::CorruptedArchive&) {
            threw = true;
        }
        assert(threw);
        assert(out.empty());
    }

    // Bogus string length throws without allocating.
    {
        Serialization::Archive w{};
        Serialization::Writer wr{w};
        wr.Write(size_t{0x10000000u});
        Serialization::Archive r_ar{w.TakeOff()};
        Serialization::Reader r{r_ar};
        std::string out;
        bool threw = false;
        try {
            r.Read(out);
        } catch (const Serialization::CorruptedArchive&) {
            threw = true;
        }
        assert(threw);
        assert(out.empty());
    }
}

static void test_pixel_format_fallbacks() {
    using AmdGpu::DataFormat;
    using AmdGpu::NumberFormat;

    assert(AmdGpu::NameOf(DataFormat::Format8_8_8_8) == "Format8_8_8_8");
    assert(AmdGpu::NumComponents(DataFormat::Format8_8_8_8) == 4);
    assert(AmdGpu::NumBitsPerBlock(DataFormat::Format8_8_8_8) == 32);
    assert(AmdGpu::NumBitsPerElement(DataFormat::Format8_8_8_8) == 32);

    assert(AmdGpu::NameOf(DataFormat::FormatInvalid) == "FormatInvalid");
    assert(AmdGpu::NumComponents(DataFormat::FormatInvalid) == 0);
    assert(AmdGpu::NumBitsPerBlock(DataFormat::FormatInvalid) == 0);
    assert(AmdGpu::NumBitsPerElement(DataFormat::FormatInvalid) == 0);

    for (auto raw : {15u, 25u, 63u}) {
        const auto fmt = static_cast<DataFormat>(raw);
        assert(AmdGpu::NameOf(fmt) == "Unknown");
        assert(AmdGpu::NumComponents(fmt) == 4);
        assert(AmdGpu::NumBitsPerBlock(fmt) == 32);
        assert(AmdGpu::NumBitsPerElement(fmt) == 32);
    }
    assert(AmdGpu::NameOf(static_cast<NumberFormat>(15)) == "Unknown");
}

int main() {
    test_serdes_valid_and_corrupt();
    test_pixel_format_fallbacks();
    return 0;
}
