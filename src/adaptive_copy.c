#include "bench.h"

bool choose_async(const Config *config)
{
    if (config->mode != ADAPTIVE)
        return config->mode == ASYNC;

    // The gap is declared independent-work iterations, a timing hint available at submission.
    int64_t score = (int64_t)config->bytes
                  + (int64_t)config->gap_bonus * config->gap
                  - (int64_t)config->reuse_penalty * (config->reuse - 1);
    return score >= config->threshold;
}
