// SPDX-License-Identifier: GPL-2.0-or-later
// Saved FSR 4 choices must be safe before the first rendered frame on older GPUs.
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <initializer_list>
#include <string>
#include <unistd.h>
#include "sanctuary_settings.h"

int main() {
    using namespace SanctuarySettings;
    char path[] = "/tmp/sanctuary-upscaler-test-XXXXXX";
    const int fd = mkstemp(path);
    assert(fd >= 0);
    close(fd);
    setenv("SANCTUARY_CONFIG", path, 1);
    unsetenv("SANCTUARY_UPSCALER");
    unsetenv("SANCTUARY_UPSCALE_PRESET");
    unsetenv("SANCTUARY_RENDER_RES");
    auto& s = Get();
    s.upscaler = UpscalerTaa;
    s.preset = Performance;
    assert(RenderPreset() == NativeAA && s.preset == Performance);
    Save();
    s.upscaler = UpscalerOff;
    Load();
    assert(s.upscaler == UpscalerTaa && s.preset == Performance);
    assert(RenderPreset() == NativeAA && !ResolutionNeedsRestart());
    s.upscaler = UpscalerFsr3;
    assert(RenderPreset() == Performance);
    for (bool fsr4 : {false, true}) {
        for (bool fsr411 : {false, true}) {
            for (int requested = 0; requested < UpscalerCount; ++requested) {
                FILE* config = std::fopen(path, "w");
                assert(config);
                std::fprintf(config, "upscaler=%s\npreset=3\noutput_res=2560x1440\n",
                             UpscalerName(requested));
                std::fclose(config);
                s.fsr4_problem = nullptr;
                Load();
                assert(s.upscaler == requested);
                ConfigureUpscalerSupport(fsr4, fsr411);
                const bool unsupported = (requested == UpscalerFsr4 && !fsr4) ||
                    (requested == UpscalerFsr411 && !(fsr4 && fsr411));
                assert(s.upscaler == (unsupported ? UpscalerFsr3 : requested));
                assert(s.fsr4_supported == fsr4);
                assert(s.fsr411_supported == (fsr4 && fsr411));
                assert(bool(s.fsr4_problem.load()) == unsupported);
                assert(s.preset == Performance && s.output_size == PackOutput(2560, 1440));
                // Startup patch settings still describe the already applied guest patches.
                assert(s.startup_upscaler == requested);
                ConfigureUpscalerSupport(fsr4, fsr411);
                assert(s.upscaler == (unsupported ? UpscalerFsr3 : requested));
            }
        }
    }
    s.startup_preset = Quality;
    s.startup_upscaler = UpscalerFsr3;
    s.upscaler = UpscalerFsr3;
    s.preset = Performance;
    assert(RenderPreset() == Performance && !ResolutionNeedsRestart());
    setenv("SANCTUARY_RENDER_RES", "1706x960", 1);
    assert(RenderPreset() == Quality && ResolutionNeedsRestart());
    s.preset = Quality;
    assert(!ResolutionNeedsRestart());
    s.upscaler = UpscalerOff;
    assert(ResolutionNeedsRestart());
    s.upscaler = UpscalerFsr4;
    assert(!ResolutionNeedsRestart()); // provider change at the same patched size is live
    s.upscaler = UpscalerTaa;          // TAA needs native guest targets
    assert(ResolutionNeedsRestart());
    s.upscaler = UpscalerFsr4;
    const auto output = s.startup_output_size;
    s.output_size = output == PackOutput(3840, 2160) ? PackOutput(2560, 1440) : PackOutput(3840, 2160);
    assert(ResolutionNeedsRestart());
    s.output_size = output;
    setenv("SANCTUARY_RENDER_RES", "", 1);
    assert(!FixedRenderSession() && !ResolutionNeedsRestart());
    unsetenv("SANCTUARY_RENDER_RES");
    // Ultra Quality: an appended stored value; FSR 4's model is Quality's.
    s.upscaler = UpscalerFsr3;
    s.preset = UltraQuality;
    Save();
    s.preset = NativeAA;
    Load();
    assert(s.preset == UltraQuality && RenderPreset() == UltraQuality);
    assert(StandardMode(UltraQuality) == Quality && StandardMode(Performance) == Performance);
    // DLSS model: stored by letter, unknown or retired presets read as the default.
    assert(DlssPresetFromName("K") == 11 && DlssPresetFromName("k") == 11 &&
           DlssPresetFromName("13") == 13 && DlssPresetFromName("default") == 0 &&
           DlssPresetFromName("F") == 0 && DlssPresetFromName("") == 0);
    assert(std::string(DlssPresetName(11)) == "K" && std::string(DlssPresetName(0)) == "default");
    s.dlss_preset = 12;
    s.jitter_amount = 75;
    Save();
    s.dlss_preset = 0;
    s.jitter_amount = 50;
    Load();
    assert(s.dlss_preset == 12 && s.jitter_amount == 75);
    std::remove(path);
    std::puts("Upscaler support: saved choices and FSR 3.1 fallback PASS");
}
