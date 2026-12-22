# FSR 3 in Dynasty Warriors 8: Xtreme Legends

The runtime's FSR 3.1 path (`gpu/shadps4/video_core/renderer_vulkan/vk_temporal_upscaler.cpp`, the
portable FidelityFX build in `gpu/third_party/fsr-vulkan`) came from SanctuaryPort, which hooked it
into Diablo III's frame. The game profile sets `SANCTUARY_SCENE_LAYOUT=dw8xl`, which switches the
hooks to this game's frame (found with the launcher's F11 frame captures).

## The game's frame (1920x1080)

| Step | Targets | Notes |
|---|---|---|
| Shadow maps | D32S8 2048x4096 | light cameras; not jittered |
| Sky | RGBA16F + scene depth | depth is cleared again by the G-buffer pass |
| G-buffer | 3x RGBA8 + scene depth D32S8 | `gbuffer_draw`: the camera votes come from here |
| Lighting | 2x RGBA16F | light volumes, jittered with the scene |
| Material pass | **scene color** RGBA16F + scene depth | the geometry again (light pre-pass) |
| Second layer, effects | RGBA16F | effects blend into the scene color |
| Post chain | starts with a 480x270 downsample | **FSR 3 runs here** (`RunBeforePost`) |
| Tonemap | display buffer (RGBA8 sRGB) | |
| HUD | display buffer, vertex shader `0c2125dfca8dd184` | not jittered (after the upscale) |

## Camera

There is no per-frame camera constant buffer. Every G-buffer draw's vertex constants hold the
object-to-clip matrix (16 floats, by columns) followed by the object-to-world rows (12 floats), at an
offset that depends on the shader. `CameraMotion::OnDw8Constants` finds that pair, computes the
view-projection `clip * inverse(world)` and votes; the most common one is the frame's camera
(`ResolveDw8Camera`; a few objects disagree). Projection: right-handed, clip w = -view z, depth 0..1.

The world matrices are not all in one space: the votes hold the same camera in several spaces, from
140 to tens of thousands of units apart. Each candidate is therefore paired with last frame's nearest
one, and the camera movement most votes agree on is used. No pair at all is a camera cut: the
upscaler and frame generation start a new history.

## Status

- FSR 3 as anti-aliasing at 1920x1080 with camera motion vectors: in testing.
- DLSS Super Resolution through the same inputs (optional DLLs, see BUILDING.md).
- Frame generation: HUD-less copy before the first HUD draw. A window smaller than 1920x1080 keeps
  1920x1080 frames (FSR 3 needs frames at least the image size) and scales them into the window.
- Object motion vectors: per-vertex history of the G-buffer draws. Soldiers of one kind are identical draws
  whose order changes, so they are matched to last frame's nearest one by world position (the translation
  after the clip matrix in the vertex constants: world matrix of rigid models, first bone of skinned ones;
  `CameraMotion::Dw8ObjectPosition`, `Motion::History::Prepare`). Launcher option, on by default.
- Menu option "Anti-alias effects" (experimental): jitters blended effects too (glows on characters).
- F11 captures with the launcher's diagnostics run from one submitted flip to the next
  (`SANCTUARY_CAPTURE_BY_FLIP=1`): the HUD writes the display buffer in many passes.
- Rendering below 1080p: not done yet.
