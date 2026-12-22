/* C interface of the GPU library (gpu/): shadPS4's Liverpool/Vulkan video core,
 * GnmDriver, VideoOut and kernel event queues, adapted to the native loader. */
#ifndef SANCTUARYGPU_H
#define SANCTUARYGPU_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct {
    const char *title;          /* window title */
    const char *serial;         /* CUSA id, names the pipeline cache */
    const char *user_dir;       /* pipeline cache/logs directory */
    uint32_t sdk_version;       /* from the eboot's procparam */
    uint32_t psf_attributes;    /* param.sfo ATTRIBUTE */
    int32_t width, height;      /* initial window size */
} SanctuaryGpuConfig;
/* Registers kernel event queues (needed with or without graphics). */
void sanctuarygpu_register_kernel(void);
/* The calling thread prefers the performance cores of a hybrid CPU (SANCTUARY_PREFER_PCORES=1). */
void sanctuarygpu_prefer_performance_cores(const char *name);
/* Creates window, Vulkan device, presenter and GPU command processor. */
int sanctuarygpu_init(const SanctuaryGpuConfig *config);
/* Function for an imported NID ("NID#lib#mod"), or 0 when the GPU library does not provide it. */
uintptr_t sanctuarygpu_resolve(const char *scoped_nid);
/* Called first by the loader's SIGSEGV handler: 1 when a GPU page-tracking fault was handled. */
int sanctuarygpu_handle_fault(void *ucontext, void *address);
/* SANCTUARY_WRITE_LOG=1: prints the logged GPU-side writes to guest memory near the fault. */
void sanctuarygpu_dump_guest_writes(void *ucontext);
/* Keyboard text entry through the game window (IME dialog). begin returns 0 when
 * no window exists; poll returns 0 typing, 1 confirmed, 2 cancelled (UTF-8 text). */
int sanctuarygpu_text_input_begin(const char *initial_utf8, const char *prompt_utf8);
int sanctuarygpu_text_input_poll(char *out_utf8, uint64_t size);
/* A list for the player to choose from, drawn over the game (save list). images: a PNG path per
 * item drawn beside it (NULL array or entry: none). begin: 0 when no window exists.
 * poll: -1 while open, -2 cancelled, else the chosen index. */
int sanctuarygpu_choice_begin(const char *title, const char *const *items, const char *const *images, int count, int focus);
int sanctuarygpu_choice_poll(void);
/* After begin: only this gamepad (SDL joystick id) and the keyboard answer the list, and the
 * game's input is not held while it is open (a joining player chooses; the others play on).
 * 0: any input, the game held (the default of every begin). */
void sanctuarygpu_choice_set_owner(uint32_t joystick_id);
/* Closes the list as cancelled (its owner's gamepad left). */
void sanctuarygpu_choice_end(void);
/* After text_input_begin: only this gamepad's Cross/Circle (and the keyboard) finish the text. */
void sanctuarygpu_text_input_set_owner(uint32_t joystick_id);
/* libScePngDec: PNG data decoded to RGBA8 rows `pitch` bytes apart in out (out_size bytes).
 * 1 with the size in width/height; 0 when the data is not a PNG or out is too small. */
int sanctuarygpu_png_decode(const void *png, uint64_t size, void *out, uint64_t out_size, uint32_t pitch,
                       uint32_t *width, uint32_t *height);
/* 1 while the in-game settings menu is open: the game's pad input is held neutral. */
int sanctuarygpu_overlay_captures_input(void);
/* The game's flips (frames handed to VideoOut) so far: the hang watch in src/probe.c. */
unsigned long long sanctuarygpu_flips(void);
/* Controller vibration strength set in the menu, 0 (off) to 100 (the game's own). */
int sanctuarygpu_vibration_percent(void);
/* GitHub #47: 1 = OPTIONS and the touchpad click never reach the game together. */
int sanctuarygpu_block_title_combo(void);
/* GitHub #26: controller speaker volume in percent; 0 keeps those sounds on the PC. */
int sanctuarygpu_pad_speaker_percent(void);
/* The video decoder handed the game a picture: a cutscene is on screen (the presenter draws
 * black bars outside its 16:9 picture when the render resolution is not 16:9). */
void sanctuarygpu_movie_picture(void);
/* Saves the game's next frame to the screenshots folder, as F12 does. */
void sanctuarygpu_request_screenshot(void);
/* A short message in the lower right corner for a few seconds (a trophy unlock). */
void sanctuarygpu_notice(const char *utf8);
/* Mouse movement in px that counts as one step of a stick prompt, set in the menu. */
int sanctuarygpu_mouse_prompt_distance(void);
/* The pause key (touchpad right) was pressed: it lets go of the mouse lock, or takes it back. */
void sanctuarygpu_mouse_pause_key(void);
/* L2 aim with the mouse, set in the menu: 0 relative (follows movement), 1 absolute. */
int sanctuarygpu_mouse_aim_style(void);
/* L2 aim sensitivity in percent (10 to 200), set in the menu; also the mouse camera's. */
int sanctuarygpu_mouse_aim_sensitivity(void);
/* Mouse movement turns the camera (the right stick), set in the menu or the launcher. */
int sanctuarygpu_mouse_camera(void);
/* The game window has the mouse (locked, relative mode): gpu/shim/window.cpp. */
int sanctuarygpu_mouse_held(void);
/* Number of symbols registered by the vendored libraries (diagnostics). */
unsigned sanctuarygpu_symbol_count(void);
#ifdef __cplusplus
}
#endif
#endif
