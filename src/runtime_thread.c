/* Guest threads on host pthreads. Each guest thread owns a FreeBSD-style TCB
 * (variant II: static TLS below the TCB). The loader rewrites the eboot's
 * `mov rax, fs:[0]` into `mov rax, gs:[0]`, so GS base = guest TCB while glibc
 * keeps FS. Priorities/affinity are recorded, not enforced by a PS4 scheduler.
 * Windows: GS is the TEB and cannot be moved. The guest TCB lives in a TLS slot of the TEB
 * instead, and the loader rewrites the load to `mov rax, gs:[0x1480+8*slot]` (TlsSlots),
 * the same 9-byte instruction with another displacement. */
#define _GNU_SOURCE
#include "runtime.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <sched.h>
#include <setjmp.h>
#include <errno.h>
#include <unistd.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <sys/syscall.h>
#include <sys/mman.h>
#include <asm/prctl.h>
#endif
#define ERR(n) ((int32_t)(UINT32_C(0x80020000)|(n)))
#define ATTR_MAGIC UINT32_C(0x41545452)
#define STACK_MARGIN (256*1024)
#define MIN_STACK (64*1024)
#define DEFAULT_STACK (1024*1024)
#define DEFAULT_PRIO 700

typedef void *(ABI *GuestEntry)(void *);
typedef struct ThreadAttr {
    uint32_t magic;
    int detached, policy, prio, inherit;
    uint64_t stack, guard, affinity;
    void *stack_address;
    struct ThreadAttr *next;
} ThreadAttr;
typedef struct GuestThread {
    /* Guest-visible TCB is allocated separately; this is the ScePthread handle. */
    uint64_t *tcb;
    unsigned char *tls_block;
    pthread_t host;
    GuestEntry entry;
    void *argument, *result;
    ThreadAttr attr;
    char name[32];
    int detached, finished, joined, host_owned;
#ifndef _WIN32
    void *owned_stack;
    size_t owned_stack_size;
#endif
#ifdef _WIN32
    sanctuary_jmp_buf exit_jump; /* no SEH unwinding through guest frames */
#else
    jmp_buf exit_jump;
#endif
    struct GuestThread *next;
} GuestThread;

static pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;
static ThreadAttr *attributes;
static GuestThread *threads;
static _Thread_local GuestThread *current;
static _Thread_local int32_t guest_errno;
static const unsigned char *tls_template;
static uint64_t tls_filesz, tls_memsz, tls_align=16;
static size_t created, joined_count, exited;

void runtime_set_main_tls(const void *data,uint64_t filesz,uint64_t memsz,uint64_t align) {
    tls_template=data; tls_filesz=filesz; tls_memsz=memsz; tls_align=align ? align : 16;
}
static uint64_t tls_offset(void) { return (tls_memsz+tls_align-1)&~(tls_align-1); }
#ifdef _WIN32
/* TEB TlsSlots[64] start at gs:0x1480; slots 64+ live elsewhere and cannot be used. */
static DWORD tls_slot=TLS_OUT_OF_INDEXES;
uint32_t runtime_thread_tcb_offset(void) {
    if (tls_slot==TLS_OUT_OF_INDEXES) {
        tls_slot=TlsAlloc();
        if (tls_slot>=64) { fprintf(stderr,"STOP: no TEB TLS slot below 64 (got %lu)\n",tls_slot); exit(21); }
    }
    return 0x1480+8*(uint32_t)tls_slot;
}
static void set_gs(void *base) {
    runtime_thread_tcb_offset();
    if (!TlsSetValue(tls_slot,base)) { fprintf(stderr,"STOP: TlsSetValue failed (%lu)\n",GetLastError()); exit(21); }
}
#define tls_block_alloc(size) _aligned_malloc(size,64)
#else
static void set_gs(void *base) {
    if (syscall(SYS_arch_prctl,ARCH_SET_GS,(unsigned long)base)) { perror("STOP: arch_prctl(ARCH_SET_GS)"); exit(21); }
}
#define tls_block_alloc(size) aligned_alloc(64,size)
#endif
/* Build TCB/static TLS for the calling host thread and point GS at it. */
static void attach(GuestThread *t) {
    uint64_t offset=tls_offset();
    size_t total=offset+256;
    unsigned char *block=tls_block_alloc((total+63)&~(size_t)63);
    if (!block) { fputs("Cannot allocate guest TLS\n",stderr); exit(1); }
    memset(block,0,total);
    if (tls_filesz) memcpy(block,tls_template,tls_filesz);
    uint64_t *tcb=(uint64_t *)(block+offset);
    static uint64_t dtv[3];
    tcb[0]=(uint64_t)(uintptr_t)tcb;         /* tcb_self */
    tcb[1]=(uint64_t)(uintptr_t)dtv;         /* tcb_dtv (static module only) */
    tcb[2]=(uint64_t)(uintptr_t)t;           /* tcb_thread */
    t->tls_block=block; t->tcb=tcb;
    set_gs(tcb);
    current=t;
}
static GuestThread *new_thread(void) {
    GuestThread *t=calloc(1,sizeof(*t));
    if (!t) return NULL;
    t->attr=(ThreadAttr){.magic=ATTR_MAGIC,.policy=1,.prio=DEFAULT_PRIO,.stack=DEFAULT_STACK,.affinity=0x7f};
    return t;
}
static void publish(GuestThread *t) {
    pthread_mutex_lock(&lock); t->next=threads; threads=t; pthread_mutex_unlock(&lock);
}
static void forget_locked(GuestThread *t) {
    GuestThread **link = &threads;
    while (*link != t) link = &(*link)->next;
    *link = t->next;
}
static void forget(GuestThread *t) {
    pthread_mutex_lock(&lock);
    forget_locked(t);
    pthread_mutex_unlock(&lock);
}
/* A finished thread's record (handle, TCB and static TLS) can go once nobody may join it: after the
 * join, or at exit when detached. Some games (DW8XL's collision jobs) create and join thousands of
 * threads per second; keeping every record grew memory without bound and made each handle lookup
 * (a list walk under the global lock) slower and slower. A detached thread's own low stack (not
 * Windows) cannot be unmapped by the thread itself, so such a record stays. */
static int reclaimable_locked(const GuestThread *t) {
    if (t->host_owned) return 0;
#ifndef _WIN32
    if (t->owned_stack) return 0;
#endif
    return 1;
}

static void destroy_private_thread(GuestThread *t) {
#ifdef _WIN32
    _aligned_free(t->tls_block);
#else
    free(t->tls_block);
    if (t->owned_stack) munmap(t->owned_stack, t->owned_stack_size);
#endif
    free(t);
}
/* Host threads that call into guest code without being created by the guest
 * (the main thread, test threads) get a record on first use. */
GuestThread *runtime_thread_current(void) {
    if (current) return current;
    GuestThread *t=new_thread();
    if (!t) { fputs("Cannot allocate guest thread\n",stderr); exit(1); }
    t->host=pthread_self(); t->host_owned=1;
    snprintf(t->name,sizeof(t->name),"host");
    attach(t); publish(t);
    return t;
}
/* Host threads that call guest code (HLE decoders invoking guest callbacks) need
 * a TCB/TLS like guest threads; the record lives until process exit. */
void runtime_thread_attach_host(const char *name) {
    GuestThread *t=runtime_thread_current();
    snprintf(t->name,sizeof(t->name),"%s",name ? name : "host");
}
/* Guest threads, the main one included, start with the PS4's FPU state: MXCSR 0x9fc0 (flush to
 * zero, denormals are zero) and the x87 control word 0x037f. The host default is 0x1f80.
 * SANCTUARY_GUEST_MXCSR=<hex> picks another value; SANCTUARY_GUEST_MXCSR=1f80 restores the host default. */
static void set_guest_fpu(void) {
    static unsigned value=0x9fc0;
    static int once;
    if (!once) {
        const char *env=getenv("SANCTUARY_GUEST_MXCSR");
        if (env) value=(unsigned)strtoul(env,NULL,16);
        once=1;
    }
    if (!value) return;
    uint32_t mxcsr=value;
    uint16_t fpucw=0x037f;
    __asm__ volatile("ldmxcsr %0" : : "m"(mxcsr));
    __asm__ volatile("fldcw %0" : : "m"(fpucw));
}
void runtime_thread_attach_main(void) {
    GuestThread *t=runtime_thread_current();
    snprintf(t->name,sizeof(t->name),"main");
    set_guest_fpu();
}
static GuestThread *find_thread(void *handle) {
    GuestThread *found=NULL;
    pthread_mutex_lock(&lock);
    for (GuestThread *t=threads;t;t=t->next) if (t==handle) { found=t; break; }
    pthread_mutex_unlock(&lock);
    return found;
}
static ThreadAttr *find_attr(ThreadAttr **slot) {
    if (!slot || !*slot) return NULL;
    ThreadAttr *found=NULL;
    pthread_mutex_lock(&lock);
    for (ThreadAttr *a=attributes;a;a=a->next) if (a==*slot && a->magic==ATTR_MAGIC) { found=a; break; }
    pthread_mutex_unlock(&lock);
    return found;
}

const char *runtime_thread_name(void *handle) {
    GuestThread *t=find_thread(handle);
    return t ? t->name : NULL;
}
static ABI void *thread_self(void) { return runtime_thread_current(); }
static ABI int32_t *guest_error(void) { return &guest_errno; }
int32_t *runtime_errno(void) { return &guest_errno; }

static ABI int32_t attr_init(ThreadAttr **out) {
    if (!out) return ERR(22);
    ThreadAttr *a=calloc(1,sizeof(*a));
    if (!a) return ERR(12);
    *a=(ThreadAttr){.magic=ATTR_MAGIC,.policy=1,.prio=DEFAULT_PRIO,.inherit=4,.stack=DEFAULT_STACK,.guard=4096,.affinity=0x7f};
    pthread_mutex_lock(&lock); a->next=attributes; attributes=a; pthread_mutex_unlock(&lock);
    *out=a; return 0;
}
static ABI int32_t attr_destroy(ThreadAttr **slot) {
    ThreadAttr *a=find_attr(slot);
    if (!a) return ERR(22);
    pthread_mutex_lock(&lock);
    ThreadAttr **link=&attributes;
    while (*link!=a) link=&(*link)->next;
    *link=a->next; a->magic=0;
    pthread_mutex_unlock(&lock);
    free(a); *slot=NULL; return 0;
}
static ABI int32_t attr_get(void *thread,ThreadAttr **out) {
    ThreadAttr *a=find_attr(out);
    if (!a || !thread) return ERR(22);
    GuestThread *t=find_thread(thread);
    if (!t) return ERR(3);
    ThreadAttr *next=a->next;
    *a=t->attr; a->magic=ATTR_MAGIC; a->next=next;
    a->detached=t->detached;
    return 0;
}
static ABI int32_t attr_set_stack(ThreadAttr **slot,uint64_t size) {
    ThreadAttr *a=find_attr(slot);
    if (!a || size<16384) return ERR(22);
    a->stack=size; return 0;
}
static ABI int32_t attr_set_stack_address(ThreadAttr **slot,void *address,uint64_t size) {
    ThreadAttr *a=find_attr(slot);
    if (!a || !address || size<16384 || size>SIZE_MAX-STACK_MARGIN ||
        (uintptr_t)address>UINTPTR_MAX-size) return ERR(22);
    a->stack_address=address;
    a->stack=size;
    return 0;
}
static ABI int32_t attr_get_stack(ThreadAttr **slot,uint64_t *size) {
    ThreadAttr *a=find_attr(slot);
    if (!a || !size) return ERR(22);
    *size=a->stack; return 0;
}
static ABI int32_t attr_set_detach(ThreadAttr **slot,int state) {
    ThreadAttr *a=find_attr(slot);
    if (!a || (state!=0 && state!=1)) return ERR(22);
    a->detached=state; return 0;
}
static ABI int32_t attr_get_detach(ThreadAttr **slot,int *state) {
    ThreadAttr *a=find_attr(slot);
    if (!a || !state) return ERR(22);
    *state=a->detached; return 0;
}
static ABI int32_t attr_set_policy(ThreadAttr **slot,int policy) {
    ThreadAttr *a=find_attr(slot);
    if (!a || policy<1 || policy>3) return ERR(22);
    a->policy=policy; return 0;
}
static ABI int32_t attr_set_inherit(ThreadAttr **slot,int inherit) {
    ThreadAttr *a=find_attr(slot);
    if (!a || (inherit!=0 && inherit!=4)) return ERR(22);
    a->inherit=inherit; return 0;
}
static ABI int32_t attr_set_param(ThreadAttr **slot,const int *param) {
    ThreadAttr *a=find_attr(slot);
    if (!a || !param) return ERR(22);
    a->prio=*param; return 0;
}
static ABI int32_t attr_get_param(ThreadAttr **slot,int *param) {
    ThreadAttr *a=find_attr(slot);
    if (!a || !param) return ERR(22);
    *param=a->prio; return 0;
}
static ABI int32_t attr_set_affinity(ThreadAttr **slot,uint64_t mask) {
    ThreadAttr *a=find_attr(slot);
    if (!a) return ERR(22);
    a->affinity=mask; return 0;
}
static ABI int32_t attr_affinity(ThreadAttr **slot,uint64_t *mask) {
    ThreadAttr *a=find_attr(slot);
    if (!a || !mask) return ERR(22);
    *mask=a->affinity; return 0;
}
static ABI int32_t attr_set_guard(ThreadAttr **slot,uint64_t size) {
    ThreadAttr *a=find_attr(slot);
    if (!a) return ERR(22);
    a->guard=size; return 0;
}

/* Linux thread names hold 15 characters; longer ones would be rejected. */
static void set_host_name(const char *name) {
    char host[16]={0};
    memcpy(host,name,strnlen(name,sizeof(host)-1));
    pthread_setname_np(pthread_self(),host);
#ifdef _WIN32
    /* The Windows name too: the thread dump (probe.c) prints it. Windows 10 1607+. */
    typedef HRESULT (WINAPI *SetDescription)(HANDLE,PCWSTR);
    static SetDescription set_description;
    static int looked_up;
    if (!looked_up) { set_description=(SetDescription)(void (*)(void))GetProcAddress(GetModuleHandleA("kernel32.dll"),"SetThreadDescription"); looked_up=1; }
    if (set_description) {
        wchar_t wide[32];
        size_t i=0;
        for (; name[i] && i<sizeof(wide)/sizeof(*wide)-1; ++i) wide[i]=(unsigned char)name[i];
        wide[i]=0;
        set_description(GetCurrentThread(),wide);
    }
#endif
}
#ifdef _WIN32
#define exit_setjmp(t) sanctuary_setjmp((t)->exit_jump)
#define exit_longjmp(t) sanctuary_longjmp((t)->exit_jump,1)
#else
#define exit_setjmp(t) setjmp((t)->exit_jump)
#define exit_longjmp(t) longjmp((t)->exit_jump,1)
#endif
static void *host_start(void *p) {
    GuestThread *t=p;
    attach(t);
    set_host_name(t->name);
    set_guest_fpu();
    if (!exit_setjmp(t)) t->result=t->entry(t->argument);
    runtime_thread_keys_cleanup();
    runtime_release_module_tls();
    void *result=t->result;
    pthread_mutex_lock(&lock);
    t->finished=1; ++exited;
    const int reclaim=t->detached && reclaimable_locked(t);
    if (reclaim) forget_locked(t);
    pthread_mutex_unlock(&lock);
    if (reclaim) {
        current=NULL;
#ifdef _WIN32
        TlsSetValue(tls_slot,NULL);
#endif
        destroy_private_thread(t);
    }
    return result;
}
static int32_t create_thread(GuestThread **out,ThreadAttr **attr_slot,GuestEntry entry,void *argument,
                             const char *name,int private_thread) {
    if (!out || !entry) return ERR(22);
    ThreadAttr *a=NULL;
    if (attr_slot && !(a=find_attr(attr_slot))) return ERR(22);
    GuestThread *t=new_thread();
    if (!t) return ERR(12);
    if (a) { t->attr=*a; t->attr.next=NULL; }
    t->entry=entry; t->argument=argument; t->detached=t->attr.detached;
    snprintf(t->name,sizeof(t->name),"%s",name ? name : "guest");
    pthread_attr_t host;
    pthread_attr_init(&host);
    uint64_t stack=t->attr.stack<MIN_STACK ? MIN_STACK : t->attr.stack;
    /* Stacks below 1 TiB as on PS4; guest code may pack stack addresses. */
    size_t stack_bytes=(size_t)stack+STACK_MARGIN;
#ifdef _WIN32
    /* Windows places the stack itself (low: no high-entropy ASLR) and commits all of it:
     * guest code has no stack probes and would step over the guard page. */
    pthread_attr_setstacksize(&host,stack_bytes);
#else
    if (t->attr.stack_address) {
        int error=pthread_attr_setstack(&host,t->attr.stack_address,t->attr.stack);
        if (error) {
            pthread_attr_destroy(&host);
            free(t);
            return ERR(error);
        }
    } else {
        void *stack_memory=runtime_low_map(stack_bytes,PROT_READ|PROT_WRITE);
        if (stack_memory) {
            t->owned_stack=stack_memory;
            t->owned_stack_size=stack_bytes;
            pthread_attr_setstack(&host,stack_memory,stack_bytes);
        } else pthread_attr_setstacksize(&host,stack_bytes);
    }
#endif
    publish(t);
    /* Publish the handle before the thread can run and inspect itself. */
    *out=t;
    /* A thread created detached may finish and free its record before pthread_create returns:
     * it starts detached on the host as well, and t is not touched once it runs. */
    const int detached=t->detached;
    char name_copy[sizeof(t->name)];
    memcpy(name_copy,t->name,sizeof(name_copy));
    const int prio=t->attr.prio;
    if (detached) pthread_attr_setdetachstate(&host,PTHREAD_CREATE_DETACHED);
    pthread_t host_thread;
    int e=pthread_create(detached ? &host_thread : &t->host,&host,host_start,t);
    pthread_attr_destroy(&host);
    if (e) {
        *out=NULL;
        forget(t);
        destroy_private_thread(t);
        return ERR(e);
    }
    pthread_mutex_lock(&lock); ++created; pthread_mutex_unlock(&lock);
    if (!private_thread)
        printf("Runtime: guest thread '%s' created (stack=%llu, prio=%d)\n",name_copy,(unsigned long long)stack,prio);
    return 0;
}
static int32_t create(GuestThread **out,ThreadAttr **attr_slot,GuestEntry entry,void *argument,const char *name) {
    return create_thread(out,attr_slot,entry,argument,name,0);
}
static ABI int32_t thread_create(GuestThread **out,ThreadAttr **attr,GuestEntry entry,void *argument,const char *name) {
    return create(out,attr,entry,argument,name);
}
static ABI int32_t thread_join(GuestThread *t,void **result) {
    if (t && t==current) return ERR(11);
    pthread_mutex_lock(&lock);
    GuestThread *found=threads;
    while (found && found!=t) found=found->next;
    int32_t error=!found || t->host_owned ? ERR(3) : t->detached || t->joined ? ERR(22) : 0;
    if (!error) t->joined=1;
    pthread_mutex_unlock(&lock);
    if (error) return error;
    void *value=NULL;
    int e=pthread_join(t->host,&value);
    if (e) { fprintf(stderr,"STOP: host pthread_join failed: %d\n",e); exit(21); }
    if (result) *result=t->result;
    pthread_mutex_lock(&lock);
    ++joined_count;
    const int reclaim=reclaimable_locked(t);
    if (reclaim) forget_locked(t);
    pthread_mutex_unlock(&lock);
    if (reclaim) destroy_private_thread(t);
    return 0;
}
int32_t runtime_thread_spawn(void **out, void *(ABI *entry)(void *), void *argument, const char *name) {
    GuestThread *thread = NULL;
    int32_t result = create_thread(&thread, NULL, entry, argument, name, 1);
    *out = thread;
    return result;
}
int32_t runtime_thread_join_handle(void *thread, void **result) {
    return thread_join(thread, result); /* the joined record is reclaimed there */
}
static ABI int32_t thread_detach(GuestThread *t) {
    pthread_mutex_lock(&lock);
    GuestThread *found=threads;
    while (found && found!=t) found=found->next;
    if (!found) { pthread_mutex_unlock(&lock); return ERR(3); }
    if (t->detached || t->joined) { pthread_mutex_unlock(&lock); return ERR(22); }
    t->detached=1;
    /* Already finished: host_start saw it joinable and left the record to us. Otherwise the
     * thread may now free its record at exit, so nothing of it is read after the unlock. */
    const int reclaim=t->finished && reclaimable_locked(t);
    const int host_owned=t->host_owned;
    const pthread_t host=t->host;
    if (reclaim) forget_locked(t);
    pthread_mutex_unlock(&lock);
    if (!host_owned) pthread_detach(host);
    if (reclaim) destroy_private_thread(t);
    return 0;
}
static ABI __attribute__((noreturn)) void thread_exit(void *value) {
    GuestThread *t=runtime_thread_current();
    if (t->host_owned) { fputs("STOP: pthread_exit on host-owned/main thread\n",stderr); exit(21); }
    t->result=value;
    /* No host unwinder: guest frames have no registered FDEs. */
    exit_longjmp(t);
}
/* DW8XL 1.04 (#34): the KTGLSysUsrTh job queues are double buffered (0xabd580). Each frame the
 * main thread yields until the worker has emptied the current buffer, swaps buffers and wakes
 * the worker only if the new one already holds jobs. A job added after that check sits in a
 * buffer nobody woke the worker for, and the next frame the main thread yields forever while
 * the worker sleeps (a freeze on loading screens). When the main thread has yielded there for a
 * second on the same non-empty buffer and the worker sleeps on its flag, it is woken here, as
 * the swap would have done. thread_yield_entry passes the queue (r14), the count it waits on
 * (rbx) and the return address; the code is matched on its bytes. */
int runtime_eventflag_set_if_waited(void *handle, uint64_t bits);
ABI int32_t thread_yield_spin(const unsigned char *queue, const uint32_t *count, uintptr_t ret);
ABI int32_t thread_yield_entry(void);
__asm__(".text\n.globl thread_yield_entry\nthread_yield_entry:\n"
        " mov %r14,%rdi\n mov %rbx,%rsi\n mov (%rsp),%rdx\n jmp thread_yield_spin\n");
const char *runtime_eventflag_name(void *handle);
/* The worker object (0xc45bf0): vtable 0x119a9e0, references, thread, event flag, loop, queue. */
typedef struct { uint64_t vtable; int32_t references, pad; void *thread, *flag; uint64_t loop; const unsigned char *queue; } JobWorker;
/* The code's places in 1.04 and in 1.00 (no update; GitHub #40): the wait loop's return address,
 * the worker's vtable, its loop and the per-job function. */
typedef struct { uintptr_t wait_return, vtable, loop, run; } JobQueueCode;
static const JobQueueCode job_code[]={
    {0xabd5b5,0x119a9e0,0xabc8c0,0xabcaa0},     /* 1.04 */
    {0xa9d9b5,0x1174240,0xa9ccc0,0xa9cea0},     /* 1.00 */
};
static _Thread_local const JobQueueCode *job_place;
typedef ABI const void *(*JobRun)(const unsigned char *queue, const void *job);
/* Whether the worker thread has ended (its loop returned: woken with nothing to do). */
static int job_worker_ended(const JobWorker *worker) {
    int ended=1;
    pthread_mutex_lock(&lock);
    for (GuestThread *t=threads;t;t=t->next) if (t==worker->thread) { ended=t->finished; break; }
    pthread_mutex_unlock(&lock);
    return ended;
}
/* Queues whose worker was seen ended: later waits on them check it at once, not after a second. */
static const unsigned char *orphan_queues[32];
static int job_queue_orphaned(const unsigned char *queue) {
    for (size_t i=0;i<sizeof(orphan_queues)/sizeof(*orphan_queues);++i) if (orphan_queues[i]==queue) return 1;
    return 0;
}
/* Runs a queue's pending jobs on this thread as the worker loop 0xabc8c0 would, then clears it. */
static void job_queue_run(const unsigned char *queue, const unsigned char *buffers, uint32_t index) {
    static volatile long rescued;
    const unsigned char *image=runtime_image_base();
    uint32_t *count=(uint32_t *)(buffers+0x20+index*0x18);
    const uint32_t jobs=*count;
    const void *job=*(const void *const *)(buffers+0x10+index*0x18);
    const JobRun run=(JobRun)(uintptr_t)(image+job_place->run);
    for (uint32_t i=0;i<jobs;++i) job=run(queue,job);
    *(volatile uint32_t *)(buffers+0x1c+index*0x18)=0;
    *(volatile uint32_t *)count=0;
    if (!job_queue_orphaned(queue))
        for (size_t i=0;i<sizeof(orphan_queues)/sizeof(*orphan_queues);++i)
            if (!orphan_queues[i]) { orphan_queues[i]=queue; break; }
    if (__atomic_fetch_add(&rescued,1,__ATOMIC_RELAXED)<8)
        printf("Runtime: job queue %p: its worker thread had ended; %u jobs run on the main thread (#34)\n",
               (const void *)queue,jobs);
}
static void job_queue_spin(const unsigned char *queue, const uint32_t *count) {
    static _Thread_local const uint32_t *spin_count;
    static _Thread_local struct timespec spin_since;
    static _Thread_local unsigned spin_seconds;
    static volatile long reported;
    const unsigned char *image=runtime_image_base();
    const unsigned char *buffers=*(const unsigned char *const *)(queue+0x18);
    uint32_t index=*(const volatile uint32_t *)(buffers+4);
    if (index>1 || count!=(const uint32_t *)(buffers+0x20+index*0x18) || !*(const volatile uint32_t *)count) {
        spin_count=NULL;
        return;
    }
    const JobWorker *worker=*(const JobWorker *const *)(buffers+8);
    const int ours=worker->vtable==(uint64_t)(uintptr_t)(image+job_place->vtable) && worker->queue==queue;
    /* The worker's loop returns when it is woken with nothing to do, and its thread ends; the
     * queue then waits forever (#34, a freeze when a mode loads). Its jobs are run here as the
     * loop 0xabc8c0 runs them (0xabcaa0 per job), and the count cleared as it clears it. Once a
     * queue's worker is seen ended (after a second's wait), later waits on it check at once. */
    const int runnable=ours && worker->loop==(uint64_t)(uintptr_t)(image+job_place->loop);
    if (runnable && job_queue_orphaned(queue) && job_worker_ended(worker)) { job_queue_run(queue,buffers,index); spin_count=NULL; return; }
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC,&now);
    if (spin_count!=count) { spin_count=count; spin_since=now; spin_seconds=0; return; }
    if ((now.tv_sec-spin_since.tv_sec)*1000+(now.tv_nsec-spin_since.tv_nsec)/1000000<1000) return;
    spin_since=now;
    ++spin_seconds;
    if (runnable && job_worker_ended(worker)) { job_queue_run(queue,buffers,index); spin_count=NULL; return; }
    /* Only this queue's own worker is woken: a stale pointer could name another queue's, which
     * woken with nothing to do would end. */
    const int state=ours ? runtime_eventflag_set_if_waited(worker->flag,1) : -2;
    /* The first second of every wait, then every 10 s of a long one (a freeze, #34). */
    if ((spin_seconds==1 || spin_seconds%10==0) && __atomic_fetch_add(&reported,1,__ATOMIC_RELAXED)<60)
        printf("Runtime: job queue %p: the main thread waited %u s for %u jobs (other buffer %u, busy %u); "
               "worker %p flag %p '%s': %s (#34)\n",
               (const void *)queue,spin_seconds,*count,*(const uint32_t *)(buffers+0x20+(index^1)*0x18),
               *(const uint32_t *)(queue+0x28),(const void *)worker,ours ? worker->flag : NULL,
               state>=0 ? runtime_eventflag_name(worker->flag) : "?",
               state==1 ? "it was asleep, woke it" : state==2 ? "already set, the worker is running"
               : state==0 ? "nobody waits on it, the worker is running a job"
               : state==-1 ? "not a live event flag" : "the worker object is not this queue's");
}
ABI int32_t thread_yield_spin(const unsigned char *queue, const uint32_t *count, uintptr_t ret) {
    static const unsigned char wait_loop[5]={0x83,0x3b,0x00,0x75,0xf6};  /* cmpl $0,(%rbx); jne <yield> */
    const unsigned char *image=runtime_image_base();
    if (image)
        for (size_t i=0;i<sizeof(job_code)/sizeof(*job_code);++i)
            if (ret-(uintptr_t)image==job_code[i].wait_return && !memcmp((const void *)ret,wait_loop,5)) {
                job_place=&job_code[i];
                job_queue_spin(queue,count);
                break;
            }
    sched_yield();
    return 0;
}
static ABI int32_t thread_get_prio(GuestThread *t,int *prio) {
    if (!find_thread(t)) return ERR(3);
    if (!prio) return ERR(22);
    *prio=t->attr.prio; return 0;
}
static ABI int32_t thread_set_prio(GuestThread *t,int prio) {
    if (!find_thread(t)) return ERR(3);
    t->attr.prio=prio; return 0;
}
static ABI int32_t thread_set_affinity(GuestThread *t,uint64_t mask) {
    if (!find_thread(t)) return ERR(3);
    t->attr.affinity=mask; return 0;
}
static ABI int32_t thread_get_affinity(GuestThread *t,uint64_t *mask) {
    if (!find_thread(t)) return ERR(3);
    if (!mask) return ERR(22);
    *mask=t->attr.affinity; return 0;
}
static ABI int32_t thread_rename(GuestThread *t,const char *name) {
    if (!find_thread(t)) return ERR(3);
    if (!name) return ERR(22);
    snprintf(t->name,sizeof(t->name),"%s",name);
    if (t==current) set_host_name(t->name);
    return 0;
}
static ABI int32_t thread_equal(GuestThread *a,GuestThread *b) { return a==b; }

/* POSIX (libScePosix) variants return positive errno values. */
static int32_t posix(int32_t r) { return r ? (int32_t)((uint32_t)r&0xffff) : 0; }
static ABI int32_t posix_attr_init(ThreadAttr **a) { return posix(attr_init(a)); }
static ABI int32_t posix_attr_destroy(ThreadAttr **a) { return posix(attr_destroy(a)); }
static ABI int32_t posix_attr_set_detach(ThreadAttr **a,int s) { return posix(attr_set_detach(a,s)); }
static ABI int32_t posix_attr_set_stack(ThreadAttr **a,uint64_t s) { return posix(attr_set_stack(a,s)); }
static ABI int32_t posix_attr_set_param(ThreadAttr **a,const int *p) { return posix(attr_set_param(a,p)); }
static ABI int32_t posix_create(GuestThread **t,ThreadAttr **a,GuestEntry e,void *arg) { return posix(create(t,a,e,arg,"posix")); }
static ABI int32_t posix_create_name(GuestThread **t,ThreadAttr **a,GuestEntry e,void *arg,const char *name) { return posix(create(t,a,e,arg,name)); }
static ABI int32_t posix_join(GuestThread *t,void **r) { return posix(thread_join(t,r)); }

uintptr_t runtime_thread_resolve(const char *name) {
    static const struct { const char *nid; void *fn; } table[]={
        {"aI+OeCz8xrQ#libkernel",thread_self}, {"EotR8a3ASf4#libkernel",thread_self},
        {"9BcDykPmo1I#libkernel",guest_error},
        {"nsYoNRywwNg#libkernel",attr_init}, {"62KCwEMmzcM#libkernel",attr_destroy},
        {"x1X76arYMxU#libkernel",attr_get}, {"8+s5BzZjxSg#libkernel",attr_affinity},
        {"Bvn74vj6oLo#libkernel",attr_set_stack_address},
        {"UTXzJbWhhTE#libkernel",attr_set_stack}, {"-Wreprtu0Qs#libkernel",attr_set_detach},
        {"4+h9EzwKF4I#libkernel",attr_set_policy}, {"DzES9hQF4f4#libkernel",attr_set_param},
        {"3qxgM4ezETA#libkernel",attr_set_affinity}, {"eXbUSpEaTsA#libkernel",attr_set_inherit},
        {"JaRMy+QcpeU#libkernel",attr_get_detach}, {"-fA+7ZlGDQs#libkernel",attr_get_stack},
        {"FXPWHNk8Of0#libkernel",attr_get_param}, {"El+cQ20DynU#libkernel",attr_set_guard},
        {"6UgtwV+0zb4#libkernel",thread_create}, {"onNY9Byn-W8#libkernel",thread_join},
        {"4qGrR6eoP9Y#libkernel",thread_detach}, {"3kg7rT0NQIs#libkernel",thread_exit},
        {"T72hz6ffq08#libkernel",thread_yield_entry}, {"1tKyG7RlMJo#libkernel",thread_get_prio},
        {"W0Hpm2X0uPE#libkernel",thread_set_prio}, {"bt3CTBKmGyI#libkernel",thread_set_affinity}, {"rcrVFJsQWRY#libkernel",thread_get_affinity},
        {"GBUY7ywdULE#libkernel",thread_rename}, {"3PtV6p3QNX4#libkernel",thread_equal},
        {"wtkt-teR1so#libkernel",posix_attr_init}, {"zHchY8ft5pk#libkernel",posix_attr_destroy},
        {"E+tyo3lp5Lw#libkernel",posix_attr_set_detach}, {"2Q0z6rnBrTE#libkernel",posix_attr_set_stack},
        {"euKRgm0Vn2M#libkernel",posix_attr_set_param}, {"OxhIB8LB-PQ#libkernel",posix_create},
        {"Jmi+9w9u0E4#libkernel",posix_create_name}, {"h9CcP3J0oVM#libkernel",posix_join},
        {"FJrT5LuUBAU#libkernel",thread_exit},
    };
    for (size_t i=0;i<sizeof(table)/sizeof(*table);++i)
        if (!strcmp(name,table[i].nid)) return (uintptr_t)table[i].fn;
    return 0;
}
void runtime_thread_report(void) {
    pthread_mutex_lock(&lock);
    printf("Runtime: guest threads created=%zu, exited=%zu, joined=%zu\n",created,exited,joined_count);
    pthread_mutex_unlock(&lock);
}

