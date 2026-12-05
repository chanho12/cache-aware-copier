#include "bench.h"
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static uint64_t ns_from_clock(clockid_t clock_id)
{
    struct timespec t;
    if (clock_gettime(clock_id, &t) != 0) {
        perror("clock_gettime");
        exit(EXIT_FAILURE);
    }
    return (uint64_t)t.tv_sec * UINT64_C(1000000000) + (uint64_t)t.tv_nsec;
}

uint64_t now_ns(void)
{
#if defined(__APPLE__)
    return clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
#else
    return ns_from_clock(CLOCK_MONOTONIC);
#endif
}

uint64_t thread_ns(void)
{
    return ns_from_clock(CLOCK_THREAD_CPUTIME_ID);
}

uint64_t independent_work(uint64_t value, unsigned iterations)
{
    for (unsigned i = 0; i < iterations; ++i) {
        value ^= value >> 13;
        value *= UINT64_C(0x2545f4914f6cdd1d);
    }
    return value;
}
