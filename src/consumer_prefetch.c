#include "bench.h"

size_t prefetch_segment(const Config *config, const Request *req, size_t position,
                        const uint16_t *line_order)
{
    size_t next = position + (size_t)config->prefetch;
    if (next >= atomic_load_explicit(&req->ready, memory_order_acquire))
        return 0;

    size_t id = req->order[next];
    size_t n = segment_bytes(req, id);
    const unsigned char *base = req->dst + id * req->segment;
    if (config->pattern == RANDOM_LINES) {
        for (size_t i = 0; i < (n + config->line - 1) / config->line; ++i)
            __builtin_prefetch(base + (size_t)line_order[i] * config->line, 0, 3);
    } else {
        for (size_t offset = 0; offset < n; offset += config->line)
            __builtin_prefetch(base + offset, 0, 3);
    }
    return 1;
}
