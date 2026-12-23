"""Round 3 (Claude Code review, 2026-12-12): defects found with REAL Yahoo data.

1. Yahoo prints HKEX half-day sessions as flat zero-volume bars. v0.2 treated them as
   suspensions and demanded 61 straight positive-volume days -> after 2026-12-24 every stock
   would have been excluded for ~3 months (time bomb). Same for feed outages (2024-01-15).
2. Unadjusted prices: ex-dividend drops looked like breakdowns and shorts kept the dividend.
3. Exclusion messages said "停牌" when Yahoo had merely skipped a day.
"""
import sqlite3
import sys
import types
import warnings

import numpy as np
import pandas as pd
import pytest

from edge.backtest import simulate, metrics
from edge.calendar import sessions, half_days
from edge.data import adjust_dividends, get_prices
from edge.scanner import scan_market, exclusion_reason
from edge.strategy import features, signals, repair_volume_defects
from test_edge import sample


def synthetic(ticker, end='2026-12-31', start='2024-01-02'):
    """Deterministic random walk on the XHKG calendar up to any end date."""
    import hashlib
    idx = sessions(start, end)
    rng = np.random.default_rng(int.from_bytes(hashlib.sha256(ticker.encode()).digest()[:4], 'little'))
    c = 100 * np.exp(np.cumsum(rng.normal(.0004, .014, len(idx))))
    o = c * np.exp(rng.normal(0, .004, len(idx)))
    return pd.DataFrame({'open': o, 'high': np.maximum(o, c) * 1.008, 'low': np.minimum(o, c) * .992,
                         'close': c, 'volume': rng.integers(800_000, 4_000_000, len(idx)).astype(float)}, index=idx)


def placeholder(f, day):
    """What Yahoo prints for a half-day: O=H=L=C=close, volume 0."""
    f = f.copy()
    c = f.at[pd.Timestamp(day), 'close']
    f.loc[pd.Timestamp(day), ['open', 'high', 'low', 'close', 'volume']] = [c, c, c, c, 0.]
    return f


def test_calendar_knows_upcoming_half_days():
    hd = set(half_days())
    assert {pd.Timestamp('2026-12-24'), pd.Timestamp('2026-12-31'), pd.Timestamp('2027-02-05')} <= hd


def test_half_day_placeholder_is_repaired_not_suspension():
    f = placeholder(synthetic('0700.HK'), '2025-12-24')
    r = repair_volume_defects(f, half_days())
    d = pd.Timestamp('2025-12-24')
    assert bool(r.at[d, 'est_bar']) and r.at[d, 'volume'] > 0
    assert r.at[d, 'close'] == f.at[d, 'close']           # the real close is kept
    assert r.at[d, 'high'] > r.at[d, 'low']               # estimated range
    assert not r.drop(d).est_bar.any()


def test_repair_accepts_the_whole_number_volumes_yahoo_sends():
    """Pandas will refuse to write an estimate into an integer column. Until then every stock printed a warning."""
    f, days = placeholder(synthetic('0700.HK'), '2025-12-24'), half_days()
    with warnings.catch_warnings():
        warnings.simplefilter('error', FutureWarning)
        r = repair_volume_defects(f.astype({'volume': 'int64'}), days)
    pd.testing.assert_frame_equal(r, repair_volume_defects(f, days))


def test_unchanged_flat_bar_on_full_session_stays_suspension():
    f = synthetic('0700.HK')
    d = f.index[300]
    f.loc[d, ['open', 'high', 'low', 'close', 'volume']] = [f.close.iloc[299]] * 4 + [0.]
    r = repair_volume_defects(f, half_days())
    assert not bool(r.at[d, 'est_bar']) and r.at[d, 'volume'] == 0


def test_feed_outage_bar_with_moved_close_is_repaired():
    f = synthetic('0700.HK')
    d = pd.Timestamp('2025-03-14')
    f = placeholder(f, d)                                 # close differs from previous close
    assert bool(repair_volume_defects(f, half_days()).at[d, 'est_bar'])


def test_repair_uses_only_past_bars():
    f = placeholder(synthetic('0700.HK'), '2025-12-24')
    full = repair_volume_defects(f, half_days())
    cut = repair_volume_defects(f.loc[:'2025-12-24'], half_days())
    pd.testing.assert_frame_equal(full.loc[:'2025-12-24'], cut)


def test_time_bomb_scan_after_christmas_eve_2026():
    """v0.2 would cover 0/2 here: every stock has a placeholder on 2026-12-24 and 2026-12-31."""
    def load(t, *a):
        f = synthetic(t, end='2027-01-29')
        return placeholder(placeholder(f, '2026-12-24'), '2026-12-31')
    r = scan_market(tickers=['0700.HK', '9988.HK'], loader=load)
    assert r.date == pd.Timestamp('2027-01-29') and len(r.features) == 2 and not r.errors


def test_scan_on_the_half_day_itself():
    def load(t, *a):
        return placeholder(synthetic(t, end='2026-12-24'), '2026-12-24')
    r = scan_market(tickers=['0700.HK'], loader=load)
    assert len(r.features) == 1
    s = r.signals['0700.HK']
    # no breakout or READY can be born on an estimated bar (open==close, rvol 0.5)
    assert not ((s.date == pd.Timestamp('2026-12-24')) & s.state.eq('READY')).any()


def test_backtest_never_fills_on_estimated_bar():
    f, s = sample()
    f['est_bar'] = False
    f.loc[f.index[1], 'est_bar'] = True
    t = simulate(f, s, horizon=5)
    assert t.empty and t.attrs['audit'].reason.tolist() == ['ESTIMATED_ENTRY_BAR']


def test_backtest_ignores_estimated_range_while_holding():
    f, s = sample()
    f['est_bar'] = False
    d = f.index[2]
    f.loc[d, ['low', 'est_bar']] = [90., True]            # estimated low below the 97 stop, close 100
    t = simulate(f, s, horizon=5, fee_bps=0, slippage_bps=0, annual_carry=0)
    assert t.reason.tolist() == ['TIME']                  # v0.2 logic would have stopped out on a guess


def test_ready_on_last_bar_is_pending_not_skipped():
    f, s = sample()
    s = s.assign(date=f.index[-1])
    t = simulate(f, s, horizon=5)
    m = metrics(t)
    assert t.attrs['audit'].status.tolist() == ['PENDING'] and m['pending'] == 1 and m['skipped'] == 0


def test_exclusion_reason_names_missing_days_not_suspension():
    raw = synthetic('0700.HK', end='2026-12-11'); bench = synthetic('^HSI', end='2026-12-11')
    gap = raw.index[-10]
    f = features(raw.drop(gap), bench)
    msg = exclusion_reason(f, raw.index[-1], bench.index)
    assert '缺 1 天' in msg and gap.date().isoformat() in msg and '停牌' not in msg


def test_dividend_adjustment_removes_ex_date_gap():
    idx = sessions('2026-06-01', '2026-06-10')
    close = pd.Series([10., 10., 10., 10., 9.5, 9.5, 9.5, 9.5], index=idx[:8])   # 0.5 dividend, ex-date idx[4]
    adj = close.copy(); adj.iloc[:4] = 10. * .95                                  # Yahoo-style back adjustment
    raw = pd.DataFrame({'Open': close, 'High': close + .1, 'Low': close - .1, 'Close': close,
                        'Adj Close': adj, 'Volume': 1e6})
    out = adjust_dividends(raw)
    assert np.allclose(out.close, 9.5)                    # no fake breakdown on the ex-date
    assert out.close_raw.iloc[0] == 10. and out.close.iloc[-1] == out.close_raw.iloc[-1]
    with pytest.raises(ValueError):
        adjust_dividends(raw.assign(**{'Adj Close': close * 1.2}))
    with pytest.raises(ValueError):
        adjust_dividends(raw.drop(columns='Adj Close'))


def test_turnover_uses_raw_close():
    raw = synthetic('0700.HK', end='2026-12-11'); bench = synthetic('^HSI', end='2026-12-11')
    halved = raw.assign(close_raw=raw.close)
    for c in ('open', 'high', 'low', 'close'):
        halved[c] = raw[c] * .5                           # pretend a large back-adjustment
    assert np.allclose(features(halved, bench).turnover20.dropna(), features(raw, bench).turnover20.dropna())


def test_cache_stores_unadjusted_and_returns_adjusted(monkeypatch, tmp_path):
    base = synthetic('0700.HK', end='2026-12-10')
    adj = base.close * np.where(base.index < pd.Timestamp('2026-06-01'), .97, 1.)

    class Ticker:
        def __init__(self, t): pass
        def history(self, **kw): return base.rename(columns=str.title).assign(**{'Adj Close': adj})

    monkeypatch.setitem(sys.modules, 'yfinance', types.SimpleNamespace(Ticker=Ticker))
    p = tmp_path / 'c.sqlite'
    a = get_prices('0700.HK', 'live', now='2026-12-10T18:00:00+08:00', db_path=p)
    assert a.attrs['basis'] == 'dividend_adjusted_v1'
    stored = pd.read_sql('select close, adj_close from bars where ticker="0700.HK" order by date', sqlite3.connect(p))
    assert np.allclose(stored.close, base.close.round(6), atol=1e-4)            # raw prices in the cache
    b = get_prices('0700.HK', 'live', now='2026-12-10T18:00:00+08:00', db_path=p)  # served from cache
    pd.testing.assert_frame_equal(a, b, check_freq=False)
    assert a.close.iloc[0] < a.close_raw.iloc[0]


def test_old_v02_cache_is_migrated(tmp_path, monkeypatch):
    p = tmp_path / 'old.sqlite'
    with sqlite3.connect(p) as c:
        c.execute('CREATE TABLE bars (ticker TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, PRIMARY KEY(ticker,date))')
        c.execute('CREATE TABLE cache_metadata (ticker TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, source TEXT NOT NULL, basis TEXT NOT NULL)')
        c.execute("INSERT INTO cache_metadata VALUES ('0700.HK','x','yfinance','unadjusted_dividends')")
    base = synthetic('0700.HK', end='2026-12-10')

    class Ticker:
        def __init__(self, t): pass
        def history(self, **kw): return base.rename(columns=str.title).assign(**{'Adj Close': base.close})

    monkeypatch.setitem(sys.modules, 'yfinance', types.SimpleNamespace(Ticker=Ticker))
    f = get_prices('0700.HK', 'live', now='2026-12-10T18:00:00+08:00', db_path=p)
    assert f.attrs['basis'] == 'dividend_adjusted_v1' and f.index[-1] == pd.Timestamp('2026-12-10')
