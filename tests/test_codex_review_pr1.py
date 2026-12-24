"""Codex review of PR #1 (@04c6373, 2026-12-12): one regression test per finding, using the
reviewer's own minimal inputs where possible.

P0-1 stale stocks still passed the live release gate      -> scan.stale + build_site.release_problem
P0-2 random control crashed on a short, early-exit history -> skip, count random_control_missing
P1-1 unchanged half-day bar settled a suspended stock      -> est_uncertain: no scan, no exit
P1-2 random control kept the signal-time stop price        -> stop placed from the control's own fill
P1-3 '<!--' became the invalid JSON escape '<\\!--'        -> every '<' written as \\u003c
P1-4 one entry month produced t ~ 1e16                     -> se/t/ci95 None below two clusters
"""
import json
import re
import sys
import types

import numpy as np
import pandas as pd
import pytest

import build_site
from edge import research
from edge.backtest import session_bars, simulate
from edge.calendar import half_days, sessions
from edge.data import StaleDataError
from edge.research import cluster_stats, control_signal, pooled, random_control, summarize, verdict
from edge.scanner import scan_market
from edge.strategy import Config, repair_volume_defects
from test_round3_claude import synthetic


# ---------- P0-1: missing latest bar must stop a live release ----------

def stale_loader(fresh, end='2026-12-11'):
    """^HSI and the `fresh` tickers have the latest session; every other stock stops one session earlier."""
    prev = sessions('2026-11-01', end)[-2]
    def load(t, *a):
        f = synthetic(t, end=end)
        return f if t == '^HSI' or t in fresh else f.loc[:prev]
    return load


def test_scan_reports_stocks_without_the_latest_bar_as_stale():
    tickers = ['0700.HK', '9988.HK', '1088.HK', '0005.HK', '0388.HK']
    r = scan_market(tickers=tickers, loader=stale_loader({'0700.HK'}))
    assert list(r.features) == ['0700.HK']
    assert sorted(r.stale) == sorted(tickers[1:]) and set(r.stale) <= set(r.errors)


def test_loader_stale_error_is_reported_as_stale():
    def load(t, *a):
        if t == '9988.HK':
            raise StaleDataError('9988.HK: missing latest completed session 2026-12-11 (no stale fallback)')
        return synthetic(t, end='2026-12-11')
    r = scan_market(tickers=['0700.HK', '9988.HK'], loader=load)
    assert r.stale == ['9988.HK'] and list(r.features) == ['0700.HK']


def test_history_gap_is_excluded_but_not_stale():
    def load(t, *a):
        f = synthetic(t, end='2026-12-11')
        return f.drop(f.index[-10]) if t == '9988.HK' else f
    r = scan_market(tickers=['0700.HK', '9988.HK'], loader=load)
    assert '9988.HK' in r.errors and r.stale == []


def live_payload(covered, stale):
    return {'meta': {'mode': 'live', 'data_date': '2026-12-11', 'built_utc': 'x'},
            'quality': {'covered': covered, 'requested': 95, 'stale': stale, 'errors': {t: 'stale' for t in stale}}}


def test_release_gate_codex_case_one_of_95():
    assert build_site.release_problem(live_payload(1, [f'S{i}' for i in range(94)])) is not None


def test_release_gate_allows_the_historical_worst_case():
    assert build_site.release_problem(live_payload(93, ['A', 'B'])) is None          # 2 = worst day since 2020
    assert build_site.release_problem(live_payload(92, ['A', 'B', 'C'])) is not None
    assert build_site.release_problem(live_payload(0, [])) is not None
    demo = live_payload(1, [f'S{i}' for i in range(94)]); demo['meta']['mode'] = 'demo'
    assert build_site.release_problem(demo) is None                                  # demo is never deployed


def test_main_exits_nonzero_and_writes_nothing_when_stale(monkeypatch, tmp_path):
    monkeypatch.setattr(build_site, 'OUT', tmp_path / 'site')
    monkeypatch.setattr(build_site, 'JOURNAL_INPUT', tmp_path / 'build' / 'journal_input.json', raising=False)
    monkeypatch.setattr(build_site, 'build', lambda *a, **k: live_payload(1, [f'S{i}' for i in range(94)]))
    monkeypatch.setattr(sys, 'argv', ['build_site.py', '--mode', 'live'])
    assert build_site.main() == 1
    assert not (tmp_path / 'site' / 'index.html').exists()                         # yesterday's site stays live


# ---------- P0-2: no room for a random entry must not crash the build ----------

def short_history(n):
    """n consecutive sessions at 100; READY on the second-to-last bar; the last bar hits the stop."""
    idx = sessions('2026-01-02', '2026-12-31')[:n]
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6}, index=idx)
    f.loc[idx[-1], 'low'] = 96.
    sig = pd.DataFrame([dict(date=idx[-2], side='LONG', score=90, state='READY', close=100., stop=97.)])
    return types.SimpleNamespace(features={'X.HK': f}, signals={'X.HK': sig})


@pytest.mark.parametrize('n', [66, 81, 82])
def test_random_control_with_no_room_does_not_raise(n):
    scan = short_history(n)
    trades = simulate(scan.features['X.HK'], scan.signals['X.HK'], horizon=20, **research.COSTS).assign(ticker='X.HK')
    assert len(trades) == 1 and trades.reason.iloc[0] == 'STOP'                       # a legal completed trade
    ctrl = random_control(scan, trades, 20, Config(), reps=5, seed=1)                # v0.3: ValueError high <= 0
    assert len(ctrl) <= 5


def test_pooled_reports_trades_without_a_control():
    res = pooled(short_history(66), 20, 3.0, reps=5)
    assert res['all']['n'] == 1 and res['random_control_missing'] == 1
    assert 'signal_minus_random' not in res


# ---------- P1-1: an unchanged flat half-day bar may be a suspension ----------

def suspended_on(f, day):
    """A real suspension that happens to fall on a half-day: O=H=L=C=previous close, volume 0."""
    f = f.copy(); d = pd.Timestamp(day)
    c = f.close.iloc[f.index.get_loc(d) - 1]
    f.loc[d, ['open', 'high', 'low', 'close', 'volume']] = [c, c, c, c, 0.]
    return f


def flat_frame(end='2027-01-15'):
    idx = sessions('2026-10-01', end)
    return pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6}, index=idx)


def test_unchanged_half_day_bar_is_flagged_uncertain():
    r = repair_volume_defects(suspended_on(flat_frame(), '2026-12-24'), half_days())
    d = pd.Timestamp('2026-12-24')
    assert bool(r.at[d, 'est_bar']) and bool(r.at[d, 'est_uncertain'])
    assert not r.drop(d).est_uncertain.any()


def test_moved_half_day_bar_is_not_uncertain():
    f = flat_frame(); d = pd.Timestamp('2026-12-24')
    f.loc[d, ['open', 'high', 'low', 'close', 'volume']] = [100.5, 100.5, 100.5, 100.5, 0.]
    r = repair_volume_defects(f, half_days())
    assert bool(r.at[d, 'est_bar']) and not bool(r.at[d, 'est_uncertain'])


def test_no_time_exit_on_an_uncertain_half_day():
    """Codex's case: enter 12-23, horizon 2. Raw zero volume waits for the next real session;
    v0.3 repaired the bar and closed the trade on the (possibly suspended) half-day."""
    f = repair_volume_defects(suspended_on(flat_frame(), '2026-12-24'), half_days())
    cal = sessions(f.index[0], f.index[-1])
    sig = pd.DataFrame([dict(date=pd.Timestamp('2026-12-22'), side='LONG', score=90, state='READY', close=100., stop=97.)])
    t = simulate(f, sig, horizon=2)
    next_real = cal[cal.get_loc(pd.Timestamp('2026-12-24')) + 1]
    assert t.entry_date.iloc[0] == pd.Timestamp('2026-12-23')
    assert t.reason.iloc[0] == 'DEFERRED_TIME' and t.exit_date.iloc[0] == next_real


def test_scan_skips_a_stock_with_an_uncertain_latest_bar():
    def load(t, *a):
        f = synthetic(t, end='2026-12-24')
        return f if t == '^HSI' else suspended_on(f, '2026-12-24')
    r = scan_market(tickers=['0700.HK'], loader=load)
    assert '0700.HK' in r.errors and '半日市' in r.errors['0700.HK'] and r.stale == []


# ---------- P1-2: the random control keeps the realized stop % at its own fill ----------

@pytest.mark.parametrize('side,gap', [('LONG', 1.02), ('LONG', .98), ('SHORT', 1.02), ('SHORT', .98)])
def test_control_stop_pct_survives_gap_and_slippage(side, gap):
    idx = sessions('2026-03-02', '2026-04-30')
    f = pd.DataFrame({'open': 100., 'high': 103., 'low': 97., 'close': 100., 'volume': 1e6}, index=idx)
    f.loc[idx[1], 'open'] = 100 * gap                                                 # Codex: close 100, next open 102
    s = 1 if side == 'LONG' else -1
    f.loc[idx[1], 'close'] = 101.
    close, stop = control_signal(session_bars(f, idx), 1, s, .03)
    assert close == 100                                                               # known before the fill, not after it
    out = simulate(f, pd.DataFrame([dict(date=idx[0], side=side, score=0, state='READY', close=close, stop=stop)]), horizon=5, **research.COSTS)
    realized = s * (out.entry.iloc[0] - out.stop.iloc[0]) / out.entry.iloc[0]
    assert realized == pytest.approx(.03, abs=1e-12)                                  # v0.3: 4.997% for the long +2% gap


def test_random_control_uses_the_real_trades_realized_stop(monkeypatch):
    """Every day gaps up 2%: whatever day is drawn, the control's realized stop % equals the trade's."""
    idx = sessions('2025-01-02', '2026-06-30')
    close = 100 * 1.0005 ** np.arange(len(idx))
    f = pd.DataFrame({'close': close, 'volume': 1e6}, index=idx)
    f['open'] = f.close.shift(fill_value=100.) * 1.02
    f['high'] = f[['open', 'close']].max(axis=1) * 1.01; f['low'] = f[['open', 'close']].min(axis=1) * .99
    d = idx[200]
    sig = pd.DataFrame([dict(date=d, side='LONG', score=90, state='READY', close=f.at[d, 'close'], stop=f.at[d, 'close'] * .99)])
    trades = simulate(f, sig, horizon=5, **research.COSTS).assign(ticker='X.HK')
    want = (trades.entry.iloc[0] - trades.stop.iloc[0]) / trades.entry.iloc[0]
    seen, real_order = [], research.run_order
    def spy(*a, **k):
        out = real_order(*a, **k)
        if out[0] == 'CLOSED': seen.append((out[2]['entry'] - out[2]['stop']) / out[2]['entry'])
        return out
    monkeypatch.setattr(research, 'run_order', spy)
    random_control(types.SimpleNamespace(features={'X.HK': f}), trades, 5, Config(), reps=10, seed=3)
    assert len(seen) >= 5 and np.allclose(seen, want, atol=1e-12)


# ---------- P1-3: page JSON must parse exactly as the browser parses it ----------

def page_script(html):
    return re.search(r'<script id="hsi-data" type="application/json">(.*?)</script>', html, re.S).group(1)


def test_comment_opener_in_a_string_still_parses(monkeypatch, tmp_path):
    monkeypatch.setattr(build_site, 'OUT', tmp_path)
    note = 'Yahoo error <!-- x --> </script><script>alert(1)</script> a<b'
    html = build_site.write_site({'meta': {'built_utc': 'x', 'note': note}}).read_text(encoding='utf-8')
    body = page_script(html)
    assert '<' not in body                                                            # no '</script', no '<!--'
    assert json.loads(body)['meta']['note'] == note                                   # what JSON.parse sees, no un-escaping


def test_old_escape_was_invalid_json():
    with pytest.raises(json.JSONDecodeError):
        json.loads('{"a":"<\\!--"}')                                                  # what v0.3 wrote


# ---------- P1-4: one entry month is not evidence ----------

def test_single_cluster_has_no_standard_error():
    s = cluster_stats(pd.Series([-.1, -.2] * 15), pd.Series(['2026-12'] * 30))
    assert s['clusters'] == 1 and s['mean'] == pytest.approx(-.15)
    assert s['se'] is None and s['t'] is None and s['ci95'] is None                 # v0.3: t = -1.08e16


def test_two_clusters_still_get_a_standard_error():
    s = cluster_stats(pd.Series([-.1, -.2] * 15), pd.Series(['2026-11'] * 15 + ['2026-12'] * 15))
    assert s['clusters'] == 2 and s['se'] is not None and np.isfinite(s['t'])


def test_verdict_does_not_call_one_month_a_clear_loss():
    tr = pd.DataFrame({'net_r': [-.1, -.2] * 15, 'entry_date': pd.Timestamp('2026-12-01'), 'reason': 'STOP'})
    v = verdict({'all': summarize(tr)})
    assert v['level'] == 'none' and '独立的月份太少' in v['text']


# ---------- round 3 review: download failures and thin random controls ----------

def test_download_failures_count_against_release_gate():
    def load(t, *a):
        if t in ('^HSI', '0700.HK'):
            return synthetic(t, end='2026-12-11')
        raise TimeoutError('yahoo timeout')
    tickers = ['0700.HK', '9988.HK', '1088.HK', '0005.HK', '0388.HK']
    r = scan_market(tickers=tickers, loader=load)
    assert sorted(r.stale) == sorted(tickers[1:]) and r.failed == []
    q = {'covered': 1, 'requested': 95, 'stale': [f'S{i}' for i in range(94)], 'failed': [], 'errors': {}}
    pl = {'meta': {'mode': 'live', 'data_date': '2026-12-11'}, 'quality': q}
    assert build_site.release_problem(pl) is not None
    pl['quality'] = dict(q, stale=['A', 'B'])
    assert build_site.release_problem(pl) is None
    pl['quality'] = dict(q, stale=[], failed=['COMPUTATION_ERROR'])
    assert build_site.release_problem(pl) is not None


def test_verdict_needs_enough_matched_random_controls():
    from edge.research import verdict
    res = dict(all=dict(n=30, mean=0.5, t=5.0, clusters=2),
               signal_minus_random=dict(n=2, mean=0.2, t=4.0), random_control_missing=28)
    v = verdict(res)
    assert v['level'] != 'good' and '配对样本太少' in v['text']
