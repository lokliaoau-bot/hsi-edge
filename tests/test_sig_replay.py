"""simulate() and entry_range() against a slow day-by-day replay written from ENTRY01, EXIT01 and COST01."""
import collections
import datetime as dt
import functools
from dataclasses import replace
from fractions import Fraction as F

import numpy as np
import pandas as pd
import pytest

from edge.backtest import entry_range, simulate
from edge.calendar import sessions
from edge.strategy import Config, features_from_closes
from test_sig_reference import CLOSES, exact, mean, path


def replay(frame, orders, cfg, horizon, *, fee, slip, carry, gap=.03, rule='fixed', calendar=None):
    """ENTRY01 / EXIT01 / COST01 for one stock, one day at a time. Returns (trades, audit).

    orders: READY signals as (date, 'LONG' or 'SHORT', close, stop). frame carries est_bar / est_uncertain."""
    days = [d.date() for d in (sessions(frame.index[0], frame.index[-1]) if calendar is None else calendar)]
    bars = {d.date(): r for d, r in zip(frame.index, frame.to_dict('records'))}
    fee, slip, carry, gap = exact(fee) / 10000, exact(slip) / 10000, exact(carry), exact(gap)
    lo, hi, reward = exact(cfg.min_stop_pct), exact(cfg.max_stop_pct), exact(cfg.reward_r)
    closes = [(d, exact(bars[d]['close'])) for d in days if d in bars]
    window = {'fixed': 0, 'ma10': 10, 'ma20': 20}[rule]

    def average(day):
        past = [c for d, c in closes if d <= day][-window:]
        return mean(past) if len(past) == window else None

    def sound(b):
        p = [b[k] for k in ('open', 'high', 'low', 'close')]
        return (all(np.isfinite(p)) and min(p) > 0 and np.isfinite(b['volume']) and b['volume'] >= 0
                and b['high'] == max(p) and b['low'] == min(p))

    trades, audit, busy_until, stuck = [], [], None, False
    for day, label, close, stop in sorted(orders, key=lambda s: s[0]):
        day, side = pd.Timestamp(day).date(), 1 if label == 'LONG' else -1
        close, stop = exact(close), F(float(stop))         # a computed stop has no decimal form: take the double
        if stuck:
            audit.append((day, label, 'SKIPPED', 'UNRESOLVED_POSITION'))
            continue
        later = [d for d in days if d > day]
        if not later:
            audit.append((day, label, 'PENDING', 'AWAITING_NEXT_SESSION'))
            continue
        entry_day, b = later[0], bars.get(later[0])
        why = None
        if busy_until and entry_day <= busy_until:
            why = 'OVERLAP'
        elif b is None:
            why = 'MISSING_ENTRY_BAR'
        elif not sound(b):
            why = 'INVALID_ENTRY_BAR'
        elif b['volume'] == 0:
            why = 'SUSPENDED_ENTRY'
        elif b['est_bar'] or b['est_uncertain']:
            why = 'ESTIMATED_ENTRY_BAR'
        elif abs(exact(b['open']) / close - 1) > gap:
            why = 'ENTRY_GAP'
        else:
            entry = exact(b['open']) * (1 + side * slip)
            risk = side * (entry - stop)
            target = entry + side * reward * risk
            if not lo <= risk / entry <= hi:
                why = 'STOP_DISTANCE'
            elif rule == 'fixed' and target <= 0:
                why = 'INVALID_TARGET'
        if why:
            audit.append((day, label, 'SKIPPED', why))
            continue
        price, reason, leave = None, 'END_OF_DATA', False
        for held, today in enumerate(later, 1):                                # entry day is day 1
            b = bars.get(today)
            if b is None or not sound(b):
                reason = 'MISSING_HELD_BAR' if b is None else 'INVALID_HELD_BAR'
                break
            if b['volume'] == 0 or b['est_uncertain']:                         # perhaps suspended: nothing can be sold
                continue
            o, h, l, c = (exact(b[k]) for k in ('open', 'high', 'low', 'close'))
            if b['est_bar']:
                if rule != 'fixed' and (leave or held > horizon):              # needs a real open, there is none
                    reason = 'UNKNOWN_TREND_EXIT_OPEN'
                    break
                o = h = l = c
            worst, best = (l, h) if side == 1 else (h, l)
            if side * (o - stop) <= 0:
                price, reason = o, 'STOP_GAP'
            elif leave:
                price, reason = o, 'TREND'
            elif rule == 'fixed' and side * (o - target) >= 0:
                price, reason = target, 'TARGET'
            elif held > horizon:
                price, reason = o, 'DEFERRED_TIME'
            elif side * (worst - stop) <= 0:
                price, reason = stop, 'STOP'
            elif rule == 'fixed' and side * (best - target) >= 0:
                price, reason = target, 'TARGET'
            elif held == horizon:
                price, reason = c, 'TIME'
            if price is not None:
                break
            if rule != 'fixed':
                line = average(today)
                if line is None:
                    reason = 'INVALID_TREND_MA'
                    break
                leave = side * (c - line) < 0
        if price is None:
            audit.append((day, label, 'UNRESOLVED', reason))
            stuck = True
            continue
        out = price * (1 - side * slip)
        nights = (today - entry_day).days + 1
        net = side * (out - entry) - fee * (entry + out) - entry * carry * nights / 365
        trades.append(dict(signal_date=day, entry_date=entry_day, exit_date=today, side=label, reason=reason, entry=entry, stop=stop,
                           target=target if rule == 'fixed' else None, exit=out, net_r=net / risk, net_return=net / entry, days=nights))
        audit.append((day, label, 'CLOSED', reason))
        busy_until = today
    return trades, audit


def replay_differences(out, trades, audit):
    """Where a simulate() result departs from the reference, trade by trade and order by order."""
    log = out.attrs.pop('audit')                       # pandas would copy it for every column read below
    a = [(r.signal_date.date(), r.side, r.status, r.reason) for r in log.itertuples()]
    if a != audit:
        return [('audit', x, y) for x, y in zip(a, audit) if x != y] or [('audit length', len(a), len(audit))]
    bad = []
    for r, w in zip(out.to_dict('records'), trades, strict=True):
        for k, v in w.items():
            got = r[k].date() if k.endswith('_date') else r[k]
            same = got == v if isinstance(v, (str, dt.date, int)) else (np.isnan(got) if v is None else np.isclose(got, float(v), rtol=1e-10, atol=1e-10))
            if not same:
                bad.append((k, r['signal_date'], got, v))
    return bad


def random_orders(f, rng, n):
    rows = []
    for i in np.sort(rng.choice(np.arange(20, len(f)), n, replace=False)):
        side, close = str(rng.choice(['LONG', 'SHORT'])), f.close.iloc[i]
        distance = rng.uniform(.01, .065) if rng.random() < .7 else rng.uniform(.013, .02)
        rows.append(dict(date=f.index[i], side=side, score=90, state='READY', close=close,
                         stop=close * (1 - distance if side == 'LONG' else 1 + distance)))
    return pd.DataFrame(rows)


def orders(sig):
    return list(zip(sig.date, sig.side, sig.close, sig.stop))


@functools.cache                                   # the exit rules are compared on the same prices and orders
def situation(seed, grid):
    rng = np.random.default_rng(seed)
    f = features_from_closes(path(rng, n=200, grid=grid, start=['2024-08-01', '2024-10-02', '2025-01-02'][seed % 3]), CLOSES)
    if seed % 5 == 0:
        f.iloc[int(rng.integers(60, 190)), f.columns.get_loc('high')] = np.nan
    cfg, horizon = Config(reward_r=float(rng.choice([1, 3, 5]))), int(rng.choice([1, 2, 5, 10, 20, 60]))
    return f, cfg, horizon, float(rng.choice([0, 10, 50])), random_orders(f, rng, 40)


@pytest.mark.parametrize('rule', ['fixed', 'ma10', 'ma20'])
def test_simulation_equals_the_slow_replay(rule):
    seen = collections.Counter()
    for seed in range(45):
        # MA exits on price ticks can meet a close exactly on the average; 4-decimal prices keep to clear cases.
        f, cfg, horizon, slip, sig = situation(seed, rule == 'fixed' and seed % 2 == 0)
        for start in range(0, len(sig), 4):       # short lists: one unresolved trade blocks everything after it
            part = sig.iloc[start:start + 4]
            out = simulate(f, part, cfg, horizon, slippage_bps=slip, exit_rule=rule)
            trades, audit = replay(f, orders(part), cfg, horizon, fee=15., slip=slip, carry=.05, rule=rule)
            assert not replay_differences(out, trades, audit), (seed, start)
            seen.update((side, reason) for _, side, _, reason in audit)
    expected = {'STOP', 'STOP_GAP', 'TIME', 'OVERLAP', 'ENTRY_GAP', 'STOP_DISTANCE', 'ESTIMATED_ENTRY_BAR', 'END_OF_DATA',
                'UNRESOLVED_POSITION', 'TARGET' if rule == 'fixed' else 'TREND'}
    assert all((side, reason) in seen for side in ('LONG', 'SHORT') for reason in expected), seen
    assert {'MISSING_HELD_BAR', 'INVALID_HELD_BAR', 'MISSING_ENTRY_BAR', 'SUSPENDED_ENTRY'} <= {reason for _, reason in seen}


@pytest.mark.parametrize('side,label', [(1, 'LONG'), (-1, 'SHORT')])
def test_opening_range_is_the_replay_entry_rule_tick_by_tick(side, label):
    rng, days, cfg = np.random.default_rng(3), sessions('2026-01-05', '2026-01-06'), Config()
    accepted = 0
    for _ in range(150):
        close = round(float(np.exp(rng.uniform(np.log(.5), np.log(600)))), 2)
        stop = close * (1 - side * float(rng.uniform(.01, .07)))
        low, high = entry_range(close, stop, side)
        for edge in (low, high):
            for k in (-2, -1, 0, 1, 2):
                price = round(edge, 4) + k * .0001
                f = pd.DataFrame(dict(open=[close, price], high=[close, price], low=[close, price], close=[close, price], volume=1e6,
                                      est_bar=False, est_uncertain=False), index=days)
                (_, _, status, _), = replay(f, [(days[0], label, close, stop)], cfg, 20, fee=15., slip=10., carry=.05)[1]
                inside = low - 1e-9 <= price <= high + 1e-9
                assert (status == 'UNRESOLVED') == inside, (close, stop, price)
                accepted += inside
    assert accepted > 300
