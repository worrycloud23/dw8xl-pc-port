/* Voices from another copy of the game (GitHub #36). SANCTUARY_VOICE_DIR: a folder holding the
 * LINKDATA.IDX and LINKDATA.BIN of a PS4 release with the wanted voices (the Asian or Japanese
 * one, for Japanese voices on CUSA00365). The game's own files are not changed:
 *   - LINKDATA.BIN reads as the game's file with the other copy's voice entries after its end;
 *   - LINKDATA.IDX reads as the game's index with those entries pointing there.
 * Voice entries: uncompressed entries of LINKDATA.BIN (the index has 32-byte records: offset,
 * size, stored size, flags; docs/RE/04-linkdata.md) whose sizes differ between the two copies and
 * that hold RIFF clips, with the same clip count in both (the first word). SANCTUARY_VOICE_SLOTS=all
 * also takes the voice entries of equal size (a test with two copies of one release). */
#define _GNU_SOURCE
#include "runtime.h"
#include "runtime_voice.h"
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#ifdef _WIN32
#include <io.h>
#define O_BINARY_FLAG O_BINARY
#define file_size(fd) _lseeki64(fd,0,SEEK_END)    /* 64-bit: LINKDATA.BIN is over 2 GB */
#else
#define O_BINARY_FLAG 0
#define file_size(fd) lseek(fd,0,SEEK_END)
#endif

#define RECORD 32
#define ALIGN 0x100
#define MAX_SEGMENTS 64
typedef struct { uint64_t offset, size, stored, flags; } Record;
typedef struct { uint64_t virt, donor, stored; } Segment;
static struct {
    int active, donor;
    unsigned char *index;
    uint64_t index_size, base_size, size;
    Segment segments[MAX_SEGMENTS];
    unsigned count;
} voice;
static pthread_once_t once=PTHREAD_ONCE_INIT;
static char game_index[1024], game_bin[1024];

static uint64_t align(uint64_t v) { return (v+ALIGN-1)&~(uint64_t)(ALIGN-1); }
static unsigned char *read_whole(const char *path,uint64_t *size) {
    FILE *f=fopen(path,"rb");
    if (!f) return NULL;
    fseek(f,0,SEEK_END); long n=ftell(f); fseek(f,0,SEEK_SET);
    unsigned char *data=n>0 ? malloc((size_t)n) : NULL;
    if (data && fread(data,1,(size_t)n,f)!=(size_t)n) { free(data); data=NULL; }
    fclose(f);
    *size=data ? (uint64_t)n : 0;
    return data;
}
static Record record(const unsigned char *index,unsigned slot) {
    Record r; memcpy(&r,index+(size_t)slot*RECORD,RECORD); return r;
}
static int read_at(int fd,void *buffer,uint64_t size,uint64_t offset) {
    return pread(fd,buffer,size,(int64_t)offset)==(ssize_t)size;
}
static int has_riff(int fd,uint64_t offset,uint64_t size) {
    static unsigned char head[65536];
    uint64_t n=size<sizeof(head) ? size : sizeof(head);
    if (!read_at(fd,head,n,offset)) return 0;
    for (uint64_t i=0;i+4<=n;++i) if (!memcmp(head+i,"RIFF",4)) return 1;
    return 0;
}
static void init(void) {
    const char *dir=getenv("SANCTUARY_VOICE_DIR");
    if (!dir || !*dir || !game_index[0]) return;
    const char *slots=getenv("SANCTUARY_VOICE_SLOTS");
    int all=slots && !strcmp(slots,"all");
    char donor_index[1100], donor_bin[1100];
    snprintf(donor_index,sizeof(donor_index),"%s/LINKDATA.IDX",dir);
    snprintf(donor_bin,sizeof(donor_bin),"%s/LINKDATA.BIN",dir);
    uint64_t ours_size, theirs_size;
    unsigned char *ours=read_whole(game_index,&ours_size), *theirs=read_whole(donor_index,&theirs_size);
    int own=open(game_bin,O_RDONLY|O_BINARY_FLAG), donor=open(donor_bin,O_RDONLY|O_BINARY_FLAG);
    const int64_t base_size=own>=0 ? (int64_t)file_size(own) : -1;
    const char *problem=!theirs ? "LINKDATA.IDX missing" : donor<0 ? "LINKDATA.BIN missing"
        : !ours || own<0 ? "the game's LINKDATA not found"
        : ours_size!=theirs_size || ours_size%RECORD ? "its LINKDATA.IDX is of another layout"
        : base_size<=0 ? "the game's LINKDATA.BIN cannot be read" : NULL;
    if (problem) {
        printf("Voice: %s: %s; the game's own voices are used\n",dir,problem);
        free(ours); free(theirs); if (own>=0) close(own); if (donor>=0) close(donor);
        return;
    }
    voice.base_size=(uint64_t)base_size;
    uint64_t end=align(voice.base_size), bytes=0;
    unsigned skipped=0;
    for (unsigned i=0;i<ours_size/RECORD && voice.count<MAX_SEGMENTS;++i) {
        Record a=record(ours,i), b=record(theirs,i);
        if (!a.size || !b.size || a.flags || b.flags || b.stored!=b.size || b.size<4) continue;
        if (a.size==b.size && !all) continue;
        if (!has_riff(donor,b.offset,b.size) || !has_riff(own,a.offset,a.size)) continue;
        uint32_t clips_a, clips_b;
        if (!read_at(own,&clips_a,4,a.offset) || !read_at(donor,&clips_b,4,b.offset)) continue;
        if (clips_a!=clips_b) { ++skipped; continue; }
        voice.segments[voice.count++]=(Segment){end,b.offset,b.stored};
        b.offset=end;
        memcpy(ours+(size_t)i*RECORD,&b,RECORD);
        end=align(end+b.stored);
        bytes+=b.stored;
    }
    close(own);
    free(theirs);
    if (!voice.count) {
        printf("Voice: %s: no voice entries to take (%u with another clip count); the game's own "
               "voices are used\n",dir,skipped);
        free(ours); close(donor);
        return;
    }
    voice.index=ours; voice.index_size=ours_size;
    voice.donor=donor; voice.size=end;
    voice.active=1;
    printf("Voice: %u voice entries (%.0f MB) read from %s",voice.count,(double)bytes/(1<<20),dir);
    if (skipped) printf("; %u left to the game (another clip count)",skipped);
    printf("\n");
}
void runtime_voice_paths(const char *index,const char *bin) {
    snprintf(game_index,sizeof(game_index),"%s",index);
    snprintf(game_bin,sizeof(game_bin),"%s",bin);
}
/* The file at the root of the game: /app0/<name>, /hostapp/<name> or a relative <name>. */
static int is_name(const char *guest,const char *name) {
    const char *base=guest;
    if (!strncmp(guest,"/app0/",6)) base=guest+6;
    else if (!strncmp(guest,"/hostapp/",9)) base=guest+9;
    while (*base=='/') ++base;
    return !strchr(base,'/') && !strcasecmp(base,name);
}
int runtime_voice_kind(const char *guest) {
    if (!guest || !getenv("SANCTUARY_VOICE_DIR")) return VOICE_NONE;
    int kind=is_name(guest,"LINKDATA.IDX") ? VOICE_INDEX : is_name(guest,"LINKDATA.BIN") ? VOICE_DATA : VOICE_NONE;
    if (kind==VOICE_NONE) return kind;
    pthread_once(&once,init);
    return voice.active ? kind : VOICE_NONE;
}
uint64_t runtime_voice_size(int kind) {
    return kind==VOICE_INDEX ? voice.index_size : voice.size;
}
int64_t runtime_voice_pread(int kind,int host,void *buffer,uint64_t size,uint64_t offset) {
    uint64_t total=runtime_voice_size(kind);
    if (offset>=total) return 0;
    if (size>total-offset) size=total-offset;
    if (kind==VOICE_INDEX) { memcpy(buffer,voice.index+offset,size); return (int64_t)size; }
    unsigned char *out=buffer;
    uint64_t done=0;
    while (done<size) {
        uint64_t at=offset+done, want=size-done;
        ssize_t n;
        if (at<voice.base_size) {
            if (want>voice.base_size-at) want=voice.base_size-at;
            n=pread(host,out+done,want,(int64_t)at);
        } else {
            const Segment *seg=NULL;
            for (unsigned i=0;i<voice.count;++i)
                if (at>=voice.segments[i].virt && at<align(voice.segments[i].virt+voice.segments[i].stored)) { seg=&voice.segments[i]; break; }
            if (!seg || at>=seg->virt+seg->stored) {       /* alignment padding */
                uint64_t next=seg ? align(seg->virt+seg->stored) : align(voice.base_size);
                for (unsigned i=0;i<voice.count && !seg;++i) if (voice.segments[i].virt>at) { next=voice.segments[i].virt; break; }
                if (next<=at) next=at+1;
                if (want>next-at) want=next-at;
                memset(out+done,0,want);
                n=(ssize_t)want;
            } else {
                if (want>seg->virt+seg->stored-at) want=seg->virt+seg->stored-at;
                n=pread(voice.donor,out+done,want,(int64_t)(seg->donor+(at-seg->virt)));
            }
        }
        if (n<0) return done ? (int64_t)done : -errno;
        if (n==0) break;
        done+=(uint64_t)n;
    }
    return (int64_t)done;
}
