/* Music of the Steam DLC in the PS4 version (scripts/steam_dlc.py, music_track). The game plays
 * ATRAC9 only: blocks of equal size, 1024 samples each, that it hands to libSceAudiodec one by one
 * (runtime_audio.c). The converter cuts an Ogg Vorbis file into such blocks:
 *   u32 block number, u32 number of the codec headers, u16 delay in blocks, u16 0, Ogg pages
 * with zeros between the pages where needed. Block n gives the samples from (n-delay)*1024 on; all
 * pages for them are in the blocks n-delay...n, so that the game can go to any block (its loops). */
#include "runtime.h"
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <libavcodec/avcodec.h>

enum { SAMPLES=RUNTIME_VORBIS_SAMPLES, BLOCK_HEADER=12, PAGE_HEADER=27, MAX_PAGE=27+255+255*255, MAX_QUEUE=1<<20 };

/* The three codec headers, Xiph laced as FFmpeg wants them. They are in the first blocks only; a
 * decoder that starts later in the file takes them from here. */
typedef struct { uint32_t number; int size; uint8_t *data; } Headers;
static Headers known[64];
static unsigned known_next;
static pthread_mutex_t known_lock=PTHREAD_MUTEX_INITIALIZER;

struct VorbisBlocks {
    AVCodecContext *codec;
    AVPacket *packet;
    AVFrame *frame;
    uint32_t headers, next_block;
    int started;                       /* next_block is valid */
    uint8_t page[MAX_PAGE*2]; size_t page_bytes;
    uint8_t *data; size_t data_bytes, data_room; /* packet that goes on in the next page */
    int data_valid;                    /* its start was seen */
    uint8_t *setup; size_t setup_bytes; size_t setup_sizes[3]; int setup_count;
    int16_t *queue; size_t queued, queue_room; /* stereo samples from queue_start on */
    int64_t queue_start;
    int position_known;                /* queue_start+queued continues at the next page */
};

static uint16_t le16(const uint8_t *p) { return (uint16_t)(p[0]|p[1]<<8); }
static uint32_t le32(const uint8_t *p) { return p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24; }

static int reserve(void **buffer, size_t *room, size_t wanted, size_t item) {
    if (wanted<=*room) return 1;
    size_t n=*room ? *room : 4096;
    while (n<wanted) n*=2;
    void *p=realloc(*buffer,n*item);
    if (!p) return 0;
    *buffer=p; *room=n;
    return 1;
}

static int open_codec(VorbisBlocks *v, const uint8_t *headers, int size) {
    avcodec_free_context(&v->codec);
    const AVCodec *codec=avcodec_find_decoder(AV_CODEC_ID_VORBIS);
    AVCodecContext *c=codec ? avcodec_alloc_context3(codec) : NULL;
    if (!c) return 0;
    c->extradata=av_mallocz((size_t)size+AV_INPUT_BUFFER_PADDING_SIZE);
    if (c->extradata) { memcpy(c->extradata,headers,(size_t)size); c->extradata_size=size; }
    c->sample_rate=48000;
    av_channel_layout_default(&c->ch_layout,2);
    if (!c->extradata || avcodec_open2(c,codec,NULL)<0) { avcodec_free_context(&c); return 0; }
    v->codec=c;
    return 1;
}
static void known_codec(VorbisBlocks *v) {
    pthread_mutex_lock(&known_lock);
    int found=0;
    for (unsigned i=0;i<64 && !found;++i)
        if (known[i].data && known[i].number==v->headers) { found=1; open_codec(v,known[i].data,known[i].size); }
    pthread_mutex_unlock(&known_lock);
}
/* All three headers are there: open the decoder and keep them. */
static void finish_headers(VorbisBlocks *v) {
    const size_t a=v->setup_sizes[0], b=v->setup_sizes[1], total=v->setup_bytes;
    uint8_t *laced=malloc(1+a/255+1+b/255+1+total);
    if (!laced) return;
    size_t n=0;
    laced[n++]=2;
    for (int i=0;i<2;++i) {
        size_t left=v->setup_sizes[i];
        for (;left>=255;left-=255) laced[n++]=255;
        laced[n++]=(uint8_t)left;
    }
    memcpy(laced+n,v->setup,total); n+=total;
    if (!open_codec(v,laced,(int)n)) { free(laced); fputs("Runtime: DLC music: FFmpeg does not open the Vorbis headers\n",stderr); return; }
    pthread_mutex_lock(&known_lock);
    int found=0;
    for (unsigned i=0;i<64;++i) found|=known[i].data && known[i].number==v->headers;
    if (!found) {
        Headers *h=&known[known_next++%64];
        free(h->data);
        *h=(Headers){v->headers,(int)n,laced};
        laced=NULL;
    }
    pthread_mutex_unlock(&known_lock);
    free(laced);
}

static int16_t to_s16(float x) {
    const float y=x*32768.0f;
    return (int16_t)(y>=32767.0f ? 32767 : y<=-32768.0f ? -32768 : y==y ? lrintf(y) : 0);
}
/* One packet; its samples go to the end of the queue. */
static void decode_packet(VorbisBlocks *v, uint8_t *data, size_t size) {
    if (!size) return;
    if (data[0]&1) {                   /* a codec header: 1, 3 and 5 in this order */
        const int k=data[0]>>1;
        if (k>2 || size<7 || memcmp(data+1,"vorbis",6)) return;
        if (!k) v->setup_count=0, v->setup_bytes=0;
        if (v->codec || k!=v->setup_count) return;
        uint8_t *p=realloc(v->setup,v->setup_bytes+size);
        if (!p) return;
        memcpy(p+v->setup_bytes,data,size);
        v->setup=p; v->setup_bytes+=size; v->setup_sizes[k]=size;
        if (++v->setup_count==3) finish_headers(v);
        return;
    }
    if (!v->codec) known_codec(v);
    if (!v->codec) return;
    v->packet->data=data;
    v->packet->size=(int)size;
    if (avcodec_send_packet(v->codec,v->packet)<0) return;
    while (avcodec_receive_frame(v->codec,v->frame)>=0) {
        const size_t n=(size_t)v->frame->nb_samples;
        if (v->frame->format==AV_SAMPLE_FMT_FLTP && v->frame->ch_layout.nb_channels==2 && v->queued+n<=MAX_QUEUE &&
            reserve((void **)&v->queue,&v->queue_room,v->queued+n,2*sizeof(int16_t))) {
            const float *l=(const float *)v->frame->extended_data[0], *r=(const float *)v->frame->extended_data[1];
            int16_t *out=v->queue+2*v->queued;
            for (size_t i=0;i<n;++i) { out[2*i]=to_s16(l[i]); out[2*i+1]=to_s16(r[i]); }
            v->queued+=n;
        }
        av_frame_unref(v->frame);
    }
}

static void drop_samples(VorbisBlocks *v, size_t n) {
    if (n>v->queued) n=v->queued;
    memmove(v->queue,v->queue+2*n,(v->queued-n)*2*sizeof(int16_t));
    v->queued-=n; v->queue_start+=(int64_t)n;
}
static void decode_page(VorbisBlocks *v, const uint8_t *page) {
    const uint8_t *lacing=page+PAGE_HEADER, *body=lacing+page[26];
    const int64_t position=(int64_t)(le32(page+6)|(uint64_t)le32(page+10)<<32);
    const size_t before=v->queued;
    if (!(page[5]&1)) v->data_bytes=0, v->data_valid=1; /* starts with a new packet */
    for (unsigned i=0;i<page[26];++i) {
        if (!reserve((void **)&v->data,&v->data_room,v->data_bytes+lacing[i]+AV_INPUT_BUFFER_PADDING_SIZE,1)) return;
        memcpy(v->data+v->data_bytes,body,lacing[i]);
        v->data_bytes+=lacing[i]; body+=lacing[i];
        if (lacing[i]==255) continue;
        memset(v->data+v->data_bytes,0,AV_INPUT_BUFFER_PADDING_SIZE);
        if (v->data_valid) decode_packet(v,v->data,v->data_bytes);
        v->data_bytes=0; v->data_valid=1;
    }
    if (position<0 || (!v->queued && !v->position_known)) return;
    if (!v->position_known) {          /* the page ends at its position */
        v->queue_start=position-(int64_t)v->queued;
        v->position_known=v->queued>before;
        if (v->queue_start<0) drop_samples(v,(size_t)-v->queue_start);
    } else if ((page[5]&4) && v->queue_start+(int64_t)v->queued>position) /* the end of the file */
        v->queued=position>v->queue_start ? (size_t)(position-v->queue_start) : 0;
}

static uint32_t page_crc(const uint8_t *p, size_t size) {
    uint32_t crc=0;
    for (size_t i=0;i<size;++i) {
        crc^=(uint32_t)(i>=22 && i<26 ? 0 : p[i])<<24;
        for (int b=0;b<8;++b) crc=crc<<1^(crc>>31 ? 0x04c11db7u : 0);
    }
    return crc;
}
static void feed(VorbisBlocks *v, const uint8_t *data, size_t size) {
    if (v->page_bytes+size>sizeof(v->page)) v->page_bytes=0; /* cannot happen: a whole page is taken out below */
    memcpy(v->page+v->page_bytes,data,size);
    v->page_bytes+=size;
    size_t at=0;
    for (;;) {
        const size_t left=v->page_bytes-at;
        const uint8_t *p=v->page+at;
        if (left<4) break;
        if (memcmp(p,"OggS",4)) { ++at; continue; }
        if (left<PAGE_HEADER || left<PAGE_HEADER+(size_t)p[26]) break;
        size_t total=PAGE_HEADER+(size_t)p[26];
        for (unsigned i=0;i<p[26];++i) total+=p[PAGE_HEADER+i];
        if (left<total) break;
        if (page_crc(p,total)!=le32(p+22)) { ++at; continue; }
        decode_page(v,p);
        at+=total;
    }
    memmove(v->page,v->page+at,v->page_bytes-at);
    v->page_bytes-=at;
}

VorbisBlocks *runtime_vorbis_open(void) {
    VorbisBlocks *v=calloc(1,sizeof(*v));
    if (!v) return NULL;
    v->packet=av_packet_alloc();
    v->frame=av_frame_alloc();
    if (!v->packet || !v->frame) { runtime_vorbis_close(v); return NULL; }
    return v;
}
void runtime_vorbis_close(VorbisBlocks *v) {
    if (!v) return;
    avcodec_free_context(&v->codec);
    av_packet_free(&v->packet);
    av_frame_free(&v->frame);
    free(v->data); free(v->setup); free(v->queue); free(v);
}
void runtime_vorbis_reset(VorbisBlocks *v) {
    v->started=0; v->page_bytes=0; v->data_bytes=0; v->data_valid=0; v->setup_count=0; v->setup_bytes=0;
    v->queued=0; v->queue_start=0; v->position_known=0;
    if (v->codec) avcodec_flush_buffers(v->codec);
}
/* One block in, RUNTIME_VORBIS_SAMPLES stereo samples out: silence where the file has none yet. */
void runtime_vorbis_decode(VorbisBlocks *v, const unsigned char *block, size_t size, int16_t *pcm) {
    memset(pcm,0,SAMPLES*2*sizeof(*pcm));
    if (size<=BLOCK_HEADER) return;
    const uint32_t number=le32(block), headers=le32(block+4);
    if (v->started && number!=v->next_block) runtime_vorbis_reset(v);
    if (v->headers!=headers) { avcodec_free_context(&v->codec); v->headers=headers; }
    v->started=1; v->next_block=number+1;
    feed(v,block+BLOCK_HEADER,size-BLOCK_HEADER);
    const int64_t from=((int64_t)number-le16(block+8))*SAMPLES;
    if (!v->position_known) return;
    if (v->queue_start<from) drop_samples(v,(size_t)(from-v->queue_start));
    const int64_t skip=v->queue_start-from; /* of this block, before the first sample there is */
    if (skip>=SAMPLES || !v->queued) return;
    const size_t room=(size_t)(SAMPLES-skip), n=v->queued<room ? v->queued : room;
    memcpy(pcm+2*skip,v->queue,n*2*sizeof(*pcm));
    drop_samples(v,n);
}
