// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <array>
#include <memory>
#include <optional>
#include <functional>
#include <unordered_map>
#include <unordered_set>
#include "video_core/renderer_vulkan/scene_resolution.h"
#include "video_core/texture_cache/image.h"

namespace VideoCore { class TextureCache; }
namespace Vulkan {
class Instance;
class Runtime;
class Scheduler;

// Raster-size proxies of the guest's scene targets (SceneResolution::Geometry), with the
// guest-size images retained for unmodified guest compute, integer texture loads, copies and
// CPU readbacks. All native access passes Runtime::Transit.
class SceneTargets {
public:
    SceneTargets(const Instance&, Scheduler&, Runtime&, VideoCore::TextureCache&);
    using Lookup = std::function<VideoCore::Image*(VideoCore::ImageId, u64)>;
    /// `guest`: the guest frame size (SceneResolution::GuestFromEnvironment in the game).
    SceneTargets(const Instance&, Scheduler&, Runtime&, Lookup,
                 SceneResolution::Size guest = SceneResolution::GuestFromEnvironment());
    ~SceneTargets();
    /// Sets the raster sizes (SceneResolution::RasterSize) of the scene stage and of the post
    /// stage (docs/RESOLUTION.md); proxies are recreated when they change.
    bool SetSize(SceneResolution::Size scene, SceneResolution::Size post);
    bool SetSize(SceneResolution::Size raster) { return SetSize(raster, raster); }
    /// The frame's stages. The scene is drawn at the scene raster (a preset's render size); from
    /// the upscaler's pass before the post chain on (EnterPost), the post chain, the display
    /// buffer and the HUD at the post raster (the output's). One stage when both are the same.
    void EnterScene() { SetStage(false); }
    void EnterPost() { SetStage(true); }
    /// Copies the scene stage's proxy of `id` up to the post stage's proxy (linear for
    /// filterable color formats) when the post stage has a larger raster size.
    void PromoteToPost(VideoCore::ImageId id);
    [[nodiscard]] bool InPost() const { return post_stage; }
    /// The raster size of the current stage: of the proxies of guest-size targets.
    SceneResolution::Size Size() const { return Geometry().raster; }
    /// The current stage's geometry (the scene stage's for a post stage at the guest size).
    const SceneResolution::Geometry& Geometry() const { return stages[Index()]; }
    /// The post stage's geometry (the upscaler's output size).
    const SceneResolution::Geometry& PostGeometry() const { return stages[1]; }
    /// Guest-size targets are drawn into proxies (the raster size differs from the guest's).
    bool Redirected() const { return Geometry().Redirected(); }
    /// A proxy can stand in for the image: a guest-size scene target or, scaled by the same
    /// factor, a half-size one (toggle SceneHalfRes).
    bool Eligible(const VideoCore::Image&) const;
    /// Eligible at the guest frame size: the upscaler's inputs, the scene start.
    bool EligibleScene(const VideoCore::Image&) const;
    /// The proxy size of an eligible image: the raster size divided like the guest size.
    SceneResolution::Size ProxySize(const VideoCore::Image&, u32 level = 0) const;
    /// 1 for a guest-size image, 2 for a half-size one, else 0 (in the current stage).
    u32 Divisor(const VideoCore::Image&) const;
    struct Target {
        vk::Image image;
        vk::ImageView view;
        vk::ImageLayout layout;
        vk::ImageUsageFlags usage;
        vk::Extent2D extent{}; ///< of the proxy
    };
    /// `feedback`: the draw also samples this proxy (FeedbackProxy): keep the feedback layout.
    /// `fill` false: the pass clears all of it (no copy of the newest content first).
    Target Attachment(VideoCore::ImageId, const VideoCore::ImageViewInfo&,
                      bool contents_may_change = true, bool feedback = false, bool fill = true);
    /// The proxy of a color target the draw also samples (a feedback loop, e.g. distortion
    /// effects), in the layout for both uses; nullopt when the native image is current.
    /// Always records a barrier: earlier draws' writes become visible to this draw's reads.
    /// `copy_epoch` (not ~0): the returned target is a per-entry copy of the proxy, taken once
    /// per epoch, while the draw still renders into the proxy (BeginRenderingFull's feedback
    /// proxy). AMD without the feedback loop layout cannot sample the proxy it draws (#37).
    std::optional<Target> FeedbackProxy(const VideoCore::Image& image,
                                        const VideoCore::ImageViewInfo& info,
                                        u64 copy_epoch,
                                        vk::PipelineStageFlags2 reader);
    /// After FeedbackProxy, when the draw went native after all: the proxy (still holding the
    /// content before the draw) is put back in the layout its descriptor was written with.
    void KeepFeedback(const VideoCore::Image& image, u32 level);
    vk::ImageLayout FeedbackLayout() const;
    Target Read(VideoCore::ImageId, const VideoCore::ImageViewInfo&,
                vk::PipelineStageFlags2 = vk::PipelineStageFlagBits2::eComputeShader,
                vk::AccessFlags2 = vk::AccessFlagBits2::eShaderRead);
    /// The post stage's proxy of a guest-size image for a compute write (the upscaler's result
    /// into the scene color), current and in the general layout; the scene stage's proxy is out
    /// of date after it.
    /// `fill` false: the caller writes all of it (no copy of the scene stage's content first).
    Target PostWrite(VideoCore::ImageId, const VideoCore::ImageViewInfo&, bool fill = true);
    /// The upscaler's scene color (SceneColorKeepsProxy).
    void SetSceneColor(VideoCore::ImageId id) { scene_color = id; }
    /// A guest copy of a depth target into a 32-bit float color image of the same size (DW8XL:
    /// the scene depth into its linear-depth target, a compute copy) done between this stage's
    /// proxies, the depth not resolved to the guest size first. False (nothing done) when the
    /// depth's proxy does not hold its newest content or the color image cannot be proxied.
    bool CopyDepthToColor(VideoCore::ImageId depth, VideoCore::ImageId color);
    /// The proxy holding the newest content of a display buffer, when it is larger than the
    /// guest image (the presenter shows it instead), else nullopt.
    std::optional<Target> DisplayProxy(const VideoCore::Image& image,
                                       const VideoCore::ImageViewInfo& info);
    void NativeAccess(VideoCore::Image&, vk::AccessFlags2);
    /// A native pass about to overwrite all of `image` (a full depth and stencil clear): its
    /// proxies' content is dropped instead of being resolved first.
    void Discard(VideoCore::Image&);
    /// The proxy of `image` for sampling when it holds the current content (else nullopt: the
    /// native image is current). Transitions only after other use (attachment, copy).
    /// Mipmapped targets have one proxy per level: views of one level only.
    std::optional<Target> SampleProxy(const VideoCore::Image& image,
                                      const VideoCore::ImageViewInfo& info);
    /// Whether SampleProxy would return the proxy of `image` for these levels.
    [[nodiscard]] bool ProxyCurrent(const VideoCore::Image& image, u32 level = 0,
                                    u32 levels = 1) const;
    /// SampleProxy for a view obtained before (valid while Generation() is unchanged): the
    /// layout to sample it in.
    vk::ImageLayout PrepareSample(const VideoCore::Image& image, u32 level = 0);
    /// Changes when proxies and their views are destroyed (SetSize) and when the stage changes
    /// the proxies guest images stand for (views obtained before belong to the other stage).
    [[nodiscard]] u64 Generation() const noexcept {
        return generation;
    }
    /// Whether NativeAccess has work for this image (a reduced-size proxy exists).
    [[nodiscard]] bool Tracks(u64 image_uid) const {
        return !copying && tracked.contains(image_uid);
    }
    void ResolveAll();
    /// Drops the proxies of guest images the texture cache deleted (destroyed once the GPU is
    /// done with them). SetSize calls it each frame.
    void ReleaseDeleted();
    bool debug = false; ///< SANCTUARY_SCENE_DEBUG frame: print resolves and fills
    VideoCore::ImageId scene_color{};
private:
    struct Entry {
        VideoCore::ImageId source{};
        u64 uid = 0;
        u32 level = 0; ///< mip level of the native image this proxy stands for
        u32 stage = 0; ///< index into `stages`
        VideoCore::UniqueImage image;
        std::vector<std::pair<VideoCore::ImageViewInfo, vk::UniqueImageView>> views;
        vk::ImageLayout layout = vk::ImageLayout::eUndefined;
        SceneResolution::Coherence state;
        /// sanctuary (GitHub #37): proxy-sized copy sampled while the proxy is drawn, taken
        /// once per FeedbackEpoch (AMD, no feedback loop layout); released with the entry.
        VideoCore::UniqueImage copy;
        std::vector<std::pair<VideoCore::ImageViewInfo, vk::UniqueImageView>> copy_views;
        vk::ImageLayout copy_layout = vk::ImageLayout::eUndefined;
        u64 copy_epoch = ~u64(0);
    };
    static constexpr u64 Key(u64 uid, u32 level, u32 stage) {
        return uid << 5 | level << 1 | stage;
    }
    /// Index into `stages` of the post stage's proxies: its own when its raster differs from the
    /// scene's and from the guest's. A post stage at the guest size has no proxies: lookups stay
    /// with the scene stage's (current only until a native write), as with one stage.
    [[nodiscard]] u32 PostIndex() const {
        return stages[1].raster != stages[0].raster && stages[1].Redirected() ? 1u : 0u;
    }
    [[nodiscard]] u32 Index() const {
        return post_stage ? PostIndex() : 0u;
    }
    void SetStage(bool post);
    /// The proxy of the current stage (`stage` given: of that stage), filled when not current.
    Entry& Get(VideoCore::ImageId, u32 level = 0);
    /// `fill` false: the caller overwrites all of it (no copy from the newest content).
    Entry& GetAt(VideoCore::ImageId, u32 level, u32 stage, bool fill = true);
    /// The same level's proxy of the other stage, or null.
    Entry* Sibling(const Entry&);
    /// Makes `e` current: from the other stage's proxy when that one holds the newest content,
    /// else from the native image.
    void Fill(Entry& e, VideoCore::Image& original);
    /// After a write to `e`: the other stage's proxy is out of date.
    void Written(Entry& e);
    Target MakeTarget(Entry& e, const VideoCore::Image& original, const VideoCore::ImageViewInfo&);
    vk::ImageView View(Entry&, const VideoCore::Image&, const VideoCore::ImageViewInfo&);
    void Copy(Entry&, VideoCore::Image&, bool to_native);
    /// Proxy to proxy of the other stage (blittable formats).
    void CopyProxy(Entry& from, Entry& to, const VideoCore::Image& original);
    // Depth/stencil formats without blit support (D32S8 on RADV) are resampled by a
    // fullscreen draw writing gl_FragDepth and, with stencil export, the stencil value.
    vk::FormatFeatureFlags Features(vk::Format) const;
    bool Blittable(vk::Format) const;
    bool ShaderResampled(const VideoCore::Image&) const;
    void Resample(vk::Image src, vk::Image dst, const VideoCore::Image& original,
                  vk::Extent2D dst_size);
    vk::Pipeline ResamplePipeline(vk::Format, bool stencil);
    void CreateResampleResources();
    void Transition(Entry&, vk::ImageAspectFlags, vk::ImageLayout,
                    vk::PipelineStageFlags2, vk::AccessFlags2);
    void TransitionImage(vk::Image, vk::ImageLayout&, vk::ImageAspectFlags, vk::ImageLayout,
                         vk::PipelineStageFlags2, vk::AccessFlags2,
                         vk::PipelineStageFlags2 src_stages =
                             vk::PipelineStageFlagBits2::eAllCommands,
                         vk::AccessFlags2 src_access = vk::AccessFlagBits2::eMemoryRead |
                                                       vk::AccessFlagBits2::eMemoryWrite);
    vk::ImageView CopyView(Entry&, const VideoCore::ImageViewInfo&);
    const Instance& instance;
    Scheduler& scheduler;
    Runtime& runtime;
    Lookup lookup;
    std::array<SceneResolution::Geometry, 2> stages; ///< scene, post
    bool post_stage = false;
    std::unordered_map<u64, std::unique_ptr<Entry>> entries; ///< by Key(uid, level)
    std::unordered_set<u64> tracked; ///< uids with proxies
    bool copying = false;
    bool force_stencil_bits = false; ///< test the portable resampler on any driver
    u64 generation = 0;
    mutable std::unordered_map<vk::Format, vk::FormatFeatureFlags> format_features;
    mutable std::array<vk::FormatFeatureFlags, 256> format_table{};
    mutable std::array<bool, 256> format_known{};
    std::array<std::pair<u64, Entry*>, 8> recent{}; ///< last entries by Key
    u32 recent_next = 0;
    vk::UniqueShaderModule fs_tri_vert, depth_frag, depth_stencil_frag, stencil_bits_frag;
    vk::UniqueDescriptorSetLayout resample_set_layout;
    vk::UniquePipelineLayout resample_layout;
    std::vector<std::pair<std::pair<vk::Format, bool>, vk::UniquePipeline>> resample_pipelines;
    /// depth_copy.comp for CopyDepthToColor (made on first use).
    vk::UniqueDescriptorSetLayout depth_copy_set_layout;
    vk::UniquePipelineLayout depth_copy_layout;
    vk::UniquePipeline depth_copy_pipeline;
};
} // namespace Vulkan
