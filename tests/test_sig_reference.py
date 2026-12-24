"""signals() against a slow reference written from RULE_REGISTRY.yaml and STRATEGY.md, not from edge/strategy.py.

The reference uses exact rational arithmetic, no pandas windows and no carried state: every signal is worked out
again from the bars up to its own day, so it cannot look ahead. Prices are read as the decimals they print as."""
import datetime as dt
import functools
from fractions import Fraction as F

import numpy as np
import pandas as pd
import pytest

from edge.calendar import half_days, sessions
from edge.data import demo
from edge.strategy import Config, clean, features, features_from_closes, signals

HALF = frozenset(d.date() for d in half_days())


@functools.cache                                   # the same prices come back thousands of times
def exact(x):
    return F(repr(float(x)))


def median(values):
    v = sorted(values)
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def mean(values):
    values = list(values)
    return sum(values) / F(len(values))


class Bar:
    def __init__(self, day, o, h, l, c, v, raw=None):
        self.day, self.o, self.h, self.l, self.c, self.v = day, o, h, l, c, v
        self.raw = c if raw is None else raw       # turnover uses the price before dividend adjustment
        self.est = self.uncertain = False


def read(frame):
    raw = frame.close_raw if 'close_raw' in frame else frame.close
    bars = [Bar(d.date(), *(exact(x) for x in r), exact(q)) for d, r, q in
            zip(frame.index, frame[['open', 'high', 'low', 'close', 'volume']].to_numpy(), raw)]
    # DATA02: flat bar without volume. Half-day or changed close: it traded, so estimate volume and range.
    flat = [b.v == 0 and b.o == b.h == b.l == b.c for b in bars]
    volumes, ranges = [b.v for b in bars], [b.h - b.l for b in bars]
    for i, b in enumerate(bars):
        if not flat[i]:
            continue
        moved = i > 0 and b.raw != bars[i - 1].raw      # the quoted price: an ex-dividend date rescales the others
        real = [k for k in range(i) if not flat[k]][-20:]
        if (moved or b.day in HALF) and len(real) >= 5 and median([volumes[k] for k in real]) > 0:
            half = median([ranges[k] for k in real]) / 4
            b.v, b.h, b.l = median([volumes[k] for k in real]) / 2, b.c + half, max(b.c - half, b.c / 2)
            b.est, b.uncertain = True, not moved
    return bars


def true_range(bars, i):
    b = bars[i]
    if i == 0:
        return b.h - b.l
    p = bars[i - 1].c
    return max(b.h - b.l, abs(b.h - p), abs(b.l - p))


class Reference:
    def __init__(self, frame, bench, cfg):
        self.bars, self.cfg = read(frame), cfg
        # Python has no exact form for 0.7: take the decimal that the registry prints.
        self.k = {n: exact(getattr(cfg, n)) for n in ('volume_multiple', 'pullback_volume_ratio', 'zone_atr', 'min_stop_pct',
                                                      'max_stop_pct', 'min_turnover', 'reward_r')}
        self.bench = {d.date(): exact(c) for d, c in bench.items()}
        self.tr = [true_range(self.bars, i) for i in range(len(self.bars))]
        self.days = {b.day: b for b in self.bars}
        for name in ('ma', 'atr', 'breakout', 'weeks'):        # speed only: same call, same answer
            setattr(self, name, functools.cache(getattr(self, name)))
        self.ema, a = [], F(2, 21)
        for b in self.bars:                        # fixed-point with 200 bits: error below 1e-55 of the price
            e = b.c if not self.ema else a * b.c + (1 - a) * self.ema[-1]
            self.ema.append(F(int(e * 2**200), 2**200))

    def ma(self, i, n):
        return mean(b.c for b in self.bars[i - n + 1:i + 1])

    def atr(self, i):
        return mean(self.tr[i - 13:i + 1])

    def breakout(self, i, side):
        """BRK01. The day itself is in neither the high nor the average volume."""
        n, b = self.cfg.breakout_window, self.bars[i]
        if i < max(n, 20):
            return None
        past = self.bars[i - n:i]
        level = max(p.h for p in past) if side == 1 else min(p.l for p in past)
        normal = mean(p.v for p in self.bars[i - 20:i])
        if side * (b.c - level) > 0 and normal > 0 and b.v >= self.k['volume_multiple'] * normal and side * (b.c - b.o) > 0:
            return level
        return None

    def complete(self, i):
        """LIQ01. Each of the last 61 scheduled sessions has a traded stock bar and an index close."""
        day = pd.Timestamp(self.bars[i].day)
        window = [d.date() for d in sessions(day - pd.Timedelta(days=120), day)[-61:]]
        return i >= 60 and all(d in self.days and self.days[d].v > 0 and d in self.bench for d in window)

    def weeks(self, i):
        """WK01. Closes of the last 11 whole calendar weeks before this one, newest first."""
        monday = self.bars[i].day - dt.timedelta(days=self.bars[i].day.weekday())
        out = []
        for k in range(1, 12):
            start = monday - dt.timedelta(days=7 * k)
            week = [b for b in self.bars[:i] if start <= b.day < start + dt.timedelta(days=7)]
            if not week:
                return None
            out.append(week[-1].c)
        return out

    def rs(self, i, n):
        now, then = self.bars[i], self.bars[i - n]
        if now.day not in self.bench or then.day not in self.bench:
            return None
        return now.c / then.c - self.bench[now.day] / self.bench[then.day]

    def tied(self, i, side):
        """Is a distance or an average exactly on its limit on this day, or was one since the breakout?"""
        start = next((j for j in range(i, max(-1, i - self.cfg.max_age - 1), -1) if self.breakout(j, side) is not None), None)
        if start is None:
            return False
        anchor, first, b = self.breakout(start, side), self.bars[start], self.bars[i]
        zone = self.k['zone_atr']
        if any(side * (self.bars[j].c - anchor) == -zone * self.atr(j) for j in range(start + 1, i + 1)):
            return True
        peak = max(p.h for p in self.bars[start:i + 1]) if side == 1 else min(p.l for p in self.bars[start:i + 1])
        weeks = self.weeks(i) or [0] * 11
        return any(x == 0 for x in (
            side * (peak - b.c) - self.atr(i) / 2, abs(b.c - anchor) - zone * self.atr(i),
            *(abs(b.c - m) - zone * self.atr(i) for m in (self.ma(i, 10), self.ma(i, 20), self.ema[i])),
            mean(p.v for p in self.bars[i - 2:i + 1]) - self.k['pullback_volume_ratio'] * first.v,
            self.ma(i, 20) - self.ma(i - 5, 20), self.ma(i, 20) - self.ma(i, 50), self.ma(i, 50) - self.ma(i - 5, 50),
            self.rs(i, 20), self.rs(i, 60), weeks[0] - mean(weeks[:10]), weeks[0] - weeks[10]))

    def row(self, i, side):
        """The registered verdict for one stock day and side; None when there is no live setup."""
        cfg, k = self.cfg, self.k
        start = next((j for j in range(i, max(-1, i - cfg.max_age - 1), -1) if self.breakout(j, side) is not None), None)
        if start is None or i < 60:
            return None
        anchor, first, b = self.breakout(start, side), self.bars[start], self.bars[i]
        if any(side * (self.bars[j].c - anchor) < -k['zone_atr'] * self.atr(j) for j in range(start + 1, i + 1)):
            return None                                                                       # INV01 / ST01
        out = dict(break_date=first.day, anchor=anchor)
        if i - start < 3:                                                                     # AGE01
            return dict(out, state='WATCH', failed={'waiting_pullback'}, score=20)
        rs20, rs60, weeks = self.rs(i, 20), self.rs(i, 60), self.weeks(i)
        if rs20 is None or rs60 is None or weeks is None or self.atr(i) <= 0:
            return None
        atr, ma20, ma50, ema = self.atr(i), self.ma(i, 20), self.ma(i, 50), self.ema[i]
        since, after = self.bars[start:i + 1], self.bars[start + 1:i + 1]
        peak = max(p.h for p in since) if side == 1 else min(p.l for p in since)
        retrace = side * (peak - b.c) >= F(1, 2) * atr                                        # PB01
        quiet = first.v > 0 and mean(p.v for p in self.bars[i - 2:i + 1]) <= k['pullback_volume_ratio'] * first.v   # PB02
        ma_near = any(abs(b.c - m) <= k['zone_atr'] * atr for m in (self.ma(i, 10), ma20, ema))   # Z01
        anchor_near = abs(b.c - anchor) <= k['zone_atr'] * atr                                # Z02
        trend = side * (ma20 - self.ma(i - 5, 20)) > 0 and side * (ma20 - ma50) > 0           # TR01
        medium = side * (ma50 - self.ma(i - 5, 50)) > 0
        weekly = side * (weeks[0] - mean(weeks[:10])) > 0 and side * (mean(weeks[:10]) - mean(weeks[1:])) > 0   # WK01
        trigger = side * (b.c - b.o) > 0 and side * (b.c - self.bars[i - 1].c) > 0            # TRG01
        liquid = (median([p.raw * p.v for p in self.bars[i - 19:i + 1]]) >= k['min_turnover'] and b.v > 0
                  and self.complete(i))                                                       # LIQ01
        worst = min(p.l for p in after) if side == 1 else max(p.h for p in after)             # STOP01
        stop = (min if side == 1 else max)(worst, anchor, ma20, ema) - side * F(1, 4) * atr
        pct = side * (b.c - stop) / b.c
        score = (20 + 15 * quiet + 20 * (ma_near and anchor_near) + 10 * trend + 5 * medium
                 + 10 * (side * rs20 > 0) + 5 * (side * rs60 > 0) + 10 * weekly + 5 * trigger)   # SCORE01
        gates = dict(retrace=retrace, quiet=quiet, ma_near=ma_near, anchor_near=anchor_near, trend=trend, rs20=side * rs20 > 0,
                     trigger=trigger, liquid_calendar=liquid, score=score >= cfg.min_score,
                     stop_range=k['min_stop_pct'] <= pct <= k['max_stop_pct'] and stop > 0)
        failed = {n for n, met in gates.items() if not met}
        return dict(out, state='WATCH' if failed else 'READY', failed=failed, score=score, stop=stop, stop_pct=pct, weekly=weekly,
                    target=b.c + side * k['reward_r'] * abs(b.c - stop), rs20=rs20, rs60=rs60,
                    pullback_ratio=mean(p.v for p in self.bars[i - 2:i + 1]) / first.v)


def differences(got, ref):
    """Rows where signals() and the reference disagree, as (date, side, field, got, reference)."""
    out, seen = [], {(r.date.date(), r.side): r for r in got.itertuples()}
    for i, b in enumerate(ref.bars):
        for side, label in ((1, 'LONG'), (-1, 'SHORT')):
            want, r = ref.row(i, side), seen.pop((b.day, label), None)
            if want is None or r is None:
                if want is not None or r is not None:
                    out.append((b.day, label, 'row', r is not None, want is not None))
                continue
            have = dict(state=r.state, score=r.score, break_date=r.break_date.date(), failed=set(filter(None, r.failed_gates.split('; '))))
            out += [(b.day, label, n, v, want[n]) for n, v in have.items() if v != want[n]]
            for n in ('anchor', 'stop', 'stop_pct', 'target', 'rs20', 'rs60', 'pullback_ratio'):
                if n in want and not np.isclose(getattr(r, n), float(want[n]), rtol=1e-11, atol=1e-12):
                    out.append((b.day, label, n, getattr(r, n), float(want[n])))
    return out + [(d, s, 'row', True, False) for d, s in seen]


TICKS = ((.25, .001), (.5, .005), (10, .01), (20, .02), (100, .05), (200, .1), (500, .2), (1000, .5), (2000, 1.))


def tick(price):
    return next(t for top, t in TICKS if price < top)


def path(rng, n=200, level=None, grid=True, start='2024-05-02', defects=True):
    """OHLCV with breakouts, quiet pullbacks and turns on both sides, so that every rule is met and missed often.

    grid: Hong Kong price ticks, else 4 decimals like dividend-adjusted prices."""
    idx = sessions(start, pd.Timestamp(start) + pd.Timedelta(days=int(n * 1.6) + 20))[:n]
    level = float(np.exp(rng.uniform(np.log(.3), np.log(700)))) if level is None else level
    vol = rng.uniform(.004, .018)
    ret, volume = rng.normal(0, vol, n), rng.lognormal(0, .25, n)
    t = 22
    while t < n - 4:
        side, rest = rng.choice([1, -1]), int(rng.integers(3, 14))
        ret[t] = side * rng.uniform(1.5, 5) * vol
        volume[t] *= rng.uniform(1.5, 4)
        m = min(rest, n - t - 1)
        ret[t + 1:t + 1 + m] = -side * rng.uniform(-.2, .7, m) * vol
        volume[t + 1:t + 1 + m] *= rng.uniform(.3, .9)
        if t + 1 + m < n:
            ret[t + 1 + m] = side * rng.uniform(.1, 1.2) * vol
        t += rest + int(rng.integers(3, 22))
    if defects:
        for t in rng.choice(np.arange(20, n), 2, replace=False):
            ret[t] = rng.choice([-1, 1]) * rng.uniform(.1, .35)                              # limit-like move
    c = level * np.exp(np.cumsum(ret))
    o = c * np.exp(-ret * rng.uniform(-.3, 1.2, n))
    h, l = np.maximum(o, c) * (1 + rng.exponential(vol / 2, n)), np.minimum(o, c) * (1 - rng.exponential(vol / 2, n))
    unit = np.array([tick(x) if grid else 1e-4 for x in c])
    o, h, l, c = (np.maximum(np.round(np.round(x / unit) * unit, 4), 1e-4) for x in (o, h, l, c))
    h, l = np.maximum.reduce([o, h, l, c]), np.minimum.reduce([o, h, l, c])
    lot = rng.choice([100, 200, 500, 1000, 2000])
    v = np.round(volume * rng.choice([3e7, 3e8]) / level / lot) * lot
    f = pd.DataFrame(dict(open=o, high=h, low=l, close=c, volume=v), index=idx)
    if defects:
        for d in idx[idx.isin(half_days())]:                                                  # Yahoo half-day placeholder
            f.loc[d, ['open', 'high', 'low']], f.loc[d, 'volume'] = f.close[d], 0
        if rng.random() < .3:                                                                 # suspension
            t = int(rng.integers(5, n - 5))
            f.iloc[t:t + 2, :4], f.iloc[t:t + 2, 4] = f.close.iloc[t - 1], 0
        if rng.random() < .3:                                                                 # days the source lost
            f = f.drop(f.index[rng.choice(np.arange(5, n), 2, replace=False)])
    return f


BENCH = demo('^HSI').round(2)
CLOSES = clean(BENCH).close
# Wide limits: many more READY rows and other window lengths than the registered defaults give.
WIDE = Config(breakout_window=10, volume_multiple=1.1, pullback_volume_ratio=1., zone_atr=1.5, max_age=20, min_stop_pct=.005, max_stop_pct=.12)


def compare(f, cfg):
    got, ref = signals(features_from_closes(f, CLOSES, cfg), cfg), Reference(f, BENCH.close, cfg)
    return got, ref, differences(got, ref)


@pytest.mark.parametrize('cfg', [Config(), WIDE], ids=['registered', 'wide'])
def test_signals_equal_the_registered_rules(cfg):
    ready = dict(LONG=0, SHORT=0)
    for seed in range(30):
        rng = np.random.default_rng(seed)
        f = path(rng, n=int(rng.integers(140, 230)), grid=False, level=.05 if seed % 6 == 5 else None, defects=seed % 2 == 0)
        got, ref, bad = compare(f, cfg)
        days = {b.day: i for i, b in enumerate(ref.bars)}
        bad = [x for x in bad if not ref.tied(days[x[0]], 1 if x[1] == 'LONG' else -1)]
        assert not bad, (seed, bad[:3])
        for side in ready:
            ready[side] += int((got.state.eq('READY') & got.side.eq(side)).sum())
    assert min(ready.values()) >= 3, ready                               # both sides were really compared


def test_on_price_ticks_only_exact_ties_can_differ():
    # Known limit: 0.75 x ATR and the averages are binary fractions, so a close exactly on a limit may fall on
    # either side of it. Everything else must match, also on coarse Hong Kong price ticks.
    rows = ties = 0
    for seed in range(100, 140):
        f = path(np.random.default_rng(seed), n=190, grid=True)
        got, ref, bad = compare(f, Config())
        days = {b.day: i for i, b in enumerate(ref.bars)}
        for x in bad:
            assert ref.tied(days[x[0]], 1 if x[1] == 'LONG' else -1), (seed, x)
        rows, ties = rows + len(got), ties + len({x[:2] for x in bad})
    assert rows > 1000 and ties < .01 * rows


def test_demo_stock_equals_the_registered_rules():
    got, _, bad = compare(demo('3692.HK'), Config())
    assert len(got) > 30 and not bad, bad[:3]


@pytest.mark.parametrize('seed', range(8))
def test_a_signal_never_changes_when_later_days_arrive(seed):
    rng = np.random.default_rng(1000 + seed)
    f = path(rng, n=200, grid=seed % 2 == 0, start='2024-10-02')         # Christmas Eve to Lunar New Year half-days inside
    for cut in rng.choice(np.arange(62, len(f) - 1), 3, replace=False):
        day = f.index[cut]
        wild, index = f.copy(), BENCH.astype(float)                           # the same past with an absurd future
        wild.loc[wild.index > day, ['open', 'high', 'low', 'close']] *= rng.uniform(.2, 5)
        wild.loc[wild.index > day, 'volume'] *= rng.choice([0, 1, 50])
        index.loc[index.index > day] *= rng.uniform(.3, 3)
        now = features(f.loc[:day], BENCH.loc[:day])
        rows = signals(now)
        for later in (features(f, BENCH), features(wild, index)):
            pd.testing.assert_frame_equal(later.loc[:day], now, check_exact=True)
            again = signals(later)
            pd.testing.assert_frame_equal(again[again.date <= day].reset_index(drop=True), rows, check_exact=True, check_dtype=False)
