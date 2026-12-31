/* Windows refuses the guest memory for a moment (GitHub #57): src/runtime_memory.c tries again,
 * and stops with the reason when the memory does not come. "--never": it never does. */
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <windows.h>

static int refusals, creates, naps;
static HANDLE create_section(HANDLE file, SECURITY_ATTRIBUTES *security, ULONG access, ULONG protect, ULONG flags,
                             ULONG64 size, PCWSTR name, MEM_EXTENDED_PARAMETER *extra, ULONG extra_count) {
    ++creates;
    if (refusals) { --refusals; SetLastError(ERROR_NO_SYSTEM_RESOURCES); return NULL; }
    /* Reserved, not committed: the test does not take 6 GB from the PC. */
    return CreateFileMapping2(file,security,access,protect,(flags & ~(ULONG)SEC_COMMIT)|SEC_RESERVE,size,name,extra,extra_count);
}
static void nap(DWORD ms) { (void)ms; ++naps; }
#define CreateFileMapping2 create_section
#define Sleep nap
#include "../src/runtime_memory.c"

int32_t *runtime_errno(void) { static int32_t value; return &value; }
uintptr_t runtime_lookup(const RuntimeExport *table, size_t count, const char *name) {
    (void)table; (void)count; (void)name;
    return 0;
}
void runtime_log_drain(void) { fflush(NULL); }

int main(int argc, char **argv) {
    const int never = argc>1 && !strcmp(argv[1],"--never");
    refusals = never ? 1000000 : 3;
    int64_t at=-1;
    int32_t result=direct_allocate(0,(int64_t)POOL_SIZE,65011712,0,0,&at);
    assert(!never); /* stopped above */
    assert(result==0 && at==0);
    assert(creates==4 && naps==3 && backing_base && section);
    assert(direct_allocate(0,(int64_t)POOL_SIZE,PAGE,0,0,&at)==0 && at==65011712);
    assert(creates==4); /* made once */
    puts("PASS: guest memory pool");
    return 0;
}
