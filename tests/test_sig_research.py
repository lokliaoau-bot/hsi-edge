"""The pooled statistics, worked out again by hand from the slow replay: same trades, controls, pairs and t values."""
import math
from collections import defaultdict
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from edge import research
from edge.data import universe
from edge.scanner import scan_market
from edge.strategy import Config
from test_sig_replay import orders, replay, replay_differences

COSTS = dict(fee=15., slip=10., carry=.05)


def by_month(values, days):
    """Mean and t with errors clustered by entry month (CR1), from the definition."""
    n, average, groups = len(values), math.fsum(values) / len(values), defaultdict(list)
    for x, d in zip(values, days):
        groups[d.year, d.month].append(x - average)
    k = len(groups)
    if k < 2:
        return n, average, None, k
    return n, average, average / math.sqrt(k / (k - 1) * math.fsum(math.fsum(g) ** 2 for g in groups.values()) / n ** 2), k


def check(stat, values, days):
    n, average, t, k = by_month(values, days)
    assert (stat['n'], stat['clusters']) == (n, k) and stat['mean'] == pytest.approx(average, abs=1e-12)
    assert stat['t'] is None if t is None else stat['t'] == pytest.approx(t, rel=1e-9)


@pytest.fixture(scope='module')
def scan():
    out = scan_market(tickers=universe().ticker.tolist()[:40])
    assert not out.errors
    return out


@pytest.mark.parametrize('horizon,reward', [(5, 3.), (20, 5.)])
def test_pooled_equals_a_calculation_by_hand(scan, horizon, reward, monkeypatch):
    real, calls, reps = research.simulate, [], 4

    def spy(f, sig, cfg, h, **kw):
        out = real(f, sig, cfg, h, **kw)
        calls.append((f, sig, cfg, h, kw, out))
        return out
    monkeypatch.setattr(research, 'simulate', spy)
    res, cfg = research.pooled(scan, horizon, reward, reps), replace(Config(), reward_r=reward)
    trades = []
    for t, f in scan.features.items():
        done, _ = replay(f, orders(scan.signals[t].query('state == "READY"')), cfg, horizon, **COSTS)
        trades += [dict(w, f=f, r=float(w['net_r'])) for w in done]
    assert len(trades) > 10
    check(res['all'], [w['r'] for w in trades], [w['entry_date'] for w in trades])
    assert res['all']['win_rate'] == pytest.approx(sum(w['r'] > 0 for w in trades) / len(trades))

    # Every random entry belongs to one trade: same stock, side, stop % at the fill, target, horizon and costs.
    draws, pairs = iter(calls[2 * len(scan.features):]), []
    for w in trades:
        got, side = [], 1 if w['side'] == 'LONG' else -1
        while len(got) < reps:
            f, sig, used, h, kw, out = next(draws)
            assert f is w['f'] and sig.side.item() == w['side'] and used == cfg and h == horizon
            assert {k: kw[k] for k in research.COSTS} == research.COSTS
            done, audit = replay(f, orders(sig), cfg, horizon, **COSTS)
            assert not replay_differences(out, done, audit)
            if done:
                c = done[0]
                assert float(side * (c['entry'] - c['stop']) / c['entry']) == pytest.approx(float(side * (w['entry'] - w['stop']) / w['entry']))
                got.append(float(c['net_r']))
        pairs.append(w['r'] - math.fsum(got) / reps)
    assert next(draws, None) is None and res['random_control_completed'] == reps * len(trades)
    check(res['signal_minus_random'], pairs, [w['entry_date'] for w in trades])
    for side in ('LONG', 'SHORT'):
        mine = [i for i, w in enumerate(trades) if w['side'] == side]
        check(res[side.lower()], [trades[i]['r'] for i in mine], [trades[i]['entry_date'] for i in mine])
        check(res['paired_by_side'][side]['gap'], [pairs[i] for i in mine], [trades[i]['entry_date'] for i in mine])


def test_clustered_t_is_not_too_large_when_nothing_is_there():
    # 24 months with a common monthly shock and no edge: |t| above 1.96 should be near 5% of the time, not 30%.
    rng, hits, naive = np.random.default_rng(5), 0, 0
    for _ in range(600):
        month = np.repeat(np.arange(24), 6)
        x = pd.Series(rng.normal(0, 1, 144) + rng.normal(0, 1, 24)[month])
        hits += abs(research.cluster_stats(x, pd.Series(month))['t']) > 1.96
        naive += abs(x.mean() / (x.std() / 12)) > 1.96
    assert .03 < hits / 600 < .11 and naive / 600 > .2
