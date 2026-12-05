#include "bench.h"

unsigned window_update(WindowPolicy *policy, size_t ahead, bool starved)
{
    policy->starved += starved;
    policy->crowded += ahead * 8 >= policy->cap * 7;
    if (++policy->seen < 16)
        return policy->cap;

    // Multiple starvation samples favor more lookahead. Sustained saturation
    // without starvation favors retaining fewer copied, unconsumed segments.
    if (policy->starved >= 2 && policy->cap < 64)
        policy->cap *= 2;
    else if (policy->starved == 0 && policy->crowded >= 12 && policy->cap > 2)
        policy->cap /= 2;
    policy->seen = policy->starved = policy->crowded = 0;
    return policy->cap;
}
