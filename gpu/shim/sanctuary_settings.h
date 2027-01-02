// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary: user settings changed at run time from the in-game menu (sanctuary_overlay.h) and kept
// in dw8xl.ini (SANCTUARY_CONFIG overrides the path). Environment variables override the file at
// start. Readers load the atomics every frame; writers are the menu and Load().

#pragma once


#include <atomic>
#include <cstdint>
#include <string>

namespace SanctuarySettings {

enum Upscaler : int { UpscalerOff = 0, UpscalerFsr3 = 1, UpscalerFsr4 = 2, UpscalerFsr411 = 3,
                      UpscalerTaa = 4, UpscalerDlss = 5, UpscalerCount };
/// FSR 4 v07 or FSR 4.1.1: the same inputs, settings and placement in the frame.
inline bool IsFsr4(int upscaler) {
    return upscaler == UpscalerFsr4 || upscaler == UpscalerFsr411;
}
/// FSR 3 and FSR 4 sharpen their own output (the menu's sharpness, RCAS inside FSR); the
/// presenter's RCAS then stays off so the picture is sharpened once. DLSS ignores a sharpness
/// (NVIDIA removed it): the presenter's RCAS sharpens it, as with no upscaler.
inline bool UpscalerSharpens(int upscaler) {
    return upscaler == UpscalerFsr3 || IsFsr4(upscaler);
}
/// Upscaler presets (dw8xl.ini preset; the scale is SceneResolution::PresetScale). The values are
/// stored: new presets are appended, the menus order them by size.
enum Preset : int {
    NativeAA = 0, Quality, Balanced, Performance, UltraPerformance, UltraQuality, PresetCount
};
enum GtaoQuality : int { GtaoOff = 0, GtaoLow = 1, GtaoHigh = 2, GtaoCount };
enum DebugView : int { DebugNone = 0, DebugReactive = 1, DebugMotion = 2, DebugViewCount };

/// The output size (dw8xl.ini output_res=<width>x<height>), packed as width | height << 16:
/// the size the scene and the display buffer are drawn at (docs/RESOLUTION.md). 1920x1080 is
/// "native", the guest frame's own size (also for the ultrawide frames).
inline constexpr std::uint32_t PackOutput(std::uint32_t width, std::uint32_t height) {
    return width | height << 16;
}
inline constexpr std::uint32_t OutputWidth(std::uint32_t packed) { return packed & 0xffff; }
inline constexpr std::uint32_t OutputHeight(std::uint32_t packed) { return packed >> 16; }
inline constexpr std::uint32_t OutputNative = PackOutput(1920, 1080);
/// "<width>x<height>" with each 320..16384, else 0.
std::uint32_t ParseOutput(const char* value);
/// SANCTUARY_PRESET_FILE's output index (scripted tests): these sizes.
inline constexpr std::uint32_t OutputPresets[] = {PackOutput(1280, 720), OutputNative,
                                                  PackOutput(2560, 1440), PackOutput(3840, 2160)};

struct Values {
    std::atomic<int> upscaler{UpscalerOff}; ///< SanctuaryPort: experimental, off unless chosen
    /// The user's choice, kept when a backend cannot run (DLSS without its DLLs, FSR 4 on an old
    /// GPU) and `upscaler` is replaced: the overlay and the log name the fallback's reason.
    std::atomic<int> requested_upscaler{UpscalerOff};
    /// The backend that really runs (set by the renderer every frame): a DLSS or FSR 4 choice that
    /// cannot run falls through to FSR 3.1, so this is what the picture is made with.
    std::atomic<int> active_upscaler{UpscalerOff};
    std::atomic<int> preset{NativeAA};
    /// DLSS model (dw8xl.ini dlss_preset): an NVSDK_NGX_DLSS_Hint_Render_Preset value of
    /// DlssPresets, 0 for NVIDIA's default per mode. Live: the DLSS feature is recreated.
    std::atomic<int> dlss_preset{0};
    std::atomic<bool> sharpen{true};
    std::atomic<float> sharpness{0.3f};
    std::atomic<bool> jitter{true};
    /// How far the jitter moves, in percent of a pixel (dw8xl.ini jitter_amount: 50, 75 or 100).
    /// 50 (GitHub #21): far ground shadows flicker less; 100 smooths edges a little more. Live.
    std::atomic<int> jitter_amount{50};
    std::atomic<bool> reactive{false};
    /// DW8XL: also jitter blended effects drawn on the scene depth (glows on characters).
    std::atomic<bool> jitter_effects{false};
    /// DW8XL: also jitter the light volumes (#21): blended geometry drawn with the scene depth
    /// into the lighting targets, whose lit/shadowed edge otherwise sits off the geometry's own
    /// sub-pixel. SANCTUARY_JITTER_LIGHTS=1; off by default (start of run).
    std::atomic<bool> jitter_lights{false};
    std::atomic<bool> object_motion{true};
    /// Experimental: FSR 3 frame generation (one interpolated frame before each real one).
    /// Read at start; needs temporal_aa=fsr3 and a display of at least twice the frame rate.
    std::atomic<bool> frame_generation{false};
    std::atomic<float> reactive_scale{1.0f};
    std::atomic<float> reactive_threshold{0.2f};
    std::atomic<float> reactive_max{0.9f};
    std::atomic<int> debug_view{DebugNone};
    std::atomic<bool> show_fps{false};
    /// Performance overlay (sanctuary_perf_stats.h): items shown, font size and background opacity
    /// in percent, corner (0 top left, 1 top right, 2 bottom left, 3 bottom right), layout
    /// (0 one line, 1 one item per line). menu_tab: the menu's last tab.
    std::atomic<unsigned> overlay_items{7};
    std::atomic<int> overlay_scale{100}, overlay_corner{1}, overlay_opacity{50}, overlay_layout{0};
    std::atomic<int> menu_tab{0};
    // Graphics (sanctuary_graphics.h). Live: applied on the next frame.
    std::atomic<int> display_mode{0};
    std::atomic<bool> vsync{true};
    std::atomic<int> fps_limit{0};
    std::atomic<bool> async_shaders{true};
    /// Experimental: hand recorded GPU work over in parts (every 500 draws) instead of once per
    /// game submission, so the GPU starts earlier (vk_rasterizer.cpp MaybeSplitSubmission). Live.
    std::atomic<bool> split_submit{true};
    std::atomic<bool> fsr1{false};
    std::atomic<bool> rcas{true};
    /// FXAA of the finished frame while FSR 3 is off (vk_fxaa.cpp), dw8xl.ini `fxaa`.
    std::atomic<bool> fxaa{false};
    /// Ground-truth ambient occlusion replacing Diablo III's SSAO upscale output (vk_gtao.cpp),
    /// dw8xl.ini `gtao` (off, low, high). Live, opt-in, falls back to stock SSAO.
    std::atomic<int> gtao{GtaoOff};
    /// DW8XL: the game's own screen-space AO (dw8xl.ini `game_ao`). Off skips the AO pass and the
    /// draw that multiplies it into the lighting (Rasterizer::Dw8GameAoDraw). Live. The faint
    /// copies of each character it used to leave (GitHub #41) are fixed in Dw8AoNoisePass.
    std::atomic<bool> game_ao{true};
    /// DW8XL shadow detail (dw8xl.ini `shadow_detail`, GitHub #42): 0 the game's shadows, 1 medium,
    /// 2 low. Medium and low leave small shadow casters (fewer indices than a limit: distant
    /// soldiers' low-detail models, small props) out of the shadow map, which saves CPU time on
    /// both draw threads and GPU time (Rasterizer::Dw8ShadowSkip). Live.
    std::atomic<int> shadow_detail{0};
    /// DW8XL point light shadows (dw8xl.ini `light_shadows`, GitHub #46):
    /// 0 original penumbra, 1 smooth + fast (skips small casters < 1500 indices in 256x256 fire cubes),
    /// 2 smooth (full casters), 3 off (clears each fire cube face once and skips all fire shadow draws,
    /// keeping fire light illumination). Live.
    std::atomic<int> light_shadows{1};
    /// DW8XL depth of field (dw8xl.ini `depth_of_field`, `dof_strength` in percent): scales the
    /// circle of confusion the game writes (vk_pipeline_cache.cpp Dw8DofCocScale). Live.
    std::atomic<bool> depth_of_field{true};
    std::atomic<int> dof_strength{100};
    /// Low-VRAM protection (dw8xl.ini `low_vram`): 0 auto (on when VRAM budget <= 4.5 GiB),
    /// 1 off, 2 on. Tightens texture GC marks, shrinks stream buffer to 64 MiB at start, and
    /// applies a mild +0.5 scene texture LOD bias when texture_lod_bias is 0. Live (except stream size).
    std::atomic<int> low_vram{0};
    std::atomic<bool> low_vram_active{false}; ///< runtime-computed effective state
    /// Extra 3D-scene texture LOD bias in hundredths (dw8xl.ini `texture_lod_bias`: 0, 50, 100, 150
    /// for 0.0, +0.5, +1.0, +1.5; float values <= 2.0 are also accepted on load). Live.
    std::atomic<int> texture_lod_bias{0};
    std::atomic<int> rcas_strength{75};
    /// Set by the presenter: sharpening ran on the last frame (it needs FSR 1 when the game's
    /// image is smaller than the window).
    std::atomic<bool> rcas_applied{false};
    /// Set by the presenter: the game's image and the window it is shown in, in pixels.
    std::atomic<int> image_width{0}, image_height{0}, window_width{0}, window_height{0};
    std::atomic<int> frames_queued{1};
    /// Controller vibration strength in percent; 0 turns it off (runtime_pad.c). Live.
    std::atomic<int> vibration{100};
    /// GitHub #26: volume in percent of the game's controller-speaker sounds on a PS4 / PS5
    /// controller connected by USB; 0 keeps them on the PC's speakers (runtime_audio.c). Live.
    std::atomic<int> pad_speaker{0};
    /// GitHub #47: Start and Back together (OPTIONS + touchpad click) no longer return the game to
    /// its title screen: only the one pressed first counts (runtime_pad.c). Live.
    std::atomic<bool> block_title_combo{false};
    /// Mouse movement in px that counts as one step of a stick prompt (runtime_pad.c). Live.
    std::atomic<int> mouse_prompt_distance{48};
    /// Keep the mouse in the game window while the game has it (window.cpp). Live.
    std::atomic<bool> mouse_lock{false}; // DW8XL has no mouse input: leave the cursor free
    /// Mouse movement turns the camera (the right stick, runtime_pad.c); locks the mouse like
    /// mouse_lock. Sensitivity: mouse_aim_sensitivity. Live.
    std::atomic<bool> mouse_camera{false};
    /// L2 aim with the mouse (runtime_pad.c): 0 relative (follows movement), 1 absolute. Live.
    std::atomic<int> mouse_aim_style{0};
    /// L2 aim sensitivity in percent, 10 to 200: lower needs more mouse for the same stick. Live.
    std::atomic<int> mouse_aim_sensitivity{100};
    // Startup: run.py turns them into patches and environment variables; "Apply and restart".
    std::atomic<int> render_resolution{0};
    std::atomic<int> engine_fps{120};
    std::atomic<bool> deferred_readback{true};
    std::atomic<bool> stale_readback{true};
    /// SanctuaryGraphics::Anisotropies; the samplers read startup_anisotropy.
    std::atomic<int> anisotropy{0};
    int startup_anisotropy = 0;
    /// Set before an "Apply and restart"; cleared once the new launch shows the game. run.py
    /// restores the previous startup options when a launch never cleared it.
    std::atomic<bool> restart_unconfirmed{false};
    int startup_render_resolution = 0, startup_engine_fps = 120;
    /// The engine rate this launch really runs at (run.py's SANCTUARY_ENGINE_FPS): 60 when the frame
    /// rate patch does not apply to this game build.
    std::atomic<int> applied_engine_fps{120};
    bool startup_deferred_readback = true, startup_stale_readback = true;
    // FSR 4 checks (menu): the provider's auto exposure, the jitter sign it is given.
    std::atomic<bool> fsr4_auto_exposure{true};
    std::atomic<bool> fsr4_invert_jitter{false};
    std::atomic<int> active_render_width{1920}, active_render_height{1080};
    std::atomic<std::uint32_t> output_size{OutputNative}; ///< PackOutput
    /// Live resolution and preset changes (run.sh): 0 off by default (startup patch, fastest
    /// on the Steam Deck and older GPUs), -1 auto (strong discrete GPUs), 1 on. On restart.
    std::atomic<int> live_resolution{0};
    /// Why FSR 4 cannot run (assets, device features), or null. Set by the renderer.
    std::atomic<const char*> fsr4_problem{nullptr};
    std::atomic<bool> fsr4_supported{false}, fsr411_supported{false};
    /// DLSS (sanctuary_dlss.dll, NVIDIA RTX) is ready, or why not (null before the device exists).
    std::atomic<bool> dlss_supported{false};
    std::atomic<const char*> dlss_problem{nullptr};

    /// Startup settings for the explicit SANCTUARY_RENDER_RES compatibility patch only.
    int startup_preset = NativeAA;
    int startup_upscaler = UpscalerOff;
    bool startup_object_motion = true;
    std::uint32_t startup_output_size = OutputNative;
    int startup_live_resolution = 0;
};

Values& Get();

/// Reads the file, then the environment overrides. Called once at start.
void Load();
/// Checks the loaded choice before the first frame; unsupported FSR 4 uses FSR 3.1.
void ConfigureUpscalerSupport(bool fsr4, bool fsr411);
/// After device creation: DLSS availability; a DLSS setting falls back to FSR 3.1 without it.
void ConfigureDlssSupport(bool available, const char* problem);
/// Startup-patched scene dimensions cannot change until run.sh prepares a new image.
bool FixedRenderSession();
int RenderPreset();
bool ResolutionNeedsRestart();
/// A startup graphics option differs from the one this launch started with.
bool GraphicsNeedRestart();
/// Writes the file (menu changes).
void Save();

const char* PresetName(int preset);
/// DLSS models offered (dlss_preset): NVIDIA's default per mode, then presets J..M (DLSS 4
/// transformer models; DLSS 310 deprecates the older ones). Values as NVSDK_NGX_DLSS_Hint_Render_Preset.
inline constexpr int DlssPresets[] = {0, 11, 10, 13, 12};
inline constexpr int DlssPresetCount = int(sizeof(DlssPresets) / sizeof(DlssPresets[0]));
/// "default", or the preset's letter ("K").
const char* DlssPresetName(int value);
/// From DlssPresetName's names or a number; unknown values give 0 (the default).
int DlssPresetFromName(const std::string& name);
/// The standard mode of a preset (NativeAA .. UltraPerformance) for upscalers with a fixed set
/// of modes (FSR 4's models): Ultra Quality uses Quality's.
int StandardMode(int preset);
const char* UpscalerName(int upscaler);
/// The name shown to the user ("off", "FSR 3.1", "DLSS", ...), for the overlay and the log.
const char* UpscalerDisplayName(int upscaler);

} // namespace SanctuarySettings
