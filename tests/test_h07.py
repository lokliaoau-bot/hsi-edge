"""H07 trend exits: execution rules, data isolation and pre-registered gates (research/PREREGISTRATION.md)."""
import csv
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from edge import h07
from edge.backtest import simulate
from edge.calendar import sessions

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('h07_exits', ROOT / 'research' / 'h07_exits.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
ZERO = dict(fee_bps=0., slippage_bps=0., annual_carry=0.)


# ---------- execution: close beyond the MA -> next tradable open ----------

def bars(closes, opens=None, ma=100., volume=None):
    idx = sessions('2025-03-03', '2026-12-31')[:len(closes)]
    c = np.asarray(closes, float)
    o = c.copy() if opens is None else np.asarray(opens, float)
    f = pd.DataFrame({'open': o, 'high': np.maximum(o, c) * 1.005, 'low': np.minimum(o, c) * .995, 'close': c,
                      'volume': 1e6 if volume is None else np.asarray(volume, float)}, index=idx)
    f['ma10'] = ma
    f['ma20'] = ma
    return f


def ready(f, side='LONG', stop=97.):
    return pd.DataFrame([dict(date=f.index[0], side=side, score=80, state='READY', close=float(f.close.iloc[0]), stop=stop)])


def test_long_close_below_ma_exits_next_open():
    f = bars([100, 102, 103, 99.5, 99.2, 104], opens=[100, 101, 102, 103, 99.0, 104])
    tr = simulate(f, ready(f), horizon=60, exit_rule='ma10', **ZERO)
    assert tr.reason.tolist() == ['TREND'] and tr.exit_date.iloc[0] == f.index[4] and tr.exit.iloc[0] == pytest.approx(99.0)
    assert tr.net_r.iloc[0] == pytest.approx((99 - 101) / (101 - 97))
    assert np.isnan(tr.target.iloc[0])


def test_entry_day_close_below_ma_counts():
    f = bars([100, 99.6, 101, 102], opens=[100, 101, 99.8, 102])
    tr = simulate(f, ready(f), horizon=60, exit_rule='ma10', **ZERO)
    assert tr.reason.tolist() == ['TREND'] and tr.exit_date.iloc[0] == f.index[2] and tr.exit.iloc[0] == pytest.approx(99.8)


def test_intraday_stop_is_checked_before_the_close():
    f = bars([100, 102, 96, 95], opens=[100, 101, 101, 95])
    tr = simulate(f, ready(f), horizon=60, exit_rule='ma10', **ZERO)
    assert tr.reason.tolist() == ['STOP'] and tr.exit.iloc[0] == pytest.approx(97) and tr.exit_date.iloc[0] == f.index[2]


def test_trend_exit_waits_for_a_tradable_open():
    f = bars([100, 102, 99.5, 99.5, 98.5, 98], opens=[100, 101, 101, 99.5, 98.4, 98], volume=[1e6, 1e6, 1e6, 0, 1e6, 1e6])
    tr = simulate(f, ready(f), horizon=60, exit_rule='ma20', **ZERO)
    assert tr.reason.tolist() == ['TREND'] and tr.exit_date.iloc[0] == f.index[4] and tr.exit.iloc[0] == pytest.approx(98.4)


def test_no_target_and_time_exit_after_sixty_sessions():
    closes = [100] + list(np.linspace(102, 160, 70))
    f = bars(closes, opens=[100, 101] + closes[2:])
    tr = simulate(f, ready(f), horizon=60, exit_rule='ma10', **ZERO)
    assert tr.reason.tolist() == ['TIME'] and tr.exit_date.iloc[0] == f.index[60]   # entry day 1 + 59 sessions
    assert tr.net_r.iloc[0] > 5      # a fixed 3R target would have cut this trade
    fixed = simulate(f, ready(f), horizon=60, **ZERO)
    assert fixed.reason.tolist() == ['TARGET'] and fixed.net_r.iloc[0] == pytest.approx(3)


def test_short_mirror():
    f = bars([100, 98, 100.5, 101], opens=[100, 99, 98, 100.8])
    tr = simulate(f, ready(f, 'SHORT', stop=103.), horizon=60, exit_rule='ma10', **ZERO)
    assert tr.reason.tolist() == ['TREND'] and tr.exit_date.iloc[0] == f.index[3]
    assert tr.net_r.iloc[0] == pytest.approx((99 - 100.8) / (103 - 99))


def test_queued_trend_exit_on_estimated_bar_is_unresolved():
    f = bars([100, 102, 99.5, 99.5, 98], opens=[100, 101, 101, 99.5, 98])
    f['est_bar'] = False
    f.loc[f.index[3], 'est_bar'] = True            # half-day placeholder: real open unknown
    tr = simulate(f, ready(f), horizon=60, exit_rule='ma10', **ZERO)
    assert tr.empty and tr.attrs['audit'].reason.tolist() == ['UNKNOWN_TREND_EXIT_OPEN']


def test_invalid_ma_leaves_trade_unresolved():
    f = bars([100, 102, 103, 104])
    f.loc[f.index[2], 'ma10'] = np.nan
    tr = simulate(f, ready(f), horizon=60, exit_rule='ma10', **ZERO)
    assert tr.empty and tr.attrs['audit'].reason.tolist() == ['INVALID_TREND_MA']


def test_nullable_or_text_ma_is_unresolved_not_a_crash():
    for bad in (pd.NA, 'n/a'):
        f = bars([100, 102, 103, 104])
        f['ma10'] = f['ma10'].astype(object)
        f.loc[f.index[2], 'ma10'] = bad
        tr = simulate(f, ready(f), horizon=60, exit_rule='ma10', **ZERO)
        assert tr.empty and tr.attrs['audit'].reason.tolist() == ['INVALID_TREND_MA']


def test_bad_exit_rule_or_missing_ma_column_raises():
    f = bars([100, 101, 102])
    with pytest.raises(ValueError):
        simulate(f, ready(f), exit_rule='ma50')
    with pytest.raises(ValueError):
        simulate(f.drop(columns='ma10'), ready(f), exit_rule='ma10')


# ---------- isolation: development results never depend on 2024 prices ----------

def walk(seed=7, start='2019-06-03', end='2024-06-28'):
    idx = sessions(start, end)
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(.0005, .015, len(idx))))
    o = c * np.exp(rng.normal(0, .003, len(idx)))
    return pd.DataFrame({'open': o, 'high': np.maximum(o, c) * 1.01, 'low': np.minimum(o, c) * .99, 'close': c,
                         'volume': 1e6}, index=idx)


def with_ma(f):
    f = f.copy()
    f['ma10'] = f.close.rolling(10).mean()
    f['ma20'] = f.close.rolling(20).mean()
    return f


SIGNAL_DAYS = ['2021-03-01', '2022-06-01', '2023-10-03', '2023-10-04', '2023-12-28']


def hand_signals(f):
    rows = [dict(date=pd.Timestamp(d), side='LONG', score=80, state='READY', close=float(f.at[pd.Timestamp(d), 'close']),
                 stop=float(f.at[pd.Timestamp(d), 'close']) * .97) for d in SIGNAL_DAYS]
    return pd.DataFrame(rows)


def dev_trades(f):
    f = with_ma(f)
    return {n: h07.run_variant({'X': f}, {'X': hand_signals(f)}, n, 'dev', '2024-06-28')[0] for n in h07.VARIANTS}


def test_purge_line_is_the_60th_session_after_entry():
    cal = sessions('2023-06-01', '2023-12-29')
    assert h07.last_eligible_signal(cal, pd.Timestamp('2023-12-29')) == pd.Timestamp('2023-10-03')
    start, end = h07.period_bounds('dev', '2026-12-11')
    assert (start, end) == (pd.Timestamp('2020-01-01'), pd.Timestamp('2023-12-29'))
    f = with_ma(walk())
    _, _, _, window = h07.run_variant({'X': f}, {'X': hand_signals(f)}, 'E01', 'dev', '2024-06-28')
    assert window == dict(first_signal='2020-01-01', last_eligible_signal='2023-10-03', price_cutoff='2023-12-29',
                          eligible_signals=3)          # 2023-10-04 and 2023-12-28 are purged
    kept = h07.eligible(hand_signals(f), start, end, sessions('2019-06-03', end))
    assert kept.date.dt.strftime('%Y-%m-%d').tolist() == ['2021-03-01', '2022-06-01', '2023-10-03']
    got = dev_trades(walk())
    for n, tr in got.items():
        days = set(tr.signal_date.dt.strftime('%Y-%m-%d'))
        assert days <= {'2021-03-01', '2022-06-01', '2023-10-03'}, n
        assert (tr.exit_date <= pd.Timestamp('2023-12-29')).all(), n


def test_dev_result_ignores_every_price_after_2023():
    """Codex counter-example on PR #2: changing the 2024-01-02 high must not move a development delta."""
    base = walk()
    shocked = base.copy()
    later = shocked.index > '2023-12-31'
    shocked.loc[later, ['open', 'high', 'low', 'close']] *= 1.8
    shocked.loc[pd.Timestamp('2024-01-02'), 'high'] *= 3
    a, b = dev_trades(base), dev_trades(shocked)
    for n in h07.VARIANTS:
        pd.testing.assert_frame_equal(a[n].reset_index(drop=True), b[n].reset_index(drop=True))


def test_without_the_purge_the_late_signal_would_leak():
    """Shows what the guard prevents: the 2023-12-28 signal held 60 days reads 2024 prices."""
    base, shocked = with_ma(walk()), walk()
    shocked.loc[shocked.index > '2023-12-31', ['open', 'high', 'low', 'close']] *= 1.8
    shocked = with_ma(shocked)
    late = hand_signals(base).iloc[[-1]]
    r1 = simulate(base, late, horizon=60, **ZERO)
    r2 = simulate(shocked, late.assign(close=float(shocked.at[pd.Timestamp('2023-12-28'), 'close'])), horizon=60, **ZERO)
    assert len(r1) and len(r2) and r1.net_r.iloc[0] != pytest.approx(r2.net_r.iloc[0])


def test_unresolved_at_cutoff_is_reported_not_counted():
    f = walk()
    f.loc[(f.index >= '2023-10-05') & (f.index <= '2023-12-31'), 'volume'] = 0.   # suspended from the day after entry past the cutoff
    f = with_ma(f)
    sig = hand_signals(f)
    tr, unresolved, _, _ = h07.run_variant({'X': f}, {'X': sig}, 'E02c', 'dev', '2024-06-28')
    assert all(d < pd.Timestamp('2023-10-01') for d in tr.signal_date)
    assert [u['signal_date'] for u in unresolved] == ['2023-10-03'] and unresolved[0]['reason'] == 'END_OF_DATA'


def test_paired_uses_only_signals_completed_by_both():
    k = dict(ticker=['A', 'A', 'B'], signal_date=pd.to_datetime(['2021-01-04', '2021-02-01', '2021-01-04']),
             side=['LONG'] * 3, entry_date=pd.to_datetime(['2021-01-05', '2021-02-02', '2021-01-05']))
    c = pd.DataFrame(k).assign(net_r=[1.0, -1.0, 0.5])
    v = pd.DataFrame(k).iloc[[0, 2]].assign(net_r=[3.0, 0.0])
    p = h07.paired(c, v)
    assert p.delta.tolist() == [2.0, -0.5] and list(p.ticker) == ['A', 'B']


# ---------- pre-registered gates ----------

def stats(n, mean, t):
    return dict(n=n, mean=mean, t=t)


def fake(period='dev', **over):
    good = dict(delta=stats(250, .15, 3.0), delta_cost15=stats(250, .12, 2.6), own=stats(400, .05, 1.0),
                own_cost15=stats(400, .02, .4), delta_halves={h: stats(120, .1, 2) for h in h07.HALVES})
    variants = {'E01': dict(own=stats(400, -.2, -3))}
    for n in ('E02a', 'E02b', 'E02c'):
        variants[n] = {**good, **over.get(n, {})}
    return dict(period=period, variants=variants)


def test_gate_passes_and_picks_the_simpler_on_equal_t():
    d = h07.decide(fake())
    assert d['passed'] == ['E02a', 'E02b', 'E02c'] and d['selected'] == 'E02c'
    assert not any(v['signal'] for v in d['per_variant'].values())   # own mean t 1.0 < 2.4


def test_gate_picks_highest_t():
    assert h07.decide(fake(E02a=dict(delta=stats(250, .2, 3.5))))['selected'] == 'E02a'


@pytest.mark.parametrize('bad', [
    dict(delta=stats(199, .15, 3.0)),                                   # sample < 200
    dict(delta=stats(250, .09, 3.0)),                                   # lift < 0.10R
    dict(delta=stats(250, .15, 2.3)),                                   # t < 2.4
    dict(delta_cost15=stats(250, -.01, -.1)),                           # negative at 1.5x costs
    dict(delta_halves={'2020-2021': stats(100, .2, 2), '2022-2023': stats(100, -.01, -.1)}),
])
def test_gate_fails_each_condition(bad):
    d = h07.decide(fake(E02a=bad))
    assert not d['per_variant']['E02a']['hypothesis'] and 'E02a' not in d['passed']


def test_locked_period_needs_30_pairs():
    res = fake('test')
    res['variants'] = {k: v for k, v in res['variants'].items() if k in ('E01', 'E02b')}
    res['variants']['E02b']['delta'] = stats(2, .5, 3.0)
    assert not h07.decide(res)['per_variant']['E02b']['hypothesis']


def test_final_verdict_needs_both_periods():
    dev = dict(period='dev', selected='E02b', per_variant={'E02b': dict(hypothesis=True, signal=False)})
    test = dict(period='test', per_variant={'E02b': dict(hypothesis=True, signal=True)})
    v = h07.final_verdict(dev, test, 'E02b')
    assert v['hypothesis'] and not v['signal']            # development absolute gate failed -> no signal
    v = h07.final_verdict(dict(period='dev', selected='E02b', per_variant={'E02b': dict(hypothesis=False, signal=False)}), test, 'E02b')
    assert not v['hypothesis']
    with pytest.raises(ValueError):
        h07.final_verdict(dev, test, 'E01')


def test_test_period_gate():
    res = fake('test')
    res['variants'] = {k: v for k, v in res['variants'].items() if k in ('E01', 'E02b')}
    res['variants']['E02b']['delta'] = stats(80, .05, 1.5)
    assert h07.decide(res)['selected'] == 'E02b'
    res['variants']['E02b']['delta'] = stats(80, .05, 1.4)
    assert h07.decide(res)['selected'] is None


# ---------- runner: trial rows (guards live in tests/test_h07_runner.py) ----------

def test_trial_rows_record_failures_too(tmp_path):
    res = fake()
    res['variants']['E01'].update(unresolved=0, own=stats(400, -.2, -3))
    for n in ('E02a', 'E02b', 'E02c'):
        res['variants'][n]['unresolved'] = 1
    res['variants']['E02a']['delta'] = stats(250, .01, .2)
    res['decision'] = h07.decide(res)
    rows = runner.trial_rows(res, 'H07-dev-x', 'now', 'abc1234', '2026-12-11', list(h07.VARIANTS))
    path = tmp_path / 'TRIALS.csv'
    runner.append_trials(rows, path)
    got = list(csv.DictReader(path.open(encoding='utf-8')))
    assert [r['decision'] for r in got] == ['control', 'fail', 'pass', 'pass']
    assert list(got[0]) == runner.FIELDS
    assert list(csv.reader((ROOT / 'research' / 'TRIALS.csv').open(encoding='utf-8')))[0] == runner.FIELDS


# ---------- cross-check with edge.h07_protocol (PR #12) ----------

def test_evaluate_cross_checks_pairs_with_h07_protocol():
    f = with_ma(walk())
    feats = {'X': f, 'Y': with_ma(walk(seed=11))}
    sigs = {t: hand_signals(v) for t, v in feats.items()}
    res = h07.evaluate(feats, sigs, 'dev', '2024-06-28')
    for n in ('E02a', 'E02b', 'E02c'):
        chk = res['variants'][n]['integrity']
        assert chk['control_completed'] == res['variants']['E01']['own']['n']
        assert chk['control_completed'] - chk['control_unpaired'] == res['variants'][n]['delta']['n']


def test_integrity_check_refuses_a_changed_entry():
    f = with_ma(walk())
    c = h07.run_variant({'X': f}, {'X': hand_signals(f)}, 'E01', 'dev', '2024-06-28')
    v = h07.run_variant({'X': f}, {'X': hand_signals(f)}, 'E02c', 'dev', '2024-06-28')[0].copy()
    v.loc[0, 'entry'] *= 1.01
    with pytest.raises(ValueError):
        h07.integrity_check(c[0], v, c[3], h07.delta_stats(h07.paired(c[0], v)))


def test_stressed_cost_pairs_are_checked_and_disclosed():
    f = with_ma(walk())
    res = h07.evaluate({'X': f}, {'X': hand_signals(f)}, 'dev', '2024-06-28')
    for n in ('E02a', 'E02b', 'E02c'):
        rec = res['variants'][n]
        assert rec['integrity_cost15'] is not None and 'unresolved_cost15' in rec and 'skipped_cost15' in rec


def test_one_sided_trades_are_still_validated():
    f = with_ma(walk())
    c, _, _, window = h07.run_variant({'X': f}, {'X': hand_signals(f)}, 'E01', 'dev', '2024-06-28')
    late = c.copy()
    late.loc[0, 'exit_date'] = pd.Timestamp('2024-02-01')          # beyond the price cutoff
    empty = c.iloc[0:0]
    with pytest.raises(ValueError):
        h07.integrity_check(late, empty, window, dict(n=0))
    dup = pd.concat([c, c.iloc[[0]]], ignore_index=True)           # duplicated signal key
    with pytest.raises(ValueError):
        h07.integrity_check(empty, dup, window, dict(n=0))
