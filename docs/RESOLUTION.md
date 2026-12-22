# Frame sizes: guest, raster, output

How the runtime decides what size each part of a frame is drawn at, for 16:9, ultrawide
(21:9, 32:9) and 16:10 (beta), at any output size. The arithmetic is in
`gpu/shadps4/video_core/renderer_vulkan/scene_resolution.h` (pure functions, tested by
`tests/test_scene_geometry.cpp`); everything else reads its sizes from there instead of using
1920 and 1080 itself.

## The four sizes

| Size | What it is | Where it comes from |
|---|---|---|
| **Canvas** | The game's 2D coordinate space: viewports, HUD, menus. Always 1920x1080. | `SceneResolution::Canvas` |
| **Guest frame** | The size the game allocates its scene targets at. 1920x1080, W x 1080 with the ultrawide patch (2560 for 21:9, 3840 for 32:9), or 1920x1200 with the 16:10 patch. | `SANCTUARY_WIDE_VIEWPORT=1920:W` / `SANCTUARY_TALL_VIEWPORT=1080:1200` (run.py), `GuestFromEnvironment` |
| **Output** | The size the player chose (launcher / in-game menu, `output_res`). 1920x1080 means "native": the guest frame's own size. | `EffectiveOutput` |
| **Raster** | The size the host actually draws the guest-size targets at (scene proxies). | `RasterSize(guest, output, preset)` |

The raster size is the largest size of the guest's aspect ratio that fits the output, divided by
the upscaler preset (`PresetScale`: native 1, ultra quality 1.3, quality 1.5, balanced 1.7,
performance 2, ultra performance 3; launcher and in-game menu, `dw8xl.ini preset`). When the output's aspect ratio differs from the guest's,
the presenter adds bars. Examples:

| Guest | Output | Preset | Raster |
|---|---|---|---|
| 1920x1080 | 1920x1080 | native | 1920x1080 (no proxies) |
| 1920x1080 | 3840x2160 | native | 3840x2160 |
| 1920x1080 | 1920x1080 | quality | 1280x720 |
| 2560x1080 | native | native | 2560x1080 (no proxies) |
| 2560x1080 | 3440x1440 | native | 3412x1440 (14-pixel bars left and right) |
| 3840x1080 | 5120x1440 | native | 5120x1440 |

## Two stages: scene and post

With an upscaler preset the frame has two raster sizes (`SceneTargets::SetSize(scene, post)`,
set by `TemporalUpscaler::OnFrameStart`):

- **Scene stage**: `RasterSize(guest, output, preset)`, from the frame start through the
  G-buffer, lighting and effects.
- **Post stage**: `OutputFrame(guest, output)` = `RasterSize(guest, output, 0)`. DW8XL's
  upscaler pass before the post chain (`TemporalUpscaler::RunBeforePost`) upscales the scene
  color from the scene raster to this size and writes it into the scene color's post-stage proxy
  (`SceneTargets::PostWrite`); then `EnterPost` switches the stage, and the post chain, the
  display buffer and the HUD are drawn at the output's size.

| Guest | Output | Preset | Scene stage | Post stage |
|---|---|---|---|---|
| 1920x1080 | 1920x1080 | quality | 1280x720 | 1920x1080 (guest images, no proxies) |
| 1920x1080 | 3840x2160 | native (DLAA / native AA) | 3840x2160 | the same proxies |
| 1920x1080 | 3840x2160 | quality | 2560x1440 | 3840x2160 |
| 2560x1080 | 3440x1440 | quality | 2276x960 | 3412x1440 |

Each guest image has at most one proxy per stage and level (`Key(uid, level, stage)`), and at
most one of them is newer than the guest image: a write to one makes the other out of date
(`Written`). A proxy that is not current is filled from the other stage's when that one is newer
(a nearest blit, `CopyProxy`; formats that cannot be blitted go through the guest image), else
from the guest image. The stage changes `Generation()`, since views handed out before belong to
the other stage's proxies. A post stage at the guest size has no proxies of its own: the post
chain is drawn into the guest images, as without an output above the guest frame.

Without an upscaler dispatch (upscaler off, no camera, a failed provider) the frame stays in the
scene stage: the post chain is drawn at the scene raster (no preset: the output's) or, after a
pass that found no camera, into the guest images.

Frame generation works at every output size: it takes the depth from the scene stage's proxy and
the HUD-less frame from the display buffer's post-stage proxy (`Rasterizer::NoteDisplayDraw`).

## Redirected draws

When the raster size differs from the guest frame (`Geometry::Redirected`), `SceneTargets`
gives every guest-size target, and every half-size one (the game's post chain), a proxy image at
the raster size (half of it). Draws into them are redirected:

- Viewports and scissors are multiplied by `Geometry::Scale()` = raster / guest per axis.
- The shaders' `FragCoord` is converted back to guest pixels: the runtime pushes
  `Geometry::Pushed()` = raster x canvas / guest (`PushData::scene_size`), and the translated
  shader multiplies by canvas / pushed (`emit_spirv_context_get_set.cpp`). The shader only knows
  the canvas size, so the pushed value carries the guest size too.
- Half-size targets keep the full size's factor, so the same pushed value works for them.

For the factor to be exact, the raster width is a multiple of `Granularity(guest, canvas)`:
guest / gcd(guest, 1920), and even (half-size proxies). That is 2 for 1920 and 3840, 4 for 2560.
The height's step is 2.

Native accesses (compute, copies, CPU readbacks, texel loads) still see the guest-size images:
`SceneTargets` resolves the proxy into them when needed (`Coherence`).

## The ultrawide patch

The DW8XL patch makes the game allocate W x 1080 targets but leaves its 16:9 viewports. The
rasterizer (`WideViewport`, in `UpdateViewportScissorState`) stretches scene draws to the full
width and keeps 2D draws (HUD, menus, movies) at 1920 wide, centered. Those decisions are made in
guest pixels; with proxies, the resulting viewport is then scaled like any other.

## The output setting

`dw8xl.ini output_res=<W>x<H>` (`SanctuarySettings::output_size`, any size 320..16384 per side;
the in-game change applies live). The launcher offers per aspect ratio:

| Aspect (`render_resolution`) | `output_res` choices |
|---|---|
| 16:9 (`native`) | 1920x1080 (native), 2560x1440, 3840x2160 |
| 21:9 (`2560x1080`) | 2560x1080 (native), 3440x1440, 5120x2160 |
| 32:9 (`3840x1080`) | 3840x1080 (native), 5120x1440 |
| 16:10 (`1920x1200`, beta) | 1920x1200 (native) |

1920x1080 means native for every aspect ratio (older launchers stored it with the ultrawide
sizes). A size of another aspect ratio works too: the raster keeps the guest's aspect ratio and
the presenter adds bars.

## 16:10 (beta)

The resolution patch with `tall_height` also writes the 1080-line heights next to the widths:
the scene targets are 1920x1200 and the cameras get the 16:10 aspect. The game keeps its 2D in
the 1080 lines of the canvas but projects it with the patched 1200 (its HUD would hug the top),
so the rasterizer (`TallViewport`, vk_rasterizer.cpp) places it:

- Menus and other 2D: centered (60 lines above and below).
- Battle HUD on the display (`Dw8SpriteSpan`: the vertical extent of each draw's vertices): a
  draw entirely above the middle keeps to the top of the screen, one entirely below line 640
  to the bottom, one between stays centered (an element is never split). Sprites projected from
  the scene (health bars over officers) draw before the game clears depth for its HUD
  (`DB_RENDER_CONTROL` 0) and stay where they are. `SANCTUARY_TALL_EDGES=0` centers the HUD too.
- The loading panel (RGBA16F layers): the patched game lays it out in 1200 lines itself.

## Where the sizes are used

| Place | Uses |
|---|---|
| `SceneTargets` (`vk_scene_resolution.cpp`) | which targets get proxies (`Divisor`), proxy sizes |
| `TemporalUpscaler::OnFrameStart` | sets both stages' raster sizes each frame (output or preset changed), enters the scene stage |
| `TemporalUpscaler::RunBeforePost` / `Run` | upscales scene raster -> post raster, enters the post stage |
| `TemporalUpscaler::Scaled` | `OutputFrame` differs from the guest frame |
| `TemporalUpscaler::SceneMipBias` | texture LOD bias of scene materials, log2(scene raster / output frame) |
| `Rasterizer` | G-buffer detection (guest-size depth), post chain start (`BelowGuest`), viewport scale, pushed size |
| `Presenter` | shows the display buffer's newest proxy when it is larger than the guest frame (`DisplayProxy`) |
| `UiComposition` | canvas-relative HUD scaling |
