// SPDX-License-Identifier: GPL-2.0-or-later
// The frame geometry (scene_resolution.h): guest frame, raster size and the factors the
// rasterizer and the shaders use, for 16:9 and the ultrawide guests. No Vulkan.
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include "gpu/shadps4/video_core/renderer_vulkan/scene_resolution.h"

using namespace Vulkan::SceneResolution;

namespace {
// The formula before Geometry (ForPreset): 16:9 results must not change.
Size OldForPreset(int preset, Size output) {
    constexpr std::array<double, 5> scales{1.0, 1.5, 1.7, 2.0, 3.0};
    const double scale = scales[std::clamp(preset, 0, 4)];
    return {uint32_t(std::max(1l, std::lround(output.width / scale / 2)) * 2),
            uint32_t(std::max(1l, std::lround(output.height / scale / 2)) * 2)};
}

void ParseTests() {
    bool rejected = true;
    assert(ParseWide(nullptr, &rejected) == Canvas && !rejected);
    assert(ParseWide("", &rejected) == Canvas && !rejected);
    assert((ParseWide("1920:2560") == Size{2560, 1080}));
    assert((ParseWide("1920:3840") == Size{3840, 1080}));
    for (const char* bad : {"1280:2560", "1920:1920", "1920:1600", "1920:2560x", "wide", "1920:9000"}) {
        assert(ParseWide(bad, &rejected) == Canvas && rejected);
    }
}

void GranularityTests() {
    assert(Granularity(1920, 1920) == 2);
    assert(Granularity(2560, 1920) == 4);
    assert(Granularity(3840, 1920) == 2);
    assert(Granularity(1080, 1080) == 2);
    assert(Granularity(3440, 1920) == 86);
}

void SixteenByNineUnchanged() {
    for (const Size output : {Size{1280, 720}, Canvas, Size{2560, 1440}, Size{3840, 2160}}) {
        for (int preset = 0; preset <= 4; ++preset) {
            const Size raster = RasterSize(Canvas, output, preset);
            assert(raster == OldForPreset(preset, output));
            // The pushed size was the raster size itself.
            assert((Geometry{Canvas, raster}.Pushed() == raster));
        }
    }
    assert(!(Geometry{Canvas, Canvas}.Redirected()));
    assert((Geometry{Canvas, Size{3840, 2160}}.Redirected()));
    // A 16:9 guest in a 16:10 output keeps its aspect ratio (bars above and below): no
    // scaling at all.
    assert((RasterSize(Canvas, {1920, 1200}, 0) == Size{1920, 1080}));
    assert((OutputFrame(Canvas, {1920, 1200}) == Canvas));
    assert((OutputFrame(Canvas, {3840, 2160}) == Size{3840, 2160}));
}

void UltrawideSizes() {
    const Size wide{2560, 1080}, super{3840, 1080};
    // The canvas output (what the launcher stored for the ultrawide modes) is native.
    assert(RasterSize(wide, Canvas, 0) == wide);
    assert(RasterSize(wide, wide, 0) == wide);
    assert((RasterSize(wide, {3440, 1440}, 0) == Size{3412, 1440}));
    assert((RasterSize(wide, {5120, 2160}, 0) == Size{5120, 2160}));
    assert((RasterSize(super, {5120, 1440}, 0) == Size{5120, 1440}));
    // docs/RESOLUTION.md, two stages: the scene stage of a preset, the post stage's OutputFrame.
    assert((RasterSize(wide, {3440, 1440}, 1) == Size{2276, 960}));
    assert((RasterSize(Canvas, {3840, 2160}, 1) == Size{2560, 1440}));
    assert((RasterSize(super, super, 1) == Size{2560, 720}));
    assert(EffectiveOutput(wide, Canvas) == wide && EffectiveOutput(Canvas, Canvas) == Canvas);
    assert(OutputFrame(wide, {2560, 1440}) == wide); // same width: bars only

    const Geometry g{wide, {3412, 1440}};
    assert(g.Divisor(wide) == 1 && g.Divisor({1280, 540}) == 2);
    assert(g.Divisor(Canvas) == 0 && g.Divisor({960, 540}) == 0);
    assert((g.Proxy(2) == Size{1706, 720}) && (g.Proxy(1, 2) == Size{853, 360}));
    assert((g.Pushed() == Size{2559, 1440}));
    const auto scale = g.Scale();
    assert(scale[0] == 3412.0f / 2560.0f && scale[1] == 1440.0f / 1080.0f);
    // DW8XL's post chain: the 32:9 half-size targets are 1920 wide.
    const Geometry s{super, super};
    assert(s.BelowGuest({1920, 540}) && !s.BelowGuest(super) && !s.BelowGuest({1920, 1080}));
    assert((Geometry{}.BelowGuest({1440, 810}) && !Geometry{}.BelowGuest({1920, 810})));
}

// For any output and preset: the raster follows the granularity, so the shaders' factor
// canvas / pushed equals guest / raster exactly, for the half-size targets too; it keeps the
// guest's aspect ratio and fits the output.
void Invariants() {
    const Size outputs[] = {{1280, 720}, {1366, 768}, Canvas, {1920, 1200}, {2560, 1080},
                            {2560, 1440}, {3440, 1440}, {3840, 1080}, {3840, 1600},
                            {3840, 2160}, {5120, 1440}, {5120, 2160}, {7680, 2160}};
    for (const Size guest : {Canvas, Size{2560, 1080}, Size{3840, 1080}}) {
        const uint32_t gx = Granularity(guest.width, Canvas.width);
        for (const Size output : outputs) {
            for (int preset = 0; preset <= 4; ++preset) {
                const Size raster = RasterSize(guest, output, preset);
                const Geometry g{guest, raster};
                assert(raster.width % gx == 0 && raster.width % 2 == 0 && raster.height % 2 == 0);
                const Size pushed = g.Pushed();
                assert(uint64_t(pushed.width) * guest.width == uint64_t(raster.width) * Canvas.width);
                assert(uint64_t(pushed.height) * guest.height ==
                       uint64_t(raster.height) * Canvas.height);
                assert(pushed.width < 65536 && pushed.height < 65536); // Pack: 16 bits each
                const Size half = g.Proxy(g.Divisor({guest.width / 2, guest.height / 2}));
                assert(half.width * 2 == raster.width && half.height * 2 == raster.height);
                const Size shown = EffectiveOutput(guest, output);
                const double aspect = double(raster.width) / raster.height;
                assert(std::abs(aspect / (double(guest.width) / guest.height) - 1.0) < 0.01);
                if (preset == 0) {
                    assert(raster.width <= shown.width + gx / 2 && raster.height <= shown.height + 1);
                }
            }
        }
    }
}
} // namespace

int main() {
    ParseTests();
    GranularityTests();
    SixteenByNineUnchanged();
    UltrawideSizes();
    Invariants();
    std::puts("Scene geometry: PASS (wide parsing, 16:9 unchanged, ultrawide sizes, exact factors)");
}
