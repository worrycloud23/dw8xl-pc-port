// SPDX-License-Identifier: GPL-2.0-or-later
#include "sanctuary_overlay.h"

#include <algorithm>
#include <atomic>
#include <cfloat>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <mutex>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

#include <SDL3/SDL.h>
#include "sanctuary_settings.h"
#include "sanctuary_graphics.h"
#include "sanctuary_perf_stats.h"
#include "sanctuary_overlay_zh.h"

extern "C" void runtime_restart(void); // src/probe.c: starts run.py again, ends this process
#include "common/elf_info.h"
#include "imgui.h"
#include "imgui_internal.h" // RegisterUserTexture (save pictures)
#include "imgui_impl_vulkan.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "video_core/renderer_vulkan/vk_frame_capture.h"
#include "video_core/renderdoc.h"

// DejaVu Sans (Cyrillic), embedded (third_party/fonts, Bitstream Vera license).
#ifdef _WIN32
asm(".section .rdata,\"dr\"\n"
    ".balign 16\n"
    ".global sanctuary_font_ttf\n"
    "sanctuary_font_ttf:\n"
    ".incbin \"" SANCTUARY_FONT_PATH "\"\n"
    ".global sanctuary_font_ttf_end\n"
    "sanctuary_font_ttf_end:\n"
    ".text\n");
#else
asm(".section .rodata\n"
    ".balign 16\n"
    ".hidden sanctuary_font_ttf\n"
    ".global sanctuary_font_ttf\n"
    "sanctuary_font_ttf:\n"
    ".incbin \"" SANCTUARY_FONT_PATH "\"\n"
    ".hidden sanctuary_font_ttf_end\n"
    ".global sanctuary_font_ttf_end\n"
    "sanctuary_font_ttf_end:\n"
    ".previous\n");
#endif
#ifdef _WIN32
extern "C" __declspec(dllimport) unsigned short __stdcall GetUserDefaultUILanguage(void);
#endif
extern "C" const unsigned char sanctuary_font_ttf[];
extern "C" const unsigned char sanctuary_font_ttf_end[];

namespace SanctuaryOverlay {

namespace {
bool cjk_font = false; // Init found a system font with Chinese characters

// SANCTUARY_LANG (zh or en) is the launcher's language; without it the Windows UI language decides.
bool ChineseWanted() {
    static const bool chinese = [] {
        if (const char* lang = std::getenv("SANCTUARY_LANG"); lang && lang[0]) {
            return !std::strcmp(lang, "zh");
        }
#ifdef _WIN32
        return (GetUserDefaultUILanguage() & 0x3FF) == 0x04; // LANG_CHINESE
#else
        return false;
#endif
    }();
    return chinese;
}
} // namespace

const char* Tr(const char* text) {
    if (!text || !cjk_font || !ChineseWanted()) {
        return text;
    }
    static const auto table = [] {
        std::unordered_map<std::string_view, const char*> map;
        for (const auto& [en, zh] : ChineseTexts) {
            map.emplace(en, zh);
        }
        return map;
    }();
    const auto found = table.find(text);
    return found == table.end() ? text : found->second;
}

namespace {

std::mutex imgui_mutex; // the ImGui context: window thread (input) and present thread
bool initialized = false;
std::atomic<bool> menu_open{false};
bool r3_down = false, l2_down = false;
std::atomic<bool> loading{false};
std::atomic<u32> loading_done{0}, loading_total{0};
std::atomic<u32> background_done{0}, background_total{0};
// A short message in a corner (saved screenshot), shown until notice_until.
std::mutex notice_mutex;
std::string notice_text;
std::atomic<s64> notice_until{0}; // steady_clock milliseconds
// Notices sent while one shows wait their turn (a trophy and the platinum it completes).
std::deque<std::pair<std::string, int>> notice_queue;
bool dirty = false; // settings changed while open: saved on close
int requested_tab = -1; // switch on the next frame (L1/R1, Q/E, menu opened)
// The game's text dialog (SetTextEntry), guarded by imgui_mutex.
bool text_entry_active = false;
std::string text_entry_prompt, text_entry_text;
// The game's save list (sceSaveDataDialog): a choice made with the arrows/D-pad.
std::atomic<bool> choice_active{false};
std::string choice_title;
std::vector<std::string> choice_items;
int choice_index = 0;
std::atomic<int> choice_result{-1}; // -1 open, -2 cancelled, else the chosen index
std::atomic<u32> choice_owner{0};    // a joining player's gamepad: only it answers (0: any)
// Save pictures: decoded by BeginChoice, made textures on the present thread (null = none).
// Closed lists' textures wait in choice_retired until the backend has destroyed them.
std::vector<SanctuaryPng::Image> choice_pictures;
std::vector<ImTextureData*> choice_textures, choice_retired;
std::atomic<bool> choice_retiring{false};
float base_scale = 1.0f;

// Present rate for the FPS counter.
std::chrono::steady_clock::time_point last_present{};
float frame_ms_avg = 0.0f;

void SetOpen(bool value) {
    if (menu_open.exchange(value) == value) {
        return;
    }
    // sanctuary: the system cursor shows over the menu (window.cpp); ImGui starts from where it is,
    // not from "no mouse" until the first motion event.
    if (value) {
        requested_tab = SanctuarySettings::Get().menu_tab;
        if (SDL_Window* focus = SDL_GetMouseFocus()) {
            float x = 0.0f, y = 0.0f;
            SDL_GetMouseState(&x, &y);
            const float density = SDL_GetWindowPixelDensity(focus);
            ImGui::GetIO().AddMousePosEvent(x * density, y * density);
        }
    }
    if (!value && dirty) {
        dirty = false;
        SanctuarySettings::Save();
    }
}

ImGuiKey KeyFromSdl(SDL_Keycode key) {
    switch (key) {
    case SDLK_TAB: return ImGuiKey_Tab;
    case SDLK_LEFT: return ImGuiKey_LeftArrow;
    case SDLK_RIGHT: return ImGuiKey_RightArrow;
    case SDLK_UP: return ImGuiKey_UpArrow;
    case SDLK_DOWN: return ImGuiKey_DownArrow;
    case SDLK_PAGEUP: return ImGuiKey_PageUp;
    case SDLK_PAGEDOWN: return ImGuiKey_PageDown;
    case SDLK_HOME: return ImGuiKey_Home;
    case SDLK_END: return ImGuiKey_End;
    case SDLK_DELETE: return ImGuiKey_Delete;
    case SDLK_BACKSPACE: return ImGuiKey_Backspace;
    case SDLK_SPACE: return ImGuiKey_Space;
    case SDLK_RETURN: return ImGuiKey_Enter;
    case SDLK_KP_ENTER: return ImGuiKey_KeypadEnter;
    case SDLK_ESCAPE: return ImGuiKey_Escape;
    case SDLK_Q: return ImGuiKey_Q;
    case SDLK_E: return ImGuiKey_E;
    case SDLK_LCTRL: return ImGuiKey_LeftCtrl;
    case SDLK_RCTRL: return ImGuiKey_RightCtrl;
    case SDLK_LSHIFT: return ImGuiKey_LeftShift;
    case SDLK_RSHIFT: return ImGuiKey_RightShift;
    case SDLK_LALT: return ImGuiKey_LeftAlt;
    case SDLK_RALT: return ImGuiKey_RightAlt;
    default: return ImGuiKey_None;
    }
}

ImGuiKey KeyFromGamepad(u8 button) {
    switch (button) {
    case SDL_GAMEPAD_BUTTON_SOUTH: return ImGuiKey_GamepadFaceDown;
    case SDL_GAMEPAD_BUTTON_EAST: return ImGuiKey_GamepadFaceRight;
    case SDL_GAMEPAD_BUTTON_WEST: return ImGuiKey_GamepadFaceLeft;
    case SDL_GAMEPAD_BUTTON_NORTH: return ImGuiKey_GamepadFaceUp;
    case SDL_GAMEPAD_BUTTON_DPAD_UP: return ImGuiKey_GamepadDpadUp;
    case SDL_GAMEPAD_BUTTON_DPAD_DOWN: return ImGuiKey_GamepadDpadDown;
    case SDL_GAMEPAD_BUTTON_DPAD_LEFT: return ImGuiKey_GamepadDpadLeft;
    case SDL_GAMEPAD_BUTTON_DPAD_RIGHT: return ImGuiKey_GamepadDpadRight;
    case SDL_GAMEPAD_BUTTON_LEFT_SHOULDER: return ImGuiKey_GamepadL1;
    case SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER: return ImGuiKey_GamepadR1;
    case SDL_GAMEPAD_BUTTON_START: return ImGuiKey_GamepadStart;
    case SDL_GAMEPAD_BUTTON_BACK: return ImGuiKey_GamepadBack;
    default: return ImGuiKey_None;
    }
}

float PixelDensity(SDL_WindowID id) {
    SDL_Window* window = SDL_GetWindowFromID(id);
    const float density = window ? SDL_GetWindowPixelDensity(window) : 1.0f;
    return density > 0.0f ? density : 1.0f;
}

// Marks the settings dirty when a widget changed them.
template <typename T>
void Store(std::atomic<T>& target, T value, bool changed) {
    if (changed) {
        target = value;
        dirty = true;
    }
}

void Checkbox(const char* label, std::atomic<bool>& value) {
    bool v = value;
    const bool changed = ImGui::Checkbox(label, &v);
    Store(value, v, changed);
}

// A combo over `count` labels storing an index or a value from `values`.
void Choice(const char* label, std::atomic<int>& target, const char* const* labels, const int* values,
            int count) {
    int current = 0;
    for (int i = 0; i < count; ++i) {
        if ((values ? values[i] : i) == target.load()) current = i;
    }
    std::vector<const char*> shown(labels, labels + count);
    for (const char*& text : shown) {
        text = Tr(text);
    }
    if (ImGui::Combo(label, &current, shown.data(), count)) {
        Store(target, values ? values[current] : current, true);
    }
}

// Controller button names in the help text follow SANCTUARY_GLYPHS (run.py sets xbox or nintendo when
// the glyph feature is on); unset is PlayStation. Read once: the environment is fixed for a run.
static const char* PadText(const char* playstation, const char* xbox, const char* nintendo) {
    static const char* style = std::getenv("SANCTUARY_GLYPHS");
    if (!style) return playstation;
    return !std::strcmp(style, "xbox") ? xbox : !std::strcmp(style, "nintendo") ? nintendo : playstation;
}

// The note for the item under the mouse or the gamepad/keyboard focus, shown in the footer.
const char* footer_help = nullptr;

void Help(const char* text) {
    if (text && (ImGui::IsItemHovered(ImGuiHoveredFlags_AllowWhenDisabled) || ImGui::IsItemFocused())) {
        footer_help = Tr(text);
    }
}

// Two-column rows: the name on the left, the control on the right.
bool BeginRows(const char* id) {
    if (!ImGui::BeginTable(id, 2, ImGuiTableFlags_SizingStretchProp)) {
        return false;
    }
    ImGui::TableSetupColumn("name", ImGuiTableColumnFlags_WidthStretch, 0.52f);
    ImGui::TableSetupColumn("value", ImGuiTableColumnFlags_WidthStretch, 0.48f);
    return true;
}

void Row(const char* label) {
    ImGui::TableNextRow();
    ImGui::TableNextColumn();
    ImGui::AlignTextToFramePadding();
    ImGui::TextUnformatted(Tr(label));
    ImGui::TableNextColumn();
    ImGui::SetNextItemWidth(-FLT_MIN);
    ImGui::PushID(label);
}

void CheckRow(const char* label, std::atomic<bool>& value, const char* help = nullptr) {
    Row(label);
    Checkbox("##value", value);
    Help(help);
    ImGui::PopID();
}

void ChoiceRow(const char* label, std::atomic<int>& target, const char* const* labels, const int* values,
               int count, const char* help = nullptr) {
    Row(label);
    Choice("##value", target, labels, values, count);
    Help(help);
    ImGui::PopID();
}


void InfoRow(const char* label, const char* text) {
    Row(label);
    ImGui::TextDisabled("%s", Tr(text));
    ImGui::PopID();
}

void SliderRow(const char* label, std::atomic<int>& value, int lo, int hi, const char* format, const char* help) {
    Row(label);
    int v = value;
    if (ImGui::SliderInt("##value", &v, lo, hi, format, ImGuiSliderFlags_AlwaysClamp)) {
        Store(value, std::clamp(v, lo, hi), true);
    }
    Help(help);
    ImGui::PopID();
}

void DofStrengthRow(std::atomic<int>& value) {
    Row("Depth of field strength");
    static int drag_val = -1;
    int v = (drag_val >= 0) ? drag_val : value.load();
    const bool changed = ImGui::SliderInt("##value", &v, 0, 100, "%d%%", ImGuiSliderFlags_AlwaysClamp);
    if (ImGui::IsItemActive()) {
        drag_val = v;
    } else if (drag_val >= 0) {
        const int snapped = std::clamp(((drag_val + 2) / 5) * 5, 0, 100);
        drag_val = -1;
        Store(value, snapped, true);
    } else if (changed || ImGui::IsItemDeactivatedAfterEdit()) {
        Store(value, std::clamp(v, 0, 100), true);
    }
    Help("Applied in 5% steps when released so dragging does not stutter.");
    ImGui::PopID();
}

const char* UpscalerLabel(int upscaler) {
    return upscaler == SanctuarySettings::UpscalerOff ? ""
                                                      : SanctuarySettings::UpscalerDisplayName(upscaler);
}

const Vulkan::Instance* overlay_instance = nullptr; // for the overlay's measurements

// The performance overlay's text with the current settings (also the menu's preview).
std::string OverlayText() {
    namespace P = SanctuaryPerfStats;
    const auto& s = SanctuarySettings::Get();
    const unsigned items = s.overlay_items;
    if ((items & (P::Gpu | P::Cpu | P::Ram | P::Vram)) && overlay_instance) {
        P::Start(*overlay_instance);
    }
    P::Sample sample = P::Latest();
    sample.fps = frame_ms_avg > 0.0f ? 1000.0f / frame_ms_avg : 0.0f;
    sample.frame_ms = frame_ms_avg;
    // The backend that runs, not the menu's choice: a DLSS or FSR 4 choice that cannot run (DLLs
    // in the wrong folder, no RTX) runs FSR 3.1, and the label says so.
    const int backend = s.active_upscaler;
    sample.upscaler = UpscalerLabel(backend);
    if (!sample.upscaler.empty() && s.requested_upscaler != backend) {
        sample.upscaler = std::string(sample.upscaler) + " (" +
                          SanctuarySettings::UpscalerDisplayName(s.requested_upscaler) + " unavailable)";
    }
    if (sample.upscaler.empty()) {
        // No temporal upscaler: the size the game renders at this session (the render resolution
        // applied at start), and FSR 1 when it upscales the picture. "Native" read as if a 4K
        // choice had not been applied.
        namespace G = SanctuaryGraphics;
        const std::vector<std::string> names = G::ResolutionNames();
        const std::string& name =
            names[std::clamp(s.startup_render_resolution, 0, int(names.size()) - 1)];
        const auto [width, height] = G::ResolutionSize(name);
        char label[64];
        std::snprintf(label, sizeof(label), "%d × %d%s", width, height, s.fsr1.load() ? " · FSR 1" : "");
        sample.upscaler = label;
    }
    return P::Format(sample, items, s.overlay_layout == 0);
}


// SanctuaryPort: SANCTUARY_MENU_HIDE (a game profile's) names the rows this game has no use for, e.g.
// "vsync,engine_fps,readbacks" for Diablo III (VSync and the readbacks are kept off by its profile;
// it has no frame rate patch).
bool Hidden(const char* name) {
    static const std::string hidden = [] {
        const char* value = std::getenv("SANCTUARY_MENU_HIDE");
        return "," + std::string(value ? value : "") + ",";
    }();
    return hidden.find("," + std::string(name) + ",") != std::string::npos;
}


void GameTab() {
    auto& s = SanctuarySettings::Get();
    ImGui::SeparatorText(Tr("Controller"));
    if (BeginRows("##controller")) {
        SliderRow("Vibration", s.vibration, 0, 100, "%d%%",
                  "Strength of the controller's vibration. 0% turns it off.");
        SliderRow("Controller speaker", s.pad_speaker, 0, 100, "%d%%",
                  "Plays the game's controller-speaker sounds (voices, weapon hits) on a PS4 / PS5 "
                  "controller connected by USB. 0% (or Bluetooth / no USB controller) mutes this port "
                  "so voices do not double on the PC's speakers.");
        CheckRow("Block return to title", s.block_title_combo,
                 "Start and Back pressed together return the game to its title screen. On: only the "
                 "one pressed first counts.");
        CheckRow("Keep mouse in window", s.mouse_lock,
                 "While you play, the mouse stays in the game window; this menu and other windows get it back.");
        CheckRow("Mouse turns the camera", s.mouse_camera,
                 "Moving the mouse works the right stick (the camera). It keeps the mouse in the "
                 "window; the pause key or another window lets it go.");
        SliderRow("Mouse camera speed", s.mouse_aim_sensitivity, 10, 200, "%d%%",
                  "How far the mouse moves for the same camera turn: higher turns faster.");
        ImGui::EndTable();
    }
}

void ImageTab() {
    namespace G = SanctuaryGraphics;
    auto& s = SanctuarySettings::Get();
    ImGui::SeparatorText(Tr("Display"));
    if (BeginRows("##display")) {
        ChoiceRow("Display mode", s.display_mode, G::DisplayModeNames.data(), nullptr, G::DisplayModeCount,
                  "Windowed, borderless window or exclusive fullscreen.");
        if (!Hidden("vsync")) {
            CheckRow("VSync", s.vsync, "Waits for the monitor: no tearing, a little more input delay.");
        }
        ImGui::EndTable();
    }
    // The same sections as the launcher's Graphics page: Anti-aliasing, then Upscaling.
    // sanctuary: FSR 3 or DLSS (same inputs and place in the frame).
    const bool fsr3 = s.upscaler == SanctuarySettings::UpscalerFsr3 ||
                      s.upscaler == SanctuarySettings::UpscalerDlss;
    const int iw = s.image_width, ih = s.image_height, ww = s.window_width, wh = s.window_height;
    ImGui::SeparatorText(Tr("Anti-aliasing"));
    if (BeginRows("##temporal")) {
        static const char* const aa_labels[] = {"Off", "FSR 3 (experimental)", "DLSS (NVIDIA RTX)"};
        static const int aa_values[] = {SanctuarySettings::UpscalerOff, SanctuarySettings::UpscalerFsr3,
                                        SanctuarySettings::UpscalerDlss};
        const int chosen = s.upscaler;
        ChoiceRow("Temporal anti-aliasing", s.upscaler, aa_labels, aa_values, s.dlss_supported ? 3 : 2,
                  "Smooths edges using the previous frames: the best quality. Below the window it "
                  "also enlarges the picture (HUD at full size). Tell us if something smears or flickers.");
        if (s.upscaler != chosen) {
            s.requested_upscaler = s.upscaler.load(); // the label names the fallback's reason
        }
        static const bool dw8 = [] {
            const char* layout = std::getenv("SANCTUARY_SCENE_LAYOUT");
            return layout && std::strcmp(layout, "dw8xl") == 0;
        }();
        // sanctuary: the 3D scene's size for FSR 3 / DLSS; the post chain, the display buffer and
        // the HUD stay at the output size (docs/RESOLUTION.md). Live: proxies are recreated.
        if (fsr3 && dw8) {
            using namespace SanctuarySettings;
            static const char* const preset_labels[] = {
                "Native (anti-aliasing only)", "Ultra quality (77%)", "Quality (67%)",
                "Balanced (59%)", "Performance (50%)", "Ultra performance (33%)"};
            static const int preset_values[] = {NativeAA, UltraQuality, Quality, Balanced,
                                                Performance, UltraPerformance};
            static_assert(std::size(preset_labels) == PresetCount &&
                          std::size(preset_values) == PresetCount);
            ChoiceRow("Upscaling", s.preset, preset_labels, preset_values, PresetCount,
                      "The 3D scene is drawn smaller and FSR 3 / DLSS enlarge it to the render "
                      "resolution: faster, a little softer. The HUD stays sharp. Native: anti-aliasing "
                      "only (DLAA with DLSS).");
        }
        if (s.upscaler == SanctuarySettings::UpscalerDlss) {
            using namespace SanctuarySettings;
            static const char* const model_labels[] = {
                "Default (NVIDIA's choice per mode)", "K (transformer, sharpest)",
                "J (like K, less ghosting)", "M (for Performance, heavy on the GPU)",
                "L (for Ultra performance, heavy on the GPU)"};
            static_assert(std::size(model_labels) == DlssPresetCount);
            ChoiceRow("DLSS model", s.dlss_preset, model_labels, DlssPresets, DlssPresetCount,
                      "Which DLSS model draws the picture. Default: NVIDIA picks per mode (K for "
                      "native and Quality, M for Performance, L for Ultra performance). M and L look "
                      "better but cost about 5 ms more per frame than K at 2560x1440 (RTX 3060 "
                      "Laptop): on mid-range and laptop GPUs Performance can end up slower than "
                      "Quality. Choose K there.");
        }
        ImGui::BeginDisabled(fsr3 && !dw8);
        CheckRow("FXAA", s.fxaa,
                 fsr3 && dw8 ? "Also smooths what FSR 3 / DLSS leave jagged (glow edges), a little soft."
                 : fsr3      ? "Not used while FSR 3 is on."
                             : "Cheap smoothing of the 3D picture (the HUD stays sharp), a little soft.");
        ImGui::EndDisabled();
        // sanctuary: FSR's own sharpening (RCAS inside FSR, above 100% one more pass). It
        // replaces the Sharpening (RCAS) below, so the picture is sharpened once.
        if (SanctuarySettings::UpscalerSharpens(s.upscaler)) {
            Row("FSR sharpness");
            int v = int(s.sharpness.load() * 100.0f + 0.5f);
            if (ImGui::SliderInt("##value", &v, 0, 200, "%d%%", ImGuiSliderFlags_AlwaysClamp)) {
                s.sharpness = float(std::clamp(v, 0, 200)) / 100.0f;
                s.sharpen = v > 0;
                dirty = true;
            }
            Help("Sharpens FSR's picture (it is softer than the raw image). 30% is AMD's default. "
                 "Sharpening (RCAS) below is not used then, so edges are sharpened once.");
            ImGui::PopID();
        }
        if (fsr3) {
            static const char* const jitter_labels[] = {"50% (steadier far shadows)", "75%",
                                                        "100% (smoothest edges)"};
            static const int jitter_values[] = {50, 75, 100};
            ChoiceRow("Jitter amount", s.jitter_amount, jitter_labels, jitter_values, 3,
                      "How far the picture shifts between frames for anti-aliasing. More smooths "
                      "edges a little more; less keeps far ground shadows from flickering.");
            CheckRow("FSR 3 effects mask", s.reactive,
                     "Effects and glows rely less on earlier frames (fewer trails on them). "
                     "Experimental: turn off if the picture shakes.");
            CheckRow("Anti-alias effects", s.jitter_effects,
                     "Also anti-aliases glows and effects drawn on characters and the scene. "
                     "Experimental: turn off if glow edges crawl or trail.");
        }
        // sanctuary: checking the motion vectors FSR 3 gets (grey: still; colour: moving).
        if (fsr3) {
            static const char* const debug_labels[] = {"Off", "Motion vectors"};
            static const int debug_values[] = {SanctuarySettings::DebugNone, SanctuarySettings::DebugMotion};
            ChoiceRow("FSR 3 debug view", s.debug_view, debug_labels, debug_values, 2,
                      "Shows the motion FSR 3 uses: grey where nothing moves on screen, red/green "
                      "tints with the camera or objects moving. For checking, not for playing.");
        }
        ImGui::EndTable();
    }
    ImGui::SeparatorText(Tr("Ambient occlusion"));
    if (BeginRows("##occlusion")) {
        // DW8XL: GTAO replaces Diablo III's R8 SSAO output only; this game has its own AO.
        static const bool dw8_layout = [] {
            const char* layout = std::getenv("SANCTUARY_SCENE_LAYOUT");
            return layout && std::strcmp(layout, "dw8xl") == 0;
        }();
        if (dw8_layout) {
            CheckRow("Game ambient occlusion", s.game_ao,
                     "The game's own contact shadows. Off saves a little GPU time.");
            static const char* const shadow_labels[] = {"Original", "Medium", "Low"};
            static const int shadow_values[] = {0, 1, 2};
            ChoiceRow("Shadow detail", s.shadow_detail, shadow_labels, shadow_values, 3,
                      "Medium and Low leave small objects (distant soldiers, small props) out of "
                      "both sun and fire shadows: less CPU and GPU work in big battles. Low drops more.");
            static const char* const light_labels[] = {
                "Smooth (Fast)", "Smooth (Full)", "Original", "Off (Keep fire light)"};
            static const int light_values[] = {1, 2, 0, 3};
            ChoiceRow("Fire light shadows", s.light_shadows, light_labels, light_values, 4,
                      "Shadows from braziers and lamps. Smooth (Fast) removes dots and skips small "
                      "soldier shadows in fires for much higher FPS; Off skips all fire shadow passes "
                      "while keeping fire lighting.");
            CheckRow("Depth of field", s.depth_of_field,
                     "Global blur of far/near background (0-100%). The game's own Display Settings "
                     "toggle (requires 1.04 update) turns off battle blur only while keeping cutscenes.");
            ImGui::BeginDisabled(!s.depth_of_field);
            DofStrengthRow(s.dof_strength);
            ImGui::EndDisabled();
            static const char* const vram_labels[] = {"Auto (<=4GB)", "Off", "On"};
            static const int vram_values[] = {0, 1, 2};
            ChoiceRow("Low-VRAM mode", s.low_vram, vram_labels, vram_values, 3,
                      "Protects 4GB GPUs by evicting unused textures earlier, shrinking the stream "
                      "buffer on restart, and applying a mild 3D texture LOD bias (+0.5) when LOD bias is Default.");
            static const char* const lod_labels[] = {
                "Default", "+0.5 (Light)", "+1.0 (Medium)", "+1.5 (Strong)"};
            static const int lod_values[] = {0, 50, 100, 150};
            ChoiceRow("Texture LOD bias", s.texture_lod_bias, lod_labels, lod_values, 4,
                      "Shifts 3D scene texture mip levels to reduce VRAM usage and bandwidth on "
                      "older or 4GB GPUs. UI, text, and shadows are unaffected.");
        } else {
            static const char* const gtao_labels[] = {"Off (game SSAO)", "Low", "High"};
            static const int gtao_values[] = {SanctuarySettings::GtaoOff, SanctuarySettings::GtaoLow,
                                              SanctuarySettings::GtaoHigh};
            ChoiceRow("GTAO (experimental)", s.gtao, gtao_labels, gtao_values, 3,
                      "Improves contact shadows in the 3D scene. Low is lighter for integrated GPUs; "
                      "Off restores the game's SSAO.");
        }
        ImGui::EndTable();
    }
    ImGui::SeparatorText(Tr("Upscaling"));
    if (BeginRows("##scaling")) {
        // DW8XL: FSR 3 runs at the game's size there (anti-aliasing); FSR 1 still enlarges.
        static const bool fsr3_at_window = [] {
            const char* layout = std::getenv("SANCTUARY_SCENE_LAYOUT");
            return !(layout && std::strcmp(layout, "dw8xl") == 0);
        }();
        ImGui::BeginDisabled(fsr3 && fsr3_at_window);
        CheckRow("Upscale with FSR 1", s.fsr1,
                 fsr3 ? "FSR 3 (Anti-aliasing) already enlarges the picture."
                      : "Used when the Render resolution is below the window: sharper than a plain stretch.");
        ImGui::EndDisabled();
        // One sharpening: with FSR 3 / FSR 4 the FSR sharpness above replaces RCAS.
        const bool fsr_sharpens = SanctuarySettings::UpscalerSharpens(s.upscaler);
        ImGui::BeginDisabled(fsr_sharpens);
        CheckRow("Sharpening (RCAS)", s.rcas,
                 fsr_sharpens ? "Not used with FSR: FSR sharpness (Anti-aliasing) sharpens instead."
                              : "Adds back detail after smoothing or enlarging.");
        ImGui::BeginDisabled(!s.rcas);
        SliderRow("Sharpening strength", s.rcas_strength, 0, 100, "%d%%", "How strong the sharpening is.");
        ImGui::EndDisabled();
        ImGui::EndDisabled();
        ImGui::EndTable();
    }
    ImGui::SeparatorText(Tr("Textures (applied on restart)"));
    if (BeginRows("##textures")) {
        static const char* const anisotropy_labels[] = {"Off (game default)", "2x", "4x", "8x", "16x"};
        ChoiceRow("Anisotropic filtering", s.anisotropy, anisotropy_labels, G::Anisotropies.data(),
                  int(G::Anisotropies.size()),
                  "Sharper floors and walls seen at an angle. Little cost on most GPUs.");
        ImGui::EndTable();
    }
    ImGui::TextDisabled("%s", Tr("F12 saves a screenshot to the user\\screenshots folder."));
    ImGui::SeparatorText(Tr("Information"));
    if (BeginRows("##image_info")) {
        char text[96];
        std::snprintf(text, sizeof(text), "%d x %d", iw, ih);
        InfoRow("Game image", text);
        std::snprintf(text, sizeof(text), "%d x %d", ww, wh);
        InfoRow("Window", text);
        InfoRow("Sharpening", s.rcas_applied ? "applied" : "not applied");
        ImGui::EndTable();
    }
}

void PerformanceTab() {
    namespace G = SanctuaryGraphics;
    auto& s = SanctuarySettings::Get();
    ImGui::SeparatorText(Tr("Live"));
    if (BeginRows("##live")) {
        static const char* const fps_labels[] = {"30", "60", "100", "120", "240", "Unlimited"};
        if (!Hidden("fps_limit")) {
            ChoiceRow("Frame rate limit", s.fps_limit, fps_labels, G::FpsLimits.data(), int(G::FpsLimits.size()),
                      "Caps the frame rate. The engine frame rate (below) is the highest it can go.");
        } else if (const char* rate = std::getenv("SANCTUARY_FRAME_RATE"); rate && rate[0]) {
            // Diablo III: the game's own frame limiter, chosen in the launcher (Graphics > Frame rate).
            InfoRow("Frame rate", rate);
        }
        const int effective = G::EffectiveFps(s.fps_limit, s.applied_engine_fps);
        if (!Hidden("fps_limit") && (s.fps_limit == 0 || effective < s.fps_limit)) {
            char text[48];
            std::snprintf(text, sizeof(text), Tr("%d FPS (engine frame rate)"), effective);
            InfoRow("Effective limit", text);
        }
        if (!Hidden("engine_fps") && s.applied_engine_fps < s.startup_engine_fps) {
            InfoRow("Engine frame rate", "60 FPS: the frame rate patch is not available for this game build");
        }
        static const char* const queued_labels[] = {"1 (lowest latency)", "2", "Unlimited"};
        ChoiceRow("Frames queued", s.frames_queued, queued_labels, G::FramesQueued.data(),
                  int(G::FramesQueued.size()), "More frames queued: steadier FPS, slower response to input.");
        CheckRow("Compile new shaders in the background", s.async_shaders,
                 "Fewer stutters in new areas; an object or effect may appear a moment later.");
        CheckRow("Split GPU submissions (experimental)", s.split_submit,
                 "The GPU starts on a frame while the rest is still prepared: higher FPS when the "
                 "GPU is the limit. Turn off if the picture flickers or breaks.");
        ImGui::EndTable();
    }
    ImGui::SeparatorText(Tr("Applied on restart"));
    if (BeginRows("##restart")) {
        // The built-in sizes, then those of the enabled mods' patch files (ultrawide, for one).
        // The same labels as the launcher (graphics_options.resolution_label): name, exact size, aspect ratio.
        static const char* const builtin_labels[] = {
            "Native · 1920 × 1080 · 16:9", "480p · 854 × 480 · 16:9",
            "720p · 1280 × 720 · 16:9", "900p · 1600 × 900 · 16:9",
            "1440p · 2560 × 1440 · 16:9",
            "1800p · 3200 × 1800 · 16:9", "4K · 3840 × 2160 · 16:9",
            "2560 × 1080 · 21:9 (beta)", "3440 × 1440 · 21:9 (beta)",
            "3840 × 1600 · 21:9 (beta)", "5120 × 1440 · 32:9 (beta)",
            "1920 × 1200 · 16:10 (beta)", "2560 × 1600 · 16:10 (beta)",
            "1280 × 800 · 16:10", "1440 × 900 · 16:10",
            "1360 × 768 · 16:9",
            "1280 × 960 · 4:3", "1440 × 1080 · 4:3 (beta)", "1920 × 1440 · 4:3 (beta)",
            "2048 × 1536 · 4:3 (beta)", "2560 × 1920 · 4:3 (beta)", "5120 × 2160 · 21:9 (beta)"};
        static_assert(std::size(builtin_labels) == G::Resolutions.size());
        const std::vector<std::string> resolution_names = G::ResolutionNames();
        std::vector<const char*> resolution_labels;
        // By name: SANCTUARY_ALLOWED_RESOLUTIONS leaves only some built-ins, so a position in the list
        // is not a position in builtin_labels (#17: native, 1440p and 3440x1440 read "480p", "720p").
        for (const auto& name : resolution_names) {
            const auto found = std::find(G::Resolutions.begin(), G::Resolutions.end(), name);
            resolution_labels.push_back(found != G::Resolutions.end()
                                            ? builtin_labels[found - G::Resolutions.begin()]
                                            : name.c_str());
        }
        ChoiceRow("Render resolution", s.render_resolution, resolution_labels.data(), nullptr,
                  int(resolution_labels.size()), "The resolution the game draws at. Higher is sharper and slower.");
        if (!Hidden("engine_fps")) {
            static const char* const engine_labels[] = {"60 (original)", "100", "120", "240"};
            ChoiceRow("Engine frame rate", s.engine_fps, engine_labels, G::EngineFps.data(),
                      int(G::EngineFps.size()), "The highest frame rate the game itself runs at.");
        }
        if (!Hidden("readbacks")) {
            CheckRow("Game reads GPU data without waiting", s.stale_readback,
                     "Big FPS gain. Switch it off if lighting or objects look wrong.");
            CheckRow("Deferred GPU readbacks", s.deferred_readback,
                     "Fewer waits for the GPU. Switch it off if textures or shadows look wrong.");
        }
        ImGui::EndTable();
    }
}

void OverlayTab() {
    namespace P = SanctuaryPerfStats;
    auto& s = SanctuarySettings::Get();
    if (BeginRows("##overlay_on")) {
        CheckRow("Show overlay", s.show_fps, "The performance overlay in a corner of the screen.");
        ImGui::EndTable();
    }
    ImGui::BeginDisabled(!s.show_fps);
    ImGui::SeparatorText(Tr("What to show"));
    if (ImGui::BeginTable("##overlay_items", 2, ImGuiTableFlags_SizingStretchProp)) {
        ImGui::TableNextColumn();
        static const char* const names[] = {"FPS", "Frametime", "Upscaler", "GPU (name and use)", "CPU (game)",
                                            "RAM (game / total)", "VRAM (used / available)"};
        for (unsigned item = 0; item < 7; ++item) {
            const unsigned bit = 1u << item;
            bool on = (s.overlay_items & bit) != 0;
            if (ImGui::Checkbox(Tr(names[item]), &on)) {
                s.overlay_items = on ? (s.overlay_items | bit) : (s.overlay_items & ~bit);
                dirty = true;
            }
        }
        ImGui::TableNextColumn();
        ImGui::TextDisabled("%s", Tr("Preview"));
        ImGui::BeginChild("##preview", ImVec2(0, 0), ImGuiChildFlags_Borders | ImGuiChildFlags_AutoResizeY);
        ImGui::SetWindowFontScale(s.overlay_scale / 100.0f);
        const std::string text = OverlayText();
        ImGui::TextUnformatted(text.empty() ? Tr("(nothing selected)") : text.c_str());
        ImGui::SetWindowFontScale(1.0f);
        ImGui::EndChild();
        ImGui::EndTable();
    }
    ImGui::SeparatorText(Tr("Appearance"));
    if (BeginRows("##appearance")) {
        SliderRow("Font size", s.overlay_scale, 50, 300, "%d%%", "Size of the overlay text.");
        static const char* const corners[] = {"Top left", "Top right", "Bottom left", "Bottom right"};
        ChoiceRow("Corner", s.overlay_corner, corners, nullptr, 4, "Where the overlay sits.");
        SliderRow("Background opacity", s.overlay_opacity, 0, 100, "%d%%", "0% is no background.");
        static const char* const layouts[] = {"One line", "One item per line"};
        ChoiceRow("Layout", s.overlay_layout, layouts, nullptr, 2, "Items side by side or stacked.");
        ImGui::EndTable();
    }
    ImGui::EndDisabled();
    ImGui::SeparatorText(Tr("About"));
    if (BeginRows("##about")) {
        const auto& elf = Common::ElfInfo::Instance();
        char text[160];
        std::snprintf(text, sizeof(text), "%.*s v%.*s", int(elf.GameSerial().size()), elf.GameSerial().data(),
                      int(elf.AppVer().size()), elf.AppVer().data());
        InfoRow("Game", text);
        const u32 total = background_total;
        if (total) {
            std::snprintf(text, sizeof(text), Tr("loading %u%%"), u32(u64(background_done) * 100 / total));
        } else {
            std::snprintf(text, sizeof(text), "ready");
        }
        InfoRow("Shader cache", text);
        ImGui::EndTable();
    }
}

// Startup options changed since this launch (applied by "Apply and restart").
int RestartChanges() {
    const auto& s = SanctuarySettings::Get();
    return (s.render_resolution != s.startup_render_resolution) + (s.engine_fps != s.startup_engine_fps) +
           (s.deferred_readback != s.startup_deferred_readback) + (s.stale_readback != s.startup_stale_readback) +
           (s.anisotropy != s.startup_anisotropy);
}

void Menu() {
    auto& s = SanctuarySettings::Get();
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    ImGui::SetNextWindowPos(ImVec2(viewport->WorkPos.x + viewport->WorkSize.x * 0.5f,
                                   viewport->WorkPos.y + viewport->WorkSize.y * 0.5f),
                            ImGuiCond_Appearing, ImVec2(0.5f, 0.5f));
    ImGui::SetNextWindowSize(ImVec2(std::min(760.0f * base_scale, viewport->WorkSize.x * 0.95f),
                                    std::min(680.0f * base_scale, viewport->WorkSize.y * 0.9f)),
                             ImGuiCond_Appearing);
    bool keep_open = true;
    // sanctuary: the game's own title (param.sfo), not a fixed one.
    static const std::string heading = [] {
        const std::string_view title = Common::ElfInfo::Instance().Title();
        return std::string(title.empty() ? "DW8XL Port" : title) + PadText("  (Insert / R3+L2)", "  (Insert / RS+LT)", "  (Insert / RS+ZL)");
    }();
    if (!ImGui::Begin(heading.c_str(), &keep_open, ImGuiWindowFlags_NoCollapse)) {
        ImGui::End();
        return;
    }
    footer_help = nullptr;
    constexpr int TabCount = 4;
    const ImGuiIO& io = ImGui::GetIO();
    if (!io.WantTextInput) {
        const int step = ImGui::IsKeyPressed(ImGuiKey_GamepadR1, false) || ImGui::IsKeyPressed(ImGuiKey_E, false) ? 1
                         : ImGui::IsKeyPressed(ImGuiKey_GamepadL1, false) || ImGui::IsKeyPressed(ImGuiKey_Q, false)
                             ? -1
                             : 0;
        if (step) {
            requested_tab = (s.menu_tab + step + TabCount) % TabCount;
        }
    }
    const float footer = ImGui::GetFrameHeightWithSpacing() * 2.0f + ImGui::GetTextLineHeightWithSpacing() * 2.0f;
    if (ImGui::BeginTabBar("##tabs")) {
        static const char* const tabs[TabCount] = {"Game", "Image", "Performance", "Overlay"};
        for (int tab = 0; tab < TabCount; ++tab) {
            const ImGuiTabItemFlags flags = requested_tab == tab ? ImGuiTabItemFlags_SetSelected : 0;
            if (!ImGui::BeginTabItem(Tr(tabs[tab]), nullptr, flags)) {
                continue;
            }
            if (s.menu_tab != tab && requested_tab < 0) {
                s.menu_tab = tab;
                dirty = true;
            }
            // Flattened: a controller or the arrow keys walk from the buttons below straight into the rows.
            // Otherwise the page is one focus stop to be opened with A first; with the overlay off, only
            // "Quit game" and "Close" seemed selectable (GitHub #43).
            if (ImGui::BeginChild("##body", ImVec2(0, -footer), ImGuiChildFlags_NavFlattened)) {
                switch (tab) {
                case 0: GameTab(); break;
                case 1: ImageTab(); break;
                case 2: PerformanceTab(); break;
                default: OverlayTab(); break;
                }
            }
            ImGui::EndChild();
            ImGui::EndTabItem();
        }
        if (requested_tab >= 0) {
            s.menu_tab = requested_tab;
            dirty = true;
            requested_tab = -1;
        }
        ImGui::EndTabBar();
    }

    ImGui::Separator();
    ImGui::PushTextWrapPos(0.0f);
    ImGui::TextDisabled("%s", footer_help ? footer_help : Tr(PadText("L1 / R1 or Q / E: switch tabs. Changes are saved.", "LB / RB or Q / E: switch tabs. Changes are saved.", "L / R or Q / E: switch tabs. Changes are saved.")));
    ImGui::PopTextWrapPos();
    if (const int changes = RestartChanges()) {
        ImGui::TextColored(ImVec4(0.85f, 0.72f, 0.45f, 1.0f), Tr("%d change(s) need a restart (unsaved progress is lost)."),
                           changes);
        ImGui::SameLine();
        ImGui::BeginDisabled(!std::getenv("SANCTUARY_RESTART_COMMAND"));
        if (ImGui::Button(Tr("Apply and restart"))) {
            // The new launch confirms the options once the game shows; run.py restores the
            // previous ones if it never does (restart_unconfirmed).
            s.restart_unconfirmed = true;
            SanctuarySettings::Save();
            runtime_restart();
        }
        ImGui::EndDisabled();
    } else {
        ImGui::NewLine();
    }
    const float close_width = ImGui::CalcTextSize(Tr("Close")).x + ImGui::GetStyle().FramePadding.x * 2;
    // A "Quit game" button, the same as closing the window (no need to go back to the
    // game's main menu first).
    const float quit_width = ImGui::CalcTextSize(Tr("Quit game")).x + ImGui::GetStyle().FramePadding.x * 2;
    ImGui::SetCursorPosX(ImGui::GetCursorPosX() + ImGui::GetContentRegionAvail().x - close_width -
                         quit_width - ImGui::GetStyle().ItemSpacing.x);
    if (ImGui::Button(Tr("Quit game"))) {
        SDL_Event quit{};
        quit.type = SDL_EVENT_QUIT;
        SDL_PushEvent(&quit);
        keep_open = false;
    }
    ImGui::SameLine();
    if (ImGui::Button(Tr("Close"))) {
        keep_open = false;
    }
    ImGui::End();
    if (!keep_open) {
        SetOpen(false);
    }
}


// The game's text dialog: what is typed, and how to finish (keyboard or controller).
void TextEntryBox() {
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    ImGui::SetNextWindowPos(ImVec2(viewport->WorkPos.x + viewport->WorkSize.x * 0.5f,
                                   viewport->WorkPos.y + viewport->WorkSize.y * 0.42f),
                            ImGuiCond_Always, ImVec2(0.5f, 0.5f));
    ImGui::SetNextWindowSizeConstraints(ImVec2(viewport->WorkSize.x * 0.32f, 0.0f),
                                        ImVec2(viewport->WorkSize.x * 0.8f, FLT_MAX));
    ImGui::SetNextWindowBgAlpha(0.92f);
    ImGui::Begin("##text_entry", nullptr,
                 ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_AlwaysAutoResize |
                     ImGuiWindowFlags_NoInputs | ImGuiWindowFlags_NoNav |
                     ImGuiWindowFlags_NoFocusOnAppearing);
    ImGui::TextColored(ImVec4(0.85f, 0.72f, 0.45f, 1.0f), "%s", text_entry_prompt.c_str());
    ImGui::Separator();
    ImGui::SetWindowFontScale(1.4f);
    ImGui::Text("%s_", text_entry_text.c_str());
    ImGui::SetWindowFontScale(1.0f);
    ImGui::Separator();
    ImGui::TextDisabled("%s", Tr("Keyboard: type, Backspace to erase, Enter = OK, Esc = cancel"));
    ImGui::TextDisabled("%s", Tr(PadText("Controller: Cross (A) = OK, Circle (B) = cancel", "Controller: A = OK, B = cancel", "Controller: B = OK, A = cancel")));
    ImGui::End();
}

void ChoiceBox() {
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    ImGui::SetNextWindowPos(ImVec2(viewport->WorkPos.x + viewport->WorkSize.x * 0.5f,
                                   viewport->WorkPos.y + viewport->WorkSize.y * 0.5f),
                            ImGuiCond_Always, ImVec2(0.5f, 0.5f));
    ImGui::SetNextWindowSizeConstraints(ImVec2(viewport->WorkSize.x * 0.36f, 0.0f),
                                        ImVec2(viewport->WorkSize.x * 0.8f, viewport->WorkSize.y * 0.8f));
    ImGui::SetNextWindowBgAlpha(0.94f);
    ImGui::Begin("##choice", nullptr,
                 ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_AlwaysAutoResize |
                     ImGuiWindowFlags_NoInputs | ImGuiWindowFlags_NoNav |
                     ImGuiWindowFlags_NoFocusOnAppearing);
    ImGui::TextColored(ImVec4(0.85f, 0.72f, 0.45f, 1.0f), "%s", choice_title.c_str());
    ImGui::Separator();
    // Save pictures are 228x128; rows without one keep the text aligned when others have one.
    const bool pictures = std::any_of(choice_textures.begin(), choice_textures.end(),
                                      [](ImTextureData* tex) { return tex != nullptr; });
    const ImVec2 picture_size(228.0f * base_scale, 128.0f * base_scale);
    for (int i = 0; i < int(choice_items.size()); ++i) {
        const bool selected = i == choice_index;
        ImGui::BeginGroup();
        ImTextureData* tex = i < int(choice_textures.size()) ? choice_textures[i] : nullptr;
        if (tex) {
            ImGui::Image(tex->GetTexRef(), picture_size);
        } else if (pictures) {
            ImGui::Dummy(picture_size);
        }
        if (pictures) {
            ImGui::SameLine();
        }
        if (selected) {
            ImGui::TextColored(ImVec4(1.0f, 0.9f, 0.55f, 1.0f), "> %s", choice_items[i].c_str());
        } else {
            ImGui::Text("  %s", choice_items[i].c_str());
        }
        ImGui::EndGroup();
        if (selected) {
            if (pictures) {
                const ImVec2 min = ImGui::GetItemRectMin(), max = ImGui::GetItemRectMax();
                const float pad = 3.0f * base_scale;
                ImGui::GetWindowDrawList()->AddRect(ImVec2(min.x - pad, min.y - pad),
                                                    ImVec2(max.x + pad, max.y + pad),
                                                    IM_COL32(255, 230, 140, 255), 0.0f, 0,
                                                    2.0f * base_scale);
            }
            ImGui::SetScrollHereY();
        }
    }
    ImGui::Separator();
    ImGui::TextDisabled("%s", Tr(PadText("Up/Down or D-pad: choose   Enter or Cross (A): OK   Esc or Circle (B): cancel", "Up/Down or D-pad: choose   Enter or A: OK   Esc or B: cancel", "Up/Down or D-pad: choose   Enter or B: OK   Esc or A: cancel")));
    ImGui::End();
}

void LoadingScreen() {
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    ImGui::SetNextWindowPos(ImVec2(viewport->WorkPos.x + viewport->WorkSize.x * 0.5f,
                                   viewport->WorkPos.y + viewport->WorkSize.y * 0.5f),
                            ImGuiCond_Always, ImVec2(0.5f, 0.5f));
    ImGui::SetNextWindowSize(ImVec2(viewport->WorkSize.x * 0.4f, 0.0f), ImGuiCond_Always);
    ImGui::SetNextWindowBgAlpha(0.0f);
    ImGui::Begin("##loading", nullptr,
                 ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoInputs |
                     ImGuiWindowFlags_NoNav | ImGuiWindowFlags_NoFocusOnAppearing);
    const u32 done = loading_done, total = loading_total;
    ImGui::SetWindowFontScale(1.6f);
    ImGui::TextUnformatted(Tr(total ? "Loading shader cache..." : "Preparing graphics..."));
    ImGui::SetWindowFontScale(1.0f);
    if (total) {
        char count[64];
        std::snprintf(count, sizeof(count), "%u / %u (%u%%)", done, total,
                      u32(u64(done) * 100 / total));
        ImGui::ProgressBar(float(done) / float(total), ImVec2(-1.0f, 0.0f), count);
    }
    ImGui::TextDisabled("%s", Tr("The first start after an update takes longer."));
    ImGui::End();
}

void FpsCounter() {
    const auto& s = SanctuarySettings::Get();
    const std::string text = OverlayText();
    if (text.empty()) {
        return;
    }
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    const float pad = 12.0f * base_scale;
    const int corner = s.overlay_corner;
    const bool right = corner == 1 || corner == 3, bottom = corner >= 2;
    ImGui::SetNextWindowPos(ImVec2(right ? viewport->WorkPos.x + viewport->WorkSize.x - pad : viewport->WorkPos.x + pad,
                                   bottom ? viewport->WorkPos.y + viewport->WorkSize.y - pad : viewport->WorkPos.y + pad),
                            ImGuiCond_Always, ImVec2(right ? 1.0f : 0.0f, bottom ? 1.0f : 0.0f));
    ImGui::SetNextWindowBgAlpha(s.overlay_opacity / 100.0f);
    ImGui::Begin("##fps", nullptr,
                 ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_AlwaysAutoResize |
                     ImGuiWindowFlags_NoInputs | ImGuiWindowFlags_NoNav |
                     ImGuiWindowFlags_NoFocusOnAppearing);
    ImGui::SetWindowFontScale(s.overlay_scale / 100.0f);
    ImGui::TextUnformatted(text.c_str());
    ImGui::End();
}

void BackgroundLoading() {
    const u32 done = background_done, total = std::max(background_total.load(), 1u);
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    const float pad = 12.0f * base_scale;
    ImGui::SetNextWindowPos(ImVec2(viewport->WorkPos.x + pad,
                                   viewport->WorkPos.y + viewport->WorkSize.y - pad),
                            ImGuiCond_Always, ImVec2(0.0f, 1.0f));
    ImGui::SetNextWindowBgAlpha(0.35f);
    ImGui::Begin("##background_loading", nullptr,
                 ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_AlwaysAutoResize |
                     ImGuiWindowFlags_NoInputs | ImGuiWindowFlags_NoNav |
                     ImGuiWindowFlags_NoFocusOnAppearing);
    ImGui::TextDisabled(Tr("Loading shader cache %u%%"), u32(u64(done) * 100 / total));
    ImGui::End();
}

s64 NowMs() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(
               std::chrono::steady_clock::now().time_since_epoch())
        .count();
}

bool NoticeActive() {
    const s64 now = NowMs();
    if (notice_until.load(std::memory_order_relaxed) > now) {
        return true;
    }
    std::scoped_lock lock{notice_mutex};
    if (notice_queue.empty()) {
        return false;
    }
    notice_text = std::move(notice_queue.front().first);
    notice_until.store(now + notice_queue.front().second, std::memory_order_relaxed);
    notice_queue.pop_front();
    return true;
}

void Notice() {
    std::string text;
    {
        std::scoped_lock lock{notice_mutex};
        text = notice_text;
    }
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    const float pad = 12.0f * base_scale;
    ImGui::SetNextWindowPos(ImVec2(viewport->WorkPos.x + viewport->WorkSize.x - pad,
                                   viewport->WorkPos.y + viewport->WorkSize.y - pad),
                            ImGuiCond_Always, ImVec2(1.0f, 1.0f));
    ImGui::SetNextWindowBgAlpha(0.6f);
    ImGui::Begin("##notice", nullptr,
                 ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_AlwaysAutoResize |
                     ImGuiWindowFlags_NoInputs | ImGuiWindowFlags_NoNav |
                     ImGuiWindowFlags_NoFocusOnAppearing);
    ImGui::TextUnformatted(text.c_str());
    ImGui::End();
}

} // namespace

void ShowNotice(const std::string& text, int milliseconds) {
    std::scoped_lock lock{notice_mutex};
    if (notice_until.load(std::memory_order_relaxed) > NowMs()) {
        if (notice_queue.size() < 8) {
            notice_queue.emplace_back(text, milliseconds);
        }
        return;
    }
    notice_text = text;
    notice_until.store(NowMs() + milliseconds, std::memory_order_relaxed);
}

void Init(const Vulkan::Instance& instance, vk::Format format, u32 image_count) {
    std::scoped_lock lock{imgui_mutex};
    if (initialized) {
        return;
    }
    IMGUI_CHECKVERSION();
    ImGui::CreateContext();
    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr; // window positions are not kept
    io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard | ImGuiConfigFlags_NavEnableGamepad;
    io.BackendFlags |= ImGuiBackendFlags_HasGamepad;
    io.BackendPlatformName = "sanctuary";

    ImGui::StyleColorsDark();
    ImGuiStyle& style = ImGui::GetStyle();
    style.WindowRounding = 6.0f;
    style.FrameRounding = 4.0f;
    style.GrabRounding = 4.0f;
    style.Colors[ImGuiCol_WindowBg].w = 0.92f;

    ImFontConfig font_config;
    font_config.FontDataOwnedByAtlas = false;
    io.Fonts->AddFontFromMemoryTTF(const_cast<unsigned char*>(sanctuary_font_ttf),
                                   int(sanctuary_font_ttf_end - sanctuary_font_ttf), 18.0f, &font_config);
    // sanctuary: the bundled font is Latin only; the game's title and save names (Chinese,
    // Japanese, Korean) come from a system font merged in (glyphs load on use, ImGui 1.92).
    {
        const char* windir = std::getenv("WINDIR");
        const std::string fonts = std::string(windir ? windir : "C:/Windows") + "/Fonts/";
        // The menu's Chinese is simplified: a font that has all of it first.
        std::vector<const char*> names{"msjh.ttc", "msyh.ttc", "mingliu.ttc", "simsun.ttc",
                                       "YuGothR.ttc", "meiryo.ttc", "malgun.ttf"};
        if (ChineseWanted()) {
            names.insert(names.begin(), {"msyh.ttc", "simsun.ttc"});
        }
        for (const char* name : names) {
            const std::string path = fonts + name;
            if (SDL_GetPathInfo(path.c_str(), nullptr)) {
                ImFontConfig cjk;
                cjk.MergeMode = true;
                io.Fonts->AddFontFromFileTTF(path.c_str(), 18.0f, &cjk);
                cjk_font = !std::strcmp(name, "msyh.ttc") || !std::strcmp(name, "simsun.ttc");
                std::printf("Overlay: CJK font %s, menu in %s\n", name,
                            cjk_font && ChineseWanted() ? "Chinese" : "English");
                break;
            }
        }
    }

    const vk::Instance vk_instance = instance.GetInstance();
    ImGui_ImplVulkan_LoadFunctions(
        instance.ApiVersion(),
        [](const char* name, void* user) {
            return VULKAN_HPP_DEFAULT_DISPATCHER.vkGetInstanceProcAddr(
                *static_cast<const vk::Instance*>(user), name);
        },
        const_cast<vk::Instance*>(&vk_instance));

    const VkFormat color_format = static_cast<VkFormat>(format);
    ImGui_ImplVulkan_InitInfo info{};
    info.ApiVersion = instance.ApiVersion();
    info.Instance = vk_instance;
    info.PhysicalDevice = instance.GetPhysicalDevice();
    info.Device = instance.GetDevice();
    info.QueueFamily = instance.GetGraphicsQueueFamilyIndex();
    info.Queue = instance.GetGraphicsQueue();
    // Font atlas plus the save list pictures (up to 33, and a closed list's until freed).
    info.DescriptorPoolSize = 128;
    info.MinImageCount = std::max(image_count, 2u);
    info.ImageCount = std::max(image_count, 2u);
    info.UseDynamicRendering = true;
    info.PipelineInfoMain.PipelineRenderingCreateInfo = {
        .sType = VK_STRUCTURE_TYPE_PIPELINE_RENDERING_CREATE_INFO_KHR,
        .colorAttachmentCount = 1,
        .pColorAttachmentFormats = &color_format,
    };
    if (!ImGui_ImplVulkan_Init(&info)) {
        std::printf("Overlay: ImGui Vulkan backend init failed\n");
        ImGui::DestroyContext();
        return;
    }
    overlay_instance = &instance;
    initialized = true;
    std::printf("Overlay: menu ready (Insert or R3+L2)\n");
}

void UpdateTextInput(SDL_Window* window) {
    bool want = false;
    {
        std::scoped_lock lock{imgui_mutex};
        want = initialized && menu_open && ImGui::GetIO().WantTextInput;
    }
    if (want != SDL_TextInputActive(window)) {
        if (want) {
            SDL_StartTextInput(window);
        } else {
            SDL_StopTextInput(window);
        }
    }
}

// imgui_mutex held. The backend frees a texture some frames after its last use.
void RetireChoiceTextures() {
    for (ImTextureData* tex : choice_textures) {
        if (tex) {
            tex->WantDestroyNextFrame = true;
            choice_retired.push_back(tex);
        }
    }
    choice_textures.clear();
    choice_pictures.clear();
    choice_retiring = !choice_retired.empty();
}

// imgui_mutex held, before NewFrame: new pictures become textures, destroyed ones are freed.
void UpdateChoiceTextures() {
    if (!choice_pictures.empty()) {
        choice_textures.assign(choice_pictures.size(), nullptr);
        for (size_t i = 0; i < choice_pictures.size(); ++i) {
            const SanctuaryPng::Image& picture = choice_pictures[i];
            if (picture.rgba.empty()) {
                continue;
            }
            ImTextureData* tex = IM_NEW(ImTextureData)();
            tex->Create(ImTextureFormat_RGBA32, picture.width, picture.height);
            std::memcpy(tex->GetPixels(), picture.rgba.data(), picture.rgba.size());
            ImGui::RegisterUserTexture(tex);
            choice_textures[i] = tex;
        }
        choice_pictures.clear();
    }
    std::erase_if(choice_retired, [](ImTextureData* tex) {
        if (tex->Status != ImTextureStatus_Destroyed) {
            return false;
        }
        ImGui::UnregisterUserTexture(tex);
        IM_DELETE(tex);
        return true;
    });
    choice_retiring = !choice_retired.empty();
}

// The save list takes the keys and buttons that move and confirm; the rest stays with the game
// (held neutral by CapturesInput).
bool HandleChoiceEvent(const SDL_Event& event) {
    int move = 0, finish = 0; // finish: 1 accept, 2 cancel
    if (event.type == SDL_EVENT_KEY_DOWN) {
        const SDL_Keycode key = event.key.key;
        move = key == SDLK_UP || key == SDLK_W ? -1 : key == SDLK_DOWN || key == SDLK_S ? 1 : 0;
        finish = key == SDLK_RETURN || key == SDLK_KP_ENTER || key == SDLK_SPACE ? 1
                 : key == SDLK_ESCAPE || key == SDLK_BACKSPACE                   ? 2
                                                                                 : 0;
    } else if (event.type == SDL_EVENT_GAMEPAD_BUTTON_DOWN) {
        if (const u32 owner = choice_owner.load(); owner && event.gbutton.which != owner) {
            return false; // another player's pad: theirs to play with
        }
        const u8 button = event.gbutton.button;
        move = button == SDL_GAMEPAD_BUTTON_DPAD_UP ? -1 : button == SDL_GAMEPAD_BUTTON_DPAD_DOWN ? 1 : 0;
        finish = button == SDL_GAMEPAD_BUTTON_SOUTH ? 1 : button == SDL_GAMEPAD_BUTTON_EAST ? 2 : 0;
    } else {
        return event.type == SDL_EVENT_KEY_UP || event.type == SDL_EVENT_GAMEPAD_BUTTON_UP;
    }
    const int count = int(choice_items.size());
    if (move && count) {
        choice_index = (choice_index + move + count) % count;
    }
    if (finish) {
        choice_result = finish == 1 && count ? choice_index : -2;
        choice_active = false;
        RetireChoiceTextures();
    }
    return true;
}

bool HandleEvent(const SDL_Event& event) {
    std::scoped_lock lock{imgui_mutex};
    if (!initialized) {
        return false;
    }
    if (choice_active && !menu_open) {
        return HandleChoiceEvent(event);
    }
    ImGuiIO& io = ImGui::GetIO();
    const bool is_open = menu_open;
    switch (event.type) {
    case SDL_EVENT_KEY_DOWN:
    case SDL_EVENT_KEY_UP: {
        const bool down = event.type == SDL_EVENT_KEY_DOWN;
        static const bool capture_key = [] {
            // sanctuary (GitHub #15): SANCTUARY_DIAG_STATS=1 alone captures on F11 too (it only
            // prints a statistics line per target, so the launcher's "diagnostic mode" is not
            // needed for an AMD report).
            const char* env = std::getenv("SANCTUARY_FRAME_CAPTURE_KEY");
            const char* stats = std::getenv("SANCTUARY_DIAG_STATS");
            return (env && *env == '1') || (stats && *stats == '1');
        }();
        if (event.key.key == SDLK_F12) {
            if (down && !event.key.repeat) {
                VideoCore::RequestScreenshot(VideoCore::ScreenshotRequest::GameOnly);
            }
            return true;
        }
        // F10: thread stacks and audio voices into the log (probe.c polls SANCTUARY_DUMP_FILE),
        // for a game that waits forever on something without freezing.
        if (event.key.key == SDLK_F10) {
            static const char* dump_file = std::getenv("SANCTUARY_DUMP_FILE");
            if (!dump_file || !*dump_file) {
                return false;
            }
            if (down && !event.key.repeat) {
                if (FILE* f = std::fopen(dump_file, "wb")) {
                    std::fclose(f);
                    ShowNotice(Tr("Diagnostics written to the log (F10)"), 3000);
                }
            }
            return true;
        }
        if (down && !event.key.repeat && capture_key && event.key.key == SDLK_F11) {
            Vulkan::FrameCapture::Request();
            return true;
        }
        if (down && !event.key.repeat &&
            (event.key.key == SDLK_INSERT || (is_open && event.key.key == SDLK_ESCAPE))) {
            SetOpen(event.key.key == SDLK_INSERT ? !is_open : false);
            return true;
        }
        if (!is_open) {
            return false;
        }
        io.AddKeyEvent(ImGuiMod_Ctrl, (event.key.mod & SDL_KMOD_CTRL) != 0);
        io.AddKeyEvent(ImGuiMod_Shift, (event.key.mod & SDL_KMOD_SHIFT) != 0);
        io.AddKeyEvent(ImGuiMod_Alt, (event.key.mod & SDL_KMOD_ALT) != 0);
        if (const ImGuiKey key = KeyFromSdl(event.key.key); key != ImGuiKey_None) {
            io.AddKeyEvent(key, down);
        }
        return true;
    }
    case SDL_EVENT_GAMEPAD_BUTTON_DOWN:
    case SDL_EVENT_GAMEPAD_BUTTON_UP: {
        const bool down = event.type == SDL_EVENT_GAMEPAD_BUTTON_DOWN;
        const u8 button = event.gbutton.button;
        // R3+L2 opens the menu: L3+R3 can be a game action.
        if (button == SDL_GAMEPAD_BUTTON_RIGHT_STICK) {
            r3_down = down;
            if (down && l2_down) {
                SetOpen(!is_open);
                return true;
            }
        }
        if (!is_open) {
            return false;
        }
        if (const ImGuiKey key = KeyFromGamepad(button); key != ImGuiKey_None) {
            io.AddKeyEvent(key, down);
        }
        return true;
    }
    case SDL_EVENT_GAMEPAD_AXIS_MOTION: {
        if (event.gaxis.axis == SDL_GAMEPAD_AXIS_LEFT_TRIGGER) {
            const bool down = event.gaxis.value > 16000;
            if (down && !l2_down && r3_down) {
                l2_down = true;
                SetOpen(!is_open);
                return true;
            }
            l2_down = down;
        }
        return false;
    }
    case SDL_EVENT_TEXT_INPUT: {
        // Typed characters (Ctrl+click on a slider, a text field): key events alone erase but
        // do not type. SDL sends them while text input is on (UpdateTextInput).
        if (!is_open) {
            return false;
        }
        io.AddInputCharactersUTF8(event.text.text);
        return true;
    }
    case SDL_EVENT_MOUSE_MOTION: {
        if (!is_open) {
            return false;
        }
        const float density = PixelDensity(event.motion.windowID);
        io.AddMousePosEvent(event.motion.x * density, event.motion.y * density);
        return true;
    }
    case SDL_EVENT_MOUSE_BUTTON_DOWN:
    case SDL_EVENT_MOUSE_BUTTON_UP: {
        if (!is_open) {
            return false;
        }
        const int button = event.button.button == SDL_BUTTON_LEFT    ? 0
                           : event.button.button == SDL_BUTTON_RIGHT  ? 1
                           : event.button.button == SDL_BUTTON_MIDDLE ? 2
                                                                      : -1;
        if (button >= 0) {
            io.AddMouseButtonEvent(button, event.type == SDL_EVENT_MOUSE_BUTTON_DOWN);
        }
        return true;
    }
    case SDL_EVENT_MOUSE_WHEEL:
        if (!is_open) {
            return false;
        }
        io.AddMouseWheelEvent(event.wheel.x, event.wheel.y);
        return true;
    default:
        return false;
    }
}

// After "Apply and restart", the new options are kept once the game has shown about ten
// seconds of frames after loading (run.py restores the previous ones otherwise).
void ConfirmRestart() {
    static u32 frames = 0;
    auto& s = SanctuarySettings::Get();
    if (!s.restart_unconfirmed || loading || ++frames < 600) {
        return;
    }
    s.restart_unconfirmed = false;
    SanctuarySettings::Save();
    std::puts("Settings: graphics options confirmed after restart");
}

void SetBackgroundLoading(u32 done, u32 total) {
    background_done = done;
    background_total = total;
}

void SetLoading(bool active, u32 done, u32 total) {
    loading_done = done;
    loading_total = total;
    loading = active;
}

bool Visible() {
    const auto& s = SanctuarySettings::Get();
    // Development: SANCTUARY_OPEN_MENU_AFTER=<seconds>[:<tab>] opens the menu once, that long after the
    // first frame, on that tab (scripted runs, whose pad file reaches the game but not the menu).
    static const char* open_spec = std::getenv("SANCTUARY_OPEN_MENU_AFTER");
    static const int open_after = open_spec ? std::atoi(open_spec) : 0;
    if (open_after > 0) {
        static const auto first = std::chrono::steady_clock::now();  // the first frame asked
        static bool opened = false;
        if (!opened && std::chrono::steady_clock::now() - first >= std::chrono::seconds(open_after)) {
            opened = true;
            if (const char* tab = std::strchr(open_spec, ':')) {
                requested_tab = std::atoi(tab + 1);
            }
            menu_open = true;  // the frame draws it; SetOpen needs the ImGui lock
            std::printf("Overlay: menu opened (SANCTUARY_OPEN_MENU_AFTER)\n");
        }
    }

    return initialized && (loading || background_total || menu_open || text_entry_active || choice_active ||
                           choice_retiring || s.show_fps || NoticeActive());
}

bool CapturesInput() {
    return menu_open || text_entry_active || (choice_active && !choice_owner.load());
}

void BeginChoice(const std::string& title, const std::vector<std::string>& items,
                 std::vector<SanctuaryPng::Image> pictures, int focus) {
    std::scoped_lock lock{imgui_mutex};
    RetireChoiceTextures();
    choice_pictures = std::move(pictures);
    choice_pictures.resize(items.size());
    choice_title = title;
    choice_items = items;
    choice_index = focus >= 0 && focus < int(items.size()) ? focus : 0;
    choice_result = -1;
    choice_owner = 0;
    choice_active = true;
}

int PollChoice() {
    return choice_result;
}

void SetChoiceOwner(u32 joystick_id) {
    choice_owner = joystick_id;
}

void EndChoice() {
    std::scoped_lock lock{imgui_mutex};
    if (!choice_active) {
        return;
    }
    choice_result = -2;
    choice_active = false;
    RetireChoiceTextures();
}

void SetTextEntry(bool active, const std::string& prompt, const std::string& text) {
    std::scoped_lock lock{imgui_mutex};
    text_entry_active = active;
    text_entry_prompt = prompt;
    text_entry_text = text;
}

void CountShownFrame() {
    // Present interval for the FPS readout (measured also while nothing is drawn).
    const auto now = std::chrono::steady_clock::now();
    const float ms = std::chrono::duration<float, std::milli>(now - last_present).count();
    last_present = now;
    if (ms > 0.0f && ms < 1000.0f) {
        frame_ms_avg = frame_ms_avg == 0.0f ? ms : frame_ms_avg * 0.95f + ms * 0.05f;
    }
}

void Render(vk::CommandBuffer cmdbuf, vk::ImageView view, vk::Extent2D extent, bool count) {
    if (count) {
        CountShownFrame();
    }
    static std::chrono::steady_clock::time_point last_drawn{};
    const auto now = std::chrono::steady_clock::now();
    const float ms = std::chrono::duration<float, std::milli>(now - last_drawn).count();
    last_drawn = now;
    ConfirmRestart();
    if (!Visible()) {
        return;
    }
    std::scoped_lock lock{imgui_mutex};
    ImGuiIO& io = ImGui::GetIO();
    io.DisplaySize = ImVec2(float(extent.width), float(extent.height));
    io.DeltaTime = ms > 0.0f && ms < 1000.0f ? ms / 1000.0f : 1.0f / 60.0f;
    // UI scale follows the display height (1080p = 1).
    const float scale = std::max(float(extent.height) / 1080.0f, 0.75f);
    if (std::abs(scale - base_scale) > 0.01f) {
        ImGuiStyle& style = ImGui::GetStyle();
        style.ScaleAllSizes(scale / base_scale);
        style.FontScaleMain = scale;
        base_scale = scale;
    }

    UpdateChoiceTextures();
    ImGui_ImplVulkan_NewFrame();
    ImGui::NewFrame();
    if (loading) {
        LoadingScreen();
    }
    if (menu_open) {
        Menu();
    }
    if (SanctuarySettings::Get().show_fps && !menu_open) {
        FpsCounter();
    }
    if (NoticeActive()) {
        Notice();
    }
    if (background_total && !loading && !menu_open) {
        BackgroundLoading();
    }
    if (text_entry_active) {
        TextEntryBox();
    }
    if (choice_active && !menu_open) {
        ChoiceBox();
    }
    ImGui::Render();

    const vk::RenderingAttachmentInfo attachment{
        .imageView = view,
        .imageLayout = vk::ImageLayout::eColorAttachmentOptimal,
        .loadOp = vk::AttachmentLoadOp::eLoad,
        .storeOp = vk::AttachmentStoreOp::eStore,
    };
    cmdbuf.beginRendering(vk::RenderingInfo{
        .renderArea = {{0, 0}, extent},
        .layerCount = 1,
        .colorAttachmentCount = 1,
        .pColorAttachments = &attachment,
    });
    {
        // Font atlas uploads submit to the graphics queue themselves.
        std::scoped_lock submit_lock{Vulkan::Scheduler::submit_mutex};
        ImGui_ImplVulkan_RenderDrawData(ImGui::GetDrawData(), cmdbuf);
    }
    cmdbuf.endRendering();
}

} // namespace SanctuaryOverlay
