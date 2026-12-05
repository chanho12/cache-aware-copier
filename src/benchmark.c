#include "bench.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { PAD = 128, MAX_SEGMENTS = MAX_BYTES / 64 + 1,
       MAX_LINES = MAX_BYTES / 64 + 1 };

typedef struct {
    unsigned char *source, *destination, *hot;
    uint32_t *order;
    uint64_t *prefix;
    unsigned prefix_line;
    uint16_t full_lines[256], tail_lines[256];
    Config last;
    bool prepared;
} Buffers;

typedef struct {
    uint64_t end_to_end, copy, consume, stall, app_cpu, worker_cpu, hot_probe;
    uint64_t copy_dispatch, worker_span, worker_credit, checksum;
    size_t misses, hints, max_ahead, window_final, credit_waits;
} Metrics;

static volatile uint64_t result_sink;

static void *allocate(size_t size)
{
    void *pointer = NULL;
    if (posix_memalign(&pointer, PAD, size) != 0) {
        fputs("buffer allocation failed\n", stderr);
        exit(EXIT_FAILURE);
    }
    return pointer;
}

static uint32_t random_next(uint32_t *state)
{
    uint32_t value = *state;
    value ^= value << 13;
    value ^= value >> 17;
    value ^= value << 5;
    return *state = value;
}

static void buffers_init(Buffers *buffers)
{
    buffers->source = allocate(MAX_BYTES + 2 * PAD);
    buffers->destination = allocate(MAX_BYTES + 2 * PAD);
    buffers->hot = allocate(MAX_HOT);
    buffers->order = allocate(MAX_SEGMENTS * sizeof(*buffers->order));
    buffers->prefix = allocate((MAX_LINES + 1) * sizeof(*buffers->prefix));
    uint32_t seed = UINT32_C(0x43f6b129);
    for (size_t i = 0; i < MAX_BYTES + 2 * PAD; ++i)
        buffers->source[i] = (unsigned char)random_next(&seed);
    memset(buffers->destination, 0xa5, MAX_BYTES + 2 * PAD);
    for (size_t i = 0; i < MAX_HOT; ++i)
        buffers->hot[i] = (unsigned char)random_next(&seed);
}

static void prepare(Buffers *b, const Config *c, size_t segments)
{
    if (b->prefix_line != c->line) {
        b->prefix[0] = 0;
        for (size_t i = 0; i < MAX_BYTES / c->line; ++i)
            b->prefix[i + 1] = b->prefix[i] + b->source[PAD + i * c->line];
        b->prefix_line = c->line;
    }
    if (b->prepared && c->seed == b->last.seed && c->bytes == b->last.bytes &&
        c->segment == b->last.segment && c->pattern == b->last.pattern &&
        c->line == b->last.line)
        return;

    uint32_t seed = c->seed ? c->seed : 1;
    for (size_t i = 0; i < segments; ++i)
        b->order[i] = (uint32_t)i;
    if (c->pattern == RANDOM_SEGMENTS) {
        for (size_t i = segments; i > 1; --i) {
            size_t j = random_next(&seed) % i;
            uint32_t value = b->order[i - 1];
            b->order[i - 1] = b->order[j];
            b->order[j] = value;
        }
    }

    size_t tail_bytes = c->bytes % c->segment;
    size_t lines[] = {(c->segment + c->line - 1) / c->line,
                      (tail_bytes + c->line - 1) / c->line};
    uint16_t *orders[] = {b->full_lines, b->tail_lines};
    if (c->pattern == RANDOM_LINES) {
        for (size_t k = 0; k < 2; ++k) {
            for (size_t i = 0; i < lines[k]; ++i)
                orders[k][i] = (uint16_t)i;
            for (size_t i = lines[k]; i > 1; --i) {
                size_t j = random_next(&seed) % i;
                uint16_t value = orders[k][i - 1];
                orders[k][i - 1] = orders[k][j];
                orders[k][j] = value;
            }
        }
    }
    b->last = *c;
    b->prepared = true;
}

static uint64_t scan_lines(const volatile unsigned char *base, size_t n,
                           unsigned line)
{
    uint64_t sum = 0;
    for (size_t i = 0; i < n; i += line)
        sum += base[i];
    return sum;
}

static uint64_t consume(const volatile unsigned char *base, size_t n,
                        const Config *c, const uint16_t *order)
{
    uint64_t sum = 0;
    for (unsigned round = 0; round < c->reuse; ++round) {
        if (c->pattern == RANDOM_LINES) {
            for (size_t i = 0; i < (n + c->line - 1) / c->line; ++i)
                sum += base[(size_t)order[i] * c->line];
        } else if (c->pattern == STRIDED) {
            for (size_t run = 0; run < 4 * c->line; run += c->line)
                for (size_t i = run; i < n; i += 4 * c->line)
                    sum += base[i];
        } else {
            sum += scan_lines(base, n, c->line);
        }
    }
    return sum;
}

static uint64_t expected_checksum(const Buffers *b, const Config *c,
                                  const Request *req)
{
    if (c->offset == 0 && c->segment % c->line == 0)
        return b->prefix[(c->bytes + c->line - 1) / c->line] * c->reuse;

    uint64_t sum = 0;
    for (size_t id = 0; id < req->count; ++id)
        sum += scan_lines(req->src + id * c->segment, segment_bytes(req, id), c->line);
    return sum * c->reuse;
}

static bool run_sample(Buffers *buffers, Worker *worker, const Config *c,
                       bool verify, Metrics *m)
{
    bool asynchronous = choose_async(c);
    bool adaptive_window = c->window == -1;
    unsigned initial_window = adaptive_window ? 8u : (unsigned)c->window;
    WindowPolicy policy = {.cap = initial_window};
    Request req = {
        .src = buffers->source + PAD + c->offset,
        .dst = buffers->destination + PAD + c->offset,
        .bytes = c->bytes, .segment = c->segment,
        .count = (c->bytes + c->segment - 1) / c->segment,
        .order = buffers->order, .copy = copy_function(c->kernel),
        .bounded = asynchronous && c->window != 0,
    };
    atomic_init(&req.window, initial_window);

    prepare(buffers, c, req.count);
    uint64_t expected = expected_checksum(buffers, c, &req);
    if (verify) {
        memset(req.dst, 0x5a, c->bytes);
        req.dst[-1] = req.dst[c->bytes] = 0xa5;
    }
    uint64_t hot_before = scan_lines(buffers->hot, c->hot, c->line);
    uint64_t app_start = thread_ns();
    uint64_t start = now_ns();
    if (asynchronous) {
        worker_submit(worker, &req);
    } else {
        req.copy(req.dst, req.src, req.bytes);
        req.copy_end = now_ns();
    }

    uint64_t independent = independent_work(UINT64_C(0x3aa7da27), c->gap);
    uint64_t consume_start = now_ns();
    for (size_t i = 0; i < req.count; ++i) {
        size_t id = req.order[i];
        size_t n = segment_bytes(&req, id);
        bool starved = false;
        if (asynchronous)
            m->stall += wait_segment(worker, &req, i, &starved);
        m->misses += starved;

        if (c->prefetch && asynchronous && i + (size_t)c->prefetch < req.count) {
            size_t next_id = req.order[i + (size_t)c->prefetch];
            const uint16_t *lines = segment_bytes(&req, next_id) < c->segment
                                  ? buffers->tail_lines : buffers->full_lines;
            m->hints += prefetch_segment(c, &req, i, lines);
        }

        const uint16_t *lines = n < c->segment ? buffers->tail_lines : buffers->full_lines;
        m->checksum += consume(req.dst + id * c->segment, n, c, lines);
        if (c->bursty && (i & 127) >= 64)
            independent = independent_work(independent, 512);

        if (req.bounded) {
            size_t ahead = atomic_load_explicit(&req.ready, memory_order_acquire) - i;
            if (ahead > m->max_ahead)
                m->max_ahead = ahead;
            if (adaptive_window) {
                unsigned cap = window_update(&policy, ahead, starved);
                atomic_store_explicit(&req.window, cap, memory_order_relaxed);
            }
            release_credit(worker, &req, i + 1);
        }
    }

    // Make the dependent ALU result observable before stopping the primary clock.
    result_sink = independent ^ m->checksum;
    uint64_t end = now_ns();
    m->app_cpu = thread_ns() - app_start;
    m->end_to_end = end - start;
    m->consume = end - consume_start - m->stall;
    m->window_final = policy.cap;
    if (asynchronous) {
        worker_join_request(worker);
        m->copy_dispatch = req.worker_start - start;
        m->worker_span = req.copy_end - req.worker_start;
        m->worker_cpu = req.worker_cpu;
        m->worker_credit = req.credit_ns;
        m->credit_waits = req.credit_waits;
    }
    m->copy = req.copy_end - start;

    uint64_t probe_start = now_ns();
    uint64_t hot_after = scan_lines(buffers->hot, c->hot, c->line);
    m->hot_probe = now_ns() - probe_start;
    result_sink = hot_after ^ m->checksum;
    return m->checksum == expected && hot_before == hot_after &&
           (!verify || (memcmp(req.src, req.dst, req.bytes) == 0 &&
                       req.dst[-1] == 0xa5 && req.dst[c->bytes] == 0xa5));
}

static bool valid(const Config *c)
{
    return c->bytes > 0 && c->bytes <= MAX_BYTES &&
           c->segment >= 64 && c->segment <= 16384 && c->hot <= MAX_HOT &&
           c->reuse >= 1 && c->reuse <= 100 && c->gap <= 10000000 &&
           c->pattern <= RANDOM_SEGMENTS && c->bursty <= 1 &&
           (c->line == 64 || c->line == 128) && c->offset < PAD &&
           c->mode >= SYNC && c->mode <= ADAPTIVE && copy_function(c->kernel) &&
           c->prefetch >= 0 && c->prefetch <= 8 && c->window >= -1 && c->window <= 64 &&
           c->app_cpu >= -1 && c->worker_cpu >= -1;
}

static void emit(const Metrics *m, const Config *c)
{
    char throughput[40] = "N/A";
    if (m->copy)
        snprintf(throughput, sizeof(throughput), "%.9f", (double)c->bytes / (double)m->copy);
    printf("%llu,%llu,%llu,%llu,%s,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,"
           "%zu,%zu,%zu,%zu,%zu,%s\n",
           (unsigned long long)m->end_to_end, (unsigned long long)m->copy,
           (unsigned long long)m->consume, (unsigned long long)m->stall,
           throughput,
           (unsigned long long)m->app_cpu, (unsigned long long)m->worker_cpu,
           (unsigned long long)(m->app_cpu + m->worker_cpu),
           (unsigned long long)m->hot_probe, (unsigned long long)m->copy_dispatch,
           (unsigned long long)m->worker_span, (unsigned long long)m->worker_credit,
           (unsigned long long)m->checksum, m->misses, m->hints, m->max_ahead,
           m->window_final, m->credit_waits, choose_async(c) ? "async" : "sync");
    fflush(stdout);
}

int main(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "--capabilities") == 0) {
        puts(nt_backend());
        return EXIT_SUCCESS;
    }
    if (argc != 2 || strcmp(argv[1], "--stream") != 0) {
        fputs("usage: copier_bench --stream | --capabilities\n", stderr);
        return EXIT_FAILURE;
    }

    Buffers buffers = {0};
    Worker worker = {0};
    buffers_init(&buffers);
    worker_init(&worker);
    int app_cpu = -1;
    unsigned long line = 0;
    char input[512];
    int status = EXIT_SUCCESS;
    while (fgets(input, sizeof(input), stdin)) {
        ++line;
        Config c = {0};
        unsigned verify;
        char trailing;
        int fields = sscanf(input, "%zu %zu %zu %u %u %u %u %u %u %u %d %d %d %d %d %d "
                            "%u %u %u %u %c", &c.bytes, &c.segment, &c.hot, &c.reuse,
                            &c.gap, &c.pattern, &c.bursty, &c.line, &c.offset, &c.seed,
                            &c.mode, &c.kernel, &c.prefetch, &c.window, &c.app_cpu,
                            &c.worker_cpu, &c.threshold, &c.gap_bonus, &c.reuse_penalty,
                            &verify, &trailing);
        if (fields != 20 || verify > 1 || !valid(&c)) {
            fprintf(stderr, "invalid configuration on input line %lu\n", line);
            status = EXIT_FAILURE;
            break;
        }
        if ((app_cpu != c.app_cpu && bind_cpu(c.app_cpu)) ||
            worker_set_cpu(&worker, c.worker_cpu)) {
            fprintf(stderr, "failed to apply requested affinity on input line %lu\n", line);
            status = EXIT_FAILURE;
            break;
        }
        app_cpu = c.app_cpu;

        Metrics metrics = {0};
        if (!run_sample(&buffers, &worker, &c, verify != 0, &metrics)) {
            fprintf(stderr, "checksum, data, or guard verification failed on input line %lu\n", line);
            status = EXIT_FAILURE;
            break;
        }
        emit(&metrics, &c);
    }
    worker_destroy(&worker);
    free(buffers.prefix);
    free(buffers.order);
    free(buffers.hot);
    free(buffers.destination);
    free(buffers.source);
    return status;
}
