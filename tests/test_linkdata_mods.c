/* Generic LINKDATA0..3 virtual slot overrides (src/runtime_voice.c, SANCTUARY_LINKDATA_MODS). */
#define _GNU_SOURCE
#include "runtime.h"
#include "runtime_voice.h"
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>

#undef assert
#define assert(x) ((x) ? (void)0 : (fprintf(stderr,"%s:%d: failed: %s\n",__FILE__,__LINE__,#x), fflush(NULL), _Exit(1)))

static void write_file(const char *path,const void *data,size_t size) {
    FILE *f=fopen(path,"wb");
    assert(f);
    assert(fwrite(data,1,size,f)==size);
    fclose(f);
}

int main(void) {
    char tmp[]="out/tmp_linkdata_mods";
    mkdir("out",0755);
    mkdir(tmp,0755);

    char idx_path[256], bin_path[256], mod1_path[256], mod3_path[256], man_path[256];
    snprintf(idx_path,sizeof(idx_path),"%s/LINKDATA1.IDX",tmp);
    snprintf(bin_path,sizeof(bin_path),"%s/LINKDATA1.BIN",tmp);
    snprintf(mod1_path,sizeof(mod1_path),"%s/slot1.bin",tmp);
    snprintf(mod3_path,sizeof(mod3_path),"%s/slot3.bin",tmp);
    snprintf(man_path,sizeof(man_path),"%s/manifest.txt",tmp);

    /* Base LINKDATA1: 4 slots, 256 bytes each. */
    unsigned char base_bin[1024];
    for (unsigned s=0;s<4;++s) memset(base_bin+s*256,(int)(0x10+s),256);
    uint64_t recs[4][4];
    for (unsigned s=0;s<4;++s) {
        recs[s][0]=s*256; recs[s][1]=256; recs[s][2]=256; recs[s][3]=0;
    }
    write_file(idx_path,recs,sizeof(recs));
    write_file(bin_path,base_bin,sizeof(base_bin));

    const char *mod1="UNCOMPRESSED_MOD_SLOT_1_DATA!";
    const char *mod3="FAKE_COMPRESSED_PAYLOAD_3";
    write_file(mod1_path,mod1,strlen(mod1));
    write_file(mod3_path,mod3,strlen(mod3));

    char manifest[1024];
    int mlen=snprintf(manifest,sizeof(manifest),
                      "# test manifest\n"
                      "1\t1\t999\t0\t%s\n"
                      "1\t3\t4096\t1\t%s\n",
                      mod1_path,mod3_path);
    write_file(man_path,manifest,(size_t)mlen);

    _putenv_s("SANCTUARY_VOICE_DIR","");
    _putenv_s("SANCTUARY_LINKDATA_MODS",man_path);
    runtime_voice_paths(1,idx_path,bin_path);

    int k_idx=runtime_voice_kind("/app0/LINKDATA1.IDX");
    int k_bin=runtime_voice_kind("/app0/LINKDATA1.BIN");
    assert(k_idx!=VOICE_NONE && k_bin!=VOICE_NONE);
    assert(runtime_voice_kind("/app0/LINKDATA2.IDX")==VOICE_NONE);

    uint64_t out_recs[4][4];
    assert(runtime_voice_size(k_idx)==sizeof(out_recs));
    assert(runtime_voice_pread(k_idx,-1,out_recs,sizeof(out_recs),0)==(int64_t)sizeof(out_recs));

    /* Slots 0 and 2 unchanged. */
    assert(out_recs[0][0]==0 && out_recs[0][1]==256 && out_recs[0][2]==256 && out_recs[0][3]==0);
    assert(out_recs[2][0]==512 && out_recs[2][1]==256 && out_recs[2][2]==256 && out_recs[2][3]==0);
    /* Slot 1: uncompressed override forces unpacked_size = stored. */
    assert(out_recs[1][0]==1024 && out_recs[1][1]==strlen(mod1) && out_recs[1][2]==strlen(mod1) && out_recs[1][3]==0);
    /* Slot 3: compressed override keeps declared unpacked_size = 4096, flags = 1, aligned after slot 1. */
    assert(out_recs[3][0]==1280 && out_recs[3][1]==4096 && out_recs[3][2]==strlen(mod3) && out_recs[3][3]==1);
    assert(runtime_voice_size(k_bin)==1536);

    int bin_fd=open(bin_path,O_RDONLY|O_BINARY);
    assert(bin_fd>=0);
    unsigned char buf[1536];
    memset(buf,0xaa,sizeof(buf));
    assert(runtime_voice_pread(k_bin,bin_fd,buf,sizeof(buf),0)==(int64_t)sizeof(buf));
    close(bin_fd);

    /* Base bytes intact, mod1 and mod3 exact, padding zeroed. */
    assert(!memcmp(buf,base_bin,1024));
    assert(!memcmp(buf+1024,mod1,strlen(mod1)));
    for (size_t i=1024+strlen(mod1);i<1280;++i) assert(buf[i]==0);
    assert(!memcmp(buf+1280,mod3,strlen(mod3)));
    for (size_t i=1280+strlen(mod3);i<1536;++i) assert(buf[i]==0);

    puts("PASS: LINKDATA mod slot overrides");
    return 0;
}
