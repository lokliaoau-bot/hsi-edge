// SYNTHETIC-DATA research prototype. Not for the repo. No real prices anywhere.
// Panel generator + ports of B3 (edge/strategy.py, edge/backtest.py) and S01-v1 (PREREGISTRATION.md s.0-6, 8 H01).
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t s[4]; double spare; int has; } Rng;
static inline uint64_t rotl(uint64_t x, int k) { return (x << k) | (x >> (64 - k)); }
static uint64_t nxt(Rng *r) {
    uint64_t *s = r->s, res = s[0] + s[3], t = s[1] << 17;
    s[2] ^= s[0]; s[3] ^= s[1]; s[1] ^= s[2]; s[0] ^= s[3]; s[2] ^= t; s[3] = rotl(s[3], 45);
    return res;
}
static inline double U(Rng *r) { return ((nxt(r) >> 11) + 0.5) * 0x1.0p-53; }
static double N(Rng *r) {
    if (r->has) { r->has = 0; return r->spare; }
    double u, v, q;
    do { u = 2 * U(r) - 1; v = 2 * U(r) - 1; q = u * u + v * v; } while (q >= 1 || q == 0);
    double m = sqrt(-2 * log(q) / q);
    r->spare = v * m; r->has = 1;
    return u * m;
}
static void seed_rng(Rng *r, uint64_t s) {
    for (int i = 0; i < 4; i++) {
        s += 0x9e3779b97f4a7c15ULL; uint64_t z = s;
        z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL; z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
        r->s[i] = z ^ (z >> 31);
    }
    r->has = 0;
}
// Fast normal for the intraday path: sum is what matters, 12-step paths of Box-Muller are fine.
static double chi2(Rng *r, int k) { double s = 0; for (int i = 0; i < k; i++) { double z = N(r); s += z * z; } return s; }
static double tscale(Rng *r, int nu) { if (nu <= 0) return 1.0; return sqrt((nu - 2) / chi2(r, nu)); }  // unit-variance scale mixture

enum { P_MKT, P_SEC, P_IDIO, P_IDSPR, P_SVSD, P_SVPH, P_NU, P_ON, P_VAC, P_VNOISE, P_VASYM, P_VSLOW, P_BETASD, P_DRIFT, P_ALPHA, P_STYLE, P_SCORE, P_GAPK, P_SPIKE, P_VPH, P_NPAR };
// P_SCORE: 0 none, 1 = 120-day return skipping last 5, 2 = nearness to 240-day high, 3 = persistent exogenous score
static int cmpd(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return (x > y) - (x < y); }
typedef struct { double v; int i; } VI;
static int cmpvi(const void *a, const void *b) { return cmpd(&((const VI *)a)->v, &((const VI *)b)->v); }

// Arrays are [stock*T + day]. half[t]=1: half-day placeholder bar (O=H=L=C, V=0) as Yahoo gives; repaired below like the repo.
void gen_panel(const double *p, uint64_t seed, int Ns, int T, int nsec, const uint8_t *half,
               double *O, double *H, double *L, double *C, double *V, double *B, uint8_t *est, double *score, double *beta_out) {
    enum { K = 24 };
    Rng r; seed_rng(&r, seed);
    double *lp = malloc(Ns * sizeof(double)), *beta = malloc(Ns * sizeof(double)), *sig = malloc(Ns * sizeof(double));
    double *h = calloc(Ns, sizeof(double)), *va = calloc(Ns, sizeof(double)), *vb = calloc(Ns, sizeof(double)), *vmu = malloc(Ns * sizeof(double));
    double *ex = malloc(Ns * sizeof(double)), *z = calloc(Ns, sizeof(double)); VI *vi = malloc(Ns * sizeof(VI));
    double *sp = malloc(nsec * (K + 1) * sizeof(double)), hm = 0, vm = 0, lb = log(20000.);
    double mpth[K + 1]; double ph = p[P_SVPH], svsd = p[P_SVSD], inn = sqrt(1 - ph * ph) * svsd;
    double on = sqrt(p[P_ON]), id = sqrt((1 - p[P_ON]) / K);
    for (int i = 0; i < Ns; i++) {
        lp[i] = log(20 + 80 * U(&r)); beta[i] = 1 + p[P_BETASD] * N(&r);
        if (beta[i] < .3) beta[i] = .3; if (beta[i] > 1.9) beta[i] = 1.9;
        beta_out[i] = beta[i];
        sig[i] = p[P_IDIO] * exp(p[P_IDSPR] * N(&r) - .5 * p[P_IDSPR] * p[P_IDSPR]);
        h[i] = svsd * N(&r); vmu[i] = log(1e7) + N(&r); ex[i] = N(&r);
    }
    hm = svsd * N(&r);
    int nu = (int)p[P_NU];
    for (int t = 0; t < T; t++) {
        hm = ph * hm + inn * N(&r); vm = .9 * vm + sqrt(1 - .81) * .12 * N(&r);
        double sm = p[P_MKT] * exp(hm - svsd * svsd) , tm = sm * tscale(&r, nu + 1);
        mpth[0] = tm * on * N(&r); for (int k = 1; k <= K; k++) mpth[k] = mpth[k - 1] + tm * id * N(&r);
        for (int s = 0; s < nsec; s++) {
            double ts = p[P_SEC] * exp(hm * .5 - svsd * svsd * .25) * tscale(&r, nu + 1), *q = sp + s * (K + 1);
            q[0] = ts * on * N(&r); for (int k = 1; k <= K; k++) q[k] = q[k - 1] + ts * id * N(&r);
        }
        lb += mpth[K] - .5 * p[P_MKT] * p[P_MKT] + p[P_DRIFT]; B[t] = exp(lb);
        double fs = p[P_ALPHA] + p[P_STYLE] * N(&r);
        int sc = (int)p[P_SCORE];
        if (sc) {   // cross-sectional score known at close t-1 -> z in [-1,1] by rank
            int m = 0;
            for (int i = 0; i < Ns; i++) {
                double x = NAN; const double *c = C + (size_t)i * T;
                if (sc == 1 && t >= 126) x = log(c[t - 6] / c[t - 126]);
                if (sc == 2 && t >= 241) { double mx = 0; for (int k = t - 240; k < t; k++) if (c[k] > mx) mx = c[k]; x = c[t - 1] / mx; }
                if (sc == 3) { ex[i] = .985 * ex[i] + sqrt(1 - .985 * .985) * N(&r); x = ex[i]; }
                score[(size_t)i * T + t] = x;
                if (x == x) { vi[m].v = x; vi[m++].i = i; }
            }
            for (int i = 0; i < Ns; i++) z[i] = 0;
            if (m > 1) { qsort(vi, m, sizeof(VI), cmpvi); for (int k = 0; k < m; k++) z[vi[k].i] = 2. * k / (m - 1) - 1; }
        }
        for (int i = 0; i < Ns; i++) {
            size_t a = (size_t)i * T + t; const double *q = sp + (i % nsec) * (K + 1);
            h[i] = ph * h[i] + inn * N(&r);
            double tot = sig[i] * exp(h[i] - svsd * svsd), ti = tot * tscale(&r, nu);
            double e = ti * on * N(&r) * p[P_GAPK], x0 = lp[i], x = x0 + beta[i] * mpth[0] + q[0] + e;
            double uv = p[P_MKT] * p[P_MKT] * beta[i] * beta[i] + p[P_SEC] * p[P_SEC] + sig[i] * sig[i];
            double dr = p[P_DRIFT] - .5 * uv + fs * z[i], o, hi, lo;
            x += dr * p[P_ON]; o = hi = lo = x;
            double cum = 0;
            for (int k = 1; k <= K; k++) {
                cum += ti * id * N(&r);
                double y = x0 + beta[i] * mpth[k] + q[k] + e + cum + dr * (p[P_ON] + (1 - p[P_ON]) * k / K);
                if (y > hi) hi = y; if (y < lo) lo = y; x = y;
            }
            lp[i] = x;
            O[a] = exp(o); H[a] = exp(hi); L[a] = exp(lo); C[a] = exp(x);
            double u = (x - x0) / sqrt(uv);
            va[i] = .95 * va[i] + sqrt(1 - .95 * .95) * p[P_VSLOW] * N(&r);
            vb[i] = p[P_VPH] * vb[i] + sqrt(1 - p[P_VPH] * p[P_VPH]) * p[P_VNOISE] * N(&r);
            // volume: slow AR + short AR/noise + rises with |r| (concave) + extra on up days + tracks volatility state
            double uu = fabs(u); if (uu > 6) uu = 6;
            V[a] = exp(vmu[i] + va[i] + vb[i] + vm + p[P_VAC] * uu + p[P_VASYM] * (u > 6 ? 6 : u < -6 ? -6 : u) + .25 * h[i] + (U(&r) < p[P_SPIKE] ? .8 : 0));
            est[a] = 0;
            if (half[t]) { O[a] = H[a] = L[a] = C[a]; V[a] = 0; }
        }
    }
    // repo's repair_volume_defects for half-day placeholders: V = .5*median(last 20 real), range = .5*median
    double bv[20], br[20];
    for (int i = 0; i < Ns; i++) for (int t = 0; t < T; t++) if (half[t]) {
        size_t a = (size_t)i * T; int m = 0;
        for (int k = t - 1; k >= 0 && m < 20; k--) if (!half[k]) { bv[m] = V[a + k]; br[m++] = H[a + k] - L[a + k]; }
        if (m < 5) continue;
        qsort(bv, m, 8, cmpd); qsort(br, m, 8, cmpd);
        double mv = m & 1 ? bv[m / 2] : .5 * (bv[m / 2 - 1] + bv[m / 2]), mr = m & 1 ? br[m / 2] : .5 * (br[m / 2 - 1] + br[m / 2]);
        V[a + t] = .5 * mv; H[a + t] = C[a + t] + .25 * mr; L[a + t] = C[a + t] - .25 * mr; est[a + t] = 1;
    }
    free(lp); free(beta); free(sig); free(h); free(va); free(vb); free(vmu); free(ex); free(z); free(vi); free(sp);
}

typedef struct { double fee, slip, carry; } Cost;
typedef struct { int status; int entry, exit, reason; double r, entry_px, stoppct; } Trade;  // status 1 closed, 0 skipped, -1 unresolved
enum { R_STOP, R_GAP, R_TARGET, R_TIME, S_GAP, S_STOPD, S_EST, S_END };

// backtest.simulate(), fixed exit rule, one signal on day d. dayno = calendar day number for the carry.
static Trade sim1(const double *O, const double *H, const double *L, const double *C, const uint8_t *est, const int *dayno,
                  int T, int d, int side, double stop, double reward, int hor, Cost c) {
    Trade t = {0, -1, -1, S_END, 0, 0, 0}; int j = d + 1;
    if (j >= T) return t;
    t.entry = j;
    if (est[j]) { t.reason = S_EST; return t; }
    double raw = O[j];
    if (fabs(raw / C[d] - 1) > .03 + 1e-15) { t.reason = S_GAP; return t; }
    double e = raw * (1 + side * c.slip), risk = side * (e - stop), sp = risk / e;
    if (!(sp >= .015 - 2e-15 && sp <= .06 + 2e-15) || stop <= 0) { t.reason = S_STOPD; return t; }
    double tg = e + side * reward * risk, x = NAN; int k, ex = j + hor - 1, why = S_END;
    for (k = j; k < T; k++) {
        double o = O[k], h = H[k], l = L[k], cl = C[k];
        if (est[k]) o = h = l = cl;
        if (side * (o - stop) <= 0) { x = o; why = R_GAP; break; }
        if (side * (o - tg) >= 0) { x = tg; why = R_TARGET; break; }
        if (side == 1 ? l <= stop : h >= stop) { x = stop; why = R_STOP; break; }
        if (side == 1 ? h >= tg : l <= tg) { x = tg; why = R_TARGET; break; }
        if (k == ex) { x = cl; why = R_TIME; break; }
    }
    t.entry_px = e; t.stoppct = sp; t.reason = why;
    if (x != x) { t.status = -1; return t; }
    double xp = x * (1 - side * c.slip), days = dayno[k] - dayno[j] + 1;
    t.r = (side * (xp - e) - (e + xp) * c.fee - e * c.carry * days / 365.) / risk;
    t.status = 1; t.exit = k; return t;
}

static double med(const double *x, int n) { double b[64]; memcpy(b, x, n * 8); qsort(b, n, 8, cmpd); return n & 1 ? b[n / 2] : .5 * (b[n / 2 - 1] + b[n / 2]); }

// B3: rows out = [stock, side, sigday, entry, exit, reason, R, stoppct, status]; counts[8]
int b3(const double *Oa, const double *Ha, const double *La, const double *Ca, const double *Va, const double *B, const uint8_t *esta,
       const int *dayno, const int *week, int Ns, int T, double reward, int hor, const double *cst, double *out, int maxout, long *cnt) {
    Cost cost = {cst[0], cst[1], cst[2]}; int n = 0;
    double *m10 = malloc(T * 8), *m20 = malloc(T * 8), *m50 = malloc(T * 8), *em = malloc(T * 8), *atr = malloc(T * 8), *rv = malloc(T * 8), *ph = malloc(T * 8), *pl = malloc(T * 8), *v3 = malloc(T * 8);
    double *tr = malloc(T * 8), *wma = malloc(T * 8), *wsl = malloc(T * 8), *wcl = malloc(T * 8);
    int nw = week[T - 1] + 2; double *wc = malloc(nw * 8);
    for (int s = 0; s < Ns; s++) {
        const double *O = Oa + (size_t)s * T, *H = Ha + (size_t)s * T, *L = La + (size_t)s * T, *C = Ca + (size_t)s * T, *V = Va + (size_t)s * T; const uint8_t *est = esta + (size_t)s * T;
        double s10 = 0, s20 = 0, s50 = 0, sv = 0, st = 0, e = 0, en = 0, sv3 = 0;
        for (int w = 0; w < nw; w++) wc[w] = NAN;
        for (int t = 0; t < T; t++) wc[week[t]] = C[t];
        double a = 2. / 21;
        for (int t = 0; t < T; t++) {
            s10 += C[t] - (t >= 10 ? C[t - 10] : 0); s20 += C[t] - (t >= 20 ? C[t - 20] : 0); s50 += C[t] - (t >= 50 ? C[t - 50] : 0);
            m10[t] = t >= 9 ? s10 / 10 : NAN; m20[t] = t >= 19 ? s20 / 20 : NAN; m50[t] = t >= 49 ? s50 / 50 : NAN;
            e = t ? (1 - a) * e + a * C[t] : C[t]; em[t] = t >= 19 ? e : NAN; (void)en;
            tr[t] = H[t] - L[t]; if (t) { double q = fabs(H[t] - C[t - 1]); if (q > tr[t]) tr[t] = q; q = fabs(L[t] - C[t - 1]); if (q > tr[t]) tr[t] = q; }
            st += tr[t] - (t >= 14 ? tr[t - 14] : 0); atr[t] = t >= 13 ? st / 14 : NAN;
            rv[t] = t >= 20 ? V[t] / (sv / 20) : NAN;              // mean of the previous 20 days
            sv += V[t] - (t >= 20 ? V[t - 20] : 0);
            sv3 += V[t] - (t >= 3 ? V[t - 3] : 0); v3[t] = t >= 2 ? sv3 / 3 : NAN;
            ph[t] = pl[t] = NAN;
            if (t >= 20) { double x = -INFINITY, y = INFINITY; for (int k = t - 20; k < t; k++) { if (H[k] > x) x = H[k]; if (L[k] < y) y = L[k]; } ph[t] = x; pl[t] = y; }
            int w = week[t] - 1; wma[t] = wsl[t] = wcl[t] = NAN;
            if (w >= 9) { double q = 0; for (int k = w - 9; k <= w; k++) q += wc[k]; wma[t] = q / 10; wcl[t] = wc[w]; if (w >= 10) wsl[t] = (wc[w] - wc[w - 10]) / 10; }
        }
        typedef struct { int d; double stop; } Sg; static Sg sg[2][4096]; int ns[2] = {0, 0};
        for (int si = 0; si < 2; si++) {
            int side = si ? -1 : 1, last = -1, ok = 1; double anc = 0, ext = 0, pb = 0, brv = 0;
            for (int i = 0; i < T; i++) {
                int brk = side == 1 ? (C[i] > ph[i] && rv[i] >= 1.5 && C[i] > O[i]) : (C[i] < pl[i] && rv[i] >= 1.5 && C[i] < O[i]);
                if (brk) { last = i; anc = side == 1 ? ph[i] : pl[i]; ext = side == 1 ? H[i] : L[i]; pb = side * INFINITY; ok = 1; brv = V[i]; if (si == 0) cnt[6]++; }
                if (last < 0) continue;
                int age = i - last; if (age > 15) { last = -1; continue; }
                if (age) {
                    double dist = side * (C[i] - anc);
                    if (dist < -.75 * atr[i]) { last = -1; continue; }
                    if (side == 1) { if (H[i] > ext) ext = H[i]; if (L[i] < pb) pb = L[i]; } else { if (L[i] < ext) ext = L[i]; if (H[i] > pb) pb = H[i]; }
                }
                if (i < 60 || age < 3) continue;
                if (!(m50[i] == m50[i] && wsl[i] == wsl[i] && atr[i] > 0)) continue;
                double z = .75 * atr[i], c = C[i];
                int retr = side * (ext - c) >= .5 * atr[i], quiet = brv > 0 && v3[i] <= .7 * brv;
                int man = fabs(c - m20[i]) <= z || fabs(c - em[i]) <= z || fabs(c - m10[i]) <= z, an = fabs(c - anc) <= z;
                double sl20 = m20[i] / m20[i - 5] - 1, sl50 = i >= 54 ? m50[i] / m50[i - 5] - 1 : NAN; if (sl50 != sl50) continue;
                int trend = side * sl20 > 0 && side * (m20[i] - m50[i]) > 0;
                double rs20 = C[i] / C[i - 20] - B[i] / B[i - 20];
                int trig = side * (c - O[i]) > 0 && side * (c - C[i - 1]) > 0;
                double stp = side == 1 ? fmin(fmin(pb, anc), fmin(m20[i], em[i])) : fmax(fmax(pb, anc), fmax(m20[i], em[i]));
                stp -= side * .25 * atr[i]; double sp = side * (c - stp) / c;
                if (retr && quiet && man && an && ok && trend && side * rs20 > 0 && trig && sp >= .015 && sp <= .06 && stp > 0) { sg[si][ns[si]].d = i; sg[si][ns[si]++].stop = stp; cnt[0]++; }
            }
        }
        int a0 = 0, a1 = 0, freeat = -1, blocked = 0;
        while (a0 < ns[0] || a1 < ns[1]) {
            int si = a0 < ns[0] && (a1 >= ns[1] || sg[0][a0].d <= sg[1][a1].d) ? 0 : 1;
            Sg g = si ? sg[1][a1++] : sg[0][a0++];
            if (blocked) continue;
            if (g.d + 1 <= freeat) { cnt[1]++; continue; }
            Trade t = sim1(O, H, L, C, est, dayno, T, g.d, si ? -1 : 1, g.stop, reward, hor, cost);
            if (t.status == 0) { if (t.reason == S_GAP) cnt[2]++; else if (t.reason == S_STOPD) cnt[3]++; else if (t.reason == S_EST) cnt[4]++; continue; }
            if (t.status < 0) { blocked = 1; cnt[5]++; continue; }
            freeat = t.exit;
            if (n < maxout) { double *q = out + 9 * n; q[0] = s; q[1] = si ? -1 : 1; q[2] = g.d; q[3] = t.entry; q[4] = t.exit; q[5] = t.reason; q[6] = t.r; q[7] = t.stoppct; q[8] = 1; }
            n++;
        }
    }
    free(m10); free(m20); free(m50); free(em); free(atr); free(rv); free(ph); free(pl); free(v3); free(tr); free(wma); free(wsl); free(wcl); free(wc);
    return n;
}

static int n_bad(const uint8_t *est, int a, int b) { int m = 0; for (int k = a; k <= b; k++) m += est[k]; return m; }
static double atr_s01(const double *H, const double *L, const double *C, const uint8_t *est, int t) {
    if (t < 13 || est[t]) return NAN;
    if (n_bad(est, t - 13, t) > 1) return NAN;
    double s = 0; int m = 0;
    for (int k = t - 13; k <= t; k++) if (!est[k]) {
        double q = H[k] - L[k];
        if (k && !est[k - 1]) { q = fmax(q, fabs(H[k] - C[k - 1])); q = fmax(q, fabs(L[k] - C[k - 1])); }
        s += q; m++;
    }
    return s / m;
}
static double ma_s01(const double *C, const uint8_t *est, int t, int n) {
    if (t < n - 1 || est[t] || n_bad(est, t - n + 1, t) > n / 10) return NAN;
    double s = 0; int m = 0; for (int k = t - n + 1; k <= t; k++) if (!est[k]) { s += C[k]; m++; }
    return s / m;
}
static double medvalid(const double *V, const uint8_t *est, int a, int b) { double x[64]; int m = 0; for (int k = a; k <= b; k++) if (!est[k] && m < 64) x[m++] = V[k]; return m ? med(x, m) : NAN; }

enum { K_BRK, K_ADV, K_TOUCH, K_INV, K_EXP, K_UNK, K_TRIG, K_FILL, K_REJGAP, K_REJSTOP, K_REJEST, K_UNRES, K_N };
// S01-v1 state machine. Planted edge: after trigger c, log drift `drift` per day on days c+1..c+pdays (stock only).
// ctrl: rows out = [stock,b,c,entry,exit,reason,R,stoppct,H01 mean ctrl R, n ctrl, b+1-open R, quiet flag, confl flag, atr%_c]
// b_only: if nonzero, plants the drift after EVERY breakout b instead of after the trigger (tests what H01 can see).
int s01(double *Oa, double *Ha, double *La, double *Ca, const double *Va, const uint8_t *esta, const int *dayno, int Ns, int T,
        const double *cst, double reward, int hor, double drift, int pdays, int b_only, uint64_t seed, double *out, int maxout, long *cnt) {
    Cost cost = {cst[0], cst[1], cst[2]}; int n = 0;
    for (int s = 0; s < Ns; s++) {
        double *O = Oa + (size_t)s * T, *H = Ha + (size_t)s * T, *L = La + (size_t)s * T, *C = Ca + (size_t)s * T; const double *V = Va + (size_t)s * T; const uint8_t *est = esta + (size_t)s * T;
        int free_from = 0, blocked = 0; Rng r; seed_rng(&r, seed * 1000003ULL + s);
        for (int b = 20; b < T && !blocked; b++) {
            if (b < free_from || est[b]) continue;
            // cheap gates first
            if (!(H[b] > L[b]) || (C[b] - L[b]) / (H[b] - L[b]) < .5) continue;
            if (est[b - 5]) continue;
            double a5 = atr_s01(H, L, C, est, b - 5); if (!(a5 > 0) || (C[b] - C[b - 5]) / a5 < 2) continue;
            if (n_bad(est, b - 20, b - 1) > 2) continue;
            double mv = medvalid(V, est, b - 20, b - 1); if (!(V[b] / mv >= 1.5)) continue;
            double A = -1; int ap = -1;
            double mxc = -1;   // max close over p+1..b-1, scanning p downward
            for (int p = b - 1; p >= b - 60 && p >= 3; p--) {
                if (p <= b - 4) {
                    int ok = 1; for (int k = p - 3; k <= p + 3; k++) if (est[k] || (k != p && H[k] >= H[p])) { ok = 0; break; }
                    if (ok && mxc <= H[p] && H[p] > A) { A = H[p]; ap = p; }
                }
                if (C[p] > mxc) mxc = C[p];
            }
            if (ap < 0 || !(C[b] > A)) continue;
            double ab = atr_s01(H, L, C, est, b); if (!(ab > 0)) continue;
            cnt[K_BRK]++;
            if (b_only && drift != 0) for (int k = b + 1; k < T; k++) { double g = exp(drift * (k - b < pdays ? k - b : pdays)); O[k] *= exp(drift * (k - b - 1 < pdays ? k - b - 1 : pdays)); H[k] *= g; L[k] *= g; C[k] *= g; if (H[k] < O[k]) H[k] = O[k]; if (L[k] > O[k]) L[k] = O[k]; }
            double Z = .75 * ab; int st = H[b] >= A + 2 * Z ? 1 : 0, tt = -1, trig = -1, i, done = 0; if (st) cnt[K_ADV]++;
            for (i = 1; b + i < T; i++) {
                int d = b + i;
                if (est[d]) { cnt[K_UNK]++; done = 1; break; }
                if (C[d] < A - Z) { cnt[K_INV]++; done = 1; break; }
                if (st == 0) { if (H[d] >= A + 2 * Z) { st = 1; cnt[K_ADV]++; } if (i >= 14) { cnt[K_EXP]++; done = 1; break; } continue; }
                if (st == 1) { if (L[d] <= A + Z) { st = 2; tt = d; cnt[K_TOUCH]++; } else if (i >= 14) { cnt[K_EXP]++; done = 1; break; } }
                if (st == 2) {
                    if (C[d] > O[d] && C[d] > C[d - 1] && H[d] > L[d] && (C[d] - L[d]) / (H[d] - L[d]) >= .5) { trig = d; cnt[K_TRIG]++; break; }
                    if (d >= tt + 4) { cnt[K_EXP]++; done = 1; break; }
                }
            }
            if (trig < 0) { if (!done) break; free_from = b + i + 1; continue; }
            int c = trig; double ac = atr_s01(H, L, C, est, c), lo = A - Z;
            for (int k = tt; k <= c; k++) lo = fmin(lo, L[k]);
            double stop = lo - .25 * ac;
            if (!(ac > 0)) { free_from = c + 2; cnt[K_REJSTOP]++; continue; }
            if (!b_only && drift != 0) for (int k = c + 1; k < T; k++) {   // plant: persistent level shift, spread evenly
                double g = exp(drift * (k - c < pdays ? k - c : pdays)), go = exp(drift * ((k - c - .7) < pdays ? k - c - .7 : pdays));
                O[k] *= go; H[k] *= g; L[k] *= g; C[k] *= g; if (H[k] < O[k]) H[k] = O[k]; if (L[k] > O[k]) L[k] = O[k];
            }
            Trade t = sim1(O, H, L, C, est, dayno, T, c, 1, stop, reward, hor, cost);
            if (t.status == 0) { free_from = c + 2; if (t.reason == S_GAP) cnt[K_REJGAP]++; else if (t.reason == S_STOPD) cnt[K_REJSTOP]++; else if (t.reason == S_EST) cnt[K_REJEST]++; continue; }
            if (t.status < 0) { cnt[K_UNRES]++; blocked = 1; continue; }
            cnt[K_FILL]++; free_from = t.exit + 1;
            // H01 controls: 5 distinct days in [b+1,b+15]
            int day[15]; for (int k = 0; k < 15; k++) day[k] = b + 1 + k;
            double cr = 0; int nc = 0;
            for (int k = 0; k < 5; k++) {
                int m = k + (int)(U(&r) * (15 - k)), q = day[m]; day[m] = day[k]; day[k] = q;
                if (q + 1 >= T || est[q + 1]) continue;
                double en = O[q + 1] * (1 + cost.slip);
                Trade u = sim1(O, H, L, C, est, dayno, T, q, 1, en * (1 - t.stoppct), reward, hor, cost);
                if (u.status == 1) { cr += u.r; nc++; }
            }
            double en = O[b + 1] * (1 + cost.slip); Trade u = sim1(O, H, L, C, est, dayno, T, b, 1, en * (1 - t.stoppct), reward, hor, cost);
            int q = b; for (int k = b + 1; k < tt; k++) if (H[k] > H[q]) q = k;
            double quiet = -1; if (q + 1 <= c - 1) { double mp = medvalid(V, est, b, q), mb = medvalid(V, est, q + 1, c - 1); quiet = mb <= .7 * mp && mb <= mv; }
            double m1 = ma_s01(C, est, tt, 10), m2 = ma_s01(C, est, tt, 20); int f1 = (m1 >= A - Z && m1 <= A + Z) || (m2 >= A - Z && m2 <= A + Z);
            int f2 = !est[b - 1] && L[b] > H[b - 1] && H[b - 1] >= A - Z && H[b - 1] <= A + Z, unk = (m1 != m1 || m2 != m2);
            if (n < maxout) {
                double *w = out + 14 * n; w[0] = s; w[1] = b; w[2] = c; w[3] = t.entry; w[4] = t.exit; w[5] = t.reason; w[6] = t.r; w[7] = t.stoppct;
                w[8] = nc >= 3 ? cr / nc : NAN; w[9] = nc; w[10] = u.status == 1 ? u.r : NAN; w[11] = quiet; w[12] = f1 || f2 ? 1 : unk ? -1 : 0; w[13] = ac / C[c];
            }
            n++;
        }
    }
    return n;
}

// Same-entry-day controls in other stocks: M random stocks, stop% scaled by ATR%. ev rows: [stock, sigday, side, stoppct]
void sameday(const double *Oa, const double *Ha, const double *La, const double *Ca, const uint8_t *esta, const int *dayno, int Ns, int T, const double *cst,
             double reward, int hor, const double *ev, int nev, int M, uint64_t seed, double *out) {
    Cost cost = {cst[0], cst[1], cst[2]}; Rng r; seed_rng(&r, seed ^ 0x5bd1e995);
    for (int e = 0; e < nev; e++) {
        int s = (int)ev[4 * e], d = (int)ev[4 * e + 1], side = (int)ev[4 * e + 2]; double sp = ev[4 * e + 3], sum = 0; int m = 0;
        double a0 = atr_s01(Ha + (size_t)s * T, La + (size_t)s * T, Ca + (size_t)s * T, esta + (size_t)s * T, d) / Ca[(size_t)s * T + d];
        for (int q = 0; q < M * 3 && m < M; q++) {
            int o = (int)(U(&r) * Ns); if (o == s) continue;
            const double *O = Oa + (size_t)o * T, *H = Ha + (size_t)o * T, *L = La + (size_t)o * T, *C = Ca + (size_t)o * T; const uint8_t *est = esta + (size_t)o * T;
            if (d + 1 >= T || est[d + 1]) continue;
            double a1 = atr_s01(H, L, C, est, d) / C[d], x = sp * a1 / a0; if (!(x > 0)) continue;
            x = fmin(fmax(x, .0151), .0599);
            double en = O[d + 1] * (1 + side * cost.slip); Trade t = sim1(O, H, L, C, est, dayno, T, d, side, en * (1 - side * x), reward, hor, cost);
            if (t.status == 1) { sum += t.r; m++; }
        }
        out[e] = m >= 3 ? sum / m : NAN;
    }
}
// S01 on caller's own random signals: simulate arbitrary list (for target/win-rate table). ev rows [stock,d,side,stop price]
void simlist(const double *Oa, const double *Ha, const double *La, const double *Ca, const uint8_t *esta, const int *dayno, int T, const double *cst,
             double reward, int hor, const double *ev, int nev, double *out) {
    Cost cost = {cst[0], cst[1], cst[2]};
    for (int e = 0; e < nev; e++) {
        size_t a = (size_t)ev[4 * e] * T; int d = (int)ev[4 * e + 1];
        Trade t = sim1(Oa + a, Ha + a, La + a, Ca + a, esta + a, dayno, T, d, (int)ev[4 * e + 2], ev[4 * e + 3], reward, hor, cost);
        out[e] = t.status == 1 ? t.r : NAN;
    }
}
