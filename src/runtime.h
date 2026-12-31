#ifndef SANCTUARY_RUNTIME_H
#define SANCTUARY_RUNTIME_H
#include <stdint.h>
#include <stddef.h>
#ifdef _WIN32
#include "compat_win.h"
/* No signals on Windows: the exception handler resumes the thread in sanctuary_longjmp
 * (gpu/shim/sanctuary_toggles.h uses the same buffer type). */
typedef sanctuary_jmp_buf sigjmp_buf;
#define sigsetjmp(buffer, save) sanctuary_setjmp(buffer)
#else
#include <setjmp.h>
#endif
/* Recovery point for speculative guest memory reads on this thread (probe.c fault handler). */
extern __thread sigjmp_buf *runtime_fault_recover;
/* Restarts the game (in-game settings menu, render resolution change). */
void runtime_restart(void);
#define ABI __attribute__((sysv_abi))
typedef void (ABI *GuestCallback)(void);
void runtime_start(uint64_t capabilities);
uintptr_t runtime_resolve(const char *name, int is_data);
void runtime_report(void);
/* sanctuary: flushes the C streams and waits until stdout's writer thread has written everything
 * to the log (probe.c); call it before _exit or TerminateProcess. */
void runtime_log_drain(void);
/* Called at the end of runtime_report (the loader adds its own counters). */
void runtime_set_report_hook(void (*hook)(void));
void runtime_finalize(void *dso);
uintptr_t runtime_mutex_resolve(const char *name);
void runtime_mutex_report(void);
uintptr_t runtime_memory_resolve(const char *name);
void runtime_memory_report(void);
int runtime_memory_is_mapped(uintptr_t address, uint64_t size);
const char *runtime_import_name(const char *name);
uintptr_t runtime_rwlock_resolve(const char *name);
void runtime_rwlock_report(void);
void runtime_set_libc_tls(const void *data, uint64_t filesz, uint64_t memsz);
void runtime_set_module_tls(uint64_t module, const void *data, uint64_t filesz, uint64_t memsz);
void runtime_set_procparam(void *param);
void **runtime_application_heap_api(void);
uintptr_t runtime_thread_resolve(const char *name);
void runtime_thread_report(void);
int32_t runtime_thread_spawn(void **out, void *(ABI *entry)(void *), void *argument, const char *name);
int32_t runtime_thread_join_handle(void *thread, void **result);
void runtime_release_module_tls(void);
uintptr_t runtime_ult_resolve(const char *name);
uintptr_t runtime_audiodec_resolve(const char *name);
void runtime_set_main_tls(const void *data, uint64_t filesz, uint64_t memsz, uint64_t align);
void runtime_thread_attach_main(void);
int32_t *runtime_errno(void);
uintptr_t runtime_sema_resolve(const char *name);
void runtime_sema_report(void);
unsigned runtime_sema_waiters(uint32_t id);
uintptr_t runtime_time_resolve(const char *name);
void runtime_content_configure(const uint32_t values[5]);
uintptr_t runtime_content_resolve(const char *name);
void runtime_content_report(void);
typedef struct { const char *name; void *function; } RuntimeExport;
#define RUNTIME_LOOKUP(table, nid) runtime_lookup(table, sizeof(table)/sizeof(*(table)), nid)
const char *runtime_symbol(const char *nid);
uintptr_t runtime_lookup(const RuntimeExport *table, size_t count, const char *nid);
uintptr_t runtime_kernel_resolve(const char *name);
uintptr_t runtime_file_resolve(const char *name);
uintptr_t runtime_services_resolve(const char *name);
uintptr_t runtime_net_resolve(const char *name);
void runtime_file_report(void);
void runtime_file_configure(const char *app0, const char *user);
int runtime_file_mount(const char *guest, const char *host);
void runtime_file_unmount(const char *guest);
int runtime_file_translate(const char *guest, char *out, size_t size);
int64_t runtime_file_open(const char *path, int flags, int mode);
int64_t runtime_file_close(int fd);
int64_t runtime_file_read(int fd, void *buffer, uint64_t size);
int64_t runtime_file_pread(int fd, void *buffer, uint64_t size, int64_t offset);
int64_t runtime_file_write(int fd, const void *buffer, uint64_t size);
int64_t runtime_file_lseek(int fd, int64_t offset, int whence);
int64_t runtime_file_stat(const char *path, void *guest_stat);
int64_t runtime_file_fstat(int fd, void *guest_stat);
int64_t runtime_file_getdents(int fd, char *buffer, uint64_t size, int64_t *base);
void runtime_thread_keys_cleanup(void);
/* Guest-visible errno values are FreeBSD's. */
int32_t runtime_guest_errno(int host_errno);
void *runtime_low_map(size_t size, int prot);
/* Windows: reserves the PS4 user address range as a placeholder (no-op elsewhere). */
void runtime_memory_reserve(void);
uintptr_t runtime_ajm_resolve(const char *name);
void runtime_ajm_report(void);
/* AjmDecMp3ParseFrame (guest layout). */
typedef struct {
    uint64_t frame_size;
    uint32_t num_channels, samples_per_channel, bitrate, sample_rate, encoder_delay, num_frames, total_samples, ofl_type;
} Mp3Frame;
typedef struct Mp3Decoder Mp3Decoder;
int runtime_mp3_parse(const unsigned char *data, uint32_t size, int parse_ofl, int layer3_only, Mp3Frame *frame);
Mp3Decoder *runtime_mp3_open(void);
void runtime_mp3_close(Mp3Decoder *decoder);
void runtime_mp3_reset(Mp3Decoder *decoder);
int runtime_mp3_decode(Mp3Decoder *decoder, const unsigned char *data, int size, float *pcm, int max_samples, int *channels);
/* Vorbis music of the Steam DLC in blocks of 1024 stereo samples (runtime_vorbis.c). */
#define RUNTIME_VORBIS_SAMPLES 1024
typedef struct VorbisBlocks VorbisBlocks;
VorbisBlocks *runtime_vorbis_open(void);
void runtime_vorbis_close(VorbisBlocks *decoder);
void runtime_vorbis_reset(VorbisBlocks *decoder);
void runtime_vorbis_decode(VorbisBlocks *decoder, const unsigned char *block, size_t size, int16_t *pcm);
uintptr_t runtime_videodec_resolve(const char *name);
uintptr_t runtime_audio_resolve(const char *name);
void runtime_audio_report(void);
uintptr_t runtime_pad_resolve(const char *name);
void runtime_pad_report(void);
size_t runtime_pad_reads(void); /* pad reads so far (hang watch) */
extern volatile int runtime_pad_opened; /* the game read the pad 30 times: it got past its start (start watch) */
/* probe --gamepad: prints one "Gamepad:" line for the first pad found (returns 1) or none (0). */
int runtime_pad_describe(void);
unsigned runtime_pad_users(void); /* bit N: user N (2..4) logged in */
void runtime_user_events(void);
unsigned runtime_pad_seated(void); /* bit N: seat N (2..4) has a gamepad, with or without its profile */
uint32_t runtime_pad_seat_device(int user); /* SDL joystick id of seat N's gamepad, 0: none */
void runtime_pad_unseat(int user); /* seat N's gamepad waits for a button press again */
void runtime_pad_set_speaker(int enable); /* DualSense USB built-in speaker HID routing (#56) */
int runtime_dialog_busy(void); /* the game's save list or text dialog is open */
/* Player profiles (runtime_profiles.c): a named save folder per seat (user 1..4). */
#define RUNTIME_PROFILE_ID_SIZE 16
#define RUNTIME_PROFILE_NAME_SIZE 17
size_t runtime_profile_clean_name(const char *in, char *out);
void runtime_profile_dir(int user, char out[RUNTIME_PROFILE_ID_SIZE]);
void runtime_profile_name(int user, char out[RUNTIME_PROFILE_NAME_SIZE]);
int runtime_profile_seat_ready(int user);
void runtime_profile_seat_left(int user);
/* A controller took seat `user`: its identity (any may be NULL; the keyboard's guid "keyboard"). */
void runtime_profile_device(int user, const char *serial, const char *path, const char *guid);
int runtime_profile_create(const char *name, char out[RUNTIME_PROFILE_ID_SIZE]);
void runtime_profile_prompts(void);
void runtime_profile_yield(void);
unsigned runtime_content_addons_ready(void); /* add-ons listed, once AppContent is up */
uintptr_t runtime_rtc_resolve(const char *name);
const char *runtime_file_user_dir(void);
void runtime_savedata_configure(const char *title);
uintptr_t runtime_savedata_resolve(const char *name);
void runtime_savedata_report(void);
/* OrbisSaveDataParam (1328 bytes) of a save directory of the current title. */
#define RUNTIME_SAVE_PARAM_SIZE 1328
int runtime_savedata_param(int32_t user, const char *dir, void *param);
int runtime_savedata_icon(int32_t user, const char *dir, char *out, size_t size);
void runtime_thread_attach_host(const char *name);
/* Offline contracts added for MediEvil and WipEout (runtime_extra.c). */
uintptr_t runtime_extra_resolve(const char *name);
void runtime_extra_report(void);
/* libSceNgs2 (src/ngs2, AnyPS5's implementation). */
uintptr_t runtime_ngs2_resolve(const char *name);
/* libSceJson2 (runtime_json.c). */
uintptr_t runtime_json_resolve(const char *name);
void runtime_json_report(void);
const char *runtime_thread_name(void *handle);
uint64_t runtime_memory_flexible_available(void);
unsigned char *runtime_image_base(void);
#endif
