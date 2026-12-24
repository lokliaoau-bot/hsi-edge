// Synthetic check of the control group registered for S01-v1 (H01). No market data.
//
// Prices follow a fair random walk without costs, so no entry has an edge and every group must average 0 R.
// S01-v1 compares each trade with random days out of b+1..b+15. The trigger day c lies inside that window: the
// days before c are chosen knowing that the price came back to the anchor afterwards, so they lose by construction.
//
// Rules: research/PREREGISTRATION.md, S01-v1 sections 2-6, without the volume conditions (volume does not move these
// prices). All 15 days are used instead of 5 drawn ones: same average, less noise. A position ends at the first
// simulated price beyond its stop or its target, so that a fair game really averages 0.
//
//   gcc -O3 -march=native -DSD=.02 -o bias s01_control_bias.c -lm && ./bias      (SD = daily volatility)
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#ifndef SD
#define SD .02
#endif
#define DAYS 400
#define STEPS 16          // prices within a session; the overnight move counts as 4 more
#define TRADES 150000

static uint64_t S[4] = {1234567, 89101112, 1314151617, 18192021};   // xoshiro256**
static uint64_t rotl(uint64_t x, int k) { return (x << k) | (x >> (64 - k)); }
static double uniform(void) {
    uint64_t r = rotl(S[1] * 5, 7) * 9, t = S[1] << 17;
    S[2] ^= S[0]; S[3] ^= S[1]; S[1] ^= S[2]; S[0] ^= S[3]; S[2] ^= t; S[3] = rotl(S[3], 45);
    return ((r >> 11) + .5) / 9007199254740992.0;
}
static double normal(void) { return sqrt(-2 * log(uniform())) * cos(6.283185307179586 * uniform()); }

static double O[DAYS], H[DAYS], L[DAYS], C[DAYS], P[DAYS][STEPS], ATR[DAYS];
static int held;          // sessions of the last position

static void prices(void) {
    double x = 0, sd = SD / sqrt(STEPS + 4.0);
    for (int t = 0; t < DAYS; t++) {
        x += 2 * sd * normal() - 2 * sd * sd;                       // exp(x) has no drift
        O[t] = H[t] = L[t] = exp(x);
        for (int k = 0; k < STEPS; k++) {
            x += sd * normal() - .5 * sd * sd;
            P[t][k] = exp(x);
            H[t] = fmax(H[t], P[t][k]);
            L[t] = fmin(L[t], P[t][k]);
        }
        C[t] = exp(x);
    }
    for (int t = 14; t < DAYS; t++) {
        ATR[t] = 0;
        for (int k = t - 13; k <= t; k++) ATR[t] += (fmax(H[k], C[k - 1]) - fmin(L[k], C[k - 1])) / 14;
    }
}

// Buy at the open of day e with the stop a share `risk` below; target 3 R, at most 20 sessions. Result in R.
static double buy(int e, double risk) {
    double p = O[e], stop = p * (1 - risk), target = p * (1 + 3 * risk);
    for (int d = e; d < e + 20; d++) {
        held = d - e + 1;
        if (d > e && (O[d] <= stop || O[d] >= target)) return (O[d] - p) / (p * risk);
        for (int k = 0; k < STEPS; k++)
            if (P[d][k] <= stop || P[d][k] >= target) return (P[d][k] - p) / (p * risk);
    }
    return (C[e + 19] - p) / (p * risk);
}

static double close_location(int t) { return (C[t] - L[t]) / (H[t] - L[t]); }

// Highest swing high of the last 60 sessions that no close has passed yet; 0 when there is none.
static double anchor(int b) {
    double best = 0;
    for (int p = b - 60; p + 3 <= b - 1; p++) {
        int ok = 1;
        for (int k = p - 3; k <= p + 3; k++) if (k != p && H[k] >= H[p]) ok = 0;
        for (int k = p + 1; ok && k <= b - 1; k++) if (C[k] > H[p]) ok = 0;
        if (ok && H[p] > best) best = H[p];
    }
    return best;
}

// The state machine of section 4. Returns the trigger day or -1; *last is the day on which the pattern ended.
static int trigger(int b, double A, double Z, double *low, int *last) {
    int pushed = H[b] >= A + 2 * Z, touched = -1;
    *low = 1e9;
    for (int i = b + 1; ; i++) {
        *last = i;
        if (C[i] < A - Z) return -1;
        if (touched < 0) {
            int touch = pushed && L[i] <= A + Z;
            if (!pushed) pushed = H[i] >= A + 2 * Z;                // never push and touch on the same day
            if (!touch) { if (i == b + 14) return -1; continue; }
            touched = i;
        }
        *low = fmin(*low, L[i]);
        if (C[i] > O[i] && C[i] > C[i - 1] && close_location(i) >= .5) return i;
        if (i == touched + 4) return -1;
    }
}

typedef struct { double sum, squares; long n; } Mean;
static void add(Mean *m, double x) { m->sum += x; m->squares += x * x; m->n++; }
static void print(const char *name, Mean m) {
    double mean = m.sum / m.n;
    printf("%-34s n %8ld  mean %+.4f R  (se %.4f)\n", name, m.n, mean, sqrt((m.squares / m.n - mean * mean) / m.n));
}

int main(void) {
    Mean s01 = {0}, before = {0}, on = {0}, after = {0}, gap = {0};
    while (s01.n < TRADES) {
        prices();
        for (int b = 70; b < DAYS - 60; b++) {
            double A = anchor(b), low;
            if (A == 0 || C[b] <= A || close_location(b) < .5 || (C[b] - C[b - 5]) / ATR[b - 5] < 2) continue;
            int last, c = trigger(b, A, .75 * ATR[b], &low, &last);
            if (c < 0) { b = last; continue; }                      // the stock is free again from the next day
            double fill = O[c + 1], stop = fmin(low, A - .75 * ATR[b]) - .25 * ATR[c], risk = (fill - stop) / fill;
            if (risk < .015 || risk > .06 || fabs(fill / C[c] - 1) > .03) { b = c + 1; continue; }
            double r = buy(c + 1, risk), controls = 0;
            int busy = held, n = 0;
            for (int d = b + 1; d <= b + 15; d++) {
                if (fabs(O[d + 1] / C[d] - 1) > .03) continue;
                double x = buy(d + 1, risk);
                add(d < c ? &before : d == c ? &on : &after, x);
                controls += x; n++;
            }
            add(&s01, r);
            add(&gap, r - controls / n);
            b = c + busy;
        }
    }
    printf("daily volatility %.3f; every line should be 0 without an edge\n", SD);
    print("S01 trades", s01);
    print("controls before the trigger", before);
    print("controls on the trigger day", on);
    print("controls after the trigger", after);
    print("S01 minus its controls (H01)", gap);
    return 0;
}
