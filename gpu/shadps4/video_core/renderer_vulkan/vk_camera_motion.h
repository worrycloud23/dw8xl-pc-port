// SPDX-License-Identifier: GPL-2.0-or-later
// sanctuary: camera motion vectors for temporal upscaling (docs/upscaler.md). The scene constants
// give the camera of each frame; the previous one is kept here. SANCTUARY_DEBUG_MOTION=1 blends the
// motion vectors as colors into the frame before it is copied to the display.

#pragma once

#include <array>
#include <unordered_map>
#include <vector>

#include "common/types.h"
#include "sanctuary_settings.h"
#include "video_core/renderer_vulkan/scene_resolution.h"
#include "video_core/renderer_vulkan/vk_common.h"
#include "video_core/buffer_cache/buffer.h"
#include "video_core/texture_cache/image.h"

namespace VideoCore {
class TextureCache;
}

namespace Vulkan {

/// sanctuary: the scene layout of Dynasty Warriors 8: Xtreme Legends (SANCTUARY_SCENE_LAYOUT=dw8xl,
/// set by its game profile): a 3-target G-buffer with the 1920x1080 scene depth, per-draw
/// object-to-clip and object-to-world matrices, the HDR scene color before the post chain.
/// See docs/UPSCALER.md.
bool Dw8Layout();

class Instance;
class Scheduler;
class Runtime;
class ObjectMotion;

class CameraMotion {
public:
    CameraMotion(const Instance& instance, Scheduler& scheduler,
                 VideoCore::TextureCache& texture_cache, Runtime& runtime);
    ~CameraMotion();
    void InvalidateHistory() { current.valid = previous.valid = false; }
    void SetObjectMotion(ObjectMotion* motion) noexcept {
        object_motion = motion;
    }
    /// This frame's object motion image (after RecordMotion), for the debug view; or null.
    vk::ImageView ObjectMotionView() const noexcept;
    vk::Image ObjectMotionImage(u32 width, u32 height) const noexcept;

    void SetJitter(std::array<float, 2> value) noexcept {
        previous_jitter = jitter;
        jitter = value;
    }

    /// While a temporal upscaler is on: FSR 3 can be switched on from the in-game menu at any
    /// time, but with it off the camera was still resolved from every object block (CPU on the
    /// draw recording thread for nothing, GitHub #29's log).
    [[nodiscard]] bool Enabled() const noexcept {
        return debug_overlay || for_sanitize ||
               SanctuarySettings::Get().gtao.load(std::memory_order_relaxed) != SanctuarySettings::GtaoOff ||
               (for_upscaler &&
                (SanctuarySettings::Get().upscaler.load(std::memory_order_relaxed) != SanctuarySettings::UpscalerOff ||
                 // DW8XL at an output other than the guest frame (2560x1440, 3840x2160, ...): the
                 // scene is drawn at that size (scene proxies, started at the G-buffer this class
                 // finds) also without an upscaler.
                 (Dw8Layout() && OutputBeyondGuest())));
    }

    /// The output setting differs from the guest frame (SceneResolution::EffectiveOutput).
    [[nodiscard]] static bool OutputBeyondGuest() noexcept {
        const auto output = SanctuarySettings::Get().output_size.load(std::memory_order_relaxed);
        const auto guest = SceneResolution::GuestFromEnvironment();
        return SceneResolution::EffectiveOutput(guest, {SanctuarySettings::OutputWidth(output),
                                                        SanctuarySettings::OutputHeight(output)}) != guest;
    }

    /// sanctuary (GitHub #15): the AMD scene-colour clean-up finds the scene colour through the
    /// scene depth and runs on frames with a camera, so the camera is tracked while it is on even
    /// with the upscaler off (v0.1.12 skipped it there: no depth, no scene colour, no clean-up).
    void TrackForSanitize(bool on) noexcept {
        for_sanitize = on;
    }

    /// Both cameras and the scene depth of the current frame are known.
    [[nodiscard]] bool Ready() const noexcept {
        return current.valid && previous.valid && depth_id;
    }
    [[nodiscard]] VideoCore::ImageId Depth() const noexcept {
        return depth_id;
    }
    /// The render size in the scene constants (the game's viewport; its targets may be
    /// allocated larger, e.g. 1916x1080 for a 1916x1078 scene), or zero before the first camera.
    [[nodiscard]] std::array<u32, 2> RenderSize() const noexcept {
        return render_size;
    }
    /// Vertical field of view and near/far planes of the current camera.
    [[nodiscard]] float VerticalFov() const noexcept;
    [[nodiscard]] float Near() const noexcept;
    [[nodiscard]] float Far() const noexcept;
    // Current projection, previous projection, and row Z of previous-view * inverse-view.
    [[nodiscard]] std::array<std::array<float, 4>, 3> TaaDepthParameters() const noexcept;

    /// Diablo III: the scene's viewport (dynamic resolution: the top-left part of its targets).
    void SetSceneViewport(u32 width, u32 height) noexcept {
        scene_viewport = {width, height};
    }
    /// The part of a `width` x `height` target the scene covers.
    [[nodiscard]] std::array<u32, 2> SceneRect(u32 width, u32 height) const noexcept {
        if (scene_viewport[0] < 16 || scene_viewport[1] < 16 || scene_viewport[0] > width ||
            scene_viewport[1] > height) {
            return {width, height};
        }
        return scene_viewport;
    }
    /// Records the motion vector pass: `depth_view` (depth aspect, General layout) into
    /// `motion_view` (RG16F storage, General), pixels, previous minus current.
    /// `same_scale`: the consumer reads the frames in their own viewports' coordinates (FSR 3
    /// upscaling the viewport itself), so a vector is a viewport-relative position change; else
    /// the previous position is taken in the previous frame's viewport of the same target.
    void RecordMotion(vk::CommandBuffer cmdbuf, vk::ImageView depth_view, vk::ImageView motion_view,
                      u32 width, u32 height, bool same_scale = false);

    /// A bound constant buffer of 864 bytes: checks the scene constant signature.
    void OnConstants(const float* data);

    /// The G-buffer pass (5+ color targets): its depth is the scene depth.
    void OnGBufferPass(VideoCore::ImageId depth);

    /// Diablo III: a vertex shader constant block of `ObjectBlockSize` bytes. Floats [56..71]
    /// are the draw's object-to-clip matrix (rows), [416..417] the render size; the camera of
    /// the frame comes from these (ResolveObjectCamera). `shader` is the vertex shader hash.
    static constexpr u32 ObjectBlockSize = 2384;
    /// Returns true when the block holds this frame's scene camera (a perspective matrix).
    bool OnObjectBlock(const float* block, u64 shader);
    /// Diablo III: the depth target of a draw with a perspective camera. The last one before the
    /// scene depth copy is the scene's (the 2-sample scene depth): geometry drawn with it is
    /// jittered. Others are not: the pause menu draws the hero on a pedestal with its own camera
    /// and depth at the start of the frame, and taking that depth as the scene's mid-frame
    /// jittered part of the pedestal's draws and not its depth pre-pass (it flickered, #18).
    void NoteGeometryDepth(VideoCore::ImageId depth) noexcept {
        geometry_depth_candidate = depth;
    }
    /// Projection from a current-frame, depth-writing object for the earlier SSAO pass.
    void NoteGtaoDepth(VideoCore::ImageId depth, const float* block) noexcept;
    [[nodiscard]] bool GtaoProjectionFor(VideoCore::ImageId depth,
                                         std::array<float, 4>& projection) const noexcept;
    [[nodiscard]] VideoCore::ImageId GeometryDepth() const noexcept {
        return geometry_depth;
    }
    /// Diablo III: the single-sample copy of the scene depth (render size, depth only).
    void OnSceneDepthCopy(VideoCore::ImageId depth, u32 width, u32 height);

    /// The pass copying the finished frame (`frame`, the last target drawn) to the display: the
    /// frame's depth and camera are complete. Records the debug overlay, starts a new frame.
    void OnDisplayPass(VideoCore::ImageId frame);

    /// DW8XL: a vertex shader constant buffer of a G-buffer draw (`floats` long). An
    /// object-to-clip matrix (columns) followed by the object-to-world rows gives a vote for
    /// the camera's view-projection; `flip_x`/`flip_y`: the viewport's axis signs.
    /// `depth_scale`/`depth_offset`: the viewport's depth mapping (depth = scale * ndc z + offset).
    /// DW8XL object motion: the world position of a G-buffer draw's object, from its vertex
    /// constants (the translation after its object-to-clip matrix: the world matrix of rigid
    /// models, the first bone of skinned ones).
    static bool Dw8ObjectPosition(const float* data, u32 floats, float out[3]);
    void OnDw8Constants(const float* data, u32 floats, bool flip_x, bool flip_y, float depth_scale,
                        float depth_offset);
    /// DW8XL: the camera as the game gives it to its sun light pass (GitHub #53): right, up and back
    /// axes and the position, 4 floats each. Exact and in one space, unlike the votes.
    void OnDw8SunCamera(const float* data);
    /// DW8XL: this frame's camera from the votes (once per frame: the first call after the
    /// G-buffer pass; OnDisplayPass resolves it when no upscale did).
    void ResolveDw8Camera();
    /// DW8XL: the camera jumped this frame (a cut): no history to use. Once per cut.
    [[nodiscard]] bool TakeCut() noexcept {
        return std::exchange(dw8_cut, false);
    }
    /// DW8XL: frames whose camera came from another space than the last one's, and cuts.
    [[nodiscard]] std::array<u32, 2> Dw8Jumps() const noexcept {
        return {dw8_switches, dw8_cuts};
    }
    /// DW8XL: frames that took the movement from the sun pass, and those where it disagreed with
    /// the votes (not used).
    [[nodiscard]] std::array<u32, 2> Dw8SunFrames() const noexcept {
        return {dw8_sun_used, dw8_sun_refused};
    }

private:
    struct Camera {
        std::array<float, 12> view{};     ///< world to view, 3x4 rows
        std::array<float, 12> inv_view{}; ///< view to world, 3x4 rows
        std::array<float, 4> proj{};      ///< x scale, y scale, z scale, z offset
        bool valid = false;
    };

    void Overlay(VideoCore::ImageId frame);
    /// Diablo III: matches this frame's object matrices with the previous frame's; the camera
    /// displacement most of them agree on (static scenery) moves the tracked camera.
    void ResolveObjectCamera(bool after_scene);

    const Instance& instance;
    Scheduler& scheduler;
    VideoCore::TextureCache& texture_cache;
    Runtime& runtime;
    bool debug_overlay = false;
    bool for_upscaler = false;
    bool for_sanitize = false; ///< GitHub #15: the AMD clean-up needs the scene depth and camera
    vk::UniqueDescriptorSetLayout motion_desc_layout;
    vk::UniquePipelineLayout motion_pipeline_layout;
    vk::UniquePipeline motion_pipeline;

    ObjectMotion* object_motion = nullptr;
    std::array<u32, 2> scene_viewport{};
    std::array<u32, 2> previous_rect{}; ///< the scene viewport of the last RecordMotion
    Camera current, previous;
    bool frame_has_camera = false;
    std::array<float, 2> jitter{}, previous_jitter{};
    std::array<u32, 2> render_size{};
    VideoCore::ImageId depth_id{};
    VideoCore::ImageId geometry_depth{};
    VideoCore::ImageId geometry_depth_candidate{};
    struct DepthProjection {
        u64 image_uid = 0;
        std::array<float, 4> projection{};
        bool consistent = true;
    };
    std::vector<DepthProjection> gtao_projections;

    // Diablo III object-to-clip matrices of this frame and the previous one, by object key.
    struct ObjectMatrix {
        std::array<double, 16> m{};
        bool ambiguous = false; ///< the key was drawn with different matrices (copies of a mesh)
    };
    std::unordered_map<u64, ObjectMatrix> object_matrices, previous_object_matrices;
    std::array<double, 3> camera_position{}; ///< tracked camera, in the first frame's space
    u64 reference_key = 0; ///< the object whose axes and projection give the camera (kept while it agrees)
    std::array<u32, 2> frame_size{}; ///< largest render size in this frame's blocks
    bool camera_resolved = false;    ///< this frame's camera is known (scene depth copy)
    bool trace_objects = false;
    /// DW8XL: this frame's view-projection candidates (rows) and their votes.
    struct Dw8Vote {
        std::array<double, 16> vp{};
        u32 count = 0;
    };
    std::vector<Dw8Vote> dw8_votes;
    Camera Dw8Camera(const Dw8Vote& vote) const;
    std::vector<Camera> dw8_cameras, dw8_previous_cameras; ///< all candidates, this/last frame
    struct SunCamera {
        std::array<double, 9> axes{}; ///< right, up, forward
        std::array<double, 3> position{};
        bool valid = false;
    };
    /// Replaces the movement between `previous` and `current` by the sun pass's.
    void UseSunCamera();
    SunCamera dw8_sun, dw8_previous_sun;
    u32 dw8_sun_used = 0, dw8_sun_refused = 0;
    bool dw8_cut = false;
    u32 dw8_switches = 0, dw8_cuts = 0;
    std::array<float, 12> dw8_voted{}; ///< the last vote's inv_view, for dw8_switches
    bool dw8_flip_x = false, dw8_flip_y = false;
    float dw8_depth_scale = 1.0f, dw8_depth_offset = 0.0f;
    u32 trace_frames = 0;

    vk::UniqueDescriptorSetLayout desc_layout;
    vk::UniquePipelineLayout pipeline_layout;
    vk::UniquePipeline overlay_pipeline;
    vk::UniquePipeline overlay_rgb10a2_pipeline; ///< Diablo III's 10-bit frame
    /// Debug: the last two finished frames (RGBA8 packed), for the reprojection check.
    std::unique_ptr<VideoCore::Buffer> frames[2];
    u32 frame_index = 0;
};

} // namespace Vulkan
