/* Add-on folders the way DW8XL reads them (GitHub #54): list, mount, walk USRDIR/DLC/INFO, unmount,
 * and later mount again for a USRDIR/DLC/DATA file. The game keeps its own data right after the
 * 16-byte mount point, so nothing may be written past it. */
#include "../src/runtime_file.c"
#include <assert.h>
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
/* Nor the game's models. */
void runtime_model_init(int file,int index,int bin) { (void)file; (void)index; (void)bin; }
void runtime_model_read(int file,void *buffer,uint64_t size,uint64_t offset) { (void)file; (void)buffer; (void)size; (void)offset; }

typedef struct { char label[17]; uint8_t pad[3]; uint32_t status; } Info;
typedef int32_t (ABI *Module)(uint16_t);
typedef int32_t (ABI *Init)(const void *,void *);
typedef int32_t (ABI *List)(uint32_t,void *,uint32_t,uint32_t *);
typedef int32_t (ABI *MountAddon)(uint32_t,const char *,char *);
typedef int32_t (ABI *Unmount)(const char *);
#define GET(t,n) ((t)runtime_content_resolve(n))
#define ADDONS 20 /* more than the mount table had room for before */

static char root[512];
static void make(const char *relative) {
    char path[1024]; snprintf(path,sizeof(path),"%s/%s",root,relative);
    assert(!mkdir(path,0755));
}
static void put(const char *relative,const char *text) {
    char path[1024]; snprintf(path,sizeof(path),"%s/%s",root,relative);
    FILE *f=fopen(path,"wb"); assert(f); assert(fputs(text,f)>=0); assert(!fclose(f));
}
static void expect(const char *guest,const char *text) {
    int fd=(int)do_open(guest,0,0); assert(fd>=3);
    char content[64]={0}; size_t n=strlen(text);
    assert(do_read(fd,content,sizeof(content)-1)==(int64_t)n && !strcmp(content,text));
    assert(!do_close(fd));
}
static void set_folders(const char *value) {
#ifdef _WIN32
    assert(!_putenv_s("SANCTUARY_ADDCONT_DIR",value));
#else
    assert(!setenv("SANCTUARY_ADDCONT_DIR",value,1));
#endif
}
int main(int argc,char **argv) {
    assert(argc==2); /* a new folder for the test's files */
    snprintf(root,sizeof(root),"%s",argv[1]);
    assert(!mkdir(root,0755));
    make("app0"); make("dlc"); make("dlc/short");
    char name[256];
    for (int i=0;i<ADDONS;++i) {
        snprintf(name,sizeof(name),"dlc/DW8XLADDON%06d",i); make(name);
        if (i==3) continue; /* an add-on without data */
        const char *const parts[]={"USRDIR","USRDIR/DLC","USRDIR/DLC/INFO","USRDIR/DLC/DATA"};
        for (int k=0;k<4;++k) { snprintf(name,sizeof(name),"dlc/DW8XLADDON%06d/%s",i,parts[k]); make(name); }
        char text[32]; snprintf(text,sizeof(text),"info %d",i);
        snprintf(name,sizeof(name),"dlc/DW8XLADDON%06d/USRDIR/DLC/INFO/%d.bin",i,300000+i); put(name,text);
        snprintf(text,sizeof(text),"data %d",i);
        snprintf(name,sizeof(name),"dlc/DW8XLADDON%06d/USRDIR/DLC/DATA/%05d.bin",i,i); put(name,text);
    }
    char app0[600],user[600],folder[600];
    snprintf(app0,sizeof(app0),"%s/app0",root); snprintf(user,sizeof(user),"%s/user",root);
    snprintf(folder,sizeof(folder),"%s/dlc",root);
    set_folders(folder);
    runtime_file_configure(app0,user);

    const uint32_t profile[]={3,0,0,0,0};
    runtime_content_configure(profile);
    Module load=GET(Module,"g8cM39EUZ6o#libSceSysmodule");
    Init init=GET(Init,"R9lA82OraNs#libSceAppContent");
    List list=GET(List,"xnd8BJzAxmk#libSceAppContent");
    MountAddon mount=GET(MountAddon,"VANhIWcqYak#libSceAppContent");
    Unmount unmount=GET(Unmount,"3rHWaV-1KC4#libSceAppContent");
    unsigned char reserved[32]={0}, boot[40];
    assert(!load(0xb4) && !init(reserved,boot));

    uint32_t count=0;
    assert(!list(0,NULL,0,&count) && count==ADDONS); /* "short" is no label */
    Info info[ADDONS]; assert(!list(0,info,count,&count) && count==ADDONS);
    struct { char point[16]; uint32_t uses; char label[17]; } kept[ADDONS];
    int with_data=0;
    for (uint32_t i=0;i<count;++i) {
        assert(info[i].status==4);
        memset(&kept[i],0,sizeof(kept[i])); kept[i].uses=0x12345678;
        assert(!mount(0,info[i].label,kept[i].point));
        assert(kept[i].uses==0x12345678 && !strncmp(kept[i].point,"/addcont",8) && strlen(kept[i].point)<16);
        const int number=atoi(info[i].label+10);
        char path[300]; snprintf(path,sizeof(path),"%s/USRDIR/DLC/INFO",kept[i].point);
        GuestStat s;
        if (number==3) { assert(do_stat(path,&s)<0); continue; }
        assert(!do_stat(path,&s) && s.blksize>=512);
        int dir=(int)do_open(path,0x20000,0); assert(dir>=3);
        char *entries=malloc(s.blksize); assert(entries);
        int64_t bytes=do_getdents(dir,entries,s.blksize,NULL); assert(bytes>0);
        int files=0;
        for (int64_t p=0;p<bytes;) {
            uint16_t length; memcpy(&length,entries+p+4,2); assert(length);
            if (entries[p+6]==8) { /* a regular file */
                char file[600],text[32];
                snprintf(file,sizeof(file),"%s/%s",path,entries+p+8);
                snprintf(text,sizeof(text),"info %d",number); expect(file,text); ++files;
            }
            p+=length;
        }
        assert(files==1); ++with_data;
        free(entries); assert(!do_close(dir));
    }
    assert(with_data==ADDONS-1);
    /* All of them are mounted at once, each at its own place. */
    for (uint32_t i=0;i<count;++i) for (uint32_t j=0;j<i;++j) assert(strcmp(kept[i].point,kept[j].point));

    char again[16], data[300], text[32];
    const int number=atoi(info[0].label+10);
    snprintf(data,sizeof(data),"%s/USRDIR/DLC/DATA/%05d.bin",kept[0].point,number);
    snprintf(text,sizeof(text),"data %d",number);
    assert(!mount(0,info[0].label,again) && !strcmp(again,kept[0].point));
    assert(!unmount(again)); expect(data,text);  /* still mounted once */
    /* The player's files are never written. */
    assert(do_open(data,2,0)==-EROFS && do_open(data,0x601,0644)==-EROFS);
    assert(path_op(data,2,0)==-EROFS && do_rename(data,"/data/taken")==-EROFS && do_truncate(data,0)==-EROFS);
    assert(!unmount(kept[0].point)); assert(do_open(data,0,0)<0);
    assert((uint32_t)unmount(kept[0].point)==0x80d90004);
    assert(!mount(0,info[0].label,again)); expect(data,text); assert(!unmount(again));

    assert((uint32_t)mount(0,"NOT_AN_ADDON_000",again)==0x80d90005);
    assert((uint32_t)mount(1,info[0].label,again)==0x80d90005);
    assert((uint32_t)mount(0,NULL,again)==0x80d90002 && (uint32_t)mount(0,info[0].label,NULL)==0x80d90002);
    assert((uint32_t)unmount(NULL)==0x80d90002);
    puts("PASS: add-ons listed, mounted, read as the game does, read-only and unmounted");
    return 0;
}
