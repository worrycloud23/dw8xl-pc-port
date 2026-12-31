/* A correction to one of the game's models as it is read (runtime_model.c, GitHub #32). */
#ifndef SANCTUARY_RUNTIME_MODEL_H
#define SANCTUARY_RUNTIME_MODEL_H
#include <stdint.h>

/* The files with the model: the game's LINKDATA1.BIN and the 1.04 update's own copy. */
enum { MODEL_NONE = 0, MODEL_ARCHIVE, MODEL_UPDATE };
/* Once for each file, before its first read: the host's LINKDATA1.IDX (-1 for the update) and the file. */
void runtime_model_init(int file, int index, int bin);
/* After `size` bytes at `offset` of the file were read into `buffer`. */
void runtime_model_read(int file, void *buffer, uint64_t size, uint64_t offset);

#endif
