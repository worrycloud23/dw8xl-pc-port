/* Steam DLC music through libSceAudiodec, read as the game reads it (src/runtime_vorbis.c): every
 * sample must be the one FFmpeg gives for the original file, from the start and after the jump back
 * to the loop. Arguments: pairs of a converted file (RIFF, or _L1G with one or more RIFF) and the
 * Ogg files of its tracks, in order:
 *   python tests/make_vorbis_music.py tests/data/sine.ogg out/sine.riff
 *   out/gpu/vorbis-music-test out/sine.riff tests/data/sine.ogg */
#include "../src/runtime_audio.c"
/* Not assert(): on Windows a failed one can wait for a dialog nobody sees. */
#undef assert
#define assert(x) ((x) ? (void)0 : (fprintf(stderr,"%s:%d: failed: %s\n",__FILE__,__LINE__,#x), fflush(NULL), _Exit(1)))
#include <libavformat/avformat.h>
#include <libavcodec/avcodec.h>

uintptr_t runtime_lookup(const RuntimeExport *table, size_t count, const char *name) { (void)table; (void)count; (void)name; return 0; }
void runtime_pad_set_speaker(int enable) { (void)enable; }

static uint32_t u32(const unsigned char *p) { uint32_t v; memcpy(&v,p,4); return v; }
static uint16_t u16(const unsigned char *p) { uint16_t v; memcpy(&v,p,2); return v; }

static unsigned char *load(const char *path, size_t *size) {
    FILE *f=fopen(path,"rb"); assert(f);
    fseek(f,0,SEEK_END); *size=(size_t)ftell(f); rewind(f);
    unsigned char *b=malloc(*size); assert(b && fread(b,1,*size,f)==*size);
    fclose(f); return b;
}
static int16_t s16(float x) { float y=x*32768.0f; return (int16_t)(y>=32767 ? 32767 : y<=-32768 ? -32768 : lrintf(y)); }
static int16_t *reference(const char *path, size_t *count) {
    AVFormatContext *in=NULL;
    assert(!avformat_open_input(&in,path,NULL,NULL) && avformat_find_stream_info(in,NULL)>=0);
    AVCodecContext *c=avcodec_alloc_context3(avcodec_find_decoder(AV_CODEC_ID_VORBIS));
    assert(c && avcodec_parameters_to_context(c,in->streams[0]->codecpar)>=0 && !avcodec_open2(c,NULL,NULL));
    AVPacket *p=av_packet_alloc(); AVFrame *f=av_frame_alloc();
    int16_t *out=NULL; size_t n=0, room=0;
    for (int end=0;!end;) {
        end=av_read_frame(in,p)<0;
        assert(avcodec_send_packet(c,end ? NULL : p)>=0);
        av_packet_unref(p);
        while (avcodec_receive_frame(c,f)>=0) {
            if (n+(size_t)f->nb_samples>room) { room=(room+(size_t)f->nb_samples)*2; out=realloc(out,room*4); assert(out); }
            for (int i=0;i<f->nb_samples;++i,++n) { out[2*n]=s16(((float *)f->data[0])[i]); out[2*n+1]=s16(((float *)f->data[1])[i]); }
            av_frame_unref(f);
        }
    }
    av_frame_free(&f); av_packet_free(&p); avcodec_free_context(&c); avformat_close_input(&in);
    *count=n; return out;
}

/* Blocks from `first` on: drops `drop` samples, then compares with ref[at...] until `until`. */
static void play(int32_t handle, const unsigned char *data, uint32_t bytes, unsigned block, uint32_t first, size_t drop,
                 const int16_t *ref, size_t at, size_t until, size_t *wrong, int *worst) {
    static int16_t pcm[1024*2];
    for (uint32_t k=first;at<until;++k) {
        assert((k+1)*block<=bytes);
        AudiodecBuffer in={sizeof(in),0,(void *)(data+k*block),bytes-k*block,0}, out={sizeof(out),0,pcm,sizeof(pcm),0};
        AudiodecControl control={.input=&in,.output=&out};
        assert(!audiodec_decode(handle,&control) && in.bytes==block && out.bytes==sizeof(pcm));
        for (size_t i=0;i<1024 && at<until;++i) {
            if (drop) { --drop; continue; }
            const int a=abs(pcm[2*i]-ref[2*at]), b=abs(pcm[2*i+1]-ref[2*at+1]), d=a>b ? a : b;
            if (d>1) ++*wrong;
            if (d>*worst) *worst=d;
            ++at;
        }
    }
}

static const unsigned char *track(const unsigned char *b, const unsigned char *end, const char *ogg) {
    while (b+12<end && memcmp(b,"RIFF",4)) ++b;
    assert(b+12<end && !memcmp(b+8,"WAVE",4));
    const unsigned char *fmt=NULL, *fact=NULL, *smpl=NULL, *data=NULL, *stop=b+8+u32(b+4);
    assert(stop<=end);
    for (const unsigned char *c=b+12;c+8<=stop;c+=8+u32(c+4)) {
        if (!memcmp(c,"fmt ",4)) fmt=c+8;
        if (!memcmp(c,"fact",4)) fact=c+8;
        if (!memcmp(c,"smpl",4)) smpl=c+8;
        if (!memcmp(c,"data",4)) data=c+8;
    }
    assert(fmt && fact && smpl && data);
    const uint32_t bytes=u32(data-4), samples=u32(fact), skip=u32(fact+8), loop=u32(smpl+0x2c)-skip, last=u32(smpl+0x30)-skip;
    const unsigned block=u16(fmt+12);
    size_t n; int16_t *ref=reference(ogg,&n);
    assert(n==samples && last==samples-1 && loop<last && block<=2048 && bytes%block==0);
    /* What the game checks (0xc82dc0) and how far it reads before it jumps back (0xc83300). */
    assert((samples+skip+1023)/1024==bytes/block);
    assert((uint64_t)((last-1+skip+1024)/1024)*1024>=(uint64_t)last+1+skip);

    AudiodecAt9Param param={sizeof(param),1,{0}}; memcpy(param.config,fmt+0x2c,4);
    uint32_t info[9]={36};
    AudiodecControl create={.param=&param,.info=info};
    int32_t handle=audiodec_create(&create,1);
    assert(handle>0 && info[1]==2 && info[2]==48000);
    size_t wrong=0; int worst=0;
    play(handle,data,bytes,block,0,skip,ref,0,n,&wrong,&worst);
    for (int i=0;i<2;++i) {            /* the loop, as the game starts it (0xc83840) */
        if (i) assert(!audiodec_clear(handle));
        else {                         /* a new decoder: the headers' blocks come before the loop */
            assert(!audiodec_delete(handle));
            info[0]=36; handle=audiodec_create(&create,1);
            assert(handle>0);
        }
        play(handle,data,bytes,block,loop/1024,skip+loop%1024,ref,loop,i ? loop+20000<n ? loop+20000 : n : n,&wrong,&worst);
    }
    assert(!audiodec_delete(handle));
    printf("%s: %zu samples, loop at %u, blocks of %u, delay %u: %zu wrong, largest difference %d\n",ogg,n,loop,block,skip/1024,wrong,worst);
    assert(!wrong);
    free(ref);
    return stop;
}

int main(int argc, char **argv) {
    assert(argc>2 && !audiodec_init(1));
    size_t size; unsigned char *b=load(argv[1],&size); const unsigned char *p=b;
    for (int i=2;i<argc;++i) p=track(p,b+size,argv[i]);
    AudiodecAt9Param param={sizeof(param),1,{0xfe,0x76,0x18,0xf0}}; uint32_t info[9]={36}; /* ATRAC9 still works */
    AudiodecControl create={.param=&param,.info=info};
    int32_t handle=audiodec_create(&create,1);
    assert(handle>0 && info[1]==6 && !audiodec_clear(handle) && !audiodec_delete(handle) && audiodec_delete(handle)<0);
    puts("vorbis music ok");
    return 0;
}
