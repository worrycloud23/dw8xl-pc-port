/* Voices from another copy of the game (GitHub #36). SANCTUARY_VOICE_DIR: a folder holding the
 * LINKDATA*.IDX and LINKDATA*.BIN of a PS4 release with the wanted voices (the Asian or Japanese
 * one, for Japanese voices on CUSA00365). The game's own files are not changed. For each of the
 * four packs (LINKDATA, LINKDATA1, LINKDATA2, LINKDATA3) found in both:
 *   - LINKDATA*.BIN reads as the game's file with the other copy's voice entries after its end;
 *   - LINKDATA*.IDX reads as the game's index with those entries pointing there.
 * Voice entries: uncompressed entries (the index has 32-byte records: offset, size, stored size,
 * flags; docs/RE/04-linkdata.md) that hold sound in both copies: RIFF clips (LINKDATA: dialogue) or
 * wave banks ("_HBW", LINKDATA1/2: the officers' voices in battle and in the story scenes), with the
 * same entry count in both (the first word). Many wave banks have the same size in the English and
 * the Asian release (GitHub #36: 128 of LINKDATA2's 155), so equal sizes are taken too; a bank
 * without voices is the same in both. SANCTUARY_VOICE_SLOTS=differ: only entries of another size.
 * Compressed entries (flags 1) can be a single wave bank too (GitHub #50: about 300 of them, short
 * battle sounds): taken when the sizes differ, including when the bank's header differs in layout
 * (in the English release they are less than half the size). SANCTUARY_VOICE_SLOTS=strict: only when
 * the bank's header is of the same size and has the same number of sounds in both.
 * SANCTUARY_VOICE_SLOTS=raw: without these. SANCTUARY_VOICE_SLOTS=force: kept as an alias for the
 * default.
 * SANCTUARY_VOICE_SLOTS=test3: the choice of v0.2.7-test3, uncompressed entries of another size only.
 * run.log describes each compressed bank left to the game in both copies ("Voice bank ...") and
 * names each sound entry when the game first reads it ("Voice read ..."), which tells where the
 * voices of a scene are.
 * The story cutscenes are movies with their own sound (/app0/movie/NNN.mp4): a movie of the same
 * name under SANCTUARY_VOICE_DIR/movie is played instead (runtime_voice_movie). */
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
#include <miniz.h>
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
#define MAX_SEGMENTS 512
#define PACKS 4
typedef struct { uint64_t offset, size, stored, flags; } Record;
typedef struct { uint64_t virt, donor, stored; char *path; } Segment;
/* A sound or mod entry at `at` of the BIN the game sees, for the log lines. */
typedef struct { uint64_t at, size; unsigned slot; int source, seen; } Watch;
enum { WATCH_TAKEN, WATCH_LEFT, WATCH_SAME, WATCH_MOD };
static const char *const watch_names[]={"from the voice folder","the game's own, another layout","the game's own, equal size","from a mod"};
static const char *const pack_names[PACKS]={"LINKDATA","LINKDATA1","LINKDATA2","LINKDATA3"};
typedef struct {
    int active, donor;
    unsigned char *index;
    uint64_t index_size, base_size, size;
    Segment *segments;          /* sorted by `virt` */
    unsigned count;
    Watch *watch;               /* in the order of the slots */
    unsigned watches, watch_cap;
    char game_index[1024], game_bin[1024];
} Pack;
static Pack packs[PACKS];
static pthread_once_t once=PTHREAD_ONCE_INIT;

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
/* RIFF clips or a wave bank header ("_HBW0000") in the first 64 KiB of an entry. */
static int has_sound(int fd,uint64_t offset,uint64_t size) {
    static unsigned char head[65536];
    uint64_t n=size<sizeof(head) ? size : sizeof(head);
    if (!read_at(fd,head,n,offset)) return 0;
    for (uint64_t i=0;i+4<=n;++i)
        if (!memcmp(head+i,"RIFF",4) || !memcmp(head+i,"_HBW",4)) return 1;
    return 0;
}
/* The start of a compressed entry, unpacked: u32 chunk size, chunk count, unpacked size and the
 * stored size of each chunk; the chunks start at multiples of 0x80, each a u32 and a zlib stream.
 * Returns the bytes written to `out` (part of the first chunk). */
static size_t unpack_head(int fd,const Record *r,unsigned char *out,size_t size) {
    static unsigned char head[65536];
    static tinfl_decompressor inflator;
    uint32_t count;
    const uint64_t n=r->stored<sizeof(head) ? r->stored : sizeof(head);
    if (n<16 || !read_at(fd,head,n,r->offset)) return 0;
    memcpy(&count,head+4,4);
    if (!count || count>4096) return 0;
    const uint64_t at=((12+4*(uint64_t)count+127)&~(uint64_t)127)+4;
    if (at>=n) return 0;
    size_t in=(size_t)(n-at), done=size;
    tinfl_init(&inflator);
    const tinfl_status status=tinfl_decompress(&inflator,head+at,&in,out,out,&done,
        TINFL_FLAG_PARSE_ZLIB_HEADER|TINFL_FLAG_HAS_MORE_INPUT|TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF);
    return status<TINFL_STATUS_DONE ? 0 : done;
}
/* A single wave bank (u32 16, header size, data offset, data size, "_HBW" header): its header size
 * and number of sounds (the "PPVA" table). 0 when the entry is something else. */
static int bank_shape(int fd,const Record *r,uint32_t shape[2]) {
    static unsigned char data[16384];
    const size_t n=unpack_head(fd,r,data,sizeof(data));
    uint32_t start;
    if (n<32 || memcmp(data+16,"_HBW",4)) return 0;
    memcpy(&start,data,4); memcpy(&shape[0],data+4,4);
    if (start!=16 || shape[0]>n-16) return 0;
    for (size_t i=16;i+24<=16+(size_t)shape[0];i+=4)
        if (!memcmp(data+i,"PPVA",4)) { memcpy(&shape[1],data+i+20,4); return 1; }
    return 0;
}
/* What a compressed entry holds, for run.log: sizes, the bank's header size, number of sounds and
 * the first ones' sample rate, stored size and format; else its first words. */
static void describe_bank(int fd,const Record *r,char *out,size_t size) {
    static unsigned char data[16384];
    const size_t n=unpack_head(fd,r,data,sizeof(data));
    int at=snprintf(out,size,"%llu/%llu bytes",(unsigned long long)r->size,(unsigned long long)r->stored);
    uint32_t w[8]={0};
    memcpy(w,data,n<sizeof(w) ? n : sizeof(w));
    if (n<32 || memcmp(data+16,"_HBW",4)) {
        snprintf(out+at,size-(size_t)at,", no bank (%u read): %08x %08x %08x %08x %08x",(unsigned)n,w[0],w[1],w[2],w[3],w[4]);
        return;
    }
    at+=snprintf(out+at,size-(size_t)at,", header %u, data %u",w[1],w[3]);
    for (size_t i=16;i+32<=n;i+=4) {
        if (memcmp(data+i,"PPVA",4)) continue;
        uint32_t last; memcpy(&last,data+i+20,4);
        at+=snprintf(out+at,size-(size_t)at,", %llu sounds:",(unsigned long long)last+1);
        for (uint32_t k=0;k<3 && k<=last && i+32+28*(size_t)(k+1)<=n;++k) {
            uint32_t v[7]; memcpy(v,data+i+32+28*(size_t)k,sizeof(v));
            at+=snprintf(out+at,size-(size_t)at," %u Hz %u b type %u",v[1],v[2],v[4]);
        }
        return;
    }
    snprintf(out+at,size-(size_t)at,", no sound table in the first %u bytes",(unsigned)n);
}
/* Whether two entries of equal stored size hold the same bytes, by 16 samples of 4 KiB. */
static int same_samples(int a,const Record *ra,int b,const Record *rb) {
    static unsigned char x[4096], y[4096];
    if (ra->stored!=rb->stored) return 0;
    const uint64_t n=ra->stored<sizeof(x) ? ra->stored : sizeof(x);
    for (unsigned i=0;i<16;++i) {
        const uint64_t at=(ra->stored-n)/15*i;
        if (!read_at(a,x,n,ra->offset+at) || !read_at(b,y,n,rb->offset+at) || memcmp(x,y,n)) return 0;
    }
    return 1;
}
static void watch(Pack *pk,uint64_t at,uint64_t size,unsigned slot,int source) {
    if (pk->watches==pk->watch_cap) {
        unsigned cap=pk->watch_cap ? pk->watch_cap*2 : MAX_SEGMENTS;
        Watch *grown=realloc(pk->watch,sizeof(Watch)*cap);
        if (!grown) return;
        pk->watch=grown;
        pk->watch_cap=cap;
    }
    pk->watch[pk->watches++]=(Watch){at,size,slot,source,0};
}
static int push_segment(Segment **segments,unsigned *seg_cap,unsigned *count,Segment seg,const char *pack_name) {
    if (*count==*seg_cap) {
        unsigned cap=*seg_cap*2;
        Segment *grown=realloc(*segments,sizeof(Segment)*cap);
        if (!grown) { fprintf(stderr,"Voice: %s: out of memory growing segment table\n",pack_name); return 0; }
        *segments=grown;
        *seg_cap=cap;
    }
    (*segments)[(*count)++]=seg;
    return 1;
}
/* Small LRU cache of open file descriptors for LINKDATA mod slot files so overriding hundreds
 * of slots never exhausts the CRT descriptor limit. */
#define MOD_FD_CACHE 16
typedef struct { const char *path; int fd; uint64_t tick; } ModFd;
static ModFd mod_fds[MOD_FD_CACHE];
static uint64_t mod_fd_tick;
static pthread_mutex_t mod_fd_lock=PTHREAD_MUTEX_INITIALIZER;

static char *copy_string(const char *s) {
    size_t n=strlen(s)+1;
    char *p=malloc(n);
    if (p) memcpy(p,s,n);
    return p;
}
static ssize_t mod_pread(const char *path,void *buffer,uint64_t size,uint64_t offset) {
    pthread_mutex_lock(&mod_fd_lock);
    int slot=-1, oldest=0;
    for (int i=0;i<MOD_FD_CACHE;++i) {
        if (mod_fds[i].path && !strcmp(mod_fds[i].path,path)) { slot=i; break; }
        if (mod_fds[i].fd<0 && slot<0) slot=i;
        if (!mod_fds[i].path || mod_fds[i].tick<mod_fds[oldest].tick) oldest=i;
    }
    if (slot<0) slot=oldest;
    if (!mod_fds[slot].path || strcmp(mod_fds[slot].path,path)) {
        if (mod_fds[slot].fd>=0) close(mod_fds[slot].fd);
        mod_fds[slot].fd=open(path,O_RDONLY|O_BINARY_FLAG);
        mod_fds[slot].path=mod_fds[slot].fd>=0 ? path : NULL;
    }
    ssize_t n=-1;
    if (mod_fds[slot].fd>=0) {
        mod_fds[slot].tick=++mod_fd_tick;
        n=pread(mod_fds[slot].fd,buffer,size,(int64_t)offset);
    }
    pthread_mutex_unlock(&mod_fd_lock);
    return n;
}
static void init_mod_fds(void) {
    static int ready;
    if (ready) return;
    for (int i=0;i<MOD_FD_CACHE;++i) mod_fds[i]=(ModFd){NULL,-1,0};
    ready=1;
}
/* One pack; 1 when it serves voices. `problem` (pack 0 only) is reported when it cannot. */
static int init_pack(unsigned p,const char *dir,int all,int packed,int force,uint64_t *bytes_out,unsigned *skipped_out) {
    Pack *pk=&packs[p];
    if (!pk->game_index[0]) return 0;
    char donor_index[1100], donor_bin[1100];
    snprintf(donor_index,sizeof(donor_index),"%s/%s.IDX",dir,pack_names[p]);
    snprintf(donor_bin,sizeof(donor_bin),"%s/%s.BIN",dir,pack_names[p]);
    uint64_t ours_size, theirs_size;
    unsigned char *ours=read_whole(pk->game_index,&ours_size), *theirs=read_whole(donor_index,&theirs_size);
    int own=open(pk->game_bin,O_RDONLY|O_BINARY_FLAG), donor=open(donor_bin,O_RDONLY|O_BINARY_FLAG);
    const int64_t base_size=own>=0 ? (int64_t)file_size(own) : -1;
    const char *problem=!theirs ? "IDX missing" : donor<0 ? "BIN missing"
        : !ours || own<0 ? "the game's file not found"
        : ours_size!=theirs_size || ours_size%RECORD ? "its IDX is of another layout"
        : base_size<=0 ? "the game's BIN cannot be read" : NULL;
    unsigned seg_cap=MAX_SEGMENTS;
    Segment *segments=problem ? NULL : malloc(sizeof(Segment)*seg_cap);
    if (!problem && !segments) problem="out of memory";
    if (problem) {
        printf("Voice: %s/%s: %s; the game's own one is used\n",dir,pack_names[p],problem);
        free(ours); free(theirs); if (own>=0) close(own); if (donor>=0) close(donor);
        return 0;
    }
    uint64_t end=align((uint64_t)base_size), bytes=0;
    unsigned count=0, skipped=0, banks=0, other=0, forced=0, equal=0, equal_same=0;
    pk->watch=NULL;
    pk->watches=0;
    pk->watch_cap=0;
    for (unsigned i=0;i<ours_size/RECORD;++i) {
        Record a=record(ours,i), b=record(theirs,i);
        if (packed && a.flags==1 && b.flags==1 && a.size && b.size && a.size!=b.size) {
            uint32_t mine[2], voices[2];
            if (!bank_shape(donor,&b,voices)) continue;
            const int differs=!bank_shape(own,&a,mine) || mine[0]!=voices[0] || mine[1]!=voices[1];
            if (differs) {
                char ours_text[240], theirs_text[240];
                describe_bank(own,&a,ours_text,sizeof(ours_text));
                describe_bank(donor,&b,theirs_text,sizeof(theirs_text));
                printf("Voice bank %s %u: game %s | voices %s\n",pack_names[p],i,ours_text,theirs_text);
                if (!force) {
                    watch(pk,a.offset,a.stored,i,WATCH_LEFT);
                    ++other;
                    continue;
                }
                ++forced;
            }
            if (!push_segment(&segments,&seg_cap,&count,(Segment){end,b.offset,b.stored,NULL},pack_names[p])) break;
            watch(pk,end,b.stored,i,WATCH_TAKEN);
            b.offset=end;
            memcpy(ours+(size_t)i*RECORD,&b,RECORD);
            end=align(end+b.stored);
            bytes+=b.stored; ++banks;
            continue;
        }
        if (!a.size || !b.size || a.flags || b.flags || a.stored!=a.size || b.stored!=b.size || b.size<4) continue;
        if (!has_sound(donor,b.offset,b.size) || !has_sound(own,a.offset,a.size)) continue;
        if (a.size==b.size) {
            ++equal; equal_same+=(unsigned)same_samples(own,&a,donor,&b);
            if (!all) { watch(pk,a.offset,a.stored,i,WATCH_SAME); continue; }
        }
        uint32_t entries_a, entries_b;
        if (!read_at(own,&entries_a,4,a.offset) || !read_at(donor,&entries_b,4,b.offset)) continue;
        if (entries_a!=entries_b) { ++skipped; watch(pk,a.offset,a.stored,i,WATCH_LEFT); continue; }
        if (!push_segment(&segments,&seg_cap,&count,(Segment){end,b.offset,b.stored,NULL},pack_names[p])) break;
        watch(pk,end,b.stored,i,WATCH_TAKEN);
        b.offset=end;
        memcpy(ours+(size_t)i*RECORD,&b,RECORD);
        end=align(end+b.stored);
        bytes+=b.stored;
    }
    close(own);
    free(theirs);
    *skipped_out+=skipped;
    if (other) printf("Voice: %s: %u compressed banks left to the game (another layout)\n",pack_names[p],other);
    if (equal) printf("Voice: %s: %u uncompressed entries of equal size, %u of them with the same sound in both\n",
                      pack_names[p],equal,equal_same);
    if (!count) { free(ours); free(segments); free(pk->watch); pk->watch=NULL; pk->watches=0; pk->watch_cap=0; close(donor); return 0; }
    pk->index=ours; pk->index_size=ours_size;
    pk->base_size=(uint64_t)base_size;
    pk->segments=segments; pk->count=count;
    pk->donor=donor; pk->size=end;
    pk->active=1;
    *bytes_out+=bytes;
    printf("Voice: %s: %u entries (%.0f MB)",pack_names[p],count,(double)bytes/(1<<20));
    if (banks) printf(", %u of them compressed banks",banks);
    if (forced) printf(" (%u of another layout, forced)",forced);
    if (skipped) printf("; %u left to the game (another entry count)",skipped);
    printf("\n");
    return 1;
}
static int ensure_pack_active(unsigned p) {
    Pack *pk=&packs[p];
    if (pk->active) return 1;
    if (!pk->game_index[0] || !pk->game_bin[0]) return 0;
    uint64_t idx_size=0;
    unsigned char *idx=read_whole(pk->game_index,&idx_size);
    int own=open(pk->game_bin,O_RDONLY|O_BINARY_FLAG);
    const int64_t base_size=own>=0 ? (int64_t)file_size(own) : -1;
    if (own>=0) close(own);
    if (!idx || !idx_size || idx_size%RECORD || base_size<=0) {
        free(idx);
        printf("Linkdata mods: %s: game files cannot be read; skipped\n",pack_names[p]);
        return 0;
    }
    pk->index=idx; pk->index_size=idx_size;
    pk->base_size=(uint64_t)base_size;
    pk->size=align((uint64_t)base_size);
    pk->donor=-1;
    pk->segments=NULL; pk->count=0;
    pk->watch=NULL; pk->watches=0; pk->watch_cap=0;
    pk->active=1;
    return 1;
}
/* Manifest format (UTF-8, one override per line, '#' comments skipped):
 *   <pack 0..3>\t<slot>\t<unpacked_size>\t<flags 0|1>\t<host_path> */
static void init_linkdata_mods(void) {
    const char *manifest=getenv("SANCTUARY_LINKDATA_MODS");
    if (!manifest || !*manifest) return;
    init_mod_fds();
    FILE *f=fopen(manifest,"rb");
    if (!f) {
        printf("Linkdata mods: cannot open manifest %s\n",manifest);
        return;
    }
    unsigned seg_caps[PACKS]={0};
    unsigned added[PACKS]={0};
    uint64_t bytes[PACKS]={0};
    for (unsigned p=0;p<PACKS;++p) seg_caps[p]=packs[p].count;
    char line[2048];
    unsigned lineno=0;
    while (fgets(line,sizeof(line),f)) {
        ++lineno;
        size_t len=strlen(line);
        while (len && (line[len-1]=='\n' || line[len-1]=='\r')) line[--len]='\0';
        if (!len || line[0]=='#') continue;
        char *tab1=strchr(line,'\t');
        char *tab2=tab1 ? strchr(tab1+1,'\t') : NULL;
        char *tab3=tab2 ? strchr(tab2+1,'\t') : NULL;
        char *tab4=tab3 ? strchr(tab3+1,'\t') : NULL;
        if (!tab4) {
            printf("Linkdata mods: line %u malformed; skipped\n",lineno);
            continue;
        }
        *tab1=*tab2=*tab3=*tab4='\0';
        char *endp=NULL;
        unsigned long pack=strtoul(line,&endp,10);
        if (endp==line || *endp || pack>=PACKS) continue;
        unsigned long slot=strtoul(tab1+1,&endp,10);
        if (endp==tab1+1 || *endp) continue;
        unsigned long long unpacked=strtoull(tab2+1,&endp,10);
        if (endp==tab2+1 || *endp) continue;
        unsigned long flags=strtoul(tab3+1,&endp,10);
        if (endp==tab3+1 || *endp || flags>1) continue;
        const char *host_path=tab4+1;
        if (!*host_path) continue;
        if (!ensure_pack_active((unsigned)pack)) continue;
        Pack *pk=&packs[pack];
        if (slot>=pk->index_size/RECORD) {
            printf("Linkdata mods: %s slot %lu out of range (%llu); skipped\n",
                   pack_names[pack],slot,(unsigned long long)(pk->index_size/RECORD));
            continue;
        }
        int fd=open(host_path,O_RDONLY|O_BINARY_FLAG);
        const int64_t fsz=fd>=0 ? (int64_t)file_size(fd) : -1;
        if (fd>=0) close(fd);
        if (fsz<=0) {
            printf("Linkdata mods: %s slot %lu: cannot read %s; skipped\n",
                   pack_names[pack],slot,host_path);
            continue;
        }
        const uint64_t stored=(uint64_t)fsz;
        const uint64_t size=flags ? (uint64_t)unpacked : stored;
        char *dup=copy_string(host_path);
        if (!dup) continue;
        if (pk->count==seg_caps[pack]) {
            unsigned cap=seg_caps[pack] ? seg_caps[pack]*2 : 64;
            Segment *grown=realloc(pk->segments,sizeof(Segment)*cap);
            if (!grown) { free(dup); fprintf(stderr,"Linkdata mods: out of memory\n"); break; }
            pk->segments=grown;
            seg_caps[pack]=cap;
        }
        const uint64_t virt=align(pk->size);
        pk->segments[pk->count++]=(Segment){virt,0,stored,dup};
        Record rec={virt,size,stored,(uint64_t)flags};
        memcpy(pk->index+(size_t)slot*RECORD,&rec,RECORD);
        watch(pk,virt,stored,(unsigned)slot,WATCH_MOD);
        pk->size=align(virt+stored);
        ++added[pack];
        bytes[pack]+=stored;
    }
    fclose(f);
    for (unsigned p=0;p<PACKS;++p) {
        if (added[p])
            printf("Linkdata mods: %s: %u slot(s) overridden (%.2f MB)\n",
                   pack_names[p],added[p],(double)bytes[p]/(1<<20));
    }
}
static void init(void) {
    const char *dir=getenv("SANCTUARY_VOICE_DIR");
    if (dir && *dir) {
        const char *slots=getenv("SANCTUARY_VOICE_SLOTS");
        const int test3=slots && !strcmp(slots,"test3");
        const int all=!(slots && !strcmp(slots,"differ")) && !test3;
        const int packed=!(slots && !strcmp(slots,"raw")) && !test3;
        const int force=packed && !(slots && !strcmp(slots,"strict"));
        if (slots && *slots) printf("Voice: SANCTUARY_VOICE_SLOTS=%s\n",slots);
        uint64_t bytes=0;
        unsigned skipped=0, used=0, entries=0;
        for (unsigned p=0;p<PACKS;++p) if (init_pack(p,dir,all,packed,force,&bytes,&skipped)) { ++used; entries+=packs[p].count; }
        if (!used) printf("Voice: %s: no voice entries to take (%u with another entry count); the game's "
                          "own voices are used\n",dir,skipped);
        else printf("Voice: %u voice entries (%.0f MB) from %u pack(s) read from %s\n",entries,
                    (double)bytes/(1<<20),used,dir);
    }
    init_linkdata_mods();
}
void runtime_voice_paths(unsigned pack,const char *index,const char *bin) {
    if (pack>=PACKS) return;
    snprintf(packs[pack].game_index,sizeof(packs[pack].game_index),"%s",index);
    snprintf(packs[pack].game_bin,sizeof(packs[pack].game_bin),"%s",bin);
}
/* The file at the root of the game: /app0/<name>, /hostapp/<name> or a relative <name>. */
static int is_name(const char *guest,const char *name) {
    const char *base=guest;
    if (!strncmp(guest,"/app0/",6)) base=guest+6;
    else if (!strncmp(guest,"/hostapp/",9)) base=guest+9;
    while (*base=='/') ++base;
    return !strchr(base,'/') && !strcasecmp(base,name);
}
/* Kind: 0, or 1 + pack * 2 + (1 for the BIN). */
int runtime_voice_kind(const char *guest) {
    const char *vdir=getenv("SANCTUARY_VOICE_DIR"), *mdir=getenv("SANCTUARY_LINKDATA_MODS");
    if (!guest || ((!vdir || !*vdir) && (!mdir || !*mdir))) return VOICE_NONE;
    int kind=VOICE_NONE;
    char name[32];
    for (unsigned p=0;p<PACKS && !kind;++p) {
        snprintf(name,sizeof(name),"%s.IDX",pack_names[p]);
        if (is_name(guest,name)) kind=1+(int)p*2;
        snprintf(name,sizeof(name),"%s.BIN",pack_names[p]);
        if (is_name(guest,name)) kind=2+(int)p*2;
    }
    if (kind==VOICE_NONE) return kind;
    pthread_once(&once,init);
    return packs[(kind-1)/2].active ? kind : VOICE_NONE;
}
static int is_index(int kind) { return (kind-1)%2==0; }
uint64_t runtime_voice_size(int kind) {
    const Pack *pk=&packs[(kind-1)/2];
    return is_index(kind) ? pk->index_size : pk->size;
}
/* The segment holding `at` or the first after it (count when none). */
static unsigned segment_at(const Pack *pk,uint64_t at) {
    unsigned lo=0, hi=pk->count;
    while (lo<hi) {
        unsigned mid=(lo+hi)/2;
        if (align(pk->segments[mid].virt+pk->segments[mid].stored)<=at) lo=mid+1; else hi=mid;
    }
    return lo;
}
/* One line in run.log for each sound entry the game reads, the first time. */
static void note_read(Pack *pk,uint64_t offset,uint64_t size) {
    for (unsigned i=0;i<pk->watches;++i) {
        Watch *w=&pk->watch[i];
        if (offset>=w->at+w->size || offset+size<=w->at || __atomic_load_n(&w->seen,__ATOMIC_RELAXED)) continue;
        if (!__atomic_exchange_n(&w->seen,1,__ATOMIC_RELAXED)) {
            if (w->source==WATCH_MOD)
                printf("Linkdata mod read %s %u\n",pack_names[pk-packs],w->slot);
            else
                printf("Voice read %s %u: %s\n",pack_names[pk-packs],w->slot,watch_names[w->source]);
        }
    }
}
int64_t runtime_voice_pread(int kind,int host,void *buffer,uint64_t size,uint64_t offset) {
    Pack *pk=&packs[(kind-1)/2];
    uint64_t total=runtime_voice_size(kind);
    if (offset>=total) return 0;
    if (size>total-offset) size=total-offset;
    if (is_index(kind)) { memcpy(buffer,pk->index+offset,size); return (int64_t)size; }
    note_read(pk,offset,size);
    unsigned char *out=buffer;
    uint64_t done=0;
    while (done<size) {
        uint64_t at=offset+done, want=size-done;
        ssize_t n;
        if (at<pk->base_size) {
            if (want>pk->base_size-at) want=pk->base_size-at;
            n=pread(host,out+done,want,(int64_t)at);
        } else {
            const unsigned i=segment_at(pk,at);
            const Segment *seg=i<pk->count ? &pk->segments[i] : NULL;
            if (!seg || at<seg->virt || at>=seg->virt+seg->stored) {   /* alignment padding */
                uint64_t next=!seg ? total : at<seg->virt ? seg->virt : align(seg->virt+seg->stored);
                if (next<=at) next=at+1;
                if (want>next-at) want=next-at;
                memset(out+done,0,want);
                n=(ssize_t)want;
            } else if (seg->path) {
                if (want>seg->virt+seg->stored-at) want=seg->virt+seg->stored-at;
                n=mod_pread(seg->path,out+done,want,at-seg->virt);
            } else {
                if (want>seg->virt+seg->stored-at) want=seg->virt+seg->stored-at;
                n=pread(pk->donor,out+done,want,(int64_t)(seg->donor+(at-seg->virt)));
            }
        }
        if (n<0) return done ? (int64_t)done : -errno;
        if (n==0) break;
        done+=(uint64_t)n;
    }
    return (int64_t)done;
}
int runtime_voice_movie(const char *rest,char *out,size_t size) {
    const char *dir=getenv("SANCTUARY_VOICE_DIR");
    if (!dir || !*dir || !rest) return 0;
    while (rest[0]=='/' && rest[1]=='/') ++rest;
    if (strncasecmp(rest,"/movie/",7) || strchr(rest+7,'/')) return 0;
    char path[1024];
    if ((size_t)snprintf(path,sizeof(path),"%s%s",dir,rest)>=sizeof(path) || strlen(path)>=size) return 0;
    const int fd=open(path,O_RDONLY|O_BINARY_FLAG);
    if (fd<0) return 0;
    close(fd);
    static int logged;
    if (!__atomic_exchange_n(&logged,1,__ATOMIC_RELAXED))
        printf("Voice: movies read from %s/movie (first: %s)\n",dir,rest+7);
    snprintf(out,size,"%s",path);
    return 1;
}
