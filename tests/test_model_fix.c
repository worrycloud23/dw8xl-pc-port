/* Lu Lingqi's forehead jewel (GitHub #32): the model as the game reads it from LINKDATA1.BIN and from
 * the update's own file. Without arguments: small files made here. With the game's folder: its real
 * files (the update's in PATCH/DATA of that folder; a folder may have only one of the two). */
#include "../src/runtime_file.c"
#include <zlib.h>
static int32_t guest_errno;
int32_t *runtime_errno(void) { return &guest_errno; }
int32_t runtime_guest_errno(int e) { return e; }
uintptr_t runtime_lookup(const RuntimeExport *table,size_t n,const char *name) {
    for (size_t i=0;i<n;++i) if (!strcmp(table[i].name,name)) return (uintptr_t)table[i].function;
    return 0;
}
/* No voice folder in this test. */
void runtime_voice_paths(unsigned pack,const char *index,const char *bin) { (void)pack; (void)index; (void)bin; }
int runtime_voice_kind(const char *guest) { (void)guest; return VOICE_NONE; }
uint64_t runtime_voice_size(int kind) { (void)kind; return 0; }
int64_t runtime_voice_pread(int kind,int fd,void *buffer,uint64_t size,uint64_t offset) {
    (void)kind; (void)fd; (void)buffer; (void)size; (void)offset; return -1;
}
int runtime_voice_movie(const char *rest,char *out,size_t size) { (void)rest; (void)out; (void)size; return 0; }

#define CHECK(x) do { if (!(x)) { printf("line %d failed: %s\n",__LINE__,#x); fflush(stdout); _Exit(1); } } while (0)
enum { CHUNK=0x40000, FIRST=189380, COUNT=60, STRIDE=64 };
#define UPDATE "PATCH/DATA/U081_Ryoreiki_00.bin.gz"
static unsigned char chunk[CHUNK], packed[CHUNK*2], got[CHUNK*4], plain[CHUNK*4], back[CHUNK];

/* An archive with the two entries; `other`: the second one is a model without the jewel. */
static void make_archive(const char *folder,int other) {
    char path[600];
    static uint64_t index[7604][4];
    snprintf(path,sizeof(path),"%s/LINKDATA1.BIN",folder);
    FILE *f=fopen(path,"wb"); CHECK(f);
    uint32_t seed=1;
    for (int i=0;i<CHUNK;++i) { seed=seed*1103515245u+12345u; chunk[i]=(unsigned char)(seed>>16&15); }
    for (int e=0;e<2;++e) {
        for (int i=0;i<COUNT;++i) {
            const float w=.84f+.001f*(float)i, v[6]={.01f*(float)(i-30),162.5f+.03f*(float)i,13.5f,other && e ? 1.f : w,other && e ? 0.f : 1.f-w,0};
            static const unsigned char bones[4]={12,9,0,0};
            memcpy(chunk+FIRST+i*STRIDE,v,24); memcpy(chunk+FIRST+i*STRIDE+24,bones,4);
        }
        uLongf size=sizeof(packed);
        CHECK(compress2(packed,&size,chunk,CHUNK,Z_BEST_COMPRESSION)==Z_OK);
        const uint32_t length=(uint32_t)size, table[5]={CHUNK,2,CHUNK+100,length+4,104};
        static const unsigned char zeros[128];
        const uint64_t start=(uint64_t)ftell(f);
        CHECK(fwrite(table,1,sizeof(table),f)==sizeof(table) && fwrite(zeros,1,128-sizeof(table),f)==128-sizeof(table));
        CHECK(fwrite(&length,1,4,f)==4 && fwrite(packed,1,length,f)==length);
        CHECK(fwrite(zeros,1,128-(length+4)%128,f)==128-(length+4)%128 && fwrite(chunk,1,128,f)==128);
        index[7602+e][0]=start; index[7602+e][1]=CHUNK+100; index[7602+e][2]=(uint64_t)ftell(f)-start; index[7602+e][3]=1;
    }
    CHECK(!fclose(f));
    /* The update's file: the first entry alone, from its table on. */
    snprintf(path,sizeof(path),"%s/PATCH",folder); CHECK(!mkdir(path,0755));
    snprintf(path,sizeof(path),"%s/PATCH/DATA",folder); CHECK(!mkdir(path,0755));
    snprintf(path,sizeof(path),"%s/LINKDATA1.BIN",folder); f=fopen(path,"rb");
    CHECK(f && !fseek(f,(long)index[7602][0],SEEK_SET) && fread(plain,1,index[7602][2],f)==index[7602][2]); CHECK(!fclose(f));
    snprintf(path,sizeof(path),"%s/" UPDATE,folder); f=fopen(path,"wb");
    CHECK(f && fwrite(plain,1,index[7602][2],f)==index[7602][2]); CHECK(!fclose(f));
    snprintf(path,sizeof(path),"%s/LINKDATA1.IDX",folder);
    f=fopen(path,"wb"); CHECK(f && fwrite(index,1,sizeof(index),f)==sizeof(index)); CHECK(!fclose(f));
}
static int host_file(const char *folder,const char *name) {
    char path[600];
    snprintf(path,sizeof(path),"%s/%s",folder,name);
    return open(path,host_flags(0));
}
/* One model: `size` bytes at `start` of the guest's file; bin: the same file on the host. */
static void check_model(const char *guest,int bin,const char *name,uint64_t start,uint64_t size,int fixed) {
    const int fd=(int)do_open(guest,0,0); CHECK(fd>=3);
    uint32_t table[4];
    CHECK(pread(bin,table,16,(int64_t)start)==16);
    const uint64_t at=(12+4*(uint64_t)table[1]+127)&~(uint64_t)127;
    if (size>sizeof(got)) size=sizeof(got);
    CHECK(pread(bin,plain,size,(int64_t)start)==(ssize_t)size);
    CHECK(do_pread(fd,got,size,(int64_t)start)==(int64_t)size);
    /* Only the first chunk's stream may differ. */
    CHECK(!memcmp(got,plain,at+4) && !memcmp(got+at+table[3],plain+at+table[3],size-at-table[3]));
    CHECK(!!memcmp(got,plain,size)==fixed);
    z_stream z={.next_in=got+at+4,.avail_in=table[3]-4,.next_out=back,.avail_out=CHUNK};
    CHECK(inflateInit(&z)==Z_OK && inflate(&z,Z_FINISH)==Z_STREAM_END && z.total_out==CHUNK);
    printf("%s: %u of %u bytes used, %s\n",name,(unsigned)z.total_in,table[3]-4,fixed ? "changed" : "as it is");
    inflateEnd(&z);
    uLongf n=CHUNK; CHECK(uncompress(chunk,&n,plain+at+4,table[3]-4)==Z_OK && n==CHUNK);
    for (int i=0;i<CHUNK;++i) {
        const int v=(i-FIRST)/STRIDE, k=(i-FIRST)%STRIDE;
        if (i>=FIRST && v<COUNT && k>=12 && k<24 && fixed) continue;
        CHECK(back[i]==chunk[i]);
    }
    for (int i=0;i<COUNT && fixed;++i) {
        float w[3]; memcpy(w,back+FIRST+i*STRIDE+12,12); CHECK(w[0]==1.f && w[1]==0.f && w[2]==0.f);
    }
    /* The same bytes with read() in pieces, and with pread() across the ends of the stream. */
    static unsigned char piece[CHUNK*4];
    CHECK(do_lseek(fd,(int64_t)start,0)==(int64_t)start);
    for (uint64_t done=0;done<size;) {
        const uint64_t want=size-done<40961 ? size-done : 40961;
        CHECK(do_read(fd,piece+done,want)==(int64_t)want); done+=want;
    }
    CHECK(!memcmp(piece,got,size));
    const uint64_t places[]={at+3,at+4,at+5,at+table[3]-1,at+table[3]};
    for (unsigned i=0;i<sizeof(places)/sizeof(places[0]);++i) {
        CHECK(do_pread(fd,piece,1,(int64_t)(start+places[i]))==1 && piece[0]==got[places[i]]);
        CHECK(do_pread(fd,piece,9,(int64_t)(start+places[i]-4))==9 && !memcmp(piece,got+places[i]-4,9));
    }
    CHECK(!do_close(fd));
}
/* `fixed`: which of the archive's two entries must come out changed; the update's file as the first. */
static void check(const char *folder,const int fixed[2]) {
    const int index=host_file(folder,"LINKDATA1.IDX"), bin=host_file(folder,"LINKDATA1.BIN"), update=host_file(folder,UPDATE);
    CHECK((index>=0 && bin>=0) || update>=0);
    for (int e=0;e<2 && index>=0 && bin>=0;++e) {
        uint64_t record[4]; char name[32];
        CHECK(pread(index,record,32,(7602+e)*32)==32);
        snprintf(name,sizeof(name),"entry %d",7602+e);
        check_model("/app0/LINKDATA1.BIN",bin,name,record[0],record[2],fixed[e]);
    }
    if (update>=0) check_model("/app0/" UPDATE,update,"update",0,(uint64_t)lseek(update,0,SEEK_END),fixed[0]);
    if (index>=0) close(index);
    if (bin>=0) close(bin);
    if (update>=0) close(update);
}
int main(int argc,char **argv) {
    static const int both[2]={1,1}, first[2]={1,0}, none[2]={0,0};
    const char *mode=argc>1 ? argv[1] : "both", *temp=getenv("TEMP");
    char folder[300], path[600];
    /* The runtime makes its writable folders in here, never in the game's folder. */
    snprintf(folder,sizeof(folder),"%s/dw8xl-model-test-%s-%d",temp ? temp : "/tmp",mode,(int)getpid());
    CHECK(!mkdir(folder,0755));
    if (argc>2) {   /* the game's folder */
        runtime_file_configure(argv[2],folder);
        check(argv[2],!strcmp(mode,"off") ? none : both);
    } else {
        make_archive(folder,!strcmp(mode,"other"));
        runtime_file_configure(folder,folder);
        check(folder,!strcmp(mode,"off") ? none : !strcmp(mode,"other") ? first : both);
        static const char *const files[]={"LINKDATA1.BIN","LINKDATA1.IDX",UPDATE};
        for (int i=0;i<3;++i) { snprintf(path,sizeof(path),"%s/%s",folder,files[i]); CHECK(!remove(path)); }
    }
    static const char *const folders[]={"PATCH/DATA","PATCH","data","download0","temp0"};
    for (int i=argc>2 ? 2 : 0;i<5;++i) { snprintf(path,sizeof(path),"%s/%s",folder,folders[i]); CHECK(!rmdir(path)); }
    CHECK(!rmdir(folder));
    printf("model fix (%s): ok\n",mode);
    return 0;
}
