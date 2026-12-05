#ifndef CACHE_COPY_BENCH_H
#define CACHE_COPY_BENCH_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <pthread.h>

enum { MAX_BYTES = 32 * 1024 * 1024, MAX_HOT = 20 * 1024 * 1024 };
enum copy_kind { LIBC_COPY, TEMPORAL_COPY, NT_COPY };
enum access_kind { SEQUENTIAL, STRIDED, RANDOM_LINES, RANDOM_SEGMENTS };
enum selection { SYNC, ASYNC, ADAPTIVE };

typedef void (*copy_fn)(unsigned char *, const unsigned char *, size_t);
typedef struct {
    size_t bytes, segment, hot;
    unsigned reuse, gap, pattern, bursty, line, offset;
    uint32_t seed;
    int mode, kernel, prefetch, window, app_cpu, worker_cpu;
    unsigned threshold, gap_bonus, reuse_penalty;
} Config;

typedef struct {
    const unsigned char *src;
    unsigned char *dst;
    const uint32_t *order;
    size_t bytes, segment, count;
    copy_fn copy;
    bool bounded;
    _Alignas(128) _Atomic size_t ready;
    _Atomic bool waiting_ready;
    _Alignas(128) _Atomic size_t consumed;
    _Atomic unsigned window;
    _Atomic bool waiting_credit;
    uint64_t copy_end, worker_start, worker_cpu, credit_ns;
    size_t credit_waits;
} Request;

typedef struct {
    pthread_t thread;
    pthread_mutex_t mutex;
    pthread_cond_t queued, ready, credit, finished;
    Request *pending;
    bool busy, stopping;
    bool setting_cpu;
    int pinned_cpu, affinity_error;
} Worker;

typedef struct {
    unsigned cap, seen, crowded, starved;
} WindowPolicy;

uint64_t now_ns(void);
uint64_t thread_ns(void);
uint64_t independent_work(uint64_t value, unsigned iterations);
copy_fn copy_function(int kind);
const char *nt_backend(void);
bool choose_async(const Config *config);
int bind_cpu(int cpu);
void sync_copy(unsigned char *dst, const unsigned char *src, size_t bytes);
void worker_init(Worker *worker);
void worker_destroy(Worker *worker);
int worker_set_cpu(Worker *worker, int cpu);
void worker_submit(Worker *worker, Request *req);
void worker_join_request(Worker *worker);
uint64_t wait_segment(Worker *worker, Request *req, size_t position, bool *starved);
void release_credit(Worker *worker, Request *req, size_t count);
unsigned window_update(WindowPolicy *policy, size_t ahead, bool starved);
size_t prefetch_segment(const Config *config, const Request *req, size_t position,
                        const uint16_t *line_order);

static inline size_t segment_bytes(const Request *req, size_t segment_id)
{
    size_t remaining = req->bytes - segment_id * req->segment;
    return remaining < req->segment ? remaining : req->segment;
}

#endif
