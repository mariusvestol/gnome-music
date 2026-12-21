// SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
// Numeric kernels only. The caller owns every buffer. No GTK, Python or global state.
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

static double decay(double now, double stamp, double half_life)
{
    if (stamp <= 0.0)
        return 0.0;
    if (stamp >= now)
        return 1.0;
    return exp2((stamp - now) / half_life);
}

// Transform the played timestamps in place. Both arrays have n entries.
void music_recency(size_t n, double *played, const double *started,
                   double now, double listen_half_life, double start_half_life,
                   double start_weight)
{
    for (size_t i = 0; i < n; i++) {
        double listen = decay(now, played[i], listen_half_life);
        double start = start_weight * decay(now, started[i], start_half_life);
        played[i] = listen > start ? listen : start;
    }
}

// SplitMix64, seeded independently for each shuffle. Take the upper 32 bits.
static uint32_t next_random(uint64_t *state)
{
    uint64_t x = (*state += UINT64_C(0x9e3779b97f4a7c15));
    x = (x ^ (x >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
    x = (x ^ (x >> 27)) * UINT64_C(0x94d049bb133111eb);
    return (uint32_t)((x ^ (x >> 31)) >> 32);
}

// Unbiased index in [0, bound). Reject the short interval before taking
// the high half of the product. Fisher-Yates only calls this with bound >= 2.
static uint32_t below(uint64_t *state, uint32_t bound)
{
    uint64_t product = (uint64_t)next_random(state) * bound;
    if ((uint32_t)product < bound) {
        uint32_t threshold = (uint32_t)(-bound) % bound;
        while ((uint32_t)product < threshold)
            product = (uint64_t)next_random(state) * bound;
    }
    return (uint32_t)(product >> 32);
}

// scores, candidate and best each have n elements. Shuffle occurrences, so
// even identical tracks keep their individual positions in the permutation.
void music_shuffle(uint32_t n, const double *scores, uint64_t seed,
                   unsigned attempts, const double *weights, size_t window,
                   uint32_t *candidate, uint32_t *best)
{
    if (window > n)
        window = n;
    for (uint32_t i = 0; i < n; i++)
        candidate[i] = i;

    double lowest = INFINITY;
    for (unsigned pass = 0; pass < attempts; pass++) {
        for (uint32_t i = n; i > 1; i--) {
            uint32_t j = below(&seed, i);
            uint32_t tmp = candidate[i - 1];
            candidate[i - 1] = candidate[j];
            candidate[j] = tmp;
        }
        double score = 0.0;
        for (size_t i = 0; i < window; i++)
            score += weights[i] * scores[candidate[i]];
        if (pass == 0 || score < lowest) {
            lowest = score;
            memcpy(best, candidate, n * sizeof(*best));
        }
    }
}
