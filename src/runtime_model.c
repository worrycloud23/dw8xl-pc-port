/* Lu Lingqi's forehead jewel (GitHub #32). In her model the 60 vertices of the jewel follow the neck
 * by 9-16 %, the plate behind it only the head. When she turns her head by more than about 38 degrees
 * (the close-up of her ground musou) the jewel sinks into the plate. The model is in LINKDATA1
 * (entries 7602 and 7603) and again in the 1.04 update (PATCH/DATA/U081_Ryoreiki_00.bin.gz), which the
 * game uses instead. The files are not changed: reads return the model's first chunk with the jewel on
 * the head bone alone. SANCTUARY_JEWEL_FIX=0: the model as it is.
 * An entry, and a file of the update, is a table (u32 chunk size, chunk count, unpacked size, the stored
 * size of each chunk) and its chunks at multiples of 0x80, each a u32 (bytes of the stream) and a zlib
 * stream. The new stream takes the place of the old one, so it must not be longer: zlib at its highest
 * level, as the game's own streams are (miniz packs a little worse and does not fit). */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "runtime.h"
#include "runtime_model.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <zlib.h>

enum { MODELS=3, CHUNK=0x40000, FIRST_VERTEX=189380, VERTICES=60, STRIDE=64, HEAD=12, NECK=9 };
static const struct { int file; unsigned entry; const char *name; } models[MODELS]={
    {MODEL_ARCHIVE,7602,"LINKDATA1 7602"}, {MODEL_ARCHIVE,7603,"LINKDATA1 7603"}, {MODEL_UPDATE,0,"the update's U081_Ryoreiki_00"}};
typedef struct { uint64_t at; uint32_t size; unsigned char *bytes; int seen; } Patch;
static Patch patches[MODELS];

static int read_at(int fd,void *buffer,uint64_t size,uint64_t offset) {
    return pread(fd,buffer,size,(int64_t)offset)==(ssize_t)size;
}
/* The jewel's vertices: position, three weights (the fourth is the rest), four bones. */
static int fix_vertices(unsigned char *chunk) {
    for (unsigned i=0;i<VERTICES;++i) {
        const unsigned char *v=chunk+FIRST_VERTEX+i*STRIDE;
        float f[6];
        memcpy(f,v,sizeof(f));
        if (!(f[0]>-1.2f && f[0]<1.2f && f[1]>162.f && f[1]<165.f && f[2]>12.8f && f[2]<14.1f)) return 0;
        if (!(f[3]>.8f && f[3]<.95f && f[3]+f[4]>.999f && f[3]+f[4]<1.001f && f[5]==0.f)) return 0;
        if (v[24]!=HEAD || v[25]!=NECK) return 0;
    }
    static const float head_only[3]={1.f,0.f,0.f};
    for (unsigned i=0;i<VERTICES;++i) memcpy(chunk+FIRST_VERTEX+i*STRIDE+12,head_only,sizeof(head_only));
    return 1;
}
/* NULL, or why the model stays as it is. index: of the archive; -1: the file is a single entry. */
static const char *make_patch(int index,int bin,unsigned entry,Patch *patch) {
    uint64_t record[4]={0,0,0,1};   /* offset, size, stored size, flags */
    uint32_t table[4], length;   /* chunk size, chunks, unpacked size, stored size of the first chunk */
    if (index>=0 && !read_at(index,record,sizeof(record),(uint64_t)entry*sizeof(record))) return "not in the index";
    if (record[3]!=1 || !read_at(bin,table,sizeof(table),record[0])) return "another kind of entry";
    if (table[0]!=CHUNK || !table[1] || table[1]>4096 || table[3]<64 || table[3]>CHUNK) return "another kind of entry";
    const uint64_t at=record[0]+((12+4*(uint64_t)table[1]+127)&~(uint64_t)127);
    if (!read_at(bin,&length,sizeof(length),at) || length+4!=table[3]) return "another kind of entry";
    unsigned char *packed=calloc(1,length), *chunk=malloc(CHUNK);
    const char *problem=NULL;
    uLongf size=CHUNK, room=length;
    if (!packed || !chunk) problem="out of memory";
    else if (!read_at(bin,packed,length,at+4) || uncompress(chunk,&size,packed,length)!=Z_OK || size!=CHUNK)
        problem="its first chunk cannot be unpacked";
    else if (!fix_vertices(chunk)) problem="another model";
    else {
        memset(packed,0,length);   /* zeros after the end of the shorter stream */
        if (compress2(packed,&room,chunk,CHUNK,Z_BEST_COMPRESSION)!=Z_OK) problem="the changed chunk does not fit";
    }
    free(chunk);
    if (problem) { free(packed); return problem; }
    *patch=(Patch){at+4,length,packed,0};
    return NULL;
}
void runtime_model_init(int file,int index,int bin) {
    const char *off=getenv("SANCTUARY_JEWEL_FIX");
    if (off && off[0]=='0') return;
    for (unsigned i=0;i<MODELS;++i) {
        if (models[i].file!=file) continue;
        const char *problem=make_patch(index,bin,models[i].entry,&patches[i]);
        if (problem) printf("Runtime: %s stays as it is, no jewel fix (#32): %s\n",models[i].name,problem);
        else printf("Runtime: %s: the jewel follows the head only (#32)\n",models[i].name);
    }
}
void runtime_model_read(int file,void *buffer,uint64_t size,uint64_t offset) {
    for (unsigned i=0;i<MODELS;++i) {
        Patch *p=&patches[i];
        if (models[i].file!=file || !p->bytes || offset>=p->at+p->size || offset+size<=p->at) continue;
        const uint64_t from=offset>p->at ? offset : p->at;
        const uint64_t to=offset+size<p->at+p->size ? offset+size : p->at+p->size;
        memcpy((unsigned char *)buffer+(from-offset),p->bytes+(from-p->at),(size_t)(to-from));
        if (!__atomic_exchange_n(&p->seen,1,__ATOMIC_RELAXED)) printf("Runtime: the game reads %s with the jewel fix\n",models[i].name);
    }
}
