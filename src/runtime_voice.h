/* Voices from another copy of the game (runtime_voice.c, GitHub #36). */
#ifndef SANCTUARY_RUNTIME_VOICE_H
#define SANCTUARY_RUNTIME_VOICE_H
#include <stdint.h>

enum { VOICE_NONE = 0, VOICE_INDEX, VOICE_DATA };
/* The host paths of the game's LINKDATA.IDX and LINKDATA.BIN (set before the first open). */
void runtime_voice_paths(const char *index, const char *bin);
/* What a guest file is to the overlay: VOICE_NONE (a plain file) or one of the two it serves. */
int runtime_voice_kind(const char *guest);
/* The size the game sees. */
uint64_t runtime_voice_size(int kind);
/* Reads at a position of the file the game sees; `host` is the game's own file. */
int64_t runtime_voice_pread(int kind, int host, void *buffer, uint64_t size, uint64_t offset);

#endif
