#include "bench.h"
#include <errno.h>
#if defined(__linux__)
#include <sched.h>
static _Thread_local cpu_set_t allowed;
static _Thread_local bool has_mask;
#endif

int bind_cpu(int cpu)
{
#if defined(__linux__)
    if (!has_mask) {
        int error = pthread_getaffinity_np(pthread_self(), sizeof(allowed), &allowed);
        if (error)
            return error;
        has_mask = true;
    }
    if (cpu < 0)
        return pthread_setaffinity_np(pthread_self(), sizeof(allowed), &allowed);
    if (cpu >= CPU_SETSIZE || !CPU_ISSET(cpu, &allowed))
        return EINVAL;
    cpu_set_t mask;
    CPU_ZERO(&mask);
    CPU_SET(cpu, &mask);
    int error = pthread_setaffinity_np(pthread_self(), sizeof(mask), &mask);
    if (error)
        return error;
    error = pthread_getaffinity_np(pthread_self(), sizeof(mask), &mask);
    if (error)
        return error;
    return CPU_COUNT(&mask) == 1 && CPU_ISSET(cpu, &mask) ? 0 : EINVAL;
#else
    return cpu < 0 ? 0 : ENOTSUP;
#endif
}

