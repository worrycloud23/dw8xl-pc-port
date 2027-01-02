// SPDX-License-Identifier: GPL-2.0-or-later
#include "sanctuary_settings.h"
#include "sanctuary_graphics.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cctype>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <string_view>
#include <vector>

namespace SanctuarySettings {

namespace {

const char* Path() {
    const char* env = std::getenv("SANCTUARY_CONFIG");
    return env && env[0] ? env : "dw8xl.ini";
}

float Clamp(float v, float lo, float hi) {
    return std::clamp(v, lo, hi);
}

void Set(Values& v, const std::string& key, const std::string& value) {
    const float f = float(std::atof(value.c_str()));
    const int i = std::atoi(value.c_str());
    static const char* const overlay_keys[] = {"overlay_fps", "overlay_frametime", "overlay_upscaler",
                                               "overlay_gpu", "overlay_cpu", "overlay_ram", "overlay_vram"};
    for (unsigned item = 0; item < 7; ++item) {
        if (key == overlay_keys[item]) {
            const unsigned bit = 1u << item;
            v.overlay_items = i ? (v.overlay_items | bit) : (v.overlay_items & ~bit);
            return;
        }
    }
    if (key == "overlay_scale") {
        v.overlay_scale = std::clamp(i, 50, 300);
        return;
    }
    if (key == "overlay_corner") {
        v.overlay_corner = i >= 0 && i <= 3 ? i : 1;
        return;
    }
    if (key == "overlay_opacity") {
        v.overlay_opacity = std::clamp(i, 0, 100);
        return;
    }
    if (key == "overlay_layout") {
        v.overlay_layout = i == 1 ? 1 : 0;
        return;
    }
    if (key == "menu_tab") {
        v.menu_tab = i >= 0 && i <= 3 ? i : 0;
        return;
    }
    // SanctuaryPort: Diablo III's temporal anti-aliasing (off / fsr3). The older `upscaler` key
    // was saved by every build with FSR 3 as the default while run.py kept it off, so it is not
    // read: only a choice made with this key turns FSR 3 on.
    if (key == "temporal_aa") {
        v.upscaler = value == "fsr3" ? UpscalerFsr3 : value == "dlss" ? UpscalerDlss : UpscalerOff;
        v.requested_upscaler = v.upscaler.load();
    } else if (key == "upscaler") {
        // ignored (see temporal_aa)
    } else if (key == "preset") {
        v.preset = std::clamp(i, 0, PresetCount - 1);
    } else if (key == "dlss_preset") {
        v.dlss_preset = DlssPresetFromName(value);
    } else if (key == "sharpen") {
        v.sharpen = i != 0;
    } else if (key == "sharpness") {
        v.sharpness = Clamp(f, 0.0f, 2.0f);
    } else if (key == "jitter") {
        v.jitter = i != 0;
    } else if (key == "jitter_amount") {
        v.jitter_amount = std::clamp(i, 25, 100);
    } else if (key == "reactive") {
        v.reactive = i != 0;
    } else if (key == "jitter_effects") {
        v.jitter_effects = i != 0;
    } else if (key == "jitter_lights") {
        v.jitter_lights = i != 0;
    } else if (key == "object_motion") {
        v.object_motion = i != 0;
    } else if (key == "frame_generation") {
        v.frame_generation = i != 0;
    } else if (key == "reactive_scale") {
        v.reactive_scale = Clamp(f, 0.0f, 16.0f);
    } else if (key == "reactive_threshold") {
        v.reactive_threshold = Clamp(f, 0.0f, 1.0f);
    } else if (key == "reactive_max") {
        v.reactive_max = Clamp(f, 0.0f, 1.0f);
    } else if (key == "debug_view") {
        v.debug_view = std::clamp(i, 0, DebugViewCount - 1);
    } else if (key == "show_fps") {
        v.show_fps = i != 0;
    } else if (key == "display_mode") {
        v.display_mode = SanctuaryGraphics::ParseDisplayMode(value);
    } else if (key == "vsync") {
        v.vsync = i != 0;
    } else if (key == "fps_limit") {
        v.fps_limit = SanctuaryGraphics::ParseFpsLimit(i);
    } else if (key == "async_shaders") {
        v.async_shaders = i != 0;
    } else if (key == "split_submit") {
        v.split_submit = i != 0;
    } else if (key == "fsr1") {
        // SanctuaryPort: FSR 1 is back (launcher Graphics, in-game Image): Diablo III renders
        // below the window with its resolution patches and FSR 1 upscales the picture.
        v.fsr1 = i != 0;
    } else if (key == "rcas") {
        v.rcas = i != 0;
    } else if (key == "fxaa") {
        v.fxaa = i != 0;

    } else if (key == "gtao") {
        if (value == "high" || value == "2") {
            v.gtao = GtaoHigh;
        } else if (value == "low" || value == "1") {
            v.gtao = GtaoLow;
        } else {
            v.gtao = GtaoOff;
        }
    } else if (key == "shadow_detail") {
        v.shadow_detail = std::clamp(i, 0, 2);
    } else if (key == "light_shadows") {
        v.light_shadows = value.empty() ? 1 : std::clamp(i, 0, 3);
    } else if (key == "game_ao") {
        v.game_ao = value.empty() || i != 0;
    } else if (key == "depth_of_field") {
        v.depth_of_field = value.empty() || i != 0;
    } else if (key == "dof_strength") {
        v.dof_strength = value.empty() ? 100 : std::clamp(i, 0, 100);
    } else if (key == "low_vram") {
        if (value == "auto" || value == "0" || value.empty()) {
            v.low_vram = 0;
        } else if (value == "off" || value == "1") {
            v.low_vram = 1;
        } else if (value == "on" || value == "2") {
            v.low_vram = 2;
        } else {
            v.low_vram = std::clamp(i, 0, 2);
        }
    } else if (key == "texture_lod_bias") {
        if (value.empty()) {
            v.texture_lod_bias = 0;
        } else if (f > 0.0f && f <= 2.0f && (value.find('.') != std::string::npos || i <= 2)) {
            v.texture_lod_bias = std::clamp(int(f * 100.0f + 0.5f), 0, 150);
        } else {
            v.texture_lod_bias = std::clamp(i, 0, 150);
        }
    } else if (key == "rcas_strength") {
        v.rcas_strength = SanctuaryGraphics::ParseRcasStrength(value.empty() ? -1 : i);
    } else if (key == "frames_queued") {
        v.frames_queued = SanctuaryGraphics::ParseFramesQueued(value.empty() ? -1 : i);
    } else if (key == "render_resolution") {
        v.render_resolution = SanctuaryGraphics::ParseResolution(value);
    } else if (key == "engine_fps") {
        v.engine_fps = SanctuaryGraphics::ParseEngineFps(i);
    } else if (key == "deferred_readback") {
        v.deferred_readback = i != 0;
    } else if (key == "stale_readback") {
        v.stale_readback = i != 0;
    } else if (key == "anisotropy") {
        v.anisotropy = SanctuaryGraphics::ParseAnisotropy(i);
    } else if (key == "vibration") {
        v.vibration = value.empty() ? 100 : std::clamp(i, 0, 100);
    } else if (key == "pad_speaker") {
        v.pad_speaker = std::clamp(i, 0, 100);
    } else if (key == "block_title_combo") {
        v.block_title_combo = i != 0;
    } else if (key == "mouse_prompt_distance") {
        v.mouse_prompt_distance = value.empty() ? 48 : std::clamp(i, 16, 200);
    } else if (key == "mouse_lock") {
        v.mouse_lock = value.empty() || i != 0;
    } else if (key == "mouse_camera") {
        v.mouse_camera = i != 0;
    } else if (key == "mouse_aim_style") {
        v.mouse_aim_style = std::clamp(i, 0, 1);
    } else if (key == "mouse_aim_sensitivity") {
        v.mouse_aim_sensitivity = value.empty() ? 100 : std::clamp(i, 10, 200);
    } else if (key == "restart_unconfirmed") {
        v.restart_unconfirmed = i != 0;
    } else if (key == "fsr4_auto_exposure") {
        v.fsr4_auto_exposure = i != 0;
    } else if (key == "fsr4_invert_jitter") {
        v.fsr4_invert_jitter = i != 0;
    } else if (key == "live_resolution") {
        v.live_resolution = value == "auto" ? -1 : std::clamp(i, 0, 1);
    } else if (key == "output_res") {
        if (const std::uint32_t size = ParseOutput(value.c_str())) {
            v.output_size = size;
        }
    }
}

} // namespace

std::uint32_t ParseOutput(const char* value) {
    unsigned width = 0, height = 0;
    char extra = 0;
    if (!value || std::sscanf(value, "%ux%u%c", &width, &height, &extra) != 2 ||
        width < 320 || height < 320 || width > 16384 || height > 16384) {
        return 0;
    }
    return PackOutput(width, height);
}

Values& Get() {
    static Values values;
    return values;
}

void Load() {
    auto& v = Get();
    if (FILE* file = std::fopen(Path(), "r")) {
        char line[256];
        while (std::fgets(line, sizeof(line), file)) {
            std::string text{line};
            text.erase(text.find_last_not_of(" \t\r\n") + 1);
            const auto eq = text.find('=');
            if (text.empty() || text[0] == '#' || eq == std::string::npos) {
                continue;
            }
            Set(v, text.substr(0, eq), text.substr(eq + 1));
        }
        std::fclose(file);
        std::printf("Settings: %s\n", Path());
    }
    // Environment overrides (scripts, A/B tests).
    if (const char* env = std::getenv("SANCTUARY_UPSCALER")) {
        v.upscaler = UpscalerOff;
        for (int u = 0; u < UpscalerCount; ++u) {
            if (std::strcmp(env, UpscalerName(u)) == 0) v.upscaler = u;
        }
        v.requested_upscaler = v.upscaler.load();
    }
    const std::pair<const char*, const char*> env_keys[] = {
        {"SANCTUARY_FSR_SHARPNESS", "sharpness"},        {"SANCTUARY_JITTER", "jitter"},
        {"SANCTUARY_REACTIVE", "reactive"},              {"SANCTUARY_REACTIVE_SCALE", "reactive_scale"},
        {"SANCTUARY_REACTIVE_THRESHOLD", "reactive_threshold"}, {"SANCTUARY_REACTIVE_MAX", "reactive_max"},
        {"SANCTUARY_UPSCALE_PRESET", "preset"},            {"SANCTUARY_OBJECT_MOTION", "object_motion"},
        {"SANCTUARY_DLSS_PRESET", "dlss_preset"},
        {"SANCTUARY_FRAME_GENERATION", "frame_generation"},
        {"SANCTUARY_JITTER_LIGHTS", "jitter_lights"},
        {"SANCTUARY_ASYNC_SHADERS", "async_shaders"},      {"SANCTUARY_DEFERRED_READBACK", "deferred_readback"},
        {"SANCTUARY_STALE_READBACK", "stale_readback"},     {"SANCTUARY_FSR1", "fsr1"},
        {"SANCTUARY_RCAS", "rcas"},                        {"SANCTUARY_FRAMES_AHEAD", "frames_queued"},
        {"SANCTUARY_ANISOTROPY", "anisotropy"},            {"SANCTUARY_VIBRATION", "vibration"},
        {"SANCTUARY_PAD_SPEAKER", "pad_speaker"},
        {"SANCTUARY_BLOCK_TITLE_COMBO", "block_title_combo"},
        {"SANCTUARY_MOUSE_PROMPT_DISTANCE", "mouse_prompt_distance"}, {"SANCTUARY_MOUSE_LOCK", "mouse_lock"},
        {"SANCTUARY_MOUSE_CAMERA", "mouse_camera"},
        {"SANCTUARY_MOUSE_AIM_STYLE", "mouse_aim_style"}, {"SANCTUARY_VSYNC", "vsync"}, {"SANCTUARY_MOUSE_AIM_SENSITIVITY", "mouse_aim_sensitivity"},
        {"SANCTUARY_GTAO", "gtao"}, {"SANCTUARY_GAME_AO", "game_ao"}, {"SANCTUARY_SHADOW_DETAIL", "shadow_detail"}, {"SANCTUARY_LIGHT_SHADOWS", "light_shadows"},                        {"SANCTUARY_SPLIT_SUBMIT", "split_submit"},
        {"SANCTUARY_DEPTH_OF_FIELD", "depth_of_field"},    {"SANCTUARY_DOF_STRENGTH", "dof_strength"},
    };
    for (const auto& [env, key] : env_keys) {
        if (const char* value = std::getenv(env); value && value[0]) {
            Set(v, key, value);
        }
    }
    v.startup_preset = v.preset;
    v.startup_upscaler = v.upscaler;
    v.startup_object_motion = v.object_motion;
    v.startup_output_size = v.output_size;
    v.startup_live_resolution = v.live_resolution;
    v.startup_render_resolution = v.render_resolution;
    v.startup_engine_fps = v.engine_fps;
    const char* applied = std::getenv("SANCTUARY_ENGINE_FPS");
    v.applied_engine_fps = applied && applied[0] ? SanctuaryGraphics::ParseEngineFps(std::atoi(applied))
                                                 : v.engine_fps.load();
    v.startup_deferred_readback = v.deferred_readback;
    v.startup_stale_readback = v.stale_readback;
    v.startup_anisotropy = v.anisotropy;
}

bool GraphicsNeedRestart() {
    const auto& v = Get();
    return v.render_resolution != v.startup_render_resolution ||
           v.engine_fps != v.startup_engine_fps ||
           v.deferred_readback != v.startup_deferred_readback ||
           v.stale_readback != v.startup_stale_readback ||
           v.anisotropy != v.startup_anisotropy;
}

void ConfigureUpscalerSupport(bool fsr4, bool fsr411) {
    auto& v = Get();
    v.fsr4_supported = fsr4;
    v.fsr411_supported = fsr4 && fsr411;
    const int requested = v.upscaler;
    if ((requested == UpscalerFsr4 && !v.fsr4_supported) ||
        (requested == UpscalerFsr411 && !v.fsr411_supported)) {
        v.fsr4_problem = "GPU does not support the selected FSR 4 shaders; using FSR 3.1";
        std::printf("Upscaler: %s unsupported on this GPU; falling back to FSR 3.1 before the first frame\n",
                    UpscalerName(requested));
        v.upscaler = UpscalerFsr3;
    }
}

void ConfigureDlssSupport(bool available, const char* problem) {
    auto& v = Get();
    v.dlss_supported = available;
    static std::string kept;
    kept = problem ? problem : "";
    v.dlss_problem = available || kept.empty() ? nullptr : kept.c_str();
    if (v.upscaler == UpscalerDlss && !available) {
        std::printf("Upscaler: DLSS unavailable (%s); falling back to FSR 3.1\n",
                    kept.empty() ? "sanctuary_dlss.dll or nvngx_dlss.dll missing" : kept.c_str());
        v.upscaler = UpscalerFsr3;
    }
}

bool FixedRenderSession() {
    const char* size = std::getenv("SANCTUARY_RENDER_RES");
    return size && size[0];
}

int RenderPreset() {
    const auto& v = Get();
    return FixedRenderSession() ? v.startup_preset :
        v.upscaler == UpscalerTaa ? NativeAA : v.preset.load();
}

bool ResolutionNeedsRestart() {
    const auto& v = Get();
    // TAA needs the live path (native guest targets): run.sh selects it on restart.
    return FixedRenderSession() &&
        (v.preset != v.startup_preset || v.output_size != v.startup_output_size ||
         (v.upscaler == UpscalerOff) != (v.startup_upscaler == UpscalerOff) ||
         (v.upscaler == UpscalerTaa) != (v.startup_upscaler == UpscalerTaa));
}

// The lines of `path` that hold a key (`key=value`), whole whatever their length.
static std::vector<std::string> KeyLines(const std::string& path) {
    std::vector<std::string> lines;
    std::ifstream in(path);
    for (std::string line; std::getline(in, line);) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (!line.empty() && line[0] != '#' && line.find('=') != std::string::npos) lines.push_back(line);
    }
    return lines;
}

static std::string KeyOf(const std::string& line) {
    return line.substr(0, line.find('='));
}

// sanctuary: the file holds the launcher's keys too (frame_rate, vertical_sync, dynamic_resolution,
// glyph_style, frame_stats, unlock_cosmetics...), which this menu does not know. They are kept: the
// menu's keys are written to a new file, the other lines of the old one follow, and the new file
// replaces the old in one rename, so a crash midway leaves the old file whole (GitHub PR #40, by
// thanosdk28: a save from the menu dropped them, and 120 FPS or V-Sync were gone next start).
static void SaveOwnKeys(FILE* file);

void Save() {
    const std::string path = Path();
    const std::string fresh = path + ".new";
    const std::vector<std::string> previous = KeyLines(path);
    FILE* file = std::fopen(fresh.c_str(), "w");
    if (!file) {
        std::printf("Settings: cannot write %s\n", fresh.c_str());
        return;
    }
    SaveOwnKeys(file);
    std::fclose(file);
    std::vector<std::string> written;
    for (const std::string& line : KeyLines(fresh)) written.push_back(KeyOf(line));
    if (FILE* append = std::fopen(fresh.c_str(), "a")) {
        for (const std::string& line : previous) {
            if (std::find(written.begin(), written.end(), KeyOf(line)) == written.end()) {
                std::fprintf(append, "%s\n", line.c_str());
            }
        }
        std::fclose(append);
    }
    std::error_code error;
    std::filesystem::rename(fresh, path, error);
    if (error) {
        std::printf("Settings: cannot replace %s: %s\n", path.c_str(), error.message().c_str());
        std::filesystem::remove(fresh, error);
    }
}

static void SaveOwnKeys(FILE* file) {
    const auto& v = Get();
    std::fprintf(file,
                 "# DW8XL Port settings (in-game menu: Insert / R3+L2)\n"
                 "temporal_aa=%s\npreset=%d\nsharpen=%d\nsharpness=%.2f\njitter=%d\n"
                 "reactive=%d\nobject_motion=%d\nframe_generation=%d\nreactive_scale=%.2f\nreactive_threshold=%.2f\nreactive_max=%.2f\n"
                 "debug_view=%d\nshow_fps=%d\nfsr4_auto_exposure=%d\nfsr4_invert_jitter=%d\njitter_effects=%d\n",
                 v.upscaler == UpscalerFsr3 ? "fsr3" : v.upscaler == UpscalerDlss ? "dlss" : "off",
                 v.preset.load(), int(v.sharpen.load()),
                 v.sharpness.load(), int(v.jitter.load()), int(v.reactive.load()),
                 int(v.object_motion.load()), int(v.frame_generation.load()),
                 v.reactive_scale.load(), v.reactive_threshold.load(), v.reactive_max.load(),
                 v.debug_view.load(), int(v.show_fps.load()),
                 int(v.fsr4_auto_exposure.load()), int(v.fsr4_invert_jitter.load()),
                 int(v.jitter_effects.load()));
    std::fprintf(file, "dlss_preset=%s\n", DlssPresetName(v.dlss_preset));
    std::fprintf(file, "jitter_amount=%d\n", v.jitter_amount.load());
    std::fprintf(file, "output_res=%ux%u\n", unsigned(OutputWidth(v.output_size)),
                 unsigned(OutputHeight(v.output_size)));
    std::fprintf(file,
                 "overlay_fps=%d\noverlay_frametime=%d\noverlay_upscaler=%d\noverlay_gpu=%d\n"
                 "overlay_cpu=%d\noverlay_ram=%d\noverlay_vram=%d\noverlay_scale=%d\noverlay_corner=%d\n"
                 "overlay_opacity=%d\noverlay_layout=%d\nmenu_tab=%d\n",
                 int(v.overlay_items >> 0 & 1), int(v.overlay_items >> 1 & 1), int(v.overlay_items >> 2 & 1),
                 int(v.overlay_items >> 3 & 1), int(v.overlay_items >> 4 & 1), int(v.overlay_items >> 5 & 1),
                 int(v.overlay_items >> 6 & 1), v.overlay_scale.load(), v.overlay_corner.load(),
                 v.overlay_opacity.load(), v.overlay_layout.load(), v.menu_tab.load());
    const std::vector<std::string> resolution_names = SanctuaryGraphics::ResolutionNames();
    std::fprintf(file,
                 "display_mode=%s\nvsync=%d\nfps_limit=%d\nasync_shaders=%d\n"
                 "fsr1=%d\nrcas=%d\nrcas_strength=%d\nframes_queued=%d\n"
                 "render_resolution=%s\nengine_fps=%d\ndeferred_readback=%d\nstale_readback=%d\n"
                 "restart_unconfirmed=%d\n",
                 SanctuaryGraphics::DisplayModeKeys[std::clamp(v.display_mode.load(), 0, 2)].data(),
                 int(v.vsync.load()), v.fps_limit.load(), int(v.async_shaders.load()),
                 int(v.fsr1.load()), int(v.rcas.load()), v.rcas_strength.load(), v.frames_queued.load(),
                 resolution_names[std::clamp(v.render_resolution.load(), 0, int(resolution_names.size()) - 1)].c_str(),
                 v.engine_fps.load(), int(v.deferred_readback.load()), int(v.stale_readback.load()),
                 int(v.restart_unconfirmed.load()));
    std::fprintf(file, "fxaa=%d\nsplit_submit=%d\n", int(v.fxaa.load()), int(v.split_submit.load()));
    const int gtao = v.gtao.load();
    std::fprintf(file, "gtao=%s\n", gtao == GtaoHigh ? "high" : gtao == GtaoLow ? "low" : "off");
    std::fprintf(file, "game_ao=%d\n", int(v.game_ao.load()));
    std::fprintf(file, "shadow_detail=%d\n", v.shadow_detail.load());
    std::fprintf(file, "light_shadows=%d\n", v.light_shadows.load());
    std::fprintf(file, "depth_of_field=%d\ndof_strength=%d\n",
                 int(v.depth_of_field.load()), v.dof_strength.load());
    std::fprintf(file, "low_vram=%d\ntexture_lod_bias=%d\n",
                 v.low_vram.load(), v.texture_lod_bias.load());
    std::fprintf(file, "block_title_combo=%d\n", int(v.block_title_combo.load()));
    std::fprintf(file, "pad_speaker=%d\nmouse_camera=%d\n", v.pad_speaker.load(),
                 int(v.mouse_camera.load()));
    std::fprintf(file, "anisotropy=%d\nvibration=%d\nmouse_prompt_distance=%d\nmouse_lock=%d\nmouse_aim_style=%d\n"
                       "mouse_aim_sensitivity=%d\n",
                 v.anisotropy.load(), v.vibration.load(), v.mouse_prompt_distance.load(), int(v.mouse_lock.load()),
                 v.mouse_aim_style.load(), v.mouse_aim_sensitivity.load());
    // Read by run.sh at start.
    std::fprintf(file, "live_resolution=%s\n", v.live_resolution < 0 ? "auto"
                                                  : v.live_resolution ? "1" : "0");
}

const char* PresetName(int preset) {
    static constexpr const char* names[PresetCount] = {"Native AA", "Quality", "Balanced",
                                                       "Performance", "Ultra Performance",
                                                       "Ultra Quality"};
    return names[std::clamp(preset, 0, PresetCount - 1)];
}

const char* DlssPresetName(int value) {
    static constexpr const char* letters[] = {"default", "A", "B", "C", "D", "E", "F", "G", "H",
                                              "I", "J", "K", "L", "M", "N", "O"};
    return value > 0 && value < int(std::size(letters)) ? letters[value] : letters[0];
}

int DlssPresetFromName(const std::string& name) {
    int value = 0;
    if (name.size() == 1 && std::isalpha(static_cast<unsigned char>(name[0]))) {
        value = std::toupper(static_cast<unsigned char>(name[0])) - 'A' + 1;
    } else if (!name.empty() && std::isdigit(static_cast<unsigned char>(name[0]))) {
        value = std::atoi(name.c_str());
    }
    for (const int offered : DlssPresets) {
        if (value == offered) return value;
    }
    return 0;
}

int StandardMode(int preset) {
    preset = std::clamp(preset, 0, PresetCount - 1);
    return preset == UltraQuality ? Quality : preset;
}

const char* UpscalerName(int upscaler) {
    static constexpr const char* names[UpscalerCount] = {"off", "fsr3", "fsr4", "fsr411", "taa", "dlss"};
    return names[std::clamp(upscaler, 0, UpscalerCount - 1)];
}

const char* UpscalerDisplayName(int upscaler) {
    static constexpr const char* names[UpscalerCount] = {"off", "FSR 3.1", "FSR 4", "FSR 4.1.1",
                                                         "TAA", "DLSS"};
    return names[std::clamp(upscaler, 0, UpscalerCount - 1)];
}

} // namespace SanctuarySettings
