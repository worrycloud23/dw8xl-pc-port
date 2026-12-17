/* Voices from another copy of the game (runtime_voice.c, GitHub #36). */
#ifndef SANCTUARY_RUNTIME_VOICE_H
#define SANCTUARY_RUNTIME_VOICE_H
#include <stdint.h>

enum { VOICE_NONE = 0 };
/* The host paths of the game's LINKDATA<pack>.IDX and .BIN, pack 0-3 (LINKDATA, LINKDATA1..3), set
 * before the first open. */
void runtime_voice_paths(unsigned pack, const char *index, const char *bin);
/* What a guest file is to the overlay: VOICE_NONE (a plain file) or a file it serves. */
int runtime_voice_kind(const char *guest);
/* The size the game sees. */
uint64_t runtime_voice_size(int kind);
/* Reads at a position of the file the game sees; `host` is the game's own file. */
int64_t runtime_voice_pread(int kind, int host, void *buffer, uint64_t size, uint64_t offset);
/* GitHub #36: `rest` is a guest path under /app0 ("/movie/000.mp4"). 1 and the host path of the
 * movie of that name under SANCTUARY_VOICE_DIR/movie when there is one. */
#include <stddef.h>
int runtime_voice_movie(const char *rest, char *out, size_t size);

#endif
