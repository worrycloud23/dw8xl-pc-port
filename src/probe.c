/* Minimal x86-64 native loader experiment. Not a PS4 emulator or game port. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <inttypes.h>
#include "runtime.h"
#include "cpu_check.h"
#include "isa_rewrite.h"
#include "gpu/sanctuarygpu.h"
#ifdef _WIN32
#include "redzone.h"
#endif
#if !defined(__x86_64__) || !defined(__GNUC__)
#error This prototype requires x86-64 GCC or Clang (including MinGW).
#endif
#ifdef _WIN32
#include <windows.h>
#include <tlhelp32.h>
#include <io.h>
#else
#include <sys/mman.h>
#include <malloc.h>
#include <unistd.h>
#include <signal.h>
#include <ucontext.h>
#include <fcntl.h>
#include <dlfcn.h>
#include <execinfo.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <sys/prctl.h>
#endif

typedef struct { uint64_t address, size, flags; } Segment;
typedef struct { uint64_t target, kind, value, addend; } Reloc;
static char (*names)[128];
static uint64_t import_count;
static unsigned char *image;
static uint64_t image_size;
unsigned char *runtime_image_base(void) { return image; }
static size_t page_size;
typedef struct { uint64_t base, size, init, tls_address, tls_memsz, tls_filesz, tls_module; } LinkedModule;
static LinkedModule modules[16];
static uint64_t module_count;
static int entered_game;
static int gpu_enabled;
static unsigned cpu_missing_sets; /* CPU_SET_* the host lacks; the guest code needs them rewritten */
static IsaTable *isa_table; /* rewritten sites (--isa-rewrite); the fault handlers and the report read it */
static void isa_report_hook(void) { isa_rewrite_report(isa_table, stdout); }
int vulkan_smoke(void);

static void fail(const char *message) { fprintf(stderr, "ERROR: %s\n", message); exit(1); }
static uint64_t read64(FILE *f) {
    unsigned char b[8];
    if (fread(b, 1, 8, f) != 8) fail("truncated boot file");
    uint64_t n = 0;
    for (int i = 7; i >= 0; --i) n = (n << 8) | b[i];
    return n;
}
static size_t round_page(size_t size) { return (size + page_size - 1) & ~(page_size - 1); }
static void *allocate(size_t size) {
    void *low=runtime_low_map(size,PROT_READ|PROT_WRITE);
    if (low) return low;
#ifdef _WIN32
    void *p = VirtualAlloc(NULL, size, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    if (!p) fail("VirtualAlloc failed");
#else
    void *p = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) fail("mmap failed");
#endif
    return p;
}
static void protect(void *p, size_t size, unsigned flags) {
#ifdef _WIN32
    DWORD old, mode = PAGE_NOACCESS;
    if (flags & 1) mode = (flags & 2) ? PAGE_EXECUTE_READWRITE : PAGE_EXECUTE_READ;
    else if (flags & 2) mode = PAGE_READWRITE;
    else if (flags & 4) mode = PAGE_READONLY;
    if (!VirtualProtect(p, size, mode, &old)) fail("VirtualProtect failed");
    FlushInstructionCache(GetCurrentProcess(), p, size);
#else
    int mode = ((flags & 4) ? PROT_READ : 0) | ((flags & 2) ? PROT_WRITE : 0) | ((flags & 1) ? PROT_EXEC : 0);
    if (mprotect(p, size, mode)) fail("mprotect failed");
#endif
}
static ABI __attribute__((noreturn)) void unresolved(uint32_t id, uintptr_t argument) {
    if (id >= import_count) fail("bad import trap index");
    printf("STOP: first unsupported PS4 import: %s (index %u)\n", names[id], id);
    printf("API: %s\n", runtime_import_name(names[id]));
    printf("Caller return offset: 0x%" PRIxPTR "; first argument: 0x%" PRIxPTR "\n",
           (uintptr_t)__builtin_return_address(0) - (uintptr_t)image, argument);
    uintptr_t caller=(uintptr_t)__builtin_return_address(0)-(uintptr_t)image;
    for (uint64_t m=0;m<module_count;++m)
        if (caller>=modules[m].base && caller-modules[m].base<modules[m].size)
            printf("Caller in linked module %" PRIu64 " (%s): +0x%" PRIxPTR "\n",m,m==0 ? "libc.prx" : "system module",caller-modules[m].base);
    runtime_report();
    puts(entered_game ? "Original guest entry instructions executed; game initialization is incomplete." :
                        "Native libc initialization is incomplete; game entry has not run.");
    runtime_log_drain();
    _exit(20); /* no destructors: GPU, audio and guest threads are still running */
}
#ifndef _WIN32
/* enter_on_stack(entry, arg0, arg1, stack_top): call entry(arg0,arg1) on a new stack. */
void enter_on_stack(void *entry, void *arg0, void *arg1, void *top);
__asm__(".text\n.globl enter_on_stack\nenter_on_stack:\n"
        " push %rbp\n mov %rsp,%rbp\n and $-16,%rcx\n mov %rcx,%rsp\n"
        " mov %rdi,%rax\n mov %rsi,%rdi\n mov %rdx,%rsi\n call *%rax\n"
        " mov %rbp,%rsp\n pop %rbp\n ret\n");
#endif
static ABI void guest_exit(void) { puts("Runtime: process finalizer callback reached"); }
#ifdef _WIN32
static void describe_address(char *out, size_t size, uintptr_t address) {
    HMODULE module=NULL;
    char name[MAX_PATH]="?";
    int site=isa_table ? isa_rewrite_site_of_stub(isa_table,address) : -1;
    if (site>=0 || (image && address-(uintptr_t)image<0x20000000)) {
        int n=snprintf(out,size,"guest offset 0x%" PRIxPTR,address-(uintptr_t)image);
        if (site>=0 && n>=0 && (size_t)n<size)
            snprintf(out+n,size-n," While emulating site 0x%" PRIx64 " (%s)",isa_table->sites[site].offset,isa_kind_name(isa_table->sites[site].kind));
        return;
    }
    if (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,(LPCSTR)address,&module) && module) {
        GetModuleFileNameA(module,name,sizeof(name));
        const char *base=strrchr(name,'\\');
        snprintf(out,size,"%s+0x%" PRIxPTR,base ? base+1 : name,address-(uintptr_t)module);
        return;
    }
    snprintf(out,size,"%p",(void *)address);
}
/* Watchdog (--timeout N): after N seconds, print every thread's position and the guest return
 * addresses found on its stack, then exit 124. Waiting threads sit in Windows code without frame
 * pointers, so the stack is scanned instead of walked.
 * ponytail: stack scan can list stale return addresses; use a debugger for exact frames. */
static unsigned watchdog_seconds;
/* Every other thread's position and the guest return addresses on its stack (resumed after). */
void runtime_ngs2_dump(FILE *out);
void runtime_eventflag_dump(FILE *out);
size_t runtime_eventflag_waited_unnamed(void **out, size_t max);
/* DW8XL hang reports: find the game's sound stream objects (KTSL2) by their event flag handle at
 * +0x10 in guest memory and print the fields its stream code uses (eboot 0xc55000-0xc5b000). */
static void dump_sound_streams(void) {
    void *flags[32];
    size_t n=runtime_eventflag_waited_unnamed(flags,32);
    if (!n) return;
    fputs("Sound stream objects (event flag at +0x10):\n",stderr);
    static unsigned char chunk[1<<20];
    uintptr_t ranges[2][2]={{(uintptr_t)image,(uintptr_t)image+image_size},{0x1000000000ull,0x2000000000ull}};
    unsigned found=0;
    for (int r=0;r<2;++r) {
        MEMORY_BASIC_INFORMATION info;
        for (uintptr_t at=ranges[r][0]; at<ranges[r][1] && VirtualQuery((void *)at,&info,sizeof(info)); at=(uintptr_t)info.BaseAddress+info.RegionSize) {
            if (info.State!=MEM_COMMIT || (info.Protect & (PAGE_GUARD|PAGE_NOACCESS)) || !(info.Protect & (PAGE_READWRITE|PAGE_READONLY|PAGE_EXECUTE_READWRITE|PAGE_WRITECOPY))) continue;
            uintptr_t end=(uintptr_t)info.BaseAddress+info.RegionSize;
            for (uintptr_t p=(uintptr_t)info.BaseAddress; p<end; p+=sizeof(chunk)) {
                SIZE_T want=end-p<sizeof(chunk) ? end-p : sizeof(chunk), got=0;
                if (!ReadProcessMemory(GetCurrentProcess(),(void *)p,chunk,want,&got)) continue;
                for (SIZE_T o=0; o+8<=got; o+=8) {
                    uint64_t v; memcpy(&v,chunk+o,8);
                    for (size_t k=0;k<n;++k) {
                        if (v!=(uint64_t)(uintptr_t)flags[k] || found>=24) continue;
                        uintptr_t obj=p+o-0x10;
                        static const unsigned short offs[]={0x88,0xa8,0xac,0xb0,0xf8,0xfc,0x100,0x104,0x1d8,0x248,0x24c,0x250,0x254,0x258,0x274,
                                                           0x7300,0x7304,0x7308,0x7360,0x7364,0x736c,0x738c,0xfe38,0xfe68,0xfe70,0xfe88};
                        fprintf(stderr," flag %p at %p (object %p):",flags[k],(void *)(p+o),(void *)obj);
                        for (size_t f=0;f<sizeof(offs)/sizeof(*offs);++f) {
                            uint32_t w=0; SIZE_T g=0;
                            if (ReadProcessMemory(GetCurrentProcess(),(void *)(obj+offs[f]),&w,4,&g) && g==4) fprintf(stderr," %x=%x",offs[f],w);
                        }
                        uint64_t voice=0; SIZE_T g=0;
                        if (ReadProcessMemory(GetCurrentProcess(),(void *)(obj+0xfe00),&voice,8,&g)) fprintf(stderr," voice@fe00=%llx",(unsigned long long)voice);
                        fputc('\n',stderr);
                        /* The head of the object as words, for fields not listed above. */
                        uint32_t head[0x2c0/4]; SIZE_T hg=0;
                        if (ReadProcessMemory(GetCurrentProcess(),(void *)obj,head,sizeof(head),&hg) && hg==sizeof(head)) {
                            for (size_t w=0;w<sizeof(head)/4;w+=16) {
                                fprintf(stderr,"   +%03zx:",w*4);
                                for (size_t q=w;q<w+16;++q) fprintf(stderr," %08x",head[q]);
                                fputc('\n',stderr);
                            }
                        }
                        ++found;
                    }
                }
            }
        }
    }
    fflush(stderr);
}
static void thread_name(HANDLE thread, char *out, size_t size) {
    typedef HRESULT (WINAPI *GetDescription)(HANDLE,PWSTR *);
    static GetDescription get_description;
    static int looked_up;
    if (!looked_up) { get_description=(GetDescription)(void (*)(void))GetProcAddress(GetModuleHandleA("kernel32.dll"),"GetThreadDescription"); looked_up=1; }
    out[0]=0;
    PWSTR wide=NULL;
    if (!get_description || FAILED(get_description(thread,&wide)) || !wide) return;
    size_t i=0;
    for (; wide[i] && i+1<size; ++i) out[i]=wide[i]<128 ? (char)wide[i] : '?';
    out[i]=0;
    LocalFree(wide);
}
static void dump_threads(void) {
    HANDLE snap=CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD,0);
    THREADENTRY32 entry={.dwSize=sizeof(entry)};
    const DWORD pid=GetCurrentProcessId(), self=GetCurrentThreadId();
    for (BOOL ok=Thread32First(snap,&entry); ok; ok=Thread32Next(snap,&entry)) {
        if (entry.th32OwnerProcessID!=pid || entry.th32ThreadID==self) continue;
        HANDLE thread=OpenThread(THREAD_SUSPEND_RESUME|THREAD_GET_CONTEXT|THREAD_QUERY_LIMITED_INFORMATION,FALSE,entry.th32ThreadID);
        if (!thread) continue;
        char name[64];
        thread_name(thread,name,sizeof(name));
        CONTEXT c={.ContextFlags=CONTEXT_CONTROL|CONTEXT_INTEGER};
        static uintptr_t stack[4096];
        SIZE_T got=0;
        BOOL have=FALSE;
        /* Only system calls while it is stopped: it may hold the heap, loader or stdio lock. */
        if (SuspendThread(thread)!=(DWORD)-1) {
            if ((have=GetThreadContext(thread,&c)))
                ReadProcessMemory(GetCurrentProcess(),(void *)(uintptr_t)c.Rsp,stack,sizeof(stack),&got);
            ResumeThread(thread);
        }
        if (have) {
            char where[MAX_PATH+96];
            describe_address(where,sizeof(where),(uintptr_t)c.Rip);
            fprintf(stderr,"thread %lu '%s' at %s rdi=0x%llx\n",entry.th32ThreadID,name,where,(unsigned long long)c.Rdi);
            for (size_t i=0, shown=0; i<got/sizeof(*stack) && shown<10; ++i)
                if (stack[i]-(uintptr_t)image<image_size) {
                    fprintf(stderr,"  guest return 0x%" PRIxPTR "\n",stack[i]-(uintptr_t)image); ++shown;
                }
        }
        CloseHandle(thread);
    }
    CloseHandle(snap);
    fflush(stderr);
}
/* After a hang report: where the threads that run game code are, 30 times over 3 s. A thread
 * that stays in one small range of game code is looping (#32: a collision worker in 0xd7b4bc);
 * one that moves around is working. */
static void sample_guest_threads(void) {
    enum { THREADS=512, SAMPLES=30 };
    static struct { DWORD id; HANDLE thread; uint32_t rip[SAMPLES]; unsigned n; } t[THREADS];
    unsigned count=0;
    HANDLE snap=CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD,0);
    THREADENTRY32 entry={.dwSize=sizeof(entry)};
    const DWORD pid=GetCurrentProcessId(), self=GetCurrentThreadId();
    for (BOOL ok=Thread32First(snap,&entry); ok && count<THREADS; ok=Thread32Next(snap,&entry)) {
        if (entry.th32OwnerProcessID!=pid || entry.th32ThreadID==self) continue;
        HANDLE thread=OpenThread(THREAD_SUSPEND_RESUME|THREAD_GET_CONTEXT|THREAD_QUERY_LIMITED_INFORMATION,FALSE,entry.th32ThreadID);
        if (!thread) continue;
        t[count].id=entry.th32ThreadID; t[count].thread=thread; t[count].n=0; ++count;
    }
    CloseHandle(snap);
    for (unsigned sample=0; sample<SAMPLES; ++sample, Sleep(100))
        for (unsigned i=0;i<count;++i) {
            CONTEXT c={.ContextFlags=CONTEXT_CONTROL};
            BOOL have=FALSE;
            if (SuspendThread(t[i].thread)!=(DWORD)-1) { have=GetThreadContext(t[i].thread,&c); ResumeThread(t[i].thread); }
            if (have && (uintptr_t)c.Rip-(uintptr_t)image<image_size) t[i].rip[t[i].n++]=(uint32_t)((uintptr_t)c.Rip-(uintptr_t)image);
        }
    fprintf(stderr,"Hang: threads in game code, %d samples over 3 s:\n",SAMPLES);
    for (unsigned i=0;i<count;++i) {
        if (t[i].n) {
            uint32_t low=t[i].rip[0], high=low, most=low;
            unsigned best=0;
            for (unsigned a=0;a<t[i].n;++a) {
                unsigned same=0;
                for (unsigned b=0;b<t[i].n;++b) same+=t[i].rip[b]==t[i].rip[a];
                if (same>best) { best=same; most=t[i].rip[a]; }
                if (t[i].rip[a]<low) low=t[i].rip[a];
                if (t[i].rip[a]>high) high=t[i].rip[a];
            }
            char name[64];
            thread_name(t[i].thread,name,sizeof(name));
            fprintf(stderr,"  thread %lu '%s': %u/%d in game code, 0x%x..0x%x, most at 0x%x (%u)\n",
                    t[i].id,name,t[i].n,SAMPLES,low,high,most,best);
        }
        CloseHandle(t[i].thread);
    }
    fflush(stderr);
}
static DWORD WINAPI watchdog_thread(LPVOID unused) {
    (void)unused;
    Sleep(watchdog_seconds*1000u);
    fputs("STOP: watchdog timeout; thread stacks:\n",stderr);
    dump_threads();
    runtime_log_drain();
    _exit(124);
}
/* SANCTUARY_DUMP_FILE=<file> (development): whenever that file appears, print the thread stacks and
 * delete it; the game goes on. For hangs that come after a given action (a black screen on loading). */
static DWORD WINAPI dump_request_thread(LPVOID path) {
    for (unsigned n=1;;Sleep(500)) {
        if (GetFileAttributesA((const char *)path)==INVALID_FILE_ATTRIBUTES) continue;
        fprintf(stderr,"DUMP %u: thread stacks on request:\n",n++);
        dump_threads();
        runtime_eventflag_dump(stderr);
        dump_sound_streams();
        runtime_ngs2_dump(stderr);
        runtime_report(); fflush(stdout);
        sample_guest_threads();
        DeleteFileA((const char *)path);
    }
    return 0;
}
/* A start that never gets to read the pad (black screen, #7 #19) puts the thread stacks in the
 * log once, for the bug report; the game goes on. Knack opens the pad early, so the reads count. */
static DWORD WINAPI start_watch_thread(LPVOID unused) {
    (void)unused;
    Sleep(90000);
    if (runtime_pad_opened) return 0;
    fputs("Start: the game has not read the pad after 90 s (black screen?); thread stacks for the bug report:\n",stderr);
    dump_threads();
    return 0;
}
/* A game that stops reading the pad or flipping frames for 10 s after its start (frozen picture
 * and sound, #32; a loading screen that stops, #34, may go on reading the pad) puts the thread
 * stacks in the log, for the bug report; the game goes on. The game reads the pad and flips every
 * frame, menus and loading screens included. Again after both resume, at most 3 times. */
static DWORD WINAPI hang_watch_thread(LPVOID unused) {
    (void)unused;
    while (!runtime_pad_opened) Sleep(1000);
    size_t last=runtime_pad_reads();
    unsigned long long last_flip=sanctuarygpu_flips();
    for (unsigned still=0, reports=0; reports<3; Sleep(1000)) {
        const size_t now=runtime_pad_reads();
        const unsigned long long flip=sanctuarygpu_flips();
        const int reading=now!=last, flipping=flip!=last_flip;
        last=now; last_flip=flip;
        if (reading && flipping) { still=0; continue; }
        if (++still!=10) continue;
        fprintf(stderr,"Hang: the game has not %s for 10 s (frozen?); thread stacks for the bug report:\n",
                reading ? "shown a new frame" : flipping ? "read the pad" : "read the pad or shown a new frame");
        dump_threads();
        runtime_eventflag_dump(stderr);
        runtime_report(); fflush(stdout); fflush(stderr);
        sample_guest_threads();
        ++reports;
    }
    return 0;
}
/* SANCTUARY_PROFILE=1: sample every thread's instruction pointer every 5 ms and print the hottest
 * addresses of each 5-second window (guest offsets, or host module+offset).
 * ponytail: suspends all threads per sample (slows the game a little); fine for finding hot loops. */
/* Guest instructions that hit GPU write tracking, counted while profiling (racy counts are fine). */
static int profiling;
static struct { uintptr_t rip; uint32_t count; } fault_sites[256];
static void profile_fault_site(uintptr_t rip) {
    for (size_t i=0;i<256;++i) {
        if (fault_sites[i].rip==rip || !fault_sites[i].rip) { fault_sites[i].rip=rip; ++fault_sites[i].count; return; }
    }
}
static DWORD WINAPI profiler_thread(LPVOID unused) {
    (void)unused;
    enum { SLOTS=8192, TOP=15, DEPTH=24 };
    static struct { uintptr_t key; uint32_t count; } table[SLOTS], inclusive[SLOTS];
    const DWORD pid=GetCurrentProcessId(), self=GetCurrentThreadId();
    /* SANCTUARY_PROFILE_THREAD=<part of a thread name>: only those threads, and the functions
     * on their stacks too (inclusive time: a function and what it calls). */
    const char *only=getenv("SANCTUARY_PROFILE_THREAD");
    if (only && !*only) only=NULL;
    for (unsigned window=1;;++window) {
        memset(table,0,sizeof(table));
        memset(inclusive,0,sizeof(inclusive));
        uint32_t samples=0;
        static DWORD ids[1024];
        static int nids;
        static ULONGLONG scanned;
        for (ULONGLONG end=GetTickCount64()+5000; GetTickCount64()<end; Sleep(only ? 1 : 5)) {
            /* The thread list (and, filtered, the names) is read once a second: with a filter the
             * samples then come every millisecond instead of every few dozen. */
            if (!only || GetTickCount64()-scanned>=1000) {
                scanned=GetTickCount64();
                nids=0;
                HANDLE snap=CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD,0);
                THREADENTRY32 entry={.dwSize=sizeof(entry)};
                for (BOOL ok=Thread32First(snap,&entry); ok && nids<1024; ok=Thread32Next(snap,&entry)) {
                    if (entry.th32OwnerProcessID!=pid || entry.th32ThreadID==self) continue;
                    if (only) {
                        HANDLE named=OpenThread(THREAD_QUERY_LIMITED_INFORMATION,FALSE,entry.th32ThreadID);
                        if (!named) continue;
                        char name[128];
                        thread_name(named,name,sizeof(name));
                        CloseHandle(named);
                        if (!strstr(name,only)) continue;
                    }
                    ids[nids++]=entry.th32ThreadID;
                }
                CloseHandle(snap);
            }
            for (int t=0; t<nids; ++t) {
                HANDLE thread=OpenThread(THREAD_SUSPEND_RESUME|THREAD_GET_CONTEXT,FALSE,ids[t]);
                if (!thread) continue;
                CONTEXT c={.ContextFlags=CONTEXT_FULL};
                if (SuspendThread(thread)!=(DWORD)-1) {
                    if (GetThreadContext(thread,&c)) {
                        uintptr_t key=(uintptr_t)c.Rip & ~(uintptr_t)15; /* 16-byte buckets */
                        size_t h=(key>>4)%SLOTS;
                        while (table[h].count && table[h].key!=key) h=(h+1)%SLOTS;
                        table[h].key=key; ++table[h].count; ++samples;
                        if (only) {
                            /* Walk the host frames (guest code has no unwind data: the walk ends there). */
                            CONTEXT f=c;
                            uintptr_t seen[DEPTH]; int nseen=0;
                            for (int d=0; d<DEPTH; ++d) {
                                DWORD64 image=0;
                                PRUNTIME_FUNCTION fn=RtlLookupFunctionEntry(f.Rip,&image,NULL);
                                if (!fn) break;
                                const uintptr_t start=(uintptr_t)(image+fn->BeginAddress);
                                int dup=0;
                                for (int k=0;k<nseen;++k) dup|=seen[k]==start;
                                if (!dup) {
                                    seen[nseen++]=start;
                                    size_t g=(start>>4)%SLOTS;
                                    while (inclusive[g].count && inclusive[g].key!=start) g=(g+1)%SLOTS;
                                    inclusive[g].key=start; ++inclusive[g].count;
                                }
                                PVOID handler_data=NULL; DWORD64 establisher=0;
                                RtlVirtualUnwind(UNW_FLAG_NHANDLER,image,f.Rip,fn,&f,&handler_data,&establisher,NULL);
                                if (!f.Rip) break;
                            }
                        }
                    }
                    ResumeThread(thread);
                }
                CloseHandle(thread);
            }
        }
        fprintf(stderr,"Profile window %u: %u samples; hottest:\n",window,samples);
        for (int n=0;n<TOP;++n) {
            size_t best=SLOTS;
            for (size_t i=0;i<SLOTS;++i) if (table[i].count && (best==SLOTS || table[i].count>table[best].count)) best=i;
            if (best==SLOTS) break;
            char where[MAX_PATH+96];
            describe_address(where,sizeof(where),table[best].key);
            fprintf(stderr,"  %5.1f%%  %s\n",100.0*table[best].count/(samples ? samples : 1),where);
            table[best].count=0;
        }
        if (only) {
            fprintf(stderr,"Profile window %u, functions by inclusive time (%s):\n",window,only);
            for (int n=0;n<30;++n) {
                size_t best=SLOTS;
                for (size_t i=0;i<SLOTS;++i) if (inclusive[i].count && (best==SLOTS || inclusive[i].count>inclusive[best].count)) best=i;
                if (best==SLOTS) break;
                char where[MAX_PATH+96];
                describe_address(where,sizeof(where),inclusive[best].key);
                fprintf(stderr,"  %5.1f%%  %s\n",100.0*inclusive[best].count/(samples ? samples : 1),where);
                inclusive[best].count=0;
            }
        }
        for (size_t i=0;i<256 && fault_sites[i].rip;++i) {
            if (!fault_sites[i].count) continue;
            char where[MAX_PATH+96];
            describe_address(where,sizeof(where),fault_sites[i].rip);
            fprintf(stderr,"  GPU write fault at %s: %u\n",where,fault_sites[i].count);
            fault_sites[i].count=0;
        }
        fflush(stderr);
    }
}
/* exit() while the game runs: who called it (other exit handlers may crash before they print). */
static void report_exit_caller(void) {
    void *frames[24];
    USHORT n=RtlCaptureStackBackTrace(1,24,frames,NULL);
    fprintf(stderr,"Runtime: exit() called by:\n");
    for (USHORT i=0;i<n;++i) {
        char where[MAX_PATH+96];
        describe_address(where,sizeof(where),(uintptr_t)frames[i]);
        fprintf(stderr,"  #%u %s\n",i,where);
    }
    fflush(stderr);
}
static int fatal_reported;
static void log_wait_written(int ms);
static LONG fatal_exception(EXCEPTION_POINTERS *info) {
    if (__atomic_exchange_n(&fatal_reported,1,__ATOMIC_ACQ_REL)) { Sleep(INFINITE); }
    /* What was printed before the fault is in the log above the report (stdout goes through a
     * writer thread; this report writes stderr directly). No stream lock is taken here. */
    log_wait_written(200);
    const EXCEPTION_RECORD *record=info->ExceptionRecord;
    const CONTEXT *c=info->ContextRecord;
    char where[MAX_PATH+64];
    describe_address(where,sizeof(where),(uintptr_t)c->Rip);
    if (record->ExceptionCode==EXCEPTION_ACCESS_VIOLATION && record->NumberParameters>=2)
        fprintf(stderr,"Fault: %s access to %p at %s (thread %lu)\n",
                record->ExceptionInformation[0]==1 ? "write" : record->ExceptionInformation[0]==8 ? "execute" : "read",
                (void *)record->ExceptionInformation[1],where,GetCurrentThreadId());
    else
        fprintf(stderr,"Fault: exception 0x%08lx at %s (thread %lu)\n",record->ExceptionCode,where,GetCurrentThreadId());
    fprintf(stderr,"  rax=%016llx rbx=%016llx rcx=%016llx rdx=%016llx\n  rsi=%016llx rdi=%016llx rbp=%016llx rsp=%016llx\n",
            c->Rax,c->Rbx,c->Rcx,c->Rdx,c->Rsi,c->Rdi,c->Rbp,c->Rsp);
    if (gpu_enabled) sanctuarygpu_dump_guest_writes(info);
    /* rbp chain (guest and host code keep frame pointers). */
    uintptr_t rbp=(uintptr_t)c->Rbp;
    for (int depth=0; depth<24 && rbp; ++depth) {
        uintptr_t frame[2];
        SIZE_T got=0;
        if (!ReadProcessMemory(GetCurrentProcess(),(void *)rbp,frame,sizeof(frame),&got) || got!=sizeof(frame) || frame[0]<=rbp) break;
        describe_address(where,sizeof(where),frame[1]);
        fprintf(stderr,"  #%d %s\n",depth,where);
        rbp=frame[0];
    }
    /* Host frames by their unwind data: Windows code and the runtime keep no rbp chain, so a
     * fault inside ntdll printed nothing above. Stops at the first frame without unwind data
     * (guest code: the rbp chain above covers it). */
    {
        CONTEXT u=*c;
        fprintf(stderr,"  unwind:\n");
        for (int depth=0; depth<32 && u.Rip; ++depth) {
            describe_address(where,sizeof(where),(uintptr_t)u.Rip);
            fprintf(stderr,"  u%d %s\n",depth,where);
            DWORD64 base=0;
            PRUNTIME_FUNCTION fn=RtlLookupFunctionEntry(u.Rip,&base,NULL);
            if (!fn) {
                /* A leaf function has no unwind data: its return address is at rsp. */
                DWORD64 ret=0;
                SIZE_T got=0;
                if (depth || !ReadProcessMemory(GetCurrentProcess(),(void *)u.Rsp,&ret,sizeof(ret),&got) || got!=sizeof(ret)) break;
                u.Rip=ret;
                u.Rsp+=8;
                continue;
            }
            PVOID handler_data=NULL;
            DWORD64 establisher=0;
            RtlVirtualUnwind(UNW_FLAG_NHANDLER,base,u.Rip,fn,&u,&handler_data,&establisher,NULL);
        }
    }
    if (isa_table) isa_rewrite_report(isa_table,stderr);
    runtime_log_drain();
    TerminateProcess(GetCurrentProcess(),3);
    return EXCEPTION_CONTINUE_SEARCH;
}
/* SANCTUARY_TRACE_CALLS=0xb29d10,... (development, Windows): logs calls of guest functions that
 * start with push %rbp: the arguments (rdi..r9, the first stack argument) and three return
 * addresses (the caller's, then up the rbp chain). The push is replaced with int3 and done by
 * the exception handler. SANCTUARY_TRACE_LIMIT: calls logged per function (default 12). */
#define WIN_TRACE_MAX 32
static uint64_t win_trace_offset[WIN_TRACE_MAX];
static unsigned win_trace_hits[WIN_TRACE_MAX], win_trace_count, win_trace_limit=12;
static void win_trace_install(void) {
    const char *list=getenv("SANCTUARY_TRACE_CALLS");
    if (!list || !*list) return;
    const char *limit=getenv("SANCTUARY_TRACE_LIMIT");
    if (limit) win_trace_limit=(unsigned)strtoul(limit,NULL,0);
    while (*list && win_trace_count<WIN_TRACE_MAX) {
        char *end;
        uint64_t offset=strtoull(list,&end,16);
        if (end==list) break;
        if (offset<image_size && image[offset]==0x55) {
            DWORD old;
            VirtualProtect(image+offset,1,PAGE_EXECUTE_READWRITE,&old);
            image[offset]=0xcc;
            VirtualProtect(image+offset,1,old,&old);
            FlushInstructionCache(GetCurrentProcess(),image+offset,1);
            win_trace_offset[win_trace_count++]=offset;
        } else {
            printf("Call trace: 0x%" PRIx64 " does not start with push %%rbp, skipped\n",offset);
        }
        list=*end ? end+1 : end;
    }
    printf("Call trace: %u functions\n",win_trace_count);
}
/* SANCTUARY_SKIP_CALLS=0x61af00,... (development): guest functions that start with push %rbp
 * return 0 at once (xor %eax,%eax; ret over their first 3 bytes), to see what they change. */
static void win_skip_install(void) {
    const char *list=getenv("SANCTUARY_SKIP_CALLS");
    while (list && *list) {
        char *end;
        uint64_t offset=strtoull(list,&end,16);
        if (end==list) break;
        if (offset+3<=image_size && image[offset]==0x55) {
            static const unsigned char ret0[3]={0x31,0xc0,0xc3};
            DWORD old;
            VirtualProtect(image+offset,3,PAGE_EXECUTE_READWRITE,&old);
            memcpy(image+offset,ret0,3);
            VirtualProtect(image+offset,3,old,&old);
            FlushInstructionCache(GetCurrentProcess(),image+offset,3);
            printf("Skipped calls: 0x%" PRIx64 " returns 0 at once\n",offset);
        } else {
            printf("Skipped calls: 0x%" PRIx64 " does not start with push %%rbp, left alone\n",offset);
        }
        list=*end ? end+1 : end;
    }
}
static uint64_t win_trace_guest(uint64_t address) {
    return address-(uintptr_t)image<image_size ? address-(uintptr_t)image : address;
}
static int win_trace_trap(CONTEXT *c) {
    uint64_t offset=(uint64_t)(c->Rip-(uintptr_t)image);
    for (unsigned i=0;i<win_trace_count;++i) {
        if (win_trace_offset[i]!=offset) continue;
        unsigned hit=__atomic_add_fetch(&win_trace_hits[i],1,__ATOMIC_RELAXED);
        if (hit<=win_trace_limit) {
            const uint64_t *stack=(const uint64_t *)c->Rsp, *frame=(const uint64_t *)c->Rbp;
            uint64_t up1=0, up2=0;
            if (frame && !IsBadReadPtr(frame,16)) {
                up1=frame[1];
                const uint64_t *next=(const uint64_t *)frame[0];
                if (next && !IsBadReadPtr(next,16)) up2=next[1];
            }
            printf("Call trace: 0x%" PRIx64 " #%u rdi=%llx rsi=%llx rdx=%llx rcx=%llx r8=%llx r9=%llx "
                   "[rsp+8]=%llx from 0x%llx <- 0x%llx <- 0x%llx\n",offset,hit,
                   (unsigned long long)c->Rdi,(unsigned long long)c->Rsi,(unsigned long long)c->Rdx,
                   (unsigned long long)c->Rcx,(unsigned long long)c->R8,(unsigned long long)c->R9,
                   (unsigned long long)stack[1],(unsigned long long)win_trace_guest(stack[0]),
                   (unsigned long long)win_trace_guest(up1),(unsigned long long)win_trace_guest(up2));
            fflush(stdout);
        }
        c->Rsp-=8;                                   /* the replaced push %rbp */
        *(uint64_t *)c->Rsp=c->Rbp;
        c->Rip+=1;
        return 1;
    }
    return 0;
}
/* CONTEXT <-> IsaRegs (gpr in x86 numbering). */
static void isa_context_regs(CONTEXT *c, IsaRegs *regs, int to_context) {
    DWORD64 *g[16]={&c->Rax,&c->Rcx,&c->Rdx,&c->Rbx,&c->Rsp,&c->Rbp,&c->Rsi,&c->Rdi,
                    &c->R8,&c->R9,&c->R10,&c->R11,&c->R12,&c->R13,&c->R14,&c->R15};
    for (int i=0;i<16;++i) { if (to_context) *g[i]=regs->gpr[i]; else regs->gpr[i]=*g[i]; }
    if (to_context) c->EFlags=(DWORD)regs->rflags; else regs->rflags=c->EFlags;
}
/* DW8XL 1.04 (#33, Lu Bu stages): the officer effect update 0x5b7f40 (worker thread) looks up its
 * officer's army in the 200-entry officer table at base+0xa5f20 without checking the officer
 * number. An effect still running for "no officer" (200, the number free slots get) reads past the
 * end of the table, where the next object's constructor wrote -1s (docs/RE/10-issue33-army.md); the
 * army -1 then indexes the army table at -1 * 0x290, in unmapped memory. Each of the three lookups
 * only chooses between the two army colours of an effect (0x40 when the value is 0), and the effect
 * manager looks officers up by number, so the value reads as 0 and the game goes on. Matched on the
 * instruction bytes. */
static int guest_bad_index_read(CONTEXT *c) {
    static const unsigned char imul[7]={0x48,0x69,0xc9,0x90,0x02,0x00,0x00};      /* imul $0x290,%rcx,%rcx */
    static const unsigned char load[7]={0x8b,0x84,0x08,0xa4,0x00,0x00,0x00};      /* mov 0xa4(%rax,%rcx),%eax */
    static const unsigned char test[8]={0x83,0xbc,0x08,0xa4,0x00,0x00,0x00,0x00}; /* cmpl $0,0xa4(%rax,%rcx) */
    static volatile LONG reported;
    uintptr_t rip=(uintptr_t)c->Rip, offset=rip-(uintptr_t)image;
    int is_load=offset==0x5b8d93, is_test=offset==0x5b8e39 || offset==0x5b8e88;
    if (!image || !(is_load || is_test) || (c->Rcx>>32)==0 || memcmp((const void *)(rip-7),imul,7)) return 0;
    if (is_load ? memcmp((const void *)rip,load,7) : memcmp((const void *)rip,test,8)) return 0;
    if (InterlockedIncrement(&reported)<=3) {
        /* For the cause: the officer (unit number at rbp-0x188) and its record in the 200-entry
         * officer table at base+0xa5f20 (+4 is the army, 0 or 1 in battle; 2 and +8=600 when free). */
        unsigned unit=*(const unsigned *)(uintptr_t)(c->Rbp-0x188);
        printf("Runtime: game read entry -1 of a table at guest offset 0x%" PRIxPTR ", read as 0 (#33); officer %u",offset,unit);
        if (unit>=200) printf(" (past the end of the officer table)");
        else {
            const unsigned *e=(const unsigned *)(uintptr_t)(c->Rax+0xa5f20+(DWORD64)unit*0x30);
            printf(", record");
            for (int i=0;i<12;++i) printf(" %08x",e[i]);
        }
        printf("\n");
        fflush(stdout);
    }
    if (is_load) {
        c->Rax=0;
        c->Rip+=7;
    } else {
        c->EFlags=(c->EFlags&~(DWORD)0x8d5)|0x44;  /* the result of comparing 0 with 0: ZF and PF */
        c->Rip+=8;
    }
    return 1;
}
static LONG CALLBACK vectored_fault(EXCEPTION_POINTERS *info) {
    const EXCEPTION_RECORD *record=info->ExceptionRecord;
    DWORD code=record->ExceptionCode;
    if (code==EXCEPTION_BREAKPOINT && win_trace_count && win_trace_trap(info->ContextRecord))
        return EXCEPTION_CONTINUE_EXECUTION;
    if (code==EXCEPTION_BREAKPOINT && isa_table) {
        /* An int3 ISA site: emulated here; any other breakpoint goes on to the report below. */
        IsaRegs regs;
        uintptr_t rip;
        isa_context_regs(info->ContextRecord,&regs,0);
        if (isa_rewrite_trap(isa_table,(uintptr_t)record->ExceptionAddress,&regs,&rip)) {
            isa_context_regs(info->ContextRecord,&regs,1);
            info->ContextRecord->Rip=(DWORD64)rip;
            return EXCEPTION_CONTINUE_EXECUTION;
        }
    }
    /* A jump into data (8: execute) is never page tracking: resolving it would retry it forever. */
    if (code==EXCEPTION_ACCESS_VIOLATION && record->NumberParameters>=2 && record->ExceptionInformation[0]!=8) {
        /* GPU page tracking (write-protected guest pages) is resolved first. */
        if (gpu_enabled && sanctuarygpu_handle_fault(info,(void *)record->ExceptionInformation[1])) {
            if (profiling) profile_fault_site((uintptr_t)info->ContextRecord->Rip);
            return EXCEPTION_CONTINUE_EXECUTION;
        }
        if (runtime_fault_recover) {
            /* A speculative guest memory read (GPU draw preparation) faulted: the thread resumes
             * in sanctuary_longjmp, outside the exception dispatcher, back at its recovery point. */
            unsigned long long *buffer=*runtime_fault_recover;
            runtime_fault_recover=NULL;
            CONTEXT *c=info->ContextRecord;
            c->Rsp=((c->Rsp-128)&~(DWORD64)15)-40;
            c->Rcx=(DWORD64)(uintptr_t)buffer;
            c->Rdx=1;
            c->Rip=(DWORD64)(uintptr_t)sanctuary_longjmp;
            return EXCEPTION_CONTINUE_EXECUTION;
        }
        if (guest_bad_index_read(info->ContextRecord)) return EXCEPTION_CONTINUE_EXECUTION;
    }
    if (code==EXCEPTION_ACCESS_VIOLATION || code==EXCEPTION_ILLEGAL_INSTRUCTION || code==EXCEPTION_PRIV_INSTRUCTION ||
        code==EXCEPTION_STACK_OVERFLOW || code==EXCEPTION_INT_DIVIDE_BY_ZERO || code==EXCEPTION_DATATYPE_MISALIGNMENT) {
        /* Faults in guest code, the loader or the runtime end the process with a report; drivers
         * and system libraries may handle their own exceptions. */
        uintptr_t rip=(uintptr_t)info->ContextRecord->Rip;
        HMODULE self=GetModuleHandleA(NULL), module=NULL;
        int ours=(image && rip-(uintptr_t)image<0x20000000) ||
                 (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,(LPCSTR)rip,&module) && module==self) ||
                 !module;
        if (ours) return fatal_exception(info);
    }
    /* SANCTUARY_STRICT_HANDLES=1: a closed or invalid handle used anywhere is reported (diagnostics). */
    if (code==0xC0000008 /* STATUS_INVALID_HANDLE */) return fatal_exception(info);
    return EXCEPTION_CONTINUE_SEARCH;
}
static LONG WINAPI unhandled_fault(EXCEPTION_POINTERS *info) { return fatal_exception(info); }
/* Guest code reads its TCB with `mov rax, gs:[0]` (link_*.py rewrote fs:[0]); on Windows
 * the displacement becomes the TEB TLS slot that holds the guest TCB (runtime_thread.c). */
uint32_t runtime_thread_tcb_offset(void);
static uint64_t patch_tcb_loads(const Segment *segments, uint64_t count) {
    static const unsigned char load[]={0x65,0x48,0x8b,0x04,0x25,0,0,0,0};
    uint32_t displacement=runtime_thread_tcb_offset();
    uint64_t patched=0;
    for (uint64_t s=0;s<count;++s) {
        if (!(segments[s].flags&1) || segments[s].size<sizeof(load)) continue;
        unsigned char *at=image+segments[s].address, *end=at+segments[s].size-sizeof(load);
        for (; at<=end; ++at)
            if (at[0]==0x65 && !memcmp(at,load,sizeof(load))) { memcpy(at+5,&displacement,4); ++patched; at+=sizeof(load)-1; }
    }
    return patched;
}
#endif
#ifndef _WIN32
/* ucontext gregs of IsaRegs.gpr (x86 numbering). */
static const int isa_gregs[16]={REG_RAX,REG_RCX,REG_RDX,REG_RBX,REG_RSP,REG_RBP,REG_RSI,REG_RDI,
                                REG_R8,REG_R9,REG_R10,REG_R11,REG_R12,REG_R13,REG_R14,REG_R15};
#ifndef _WIN32
/* SANCTUARY_TRACE_CALLS=0x657db0,0x65c420 (development): logs calls of guest functions that start
 * with push %rbp. The byte is replaced with int3 and the push is done by the trap handler. */
#define CALL_TRACE_MAX 32
static uint64_t call_trace_offset[CALL_TRACE_MAX];
static unsigned call_trace_hits[CALL_TRACE_MAX], call_trace_count, call_trace_limit = 12;
static void call_trace_install(void) {
    const char *list = getenv("SANCTUARY_TRACE_CALLS");
    if (!list || !*list) return;
    const char *limit = getenv("SANCTUARY_TRACE_LIMIT");
    if (limit) call_trace_limit = (unsigned)strtoul(limit, NULL, 0);
    while (*list && call_trace_count < CALL_TRACE_MAX) {
        char *end;
        uint64_t offset = strtoull(list, &end, 16);
        if (end == list) break;
        if (offset < image_size && image[offset] == 0x55) {
            uintptr_t page = ((uintptr_t)image + offset) & ~(uintptr_t)4095;
            mprotect((void *)page, 4096, PROT_READ | PROT_WRITE | PROT_EXEC);
            image[offset] = 0xcc;
            call_trace_offset[call_trace_count++] = offset;
        } else {
            printf("Call trace: 0x%" PRIx64 " does not start with push %%rbp, skipped\n", offset);
        }
        list = *end ? end + 1 : end;
    }
    printf("Call trace: %u functions\n", call_trace_count);
}
static int call_trace_trap(greg_t *g) {
    uint64_t offset = (uint64_t)((uintptr_t)g[REG_RIP] - 1 - (uintptr_t)image);
    for (unsigned i = 0; i < call_trace_count; ++i) {
        if (call_trace_offset[i] != offset) continue;
        unsigned hit = __atomic_add_fetch(&call_trace_hits[i], 1, __ATOMIC_RELAXED);
        if (hit <= call_trace_limit) {
            char line[256];
            uintptr_t ret = *(uintptr_t *)g[REG_RSP];
            snprintf(line, sizeof(line), "Call trace: 0x%" PRIx64 " #%u rdi=%llx rsi=%llx rdx=%llx rcx=%llx from 0x%lx\n",
                     offset, hit, (unsigned long long)g[REG_RDI], (unsigned long long)g[REG_RSI],
                     (unsigned long long)g[REG_RDX], (unsigned long long)g[REG_RCX],
                     (unsigned long)(ret - (uintptr_t)image));
            { ssize_t w_ = write(1, line, strlen(line)); (void)w_; }
            /* SANCTUARY_TRACE_DUMP=1: the first bytes at rcx and the value of r8/r9 (buffers, sizes). */
            const char *dump = getenv("SANCTUARY_TRACE_DUMP");
            uint64_t p = (uint64_t)g[REG_RCX];
            if (dump && dump[0] == '1' && p >= 0x1000000000ull && p < 0x2000000000ull) {
                const unsigned char *b = (const unsigned char *)p;
                int n = snprintf(line, sizeof(line), "  r8=%llx r9=%llx [rcx]:", (unsigned long long)g[REG_R8], (unsigned long long)g[REG_R9]);
                for (int k = 0; k < 24; ++k) n += snprintf(line + n, sizeof(line) - (size_t)n, " %02x", b[k]);
                line[n++] = '\n';
                { ssize_t w_ = write(1, line, (size_t)n); (void)w_; }
            }
        }
        g[REG_RSP] -= 8;                                 /* the replaced push %rbp */
        *(uint64_t *)g[REG_RSP] = (uint64_t)g[REG_RBP];
        return 1;
    }
    return 0;
}
/* SANCTUARY_TRACE_POINTS=0x67b1d8,0x6654d9 (development): logs the registers at any instruction.
 * The original byte is put back for one single step (trap flag), then the int3 returns. */
static uint64_t point_offset[CALL_TRACE_MAX];
static unsigned char point_byte[CALL_TRACE_MAX];
static unsigned point_hits[CALL_TRACE_MAX], point_count;
static __thread int point_pending = -1;
static void point_install(void) {
    const char *list = getenv("SANCTUARY_TRACE_POINTS");
    if (!list || !*list) return;
    while (*list && point_count < CALL_TRACE_MAX) {
        char *end;
        uint64_t offset = strtoull(list, &end, 16);
        if (end == list) break;
        if (offset < image_size) {
            uintptr_t page = ((uintptr_t)image + offset) & ~(uintptr_t)4095;
            mprotect((void *)page, 8192, PROT_READ | PROT_WRITE | PROT_EXEC);
            point_byte[point_count] = image[offset];
            image[offset] = 0xcc;
            point_offset[point_count++] = offset;
        }
        list = *end ? end + 1 : end;
    }
    printf("Trace points: %u\n", point_count);
}
static int point_trap(greg_t *g) {
    if (point_pending >= 0) {                      /* the single step after a point */
        image[point_offset[point_pending]] = 0xcc;
        point_pending = -1;
        g[REG_EFL] &= ~(greg_t)0x100;
        return 1;
    }
    uint64_t offset = (uint64_t)((uintptr_t)g[REG_RIP] - 1 - (uintptr_t)image);
    for (unsigned i = 0; i < point_count; ++i) {
        if (point_offset[i] != offset) continue;
        unsigned hit = __atomic_add_fetch(&point_hits[i], 1, __ATOMIC_RELAXED);
        if (hit <= call_trace_limit) {
            char line[256];
            snprintf(line, sizeof(line), "Trace point: 0x%" PRIx64 " #%u rax=%llx rdi=%llx rsi=%llx rdx=%llx rcx=%llx\n",
                     offset, hit, (unsigned long long)g[REG_RAX], (unsigned long long)g[REG_RDI],
                     (unsigned long long)g[REG_RSI], (unsigned long long)g[REG_RDX], (unsigned long long)g[REG_RCX]);
            { ssize_t w_ = write(1, line, strlen(line)); (void)w_; }
        }
        image[offset] = point_byte[i];
        g[REG_RIP] -= 1;
        g[REG_EFL] |= 0x100;
        point_pending = (int)i;
        return 1;
    }
    return 0;
}
static void call_trace_report(void) {
    for (unsigned i = 0; i < call_trace_count; ++i)
        printf("Call trace: 0x%" PRIx64 " called %u times\n", call_trace_offset[i], call_trace_hits[i]);
}
#endif
static void fault(int sig, siginfo_t *info, void *context) {
#ifndef _WIN32
    if (sig == SIGTRAP && call_trace_count && call_trace_trap(((ucontext_t *)context)->uc_mcontext.gregs)) return;
    if (sig == SIGTRAP && point_count && point_trap(((ucontext_t *)context)->uc_mcontext.gregs)) return;
#endif
    if (sig == SIGTRAP && isa_table) {
        /* An int3 ISA site (RIP is past the CC byte); any other trap ends in the report below. */
        greg_t *g = ((ucontext_t *)context)->uc_mcontext.gregs;
        IsaRegs regs;
        uintptr_t rip;
        for (int i = 0; i < 16; ++i) regs.gpr[i] = (uint64_t)g[isa_gregs[i]];
        regs.rflags = (uint64_t)g[REG_EFL];
        if (isa_rewrite_trap(isa_table, (uintptr_t)g[REG_RIP] - 1, &regs, &rip)) {
            for (int i = 0; i < 16; ++i) g[isa_gregs[i]] = (greg_t)regs.gpr[i];
            g[REG_EFL] = (greg_t)regs.rflags;
            g[REG_RIP] = (greg_t)rip;
            return;
        }
    }
    /* GPU page tracking (write-protected guest pages) is resolved first. */
    if (gpu_enabled && sig == SIGSEGV && sanctuarygpu_handle_fault(context, info->si_addr)) return;
    /* A speculative guest memory read (runtime_memory.c) failed: resume its recovery point. */
    if ((sig == SIGSEGV || sig == SIGBUS) && runtime_fault_recover) {
        sigjmp_buf *recover = runtime_fault_recover;
        runtime_fault_recover = NULL;
        sigset_t unblock;
        sigemptyset(&unblock);
        sigaddset(&unblock, sig);
        pthread_sigmask(SIG_UNBLOCK, &unblock, NULL);
        siglongjmp(*recover, 1);
    }
    /* The process is terminating: dladdr/snprintf are acceptable here. */
    ucontext_t *uc = context;
    uintptr_t rip = (uintptr_t)uc->uc_mcontext.gregs[REG_RIP];
    char line[512];
    Dl_info where;
    int site = isa_table ? isa_rewrite_site_of_stub(isa_table, rip) : -1;
    char emulating[64] = "";
    if (site >= 0)
        snprintf(emulating, sizeof(emulating), " While emulating site 0x%" PRIx64 " (%s)",
                 isa_table->sites[site].offset, isa_kind_name(isa_table->sites[site].kind));
    if (site >= 0 || rip - (uintptr_t)image < 0x10000000)
        snprintf(line, sizeof(line), "Guest fault (signal %d) at guest offset 0x%lx, address %p%s\n",
                 sig, (unsigned long)(rip - (uintptr_t)image), info->si_addr, emulating);
    else if (dladdr((void *)rip, &where) && where.dli_fname)
        snprintf(line, sizeof(line), "Host fault (signal %d) in %s+0x%lx (%s), address %p\n", sig, where.dli_fname,
                 (unsigned long)(rip - (uintptr_t)where.dli_fbase), where.dli_sname ? where.dli_sname : "?", info->si_addr);
    else
        snprintf(line, sizeof(line), "Fault (signal %d) at RIP %p, address %p\n", sig, (void *)rip, info->si_addr);
    { ssize_t written_=write(2, line, strlen(line)); (void)written_; }
    if (gpu_enabled) sanctuarygpu_dump_guest_writes(context);
#ifndef _WIN32
    call_trace_report();
#endif
#ifndef _WIN32
    /* SANCTUARY_FAULT_WAIT=1 (development): keep the process stopped so a debugger can attach. */
    { const char *w = getenv("SANCTUARY_FAULT_WAIT");
      if (w && w[0] == '1') {
          prctl(PR_SET_PTRACER, PR_SET_PTRACER_ANY, 0, 0, 0);
          snprintf(line, sizeof(line), "Fault wait: attach with gdb -p %d\n", (int)getpid());
          { ssize_t w_=write(2, line, strlen(line)); (void)w_; }
          for (;;) pause();
      } }
#endif
    /* Host call chain (frames with unwind info; guest frames end it). */
    void *frames[32];
    int depth = backtrace(frames, 32);
    for (int i = 2; i < depth; ++i) {
        if (dladdr(frames[i], &where) && where.dli_fname)
            snprintf(line, sizeof(line), "  #%d %s+0x%lx (%s)\n", i, where.dli_fname,
                     (unsigned long)((uintptr_t)frames[i] - (uintptr_t)where.dli_fbase), where.dli_sname ? where.dli_sname : "?");
        else
            snprintf(line, sizeof(line), "  #%d %p\n", i, frames[i]);
        ssize_t written_=write(2, line, strlen(line)); (void)written_;
    }
    if (isa_table) { isa_rewrite_report(isa_table, stderr); fflush(stderr); }
    _exit(128 + sig);
}
#endif
#ifndef _WIN32
/* Watchdog: dump RIP and the rbp frame chain of every thread (guest offsets
 * when inside the image). Reads use process_vm_readv so bad frames cannot fault. */
static uintptr_t exe_base;
static void write_hex(char *out, uint64_t v) {
    const char digits[] = "0123456789abcdef";
    for (int i = 0; i < 16; ++i) out[i] = digits[(v >> (60 - i * 4)) & 15];
}
static void dump_frames(ucontext_t *uc) {
    char line[] = "  tid=0000000000000000 rip=0000000000000000 image-relative=0000000000000000 host-relative=0000000000000000\n";
    uintptr_t rip=(uintptr_t)uc->uc_mcontext.gregs[REG_RIP], rbp=(uintptr_t)uc->uc_mcontext.gregs[REG_RBP];
    uint64_t tid=(uint64_t)gettid();
    /* First argument register: the lock address when a thread waits on a futex. */
    char arg[]="  tid=0000000000000000 rdi=0000000000000000\n";
    write_hex(arg+6,tid); write_hex(arg+27,(uint64_t)uc->uc_mcontext.gregs[REG_RDI]);
    { ssize_t written_=write(2,arg,sizeof(arg)-1); (void)written_; }
    for (int depth=0; depth<24; ++depth) {
        write_hex(line+6,tid); write_hex(line+27,rip); write_hex(line+59,rip-(uintptr_t)image); write_hex(line+90,rip-exe_base);
        { ssize_t written_=write(2,line,sizeof(line)-1); (void)written_; }
        uintptr_t frame[2];
        struct iovec local={frame,sizeof(frame)}, remote={(void *)rbp,sizeof(frame)};
        if (!rbp || process_vm_readv(getpid(),&local,1,&remote,1,0)!=(ssize_t)sizeof(frame)) break;
        if (frame[0]<=rbp) break;
        rbp=frame[0]; rip=frame[1];
    }
}
static void thread_dump(int sig, siginfo_t *info, void *context) { (void)sig; (void)info; dump_frames(context); }
static void watchdog(int sig, siginfo_t *info, void *context) {
    (void)info;
    const char head[]="STOP: watchdog timeout; thread stacks:\n";
    { ssize_t written_=write(2,head,sizeof(head)-1); (void)written_; }
    dump_frames(context);
    int dir=open("/proc/self/task",O_RDONLY|O_DIRECTORY);
    char buffer[4096];
    long n;
    pid_t self=gettid();
    while (dir>=0 && (n=syscall(SYS_getdents64,dir,buffer,sizeof(buffer)))>0)
        for (long at=0; at<n;) {
            struct { uint64_t ino; int64_t off; unsigned short reclen; unsigned char type; char name[]; } *d=(void *)(buffer+at);
            pid_t tid=(pid_t)strtol(d->name,NULL,10);
            if (tid>0 && tid!=self) { syscall(SYS_tgkill,getpid(),tid,SIGUSR2); usleep(20000); }
            at+=d->reclen;
        }
    usleep(100000);
    _exit(128 + sig);
}
#endif
/* param.sfo lookup: string or integer value of key, 0 when absent. */
static int sfo_value(const char *path, const char *key, char *text, size_t text_size, uint32_t *number) {
    FILE *f=fopen(path,"rb");
    if (!f) return 0;
    unsigned char data[65536];
    size_t n=fread(data,1,sizeof(data),f); fclose(f);
    if (n<20 || memcmp(data,"\0PSF",4)) return 0;
    uint32_t keys, values, count;
    memcpy(&keys,data+8,4); memcpy(&values,data+12,4); memcpy(&count,data+16,4);
    for (uint32_t i=0;i<count && 20+i*16+16<=n;++i) {
        const unsigned char *e=data+20+i*16;
        uint16_t key_offset, format; uint32_t length, offset;
        memcpy(&key_offset,e,2); memcpy(&format,e+2,2); memcpy(&length,e+4,4); memcpy(&offset,e+12,4);
        if (keys+key_offset>=n || values+offset+length>n || strcmp((const char *)data+keys+key_offset,key)) continue;
        if (format==0x0404 && number && length>=4) { memcpy(number,data+values+offset,4); return 1; }
        if (text && text_size) {
            size_t copy=length<text_size-1 ? length : text_size-1;
            memcpy(text,data+values+offset,copy); text[copy]=0;
        }
        return 1;
    }
    return 0;
}
static int mapped(Segment *segments, uint64_t count, uint64_t address, uint64_t bytes) {
    for (uint64_t i = 0; i < count; ++i)
        if (address >= segments[i].address && bytes <= segments[i].size &&
            address - segments[i].address <= segments[i].size - bytes) return 1;
    return 0;
}
/* G3PATCH2 (patches.py): the patches' image base, then byte writes at image offsets, applied
 * after relocation. A write may replace a whole base-relative pointer slot (60/90 FPS++ swap
 * function pointers): the patch holds the address at the patches' base, rebased here. */
static void apply_patches(const char *path, Segment *segments, uint64_t ns, const Reloc *relocs, uint64_t nr) {
    FILE *f=fopen(path,"rb");
    char magic[8];
    if (!f || fread(magic,1,8,f)!=8 || memcmp(magic,"G3PATCH2",8)) fail("invalid patch file");
    uint64_t base=read64(f), count=read64(f), bytes=0, rebased=0;
    unsigned char data[4096];
    for (uint64_t i=0;i<count;++i) {
        uint64_t offset=read64(f), length=read64(f);
        if (!length || length>sizeof(data) || !mapped(segments,ns,offset,length) || fread(data,1,length,f)!=length)
            fail("bad patch entry");
        uint64_t slots[sizeof(data)/8]; size_t nslots=0;
        for (uint64_t r=0;r<nr;++r) {
            if (!(relocs[r].target<offset+length && offset<relocs[r].target+8)) continue;
            uint64_t target=relocs[r].target, value;
            if (relocs[r].kind || target<offset || target+8>offset+length) fail("patch overlaps a relocation");
            memcpy(&value,data+(target-offset),8);
            if (value<base || !mapped(segments,ns,value-base,1)) fail("patch writes a pointer outside the image");
            slots[nslots++]=target;
        }
        memcpy(image+offset,data,length);
        for (size_t s=0;s<nslots;++s) {
            uint64_t value;
            memcpy(&value,image+slots[s],8);
            value=(uint64_t)(uintptr_t)image+(value-base);
            memcpy(image+slots[s],&value,8);
        }
        rebased+=nslots;
        bytes+=length;
    }
    if (fgetc(f)!=EOF) fail("trailing data in patch file");
    fclose(f);
    printf("Patches: %" PRIu64 " writes, %" PRIu64 " bytes applied, %" PRIu64 " pointers rebased\n",count,bytes,rebased);
}
/* Restarts the game through run.sh (the settings menu: a new render resolution is a patch
 * applied at start). Descriptors are closed first so the old GPU device and its memory are
 * released before the new process opens its own. */
#ifdef _WIN32
static HANDLE log_restart_output(void);
#endif
void runtime_restart(void) {
    fflush(NULL);
#ifdef _WIN32
    /* run.py sets SANCTUARY_RESTART_COMMAND: the launch command line, started again (new patches). */
    const char *command=getenv("SANCTUARY_RESTART_COMMAND");
    puts("Runtime: restarting through run.py");
    if (!command || !*command) { fputs("runtime_restart: SANCTUARY_RESTART_COMMAND is not set\n",stderr); _exit(1); }
    char *line=_strdup(command);
    /* Same output handles: a launcher reading the game's log keeps reading the new launch. */
    /* Not the log pipe (log_start_writer): it breaks when this process ends, and the new run.py
     * then fails on its first print. */
    HANDLE output=log_restart_output();
    STARTUPINFOA startup={.cb=sizeof(startup),.dwFlags=STARTF_USESTDHANDLES,
                          .hStdInput=GetStdHandle(STD_INPUT_HANDLE),.hStdOutput=output,
                          .hStdError=output};
    PROCESS_INFORMATION process;
    if (!line || !CreateProcessA(NULL,line,NULL,NULL,TRUE,0,NULL,NULL,&startup,&process)) {
        fprintf(stderr,"runtime_restart: CreateProcess failed (%lu)\n",GetLastError()); _exit(1);
    }
    CloseHandle(process.hThread); CloseHandle(process.hProcess);
    /* The new launch waits for this process's GPU device to go away (run.py --after). */
    runtime_log_drain();
    TerminateProcess(GetCurrentProcess(),0);
#else
    const char *command = getenv("SANCTUARY_RESTART_COMMAND");
    syscall(SYS_close_range, 3u, ~0u, 0u);
    if (command && *command) {
        puts("Runtime: restarting through SANCTUARY_RESTART_COMMAND");
        execl("/bin/sh", "sh", "-c", command, (char *)NULL);
    } else {
        puts("Runtime: restarting through run.sh");
        execlp("bash", "bash", "run.sh", (char *)NULL);
    }
    perror("runtime_restart: exec");
    _exit(1);
#endif
}

/* The guest code needs the PS4's instruction sets (#33, #66); SANCTUARY_CPU_CHECK=0 skips this. A
 * missing fatal set prints STOP and returns 0; the rewritable ones go to cpu_missing_sets, named
 * in missing. */
static int cpu_supported(char *missing, size_t size) {
    missing[0] = 0;
    const char *check = getenv("SANCTUARY_CPU_CHECK");
    if (check && !strcmp(check, "0")) return 1;
    const CpuFeatureWords words = cpu_feature_words();
    if (cpu_missing_fatal(words, missing, size)) {
        printf("STOP: this CPU lacks instruction sets the game's code uses: %s "
               "(Intel Sandy Bridge 2011 or newer, or AMD FX or newer, is needed)\n", missing);
        return 0;
    }
    cpu_missing_sets = cpu_missing_rewritable(words, missing, size);
    return 1;
}

/* sanctuary (GitHub #17): stdout reaches the log through a pipe that a writer thread copies to the
 * file, so a printf never waits for the disk. Writes to run.log now and then took 40 ms to over a
 * second (the stdout lock held while a write was slow), and the GPU command thread or the draw
 * recorder that was printing its statistics stalled the frame that long. stderr (crash reports)
 * still writes the file directly. Only when stdout is a file (the launcher's run.log);
 * SANCTUARY_SYNC_STDOUT=1 keeps the direct writes. */
#ifdef _WIN32
static HANDLE log_file, log_pipe, log_pipe_write, log_written;
/* Copies the pipe to the file. A NUL byte is a marker from log_wait_written: everything before it
 * is in the file once it is reached (the pipe keeps order), so it sets log_written. */
static DWORD WINAPI log_writer(LPVOID unused) {
    (void)unused;
    static char buffer[1 << 16];
    for (;;) {
        DWORD got = 0;
        if (!ReadFile(log_pipe, buffer, sizeof(buffer), &got, NULL) || !got) {
            /* The pipe closed: setup failed, or the C runtime closed stdout while the process
             * ends. Not exiting keeps this thread out of the loader's shutdown. */
            if (log_pipe_write) Sleep(INFINITE);
            return 0;
        }
        DWORD from = 0;
        for (DWORD i = 0; i <= got; ++i) {
            if (i < got && buffer[i]) continue;
            for (DWORD done = from; done < i;) {
                DWORD put = 0;
                if (!WriteFile(log_file, buffer + done, i - done, &put, NULL) || !put) break;
                done += put;
            }
            if (i < got) SetEvent(log_written);
            from = i + 1;
        }
    }
}
#endif
/* Waits up to `ms` until the writer has put everything printed so far into the file. Takes no
 * stream lock (the crash handler calls it). No peeking at the pipe: the writer's pending read
 * would hold that call back (a synchronous handle runs one request at a time). */
static void log_wait_written(int ms) {
#ifdef _WIN32
    if (!log_pipe_write) return;
    const char marker = 0;
    DWORD put = 0;
    ResetEvent(log_written);
    if (!WriteFile(log_pipe_write, &marker, 1, &put, NULL) || put != 1) return;
    WaitForSingleObject(log_written, (DWORD)ms);
#else
    (void)ms;
#endif
}
#ifdef _WIN32
/* The output a restarted launch inherits: the log file itself when the writer thread owns stdout,
 * else stdout as it is. */
static HANDLE log_restart_output(void) {
    HANDLE inherited=NULL;
    if (log_pipe_write && log_file &&
        DuplicateHandle(GetCurrentProcess(), log_file, GetCurrentProcess(), &inherited, 0, TRUE, DUPLICATE_SAME_ACCESS))
        return inherited;
    return GetStdHandle(STD_OUTPUT_HANDLE);
}
#endif
void runtime_log_drain(void) {
    fflush(NULL);
    log_wait_written(2000);
}
#ifdef _WIN32
static void log_drain_at_exit(void) { runtime_log_drain(); }
#endif
static void log_start_writer(void) {
#ifdef _WIN32
    const char *sync = getenv("SANCTUARY_SYNC_STDOUT");
    if (sync && sync[0] == '1') return;
    HANDLE out = GetStdHandle(STD_OUTPUT_HANDLE);
    if (!out || out == INVALID_HANDLE_VALUE || GetFileType(out) != FILE_TYPE_DISK) return;
    HANDLE read_end, write_end;
    if (!DuplicateHandle(GetCurrentProcess(), out, GetCurrentProcess(), &log_file, 0, FALSE, DUPLICATE_SAME_ACCESS)) return;
    log_written = CreateEventA(NULL, TRUE, FALSE, NULL);
    if (!log_written || !CreatePipe(&read_end, &write_end, NULL, 4u << 20)) { CloseHandle(log_file); return; }
    log_pipe = read_end;
    HANDLE thread = CreateThread(NULL, 0, log_writer, NULL, 0, NULL);
    int fd = thread ? _open_osfhandle((intptr_t)write_end, _O_WRONLY | _O_BINARY) : -1;
    if (fd < 0) {
        /* Nothing was redirected: the writer (if any) ends when the pipe closes. */
        CloseHandle(write_end);
        if (thread) CloseHandle(thread);
        log_pipe = NULL;
        return;
    }
    SetThreadPriority(thread, THREAD_PRIORITY_ABOVE_NORMAL);
    CloseHandle(thread);
    fflush(stdout);
    const int mode = _setmode(1, _O_BINARY);
    if (_dup2(fd, 1) != 0) { _close(fd); log_pipe = NULL; return; }
    _close(fd);
    if (mode != -1) _setmode(1, mode);
    log_pipe_write = (HANDLE)_get_osfhandle(1);
    SetStdHandle(STD_OUTPUT_HANDLE, log_pipe_write);
    atexit(log_drain_at_exit); /* registered first, so it runs after every other exit handler */
#endif
}

int main(int argc, char **argv) {
#ifndef _WIN32
    /* SANCTUARY_DEBUGGABLE=1 (development): any process of this user may read this one's memory
     * (tools that inspect the game's data while it runs). */
    { const char *d = getenv("SANCTUARY_DEBUGGABLE");
      if (d && d[0] == '1') prctl(PR_SET_PTRACER, PR_SET_PTRACER_ANY, 0, 0, 0); }
#endif
    setvbuf(stdout, NULL, _IONBF, 0);
    log_start_writer();
#ifdef _WIN32
    /* SANCTUARY_CPU_AFFINITY=<hex mask> (testing): run on these hardware threads only, e.g. F for
     * the first four, to see how a CPU with fewer threads copes. Set before any thread starts;
     * the thread pools size themselves from it (SanctuaryThreads::Available). */
    { const char *mask = getenv("SANCTUARY_CPU_AFFINITY");
      if (mask && *mask) {
          const unsigned long long bits = strtoull(mask, NULL, 16);
          if (bits && SetProcessAffinityMask(GetCurrentProcess(), (DWORD_PTR)bits))
              printf("CPU affinity: mask %llx (SANCTUARY_CPU_AFFINITY)\n", bits);
          else
              printf("CPU affinity: mask %s not applied\n", mask);
      } }
#endif
#ifndef _WIN32
    /* Keep host heap objects handed to the guest (thread handles, TLS) in the
       non-PIE brk heap, i.e. below 1 TiB: the guest packs pointers into 40 bits. */
    mallopt(M_ARENA_MAX,1);
    mallopt(M_MMAP_THRESHOLD,32*1024*1024);
#endif
    if (argc == 2 && !strcmp(argv[1], "--vulkan-only")) return vulkan_smoke();
    char missing[128];
    if (argc == 2 && !strcmp(argv[1], "--cpu-features")) {
        if (!cpu_supported(missing, sizeof missing)) return 20;
        if (cpu_missing_sets) printf("CPU: missing %s\n", missing);
        else puts("CPU: complete");
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "--gamepad")) {
        /* Before the memory reservation: this only asks SDL, nothing of the game is set up yet. */
        runtime_pad_describe();
        return 0;
    }
#ifdef _WIN32
    /* The PS4 user range must stay free of host allocations (GPU driver, heaps), and the guest
     * TCB needs one of the 64 TEB TLS slots before DLLs (Vulkan drivers) take them. */
    runtime_memory_reserve();
    runtime_thread_tcb_offset();
#endif
    int cpu_only = 0, strict_imports = 0, check_imports = 0;
    unsigned timeout_seconds = 10;
    const char *content_profile=NULL, *app0=NULL, *user_dir=NULL, *patch_file=NULL, *isa_file=NULL;
    const char *mounts[8]; int mount_count=0;
    for (int i = 2; i < argc; ++i) {
        if (!strcmp(argv[i], "--cpu-only")) cpu_only = 1;
        else if (!strcmp(argv[i], "--strict-imports")) strict_imports = 1;
        else if (!strcmp(argv[i], "--check-imports")) check_imports = 1;
        else if (!strcmp(argv[i], "--content-profile") && i+1<argc) content_profile=argv[++i];
        else if (!strcmp(argv[i], "--app0") && i+1<argc) app0=argv[++i];
        else if (!strcmp(argv[i], "--user") && i+1<argc) user_dir=argv[++i];
        else if (!strcmp(argv[i], "--patches") && i+1<argc) patch_file=argv[++i];
        else if (!strcmp(argv[i], "--isa-rewrite") && i+1<argc) isa_file=argv[++i];
        else if (!strcmp(argv[i], "--mount") && i+1<argc) {
            /* guest=host; the guest part never has '=', so the first one splits */
            const char *spec=argv[++i], *eq=strchr(spec,'=');
            if (mount_count==8 || !eq || eq==spec || !eq[1]) { fprintf(stderr, "Bad --mount (guest=host, at most 8): %s\n", spec); return 1; }
            mounts[mount_count++]=spec;
        }
        else if (!strcmp(argv[i], "--timeout") && i+1<argc) timeout_seconds=(unsigned)strtoul(argv[++i],NULL,10);
        else { fprintf(stderr, "Unknown option: %s\n", argv[i]); return 1; }
    }
    if (argc < 2) {
        fprintf(stderr, "Usage: %s boot.bin [--cpu-only] [--strict-imports] [--check-imports] [--content-profile file] [--app0 dir] [--user dir] [--patches file] [--isa-rewrite file] [--mount guest=host]... [--timeout seconds] | --vulkan-only | --cpu-features | --gamepad\n", argv[0]);
        return 1;
    }
    if (!cpu_supported(missing, sizeof missing)) return 20;
    if (cpu_missing_sets) printf("CPU: missing %s\n", missing);
    /* SANCTUARY_ISA_REWRITE=0 never rewrites, =1 rewrites every site; by default the sets the CPU lacks. */
    const char *policy = getenv("SANCTUARY_ISA_REWRITE");
    unsigned isa_sets = policy && !strcmp(policy, "1") ? 0xffffffffu : policy && !strcmp(policy, "0") ? 0 : cpu_missing_sets;
    if (cpu_missing_sets && !isa_sets) {
        printf("STOP: this CPU lacks %s and the rewrite is disabled (SANCTUARY_ISA_REWRITE=0)\n", missing);
        return 20;
    }
    if (cpu_missing_sets && !isa_file) {
        printf("STOP: this CPU lacks %s and no rewrite table matches the image\n", missing);
        return 20;
    }
    if (content_profile) {
        FILE *profile=fopen(content_profile,"rb");
        unsigned char data[28];
        if (!profile) fail("cannot open content profile");
        if (fread(data,1,sizeof(data),profile)!=sizeof(data) || fgetc(profile)!=EOF || memcmp(data,"G3CONT01",8)) fail("invalid content profile");
        fclose(profile);
        uint32_t values[5];
        for (unsigned i=0;i<5;++i) {
            unsigned char *p=data+8+i*4;
            values[i]=(uint32_t)p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24;
        }
        runtime_content_configure(values);
    }
    if (app0) {
        runtime_file_configure(app0, user_dir ? user_dir : "user");
        for (int i = 0; i < mount_count; ++i) {
            const char *eq = strchr(mounts[i], '=');
            char guest[64];
            size_t glen = (size_t)(eq - mounts[i]);
            if (glen >= sizeof(guest)) { fprintf(stderr, "Cannot mount %s: guest path longer than 63 characters\n", mounts[i]); return 1; }
            memcpy(guest, mounts[i], glen); guest[glen] = 0;
            if (runtime_file_mount(guest, eq + 1)) { fprintf(stderr, "Cannot mount %s: too many mounts or host path longer than 511 characters\n", mounts[i]); return 1; }
            printf("Runtime: mount %s -> %s\n", guest, eq + 1);
        }
        char sfo[4096], id[16]="";
        snprintf(sfo,sizeof(sfo),"%s/sce_sys/param.sfo",app0);
        if (sfo_value(sfo,"INSTALL_DIR_SAVEDATA",id,sizeof(id),NULL) || sfo_value(sfo,"TITLE_ID",id,sizeof(id),NULL))
            runtime_savedata_configure(id);
    }
    sanctuarygpu_register_kernel();
#ifdef _WIN32
    SYSTEM_INFO system_info; GetSystemInfo(&system_info); page_size = system_info.dwPageSize;
    AddVectoredExceptionHandler(1, vectored_fault);
    SetUnhandledExceptionFilter(unhandled_fault);
    if (getenv("SANCTUARY_STRICT_HANDLES")) {
        PROCESS_MITIGATION_STRICT_HANDLE_CHECK_POLICY strict={0};
        strict.RaiseExceptionOnInvalidHandleReference=1;
        strict.HandleExceptionsPermanentlyEnabled=1;
        if (!SetProcessMitigationPolicy(ProcessStrictHandleCheckPolicy,&strict,sizeof(strict)))
            fprintf(stderr,"SANCTUARY_STRICT_HANDLES: policy not set (%lu)\n",GetLastError());
    }
    watchdog_seconds = timeout_seconds;
    if (watchdog_seconds) CloseHandle(CreateThread(NULL,0,watchdog_thread,NULL,0,NULL));
    CloseHandle(CreateThread(NULL,0,start_watch_thread,NULL,0,NULL));
    CloseHandle(CreateThread(NULL,0,hang_watch_thread,NULL,0,NULL));
    { const char *dump_file=getenv("SANCTUARY_DUMP_FILE");
      /* Default: <data dir>/user/dump.request, so F10 (sanctuary_overlay.cpp) works from any launcher. */
      static char default_dump[MAX_PATH+64];
      const char *data_dir=getenv("SANCTUARY_DATA_DIR");
      if ((!dump_file || !*dump_file) && data_dir && *data_dir) {
          snprintf(default_dump,sizeof(default_dump),"%s/user/dump.request",data_dir);
          SetEnvironmentVariableA("SANCTUARY_DUMP_FILE",default_dump);
          _putenv_s("SANCTUARY_DUMP_FILE",default_dump);
          dump_file=default_dump;
      }
      if (dump_file && *dump_file) DeleteFileA(dump_file);
      if (dump_file && *dump_file) CloseHandle(CreateThread(NULL,0,dump_request_thread,(LPVOID)dump_file,0,NULL)); }
#else
    page_size = (size_t)sysconf(_SC_PAGESIZE);
    struct sigaction sa = {0}; sa.sa_sigaction = fault; sa.sa_flags = SA_SIGINFO;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGSEGV, &sa, NULL); sigaction(SIGILL, &sa, NULL); sigaction(SIGBUS, &sa, NULL);
    sigaction(SIGTRAP, &sa, NULL); /* int3 ISA sites */
    Dl_info self_info;
    if (dladdr((void *)main,&self_info)) exe_base=(uintptr_t)self_info.dli_fbase;
    struct sigaction dump = {0}; dump.sa_sigaction = thread_dump; dump.sa_flags = SA_SIGINFO|SA_RESTART;
    sigemptyset(&dump.sa_mask); sigaction(SIGUSR2, &dump, NULL);
    struct sigaction alarm_action = {0}; alarm_action.sa_sigaction = watchdog; alarm_action.sa_flags = SA_SIGINFO;
    sigemptyset(&alarm_action.sa_mask); sigaction(SIGALRM, &alarm_action, NULL);
    alarm(timeout_seconds); /* 0 disables the watchdog */
#endif
    FILE *f = fopen(argv[1], "rb");
    if (!f) fail("cannot open boot file; run prepare.py first");
    char magic[8];
    if (fread(magic, 1, 8, f) != 8 || (memcmp(magic, "G3PROBE1", 8) && memcmp(magic, "G3PROBE2", 8) && memcmp(magic,"G3PROBE3",8) && memcmp(magic,"G3PROBE4",8) && memcmp(magic,"G3PROBE5",8))) fail("bad boot file signature");
    uint64_t size = read64(f), entry = read64(f), ns = read64(f), nr = read64(f);
    import_count = read64(f);
    uint64_t capabilities = memcmp(magic, "G3PROBE1", 8) ? read64(f) : 0;
    if (capabilities & ~UINT64_C(1)) fail("unknown runtime capabilities");
    runtime_start(strict_imports ? 0 : capabilities);
    if (!size || size > 512*1024*1024 || entry >= size || !ns || ns > 64 || nr > 1000000 || import_count > 100000)
        fail("boot file limits exceeded");
    int multi=!memcmp(magic,"G3PROBE5",8);
    int linked=!memcmp(magic,"G3PROBE3",8) || !memcmp(magic,"G3PROBE4",8) || multi;
    int native_libc=linked && !strict_imports && (capabilities&1);
    uint64_t main_tls[4]={0};
    uint64_t nb=0,procparam=0;
    uint64_t *bindings=calloc(import_count ? import_count : 1,sizeof(*bindings));
    uint64_t *binding_kinds=calloc(import_count ? import_count : 1,sizeof(*binding_kinds));
    if (!bindings || !binding_kinds) fail("allocation failed");
    if (multi) {
        /* G3PROBE5: procparam, eboot TLS, module table, bindings (link_modules.py). */
        procparam=read64(f);
        for (int i=0;i<4;++i) main_tls[i]=read64(f);
        module_count=read64(f);
        if (!module_count || module_count>sizeof(modules)/sizeof(*modules)) fail("invalid module count");
        for (uint64_t m=0;m<module_count;++m) {
            LinkedModule *x=&modules[m];
            x->base=read64(f); x->size=read64(f); x->init=read64(f); x->tls_address=read64(f);
            x->tls_memsz=read64(f); x->tls_filesz=read64(f); x->tls_module=read64(f);
        }
        nb=read64(f);
    } else if (linked) {
        LinkedModule *x=&modules[0];
        module_count=1;
        x->base=read64(f); x->size=read64(f); x->init=read64(f);
        x->tls_address=read64(f); x->tls_memsz=read64(f); x->tls_filesz=read64(f); x->tls_module=2; nb=read64(f);
        procparam=read64(f);
        if (!memcmp(magic,"G3PROBE4",8)) for (int i=0;i<4;++i) main_tls[i]=read64(f);
    }
    if (linked) {
        if (main_tls[1]>main_tls[2] || main_tls[2]>1024*1024 || main_tls[0]>size ||
            main_tls[1]>size-main_tls[0] || (main_tls[3] & (main_tls[3]-1)) || main_tls[3]>4096)
            fail("invalid eboot TLS metadata");
        for (uint64_t m=0;m<module_count;++m) {
            LinkedModule *x=&modules[m];
            if (x->base>=size || !x->size || x->size>size-x->base || x->init<x->base || x->init-x->base>=x->size ||
                (x->tls_module && (x->tls_address>=size || x->tls_memsz>size-x->tls_address || x->tls_memsz>1024*1024 ||
                                   x->tls_filesz>x->tls_memsz || x->tls_module<2 || x->tls_module>7)))
                fail("invalid linked module metadata");
        }
        if (nb>import_count) fail("invalid binding count");
        for (uint64_t i=0;i<nb;++i) {
            uint64_t index=read64(f),address=read64(f),kind=read64(f);
            int inside=0;
            for (uint64_t m=0;m<module_count;++m)
                if (address>=modules[m].base && address-modules[m].base<modules[m].size) inside=1;
            if (index>=import_count || !inside || (kind!=1 && kind!=2) || bindings[index]) fail("invalid native binding");
            bindings[index]=address; binding_kinds[index]=kind;
        }
    }
    Segment *segments = calloc(ns, sizeof(*segments));
    Reloc *relocs = calloc(nr ? nr : 1, sizeof(*relocs));
    names = calloc(import_count ? import_count : 1, sizeof(*names));
    if (!segments || !relocs || !names) fail("allocation failed");
    for (uint64_t i = 0; i < ns; ++i) {
        segments[i].address = read64(f);
        segments[i].size = read64(f);
        segments[i].flags = read64(f);
        if (segments[i].address > size || segments[i].size > size - segments[i].address ||
            segments[i].address % page_size || segments[i].flags > 7) fail("bad segment");
    }
    if (fread(names, 128, import_count, f) != import_count) fail("truncated import names");
    for (uint64_t i = 0; i < import_count; ++i)
        if (!memchr(names[i], 0, 128)) fail("unterminated import name");
    for (uint64_t i = 0; i < nr; ++i) {
        relocs[i].target = read64(f);
        relocs[i].kind = read64(f);
        relocs[i].value = read64(f);
        relocs[i].addend = read64(f);
        if (!mapped(segments, ns, relocs[i].target, 8) || relocs[i].kind > 2 ||
            (relocs[i].kind && relocs[i].value >= import_count) ||
            (relocs[i].kind != 2 && relocs[i].addend) || relocs[i].addend >= page_size) fail("bad relocation");
    }
    for (uint64_t m=0;m<module_count;++m)
        if (!mapped(segments,ns,modules[m].init,1) || (modules[m].tls_module && !mapped(segments,ns,modules[m].tls_address,modules[m].tls_memsz)))
            fail("unmapped module metadata");
    if (module_count && !mapped(segments,ns,procparam,64)) fail("unmapped procparam");
    for (uint64_t i=0;i<import_count;++i) {
        if (!bindings[i]) continue;
        if (!mapped(segments,ns,bindings[i],1)) fail("unmapped native export");
        if (binding_kinds[i]==1) {
            int executable=0;
            for (uint64_t s=0;s<ns;++s)
                if ((segments[s].flags&1) && bindings[i]>=segments[s].address &&
                    bindings[i]-segments[s].address<segments[s].size) executable=1;
            if (!executable) fail("native function is not executable");
        }
    }
    isa_table = isa_sets && isa_file ? isa_table_load(isa_file) : NULL;
    if (!isa_table && cpu_missing_sets) { printf("STOP: this CPU lacks %s and no rewrite table matches the image\n", missing); return 20; }
    /* The stubs follow the image in the same low mapping (rel32 jmps reach them). */
    size_t stub_area = isa_table ? round_page(isa_stub_area_size(isa_table)) : 0;
    image = allocate(round_page(size) + stub_area);
    unsigned char *stubs = image + round_page(size);
    if (fread(image, 1, size, f) != size || fgetc(f) != EOF) fail("incorrect memory image size");
    fclose(f);
    if (isa_table && isa_table_matches(isa_table, image, size)) {
        printf("STOP: this CPU lacks %s and no rewrite table matches the image\n", missing);
        return 20;
    }
    if (!cpu_only) {
        char title[128]="DW8XL Port", serial[16]="UNKNOWN", sfo[4096];
        uint32_t attributes=0;
        snprintf(sfo,sizeof(sfo),"%s/sce_sys/param.sfo",app0 ? app0 : ".");
        sfo_value(sfo,"TITLE",title,sizeof(title),NULL);
        sfo_value(sfo,"TITLE_ID",serial,sizeof(serial),NULL);
        sfo_value(sfo,"ATTRIBUTE",NULL,0,&attributes);
        uint64_t sdk=0;
        if (procparam) memcpy(&sdk,image+procparam+16,8); /* procparam: size, magic, count, sdk_version */
        SanctuaryGpuConfig gpu={title,serial,user_dir ? user_dir : "user",(uint32_t)sdk,attributes,1920,1080};
        gpu_enabled=1; /* page tracking starts while the rasterizer registers guest memory */
        if (sanctuarygpu_init(&gpu)) fail("GPU initialization failed");
        printf("GPU: window and Vulkan presenter ready; SDK 0x%08x, %u HLE symbols\n",(unsigned)sdk,sanctuarygpu_symbol_count());
    }
    unsigned char *traps = allocate(round_page((import_count + 1) * 32));
    unsigned char *data_traps = allocate((import_count + 1) * page_size);
    protect(data_traps, (import_count + 1) * page_size, 0);
    for (uint64_t i = 0; i < import_count; ++i) {
        unsigned char *t = traps + i * 32;
        /* SysV: mov edi, index; movabs rax, handler; jmp rax. No fake return values. */
        uint32_t index = (uint32_t)i;
        uintptr_t handler = (uintptr_t)unresolved;
        t[0] = 0x48; t[1] = 0x89; t[2] = 0xfe; /* mov rsi,rdi: preserve arg0 */
        t[3] = 0xbf; memcpy(t + 4, &index, 4);
        t[8] = 0x48; t[9] = 0xb8; memcpy(t + 10, &handler, 8);
        t[18] = 0xff; t[19] = 0xe0;
    }
    for (uint64_t i = 0; i < nr; ++i) {
        uintptr_t value = relocs[i].kind == 2 ? (uintptr_t)(data_traps + page_size * relocs[i].value + relocs[i].addend)
                        : relocs[i].kind == 1 ? (uintptr_t)(traps + 32 * relocs[i].value)
                        : (uintptr_t)image + relocs[i].value;
        if (relocs[i].kind) {
            uintptr_t resolved = runtime_resolve(names[relocs[i].value], relocs[i].kind == 2);
            if (resolved) value = resolved + relocs[i].addend;
            else if (native_libc && bindings[relocs[i].value]) {
                uint64_t address=bindings[relocs[i].value];
                if (binding_kinds[relocs[i].value]!=relocs[i].kind || !mapped(segments,ns,address,relocs[i].addend+1)) fail("native export kind/range mismatch");
                value=(uintptr_t)image+address+relocs[i].addend;
            }
        }
        memcpy(image + relocs[i].target, &value, 8);
    }
    if (check_imports) {
        /* Lists every import the game would stop at, without running it (needs the GPU
         * library: without --cpu-only its symbols are registered above). */
        unsigned char *checked=calloc(import_count ? import_count : 1,1);
        if (!checked) fail("allocation failed");
        uint64_t missing=0;
        for (uint64_t i=0;i<nr;++i) {
            uint64_t index=relocs[i].value;
            if (!relocs[i].kind || checked[index]) continue;
            checked[index]=1;
            if (runtime_resolve(names[index],relocs[i].kind==2) || (native_libc && bindings[index])) continue;
            printf("MISSING: %s (%s)\n",names[index],runtime_import_name(names[index]));
            ++missing;
        }
        printf("Imports: %" PRIu64 " missing\n",missing);
        runtime_log_drain();
        _exit(missing ? 1 : 0); /* no destructors: GPU threads are running */
    }
    if (patch_file) apply_patches(patch_file, segments, ns, relocs, nr);
#ifdef _WIN32
    printf("Guest TCB loads redirected to the TEB TLS slot: %" PRIu64 "\n", patch_tcb_loads(segments, ns));
    /* Windows writes exception records into the SysV red zone: faultable accesses of the game's
     * functions that keep data there go through trampolines (src/redzone.cpp). */
    bbport_red_zone_keep_isa = isa_table != NULL;
    bbport_red_zone_protect(argv[1], image, size, (const BbRedZoneSegment *)segments, ns);
#endif
    if (isa_table) {
        IsaReport r = isa_rewrite_apply(isa_table, image, stubs, isa_sets);
        if (r.unsupported_needed) {
            printf("STOP: this CPU lacks %s and %u sites use encodings the rewrite cannot emulate\n", missing, r.unsupported_needed);
            runtime_log_drain();
            _exit(20); /* no destructors: GPU threads are running */
        }
        if (isa_sets == 0xffffffffu) printf("ISA: forced rewrite of all %u sites (SANCTUARY_ISA_REWRITE=1), %u skipped\n", r.rewritten, r.skipped);
        else printf("ISA: CPU lacks %s: %u sites rewritten (%u jmp, %u relocated, %u int3), %u skipped\n",
                    missing, r.rewritten, r.jmp, r.relocated, r.int3, r.skipped);
        runtime_set_report_hook(isa_report_hook);
        protect(stubs, stub_area, 5);
    }
    protect(traps, round_page((import_count + 1) * 32), 5);
    protect(image, round_page(size), 0);
    int executable_entry = 0;
    for (uint64_t i = 0; i < ns; ++i) {
        protect(image + segments[i].address, round_page(segments[i].size), (unsigned)segments[i].flags);
        if ((segments[i].flags & 1) && entry >= segments[i].address && entry - segments[i].address < segments[i].size)
            executable_entry = 1;
    }
    if (!executable_entry) fail("entry is not executable");
    image_size = size;
    printf("Mapped %" PRIu64 " bytes, %" PRIu64 " segments; applied %" PRIu64 " relocations\n", size, ns, nr);
    if (native_libc) {
        for (uint64_t m=0;m<module_count;++m) {
            int init_executable=0;
            for (uint64_t i=0;i<ns;++i)
                if ((segments[i].flags&1) && modules[m].init>=segments[i].address && modules[m].init-segments[i].address<segments[i].size) init_executable=1;
            if (!init_executable) fail("module init is not executable");
            if (modules[m].tls_module)
                runtime_set_module_tls(modules[m].tls_module,image+modules[m].tls_address,modules[m].tls_filesz,modules[m].tls_memsz);
        }
        runtime_set_main_tls(image+main_tls[0],main_tls[1],main_tls[2],main_tls[3]);
        runtime_thread_attach_main();
        runtime_set_procparam(image+procparam);
        /* Dependencies start in link order (libc first), as the PS4 dynamic linker does. */
        for (uint64_t m=0;m<module_count;++m) {
            printf("Starting linked module %" PRIu64 " at image offset 0x%" PRIx64 "; native bindings=%" PRIu64 "\n",m,modules[m].init,nb);
            typedef int (ABI *ModuleInit)(uint64_t,void *,void *);
            int result=((ModuleInit)(image+modules[m].init))(0,NULL,NULL);
            printf("Module %" PRIu64 " initializer returned %d\n",m,result);
            if (result) fail("module initializer failed");
        }
    }
#ifndef _WIN32
    call_trace_install();
    point_install();
#else
    win_trace_install();
    win_skip_install();
#endif
    printf("Entering original x86-64 code at guest offset 0x%" PRIx64 "\n", entry);
#ifdef _WIN32
    atexit(report_exit_caller); /* registered last, so it runs first */
    if ((profiling=getenv("SANCTUARY_PROFILE")!=NULL)) CloseHandle(CreateThread(NULL,0,profiler_thread,NULL,0,NULL));
#endif
    sanctuarygpu_prefer_performance_cores("game main thread");
    entered_game=1;
    struct { uint64_t argc; const char *argv[2]; } params = {1, {"/app0/eboot.bin", NULL}};
#ifdef _WIN32
    typedef void (ABI *Entry)(void *, void (ABI *)(void));
    ((Entry)(image + entry))(&params, guest_exit);
#else
    /* The guest main thread runs on a stack below 1 TiB like PS4 stacks. */
    enum { MAIN_STACK=8*1024*1024 };
    unsigned char *stack=runtime_low_map(MAIN_STACK,PROT_READ|PROT_WRITE);
    if (!stack) fail("cannot allocate guest main stack");
    enter_on_stack(image+entry,&params,(void *)guest_exit,stack+MAIN_STACK-64);
#endif
    fail("entry unexpectedly returned");
}
