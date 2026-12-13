// SPDX-License-Identifier: GPL-2.0-or-later
// The sizes a frame is drawn at, and how they relate (docs/RESOLUTION.md). Pure arithmetic:
// tests/test_scene_geometry.cpp covers it without Vulkan.
#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <numeric>

namespace Vulkan::SceneResolution {
struct Size {
    uint32_t width = 1920, height = 1080;
    bool operator==(const Size&) const = default;
};

/// The game's 2D coordinate space: its viewports, HUD and menus are laid out in 1920x1080
/// whatever size its targets have, and the shaders' FragCoord conversion of redirected draws
/// is relative to it (emit_spirv_context_get_set.cpp, IR::Attribute::FragCoord).
inline constexpr Size Canvas{1920, 1080};

/// The DW8XL ultrawide patch (run.py: SANCTUARY_WIDE_VIEWPORT=1920:<width>): the game allocates
/// its scene targets <width> x 1080 and keeps 16:9 viewports, which the rasterizer stretches
/// or centers. Returns the guest frame size: the canvas without the patch or for a value that
/// cannot be used (`*rejected` set).
inline Size ParseWide(const char* value, bool* rejected = nullptr) {
    if (rejected) *rejected = false;
    if (!value || !*value) return Canvas;
    unsigned from = 0, to = 0;
    char extra = 0;
    if (std::sscanf(value, "%u:%u%c", &from, &to, &extra) == 2 && from == Canvas.width &&
        to > from && to <= 8192) {
        return {to, Canvas.height};
    }
    if (rejected) *rejected = true;
    return Canvas;
}

/// The DW8XL 16:10 patch (run.py: SANCTUARY_TALL_VIEWPORT=1080:<height>): scene targets
/// 1920 x <height>, the 2D kept in 1080 lines (centered by the rasterizer). The canvas without it.
inline Size ParseTall(const char* value, bool* rejected = nullptr) {
    if (rejected) *rejected = false;
    if (!value || !*value) return Canvas;
    unsigned from = 0, to = 0;
    char extra = 0;
    if (std::sscanf(value, "%u:%u%c", &from, &to, &extra) == 2 && from == Canvas.height &&
        to > from && to <= 8192) {
        return {Canvas.width, to};
    }
    if (rejected) *rejected = true;
    return Canvas;
}

/// The guest frame size of this session (SANCTUARY_WIDE_VIEWPORT or SANCTUARY_TALL_VIEWPORT,
/// read once).
inline Size GuestFromEnvironment() {
    static const Size guest = [] {
        const char* value = std::getenv("SANCTUARY_WIDE_VIEWPORT");
        bool rejected = false;
        const Size size = ParseWide(value, &rejected);
        if (rejected) {
            std::printf("Scene resolution: SANCTUARY_WIDE_VIEWPORT=%s ignored (expected "
                        "1920:<width> with a width of 1921..8192)\n", value);
        }
        if (size != Canvas) {
            return size;
        }
        const char* tall = std::getenv("SANCTUARY_TALL_VIEWPORT");
        const Size tall_size = ParseTall(tall, &rejected);
        if (rejected) {
            std::printf("Scene resolution: SANCTUARY_TALL_VIEWPORT=%s ignored (expected "
                        "1080:<height> with a height of 1081..8192)\n", tall);
        }
        return tall_size;
    }();
    return guest;
}

/// The step of a raster dimension for a guest dimension. A guest-size target is drawn at the
/// raster size (its proxy); shaders get the factor as an integer (Geometry::Pushed), exact when
/// raster * canvas / guest is whole, and half-resolution targets need an even raster.
/// 1920 -> 2, 2560 -> 4, 3840 -> 2, 1080 -> 2.
inline uint32_t Granularity(uint32_t guest, uint32_t canvas) {
    const uint32_t step = guest / std::gcd(guest, canvas);
    return step % 2 ? step * 2 : step;
}

/// The multiple of `step` nearest to `value`, at least `step`.
inline uint32_t RoundTo(double value, uint32_t step) {
    return uint32_t(std::max(1l, std::lround(value / step))) * step;
}

/// Upscaler presets (SanctuarySettings::Preset, by stored value): the output divided by 1
/// (native), 1.5 (quality), 1.7 (balanced), 2 (performance), 3 (ultra performance), 1.3 (ultra
/// quality).
inline double PresetScale(int preset) {
    constexpr std::array<double, 6> scales{1.0, 1.5, 1.7, 2.0, 3.0, 1.3};
    return scales[std::clamp(preset, 0, int(scales.size()) - 1)];
}

/// The output size the guest frame is shown at. The canvas size is the "native" choice: the
/// guest frame's own size (the ultrawide modes stored 1920x1080 for it).
inline Size EffectiveOutput(Size guest, Size output) {
    return output == Canvas ? guest : output;
}

/// The raster size for an output size and a preset: the largest size of the guest's aspect
/// ratio within the output (bars fill the rest), divided by the preset's scale, in steps of
/// Granularity. A 16:9 guest at 2560x1440 rasters at 2560x1440; a 2560x1080 guest at
/// 3440x1440 at 3412x1440.
inline Size RasterSize(Size guest, Size output, int preset) {
    output = EffectiveOutput(guest, output);
    double width = output.width, height = output.height;
    if (width * guest.height > height * guest.width) {
        width = height * guest.width / guest.height; // a wider output: bars left and right
    } else {
        height = width * guest.height / guest.width; // a taller output: bars above and below
    }
    const double scale = PresetScale(preset);
    return {RoundTo(width / scale, Granularity(guest.width, Canvas.width)),
            RoundTo(height / scale, Granularity(guest.height, Canvas.height))};
}

/// The area the guest frame fills in the output (bars excluded): the native preset's raster.
/// The display buffer and the UI are drawn at this size when it differs from the guest frame.
inline Size OutputFrame(Size guest, Size output) {
    return RasterSize(guest, output, 0);
}

/// One frame's sizes. `guest` is what the game allocates and draws its scene at; `raster` is
/// what the host draws the guest-size targets at (scene proxies, SceneTargets). They differ
/// when an upscaler preset renders less or the output is larger than the guest frame.
struct Geometry {
    Size guest = Canvas;
    Size raster = Canvas;
    /// The half-size targets' proxy size when it is not half the raster (0x0): the post chain
    /// at large outputs follows the scene's resolution instead (SceneTargets::SetSize).
    Size half{0, 0};

    /// Guest-size targets are drawn into proxies of the raster size.
    bool Redirected() const {
        return raster != guest;
    }
    /// 1 for a guest-size target, 2 for a half-size one (DW8XL's post chain), else 0 (the
    /// target keeps its size).
    uint32_t Divisor(Size target) const {
        if (target == guest) return 1;
        if (target.width * 2 == guest.width && target.height * 2 == guest.height &&
            raster.width % 2 == 0 && raster.height % 2 == 0) {
            return 2;
        }
        return 0;
    }
    /// The proxy size of a target of this divisor (at least 1) and mip level.
    Size Proxy(uint32_t divisor, uint32_t level = 0) const {
        const Size base = Base(divisor);
        return {std::max(1u, base.width >> level), std::max(1u, base.height >> level)};
    }
    /// The raster a target of this divisor stands in for, at the guest frame's size.
    Size Full(uint32_t divisor = 1) const {
        if (divisor == 2 && half.width) return {half.width * 2, half.height * 2};
        return raster;
    }
    /// Raster pixels per guest pixel: the viewports and scissors of redirected draws.
    std::array<float, 2> Scale(uint32_t divisor = 1) const {
        const Size full = Full(divisor);
        return {float(full.width) / float(guest.width), float(full.height) / float(guest.height)};
    }
    /// The size pushed to the shaders of redirected draws (PushData::scene_size): FragCoord in
    /// proxy pixels times canvas / pushed is in guest pixels. Half-size targets: the full size
    /// they stand for.
    Size Pushed(uint32_t divisor = 1) const {
        const Size full = Full(divisor);
        return {full.width * Canvas.width / guest.width,
                full.height * Canvas.height / guest.height};
    }

private:
    Size Base(uint32_t divisor) const {
        if (divisor == 2 && half.width) return half;
        divisor = std::max(1u, divisor);
        return {std::max(1u, raster.width / divisor), std::max(1u, raster.height / divisor)};
    }

public:
    /// Smaller than the guest frame on both axes: DW8XL's post chain starts with a draw into
    /// such a target (the scene, transparents included, is complete).
    bool BelowGuest(Size target) const {
        return target.width < guest.width && target.height < guest.height;
    }
};

constexpr uint32_t Pack(Size size) { return size.width | (size.height << 16); }
constexpr Size Unpack(uint32_t packed) {
    return packed ? Size{packed & 65535u, packed >> 16} : Size{};
}
// A proxy and the guest-size image hold the same logical surface. Native shader reads
// need a resolve after proxy writes; native writes invalidate the cached proxy.
struct Coherence {
    bool valid = false, dirty = false;
    void ProxyWrite() { valid = dirty = true; }
    void CopiedToProxy() { valid = true; dirty = false; }
    void Resolved() { dirty = false; }
    void NativeWrite() { valid = dirty = false; }
};
} // namespace Vulkan::SceneResolution
