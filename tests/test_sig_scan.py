"""One damaged stock must be explained and must not touch the others; the 61-session window has exact ends."""
import functools
import statistics

import numpy as np
import pandas as pd
import pytest

from edge.calendar import half_days, sessions
from edge.data import demo, universe
from edge.scanner import scan_market
from edge.strategy import Config

TICKERS = universe().ticker.tolist()[:16]


def prices(ticker, end='2026-12-11'):
    f = demo(ticker)
    extra = sessions(f.index[-1], end)[1:]
    return pd.concat([f, pd.DataFrame(f.iloc[-len(extra):].to_numpy(), extra, f.columns)]) if len(extra) else f


def flat(f, day, close=None):
    f = f.copy()
    f.loc[day, ['open', 'high', 'low', 'close']], f.loc[day, 'volume'] = close or f.close[f.index < day].iloc[-1], 0
    return f


def scan(changes, **kw):
    def load(t, *args):
        change = changes.get(t)
        if isinstance(change, Exception):
            raise change
        return change(prices(t)) if change else prices(t)
    return scan_market(tickers=TICKERS, loader=load, **kw)


# what happened to the stock -> (list it must be counted in, words the reason must contain)
DAMAGE = {
    'refused': (ValueError('复权因子异常'), 'stale', '复权因子异常'),
    'no words': (KeyError(), 'stale', 'KeyError'),
    'timeout': (TimeoutError('timed out'), 'stale', 'timed out'),
    'empty': (lambda f: f.iloc[:0], 'stale', '无法确认'),
    'last day missing': (lambda f: f.iloc[:-1], 'stale', '无法确认'),
    'last close missing': (lambda f: f.assign(close=f.close.where(f.index < f.index[-1])), 'stale', '最新行情是 2026-12-10'),
    'column missing': (lambda f: f.drop(columns='volume'), 'failed', 'volume'),
    'Saturday': (lambda f: pd.concat([f, f.iloc[[-1]].set_axis([pd.Timestamp('2026-12-05')])]).sort_index(), 'failed', '非交易日'),
    'new listing': (lambda f: f.iloc[-64:], 'excluded', '历史不足（64 根'),
    'suspended today': (lambda f: flat(f, f.index[-1]), 'excluded', '疑似停牌'),
    'suspended once': (lambda f: flat(f, f.index[-61]), 'excluded', '1 天零成交'),
    'day lost': (lambda f: f.drop(f.index[-61]), 'excluded', '缺 1 天行情'),
}


def test_every_kind_of_damage_is_explained_and_isolated():
    whole = scan({})
    assert not whole.errors and set(whole.features) == set(TICKERS)
    damaged = dict(zip(TICKERS, DAMAGE.values()))
    out = scan({t: d[0] for t, d in damaged.items()})
    assert set(out.errors) == set(damaged)
    for t, (_, where, words) in damaged.items():
        assert words in out.errors[t], (t, out.errors[t])
        assert (t in out.stale, t in out.failed) == (where == 'stale', where == 'failed'), (t, out.errors[t])
    healthy = [t for t in TICKERS if t not in damaged]
    assert list(out.features) == list(out.signals) == healthy
    kept = whole.ranking[whole.ranking.ticker.isin(healthy)].reset_index(drop=True)
    pd.testing.assert_frame_equal(out.ranking[kept.columns], kept, check_exact=True, check_dtype=False)
    for t in healthy:
        pd.testing.assert_frame_equal(out.features[t], whole.features[t], check_exact=True)


def test_window_is_61_sessions_and_not_one_more():
    outside = {TICKERS[0]: lambda f: f.drop(f.index[-62]), TICKERS[1]: lambda f: flat(f, f.index[-62]),
               TICKERS[2]: lambda f: f.iloc[-65:]}
    out = scan(outside)
    assert not out.errors
    assert all(bool(out.features[t].calendar_complete.iloc[-1]) for t in outside)


@functools.cache                                       # all 95 stocks take a second; tests/test_baseline_by_market.py reads them too
def demo_scan():
    return scan_market('demo')


def test_order_is_score_then_ticker_then_long_first():
    out = demo_scan()
    rows = list(zip(-out.ranking.score, out.ranking.ticker, out.ranking.side))
    assert rows == sorted(rows) and len(set(rows)) == len(rows) >= 95
    assert out.ranking.groupby('ticker').state.agg(lambda s: 'NO_SETUP' not in set(s) or len(s) == 1).all()
    latest = {t: s[s.date.eq(out.date)] for t, s in out.signals.items()}
    assert {(r.ticker, r.side, r.state, r.score) for r in out.ranking.itertuples() if r.state != 'NO_SETUP'} == {
        (t, r.side, r.state, r.score) for t, s in latest.items() for r in s.itertuples()}


def test_sector_table_counts_the_scanned_stocks_only():
    out = scan({TICKERS[0]: ValueError('x')})
    u = universe().set_index('ticker').sector
    for r in out.sectors.itertuples():
        members = [out.features[t].iloc[-1] for t in out.features if u[t] == r.sector]
        assert (r.total, r.coverage) == (int(u.eq(r.sector).sum()), len(members))
        if members:
            assert r.rs20_median == pytest.approx(statistics.median(m.rs20 for m in members), abs=1e-15)
            assert r.above_ma20 == pytest.approx(sum(m.close > m.ma20 for m in members) / len(members))
        else:
            assert np.isnan(r.rs20_median)


def test_half_day_with_an_unchanged_close_is_excluded_and_a_changed_one_scanned():
    day = pd.Timestamp('2026-12-24')
    assert day in half_days()

    def load(t, *args):
        f = prices(t, '2026-12-24')
        before = f.close.iloc[-2]
        return f if t == '^HSI' else flat(f, day, before if t == TICKERS[0] else before * 1.01)
    out = scan_market(tickers=TICKERS[:3], loader=load, cfg=Config())
    assert set(out.errors) == {TICKERS[0]} and '半日市' in out.errors[TICKERS[0]] and not out.stale and not out.failed
    assert not out.ranking.state.eq('READY').any()
