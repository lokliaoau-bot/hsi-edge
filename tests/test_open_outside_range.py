"""Yahoo's opening price is sometimes outside the day's own range. One wrong field must not cost a stock 61 sessions."""
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import build_site
from edge import data
from edge.calendar import sessions
from edge.data import unknown_opens
from edge.scanner import exclusion_reason
from edge.backtest import simulate
from edge.strategy import features_from_closes, signals

FIELDS = ['open', 'high', 'low', 'close', 'volume']
# Real rows of Yahoo's daily bars. The first open of its hourly bars that day: 5.36, 19.79, 151.4 and 39.02.
REAL = [(5.37, 5.36, 5.245, 5.265, 24404701), (19.71, 20., 19.77, 19.84, 2901500),
        (149.1, 153.7, 150.6, 153.1, 476368), (38.02, 39.44, 38.52, 38.84, 6147224)]


def row(*values):
    return pd.DataFrame([values], columns=FIELDS, index=[pd.Timestamp('2026-10-22')])


@pytest.mark.parametrize('bar, unknown', [(bar, True) for bar in REAL] + [
    ((10., 10.5, 9.8, 10.2, 1000), False),         # nothing wrong
    ((12., 11., 10., 10.5, 1000), False),          # 9% outside: not a slip in one field, the row is refused
    ((10.1, 10., 9.8, 9.7, 1000), False),          # the close is outside too
    ((10.1, 10., 9.8, 9.9, 0), False),             # no trade
    ((np.nan, 10., 9.8, 9.9, 1000), False)])
def test_an_open_is_unknown_only_when_everything_else_fits(bar, unknown):
    assert unknown_opens(row(*bar)).item() is unknown


@pytest.fixture
def feed(monkeypatch, tmp_path):
    """Yahoo's answer for 0762.HK with the real row of 22 Oct 2026, 43 sessions before the last bar."""
    idx = sessions('2026-01-02', '2026-12-23')
    close = 5.3 + np.sin(np.arange(len(idx))) / 20
    frame = pd.DataFrame({'Open': close, 'High': close + .05, 'Low': close - .05, 'Close': close,
                          'Adj Close': close * .98, 'Volume': 2e7}, index=idx)
    o, h, l, c, v = REAL[0]
    frame.loc['2026-10-22'] = [o, h, l, c, c * .98, v]
    state = SimpleNamespace(frame=frame, db=tmp_path / 'prices.sqlite', calls=0)

    def history(**kw):
        state.calls += 1
        return state.frame.loc[kw['start']:].copy()
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(Ticker=lambda t: SimpleNamespace(history=history)))
    state.get = lambda **kw: data.get_prices('0762.HK', 'live', now='2026-12-23T18:00:00+08:00', db_path=state.db, **kw)
    return state


def test_the_stock_is_scanned_again(feed):
    f = feed.get()
    bench = pd.Series(20000. + np.arange(len(f)), index=f.index)
    assert len(f) == len(feed.frame) and exclusion_reason(features_from_closes(f, bench), f.index[-1], f.index) is None
    day = f.loc['2026-10-22']
    assert day.open_unknown and day.open == day.close and day.close_raw == 5.265 and f.open_unknown.sum() == 1


def test_the_cache_keeps_what_yahoo_said_and_reads_back_the_same(feed):
    import sqlite3
    from contextlib import closing
    first, again = feed.get(), feed.get()
    assert feed.calls == 1
    pd.testing.assert_frame_equal(first, again)
    with closing(sqlite3.connect(feed.db)) as conn:
        assert conn.execute("SELECT open, high FROM bars WHERE date='2026-10-22'").fetchone() == (5.37, 5.36)


def test_a_bad_open_on_the_latest_day_is_not_a_missing_day(feed):
    feed.frame.iloc[-1, 0] = feed.frame.High.iloc[-1] + .02
    f = feed.get()
    assert f.index[-1] == pd.Timestamp('2026-12-23') and f.open_unknown.iloc[-1] and feed.calls == 1


def test_a_recovered_latest_day_may_have_a_bad_open_nearby(feed):
    """The short second request returns the same rows; the open outside the range must not look like a contradiction."""
    full = feed.frame.copy()
    full.iloc[-3, 0] = full.High.iloc[-3] + .02
    answers = [full.iloc[:-1], full.loc['2026-12-02':]]
    sys.modules['yfinance'].Ticker = lambda t: SimpleNamespace(history=lambda **kw: answers.pop(0).copy())
    f = feed.get()
    assert not answers and f.index[-1] == pd.Timestamp('2026-12-23') and f.attrs['daily_retry'] == ['2026-12-23']


def test_rows_before_the_listing_are_not_history(feed):
    """0300.HK: one row of 5 Jul 2024 at 2.49 without volume, then real prices around 90."""
    feed.frame.iloc[:3] = [2.49, 2.49, 2.49, 2.49, 2.23, 0]
    f = feed.get()
    assert f.index[0] == feed.frame.index[3] and len(f) == len(feed.frame) - 3
    pd.testing.assert_frame_equal(f, feed.get())
    assert feed.calls == 1


def test_a_stock_without_any_trade_is_still_reported_as_suspended(feed):
    feed.frame = feed.frame.assign(Open=feed.frame.Close, Volume=0.)
    assert len(feed.get()) == len(feed.frame)


@pytest.fixture
def held():
    """Bought at 100 on the second day with the stop at 95 and the target at 115; one day has no known open."""
    idx = sessions('2026-06-01', '2026-06-30')
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6, 'open_unknown': False}, index=idx)
    sig = pd.DataFrame([dict(date=idx[0], side='LONG', state='READY', score=90, close=100., stop=95.)])

    def run(day, side='LONG', **bar):
        g = f.copy()
        g.loc[idx[day], list(bar)] = list(bar.values())
        g.loc[idx[day], 'open_unknown'] = True
        order = sig if side == 'LONG' else sig.assign(side='SHORT', stop=105.)
        return simulate(g, order, fee_bps=0., slippage_bps=0., annual_carry=0.)
    return run


def test_nothing_is_bought_at_an_unknown_open(held):
    t = held(1)
    assert t.empty and t.attrs['audit'].reason.tolist() == ['UNKNOWN_ENTRY_OPEN']


@pytest.mark.parametrize('side, bar', [
    ('LONG', dict(open=96., high=97., low=94., close=96.)),            # touched: it may have opened below the stop
    ('LONG', dict(open=93., high=94., low=92., close=93.)),            # the whole day below the stop
    ('LONG', dict(open=116., high=117., low=94., close=116.)),         # stop and target on one day
    ('SHORT', dict(open=104., high=106., low=103., close=104.))])
def test_no_price_is_assumed_for_a_stop_on_such_a_day(held, side, bar):
    """Codex on PR #23: "the worst price of the day" was a new execution rule, not a repair of the data."""
    t = held(5, side, **bar)
    assert t.empty and t.attrs['audit'][['status', 'reason']].values.tolist() == [['UNRESOLVED', 'UNKNOWN_EXIT_OPEN']]
    assert t.attrs['open'] is None and t.attrs['unsettled']['sessions'] == 5 and t.attrs['unsettled']['reason'] == 'UNKNOWN_EXIT_OPEN'
    f = pd.DataFrame(dict(close=100.), index=sessions('2026-06-01', '2026-06-08'))
    row, = build_site.follow_up(f, t)
    assert (row['status'], row['reason'], row['exit_date']) == ('UNSETTLED', 'UNKNOWN_EXIT_OPEN', '2026-06-08')
    late = pd.DataFrame(dict(close=100.), index=sessions('2026-06-01', '2026-06-30'))
    assert build_site.follow_up(late, t) == []                 # listed as long as a finished trade, then only in the audit


def test_target_and_time_exits_do_not_need_the_open(held):
    assert held(5, open=116., high=117., low=100., close=116.).exit.item() == 115.
    assert held(20, open=102., high=103., low=100., close=102.).reason.item() == 'TIME'


def test_such_a_day_is_neither_a_rise_nor_a_fall_from_the_open(feed):
    """The rule asks for a close above the open. With an unknown open there is no answer, so there is no signal."""
    f = feed.get()
    g = features_from_closes(f.assign(volume=f.volume.where(f.index != '2026-10-22', 1e9)), pd.Series(2e4 + np.arange(len(f)), index=f.index))
    day = g.loc['2026-10-22']
    assert day.rvol > 1.5 and not day.long_break and not day.short_break
    seen = signals(g)
    assert seen[seen.date.eq('2026-10-22')].state.ne('READY').all()


def test_the_page_gets_no_price_for_an_unknown_open(feed):
    f = feed.get()
    g = features_from_closes(f, pd.Series(2e4 + np.arange(len(f)), index=f.index))
    bars = build_site.stock_payload(g, signals(g))['bars']
    at = bars['d'].index('2026-10-22')
    assert bars['o'][at] is None and bars['c'][at] == round(5.265 * .98, 3) and bars['o'].count(None) == 1


def test_an_empty_answer_is_still_a_data_problem_not_a_connection_problem(feed):
    """A KeyError would be retried like a dropped line; the scan must name the missing prices instead."""
    feed.frame = pd.DataFrame(index=pd.DatetimeIndex([]))
    with pytest.raises(ValueError, match='Adj Close'):
        feed.get()


def test_an_exit_due_at_an_unknown_open_is_not_settled():
    """Codex on PR #23: suspended on the last day, back on a day without a known open. The close is not an opening price."""
    idx = sessions('2026-06-01', '2026-06-05')
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6, 'open_unknown': False}, index=idx)
    f.loc[idx[2], 'volume'] = 0
    f.loc[idx[3], ['open', 'high', 'close']] = [102., 103., 102.]
    sig = pd.DataFrame([dict(date=idx[0], side='LONG', state='READY', score=90, close=100., stop=95.)])
    known = simulate(f, sig, horizon=2, fee_bps=0., slippage_bps=0., annual_carry=0.)
    assert (known.reason.item(), known.exit.item()) == ('DEFERRED_TIME', 102.)
    f.loc[idx[3], 'open_unknown'] = True
    t = simulate(f, sig, horizon=2, fee_bps=0., slippage_bps=0., annual_carry=0.)
    assert t.empty and t.attrs['audit'][['status', 'reason']].values.tolist() == [['UNRESOLVED', 'UNKNOWN_EXIT_OPEN']]


def test_a_trend_exit_due_at_an_unknown_open_is_not_settled(held):
    idx = sessions('2026-06-01', '2026-06-30')
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6, 'open_unknown': False, 'ma10': 99.5}, index=idx)
    f.loc[idx[3], 'close'] = 99.2                              # below the average: sell at the next open
    f.loc[idx[4], 'open_unknown'] = True
    sig = pd.DataFrame([dict(date=idx[0], side='LONG', state='READY', score=90, close=100., stop=95.)])
    t = simulate(f, sig, exit_rule='ma10')
    assert t.attrs['audit'].reason.tolist() == ['UNKNOWN_TREND_EXIT_OPEN']


def test_the_largest_accepted_distance_is_five_percent():
    assert unknown_opens(row(10.49, 10., 9.8, 9.9, 1000)).item() and not unknown_opens(row(10.54, 10., 9.8, 9.9, 1000)).item()


def test_a_window_with_an_unknown_open_is_not_complete():
    from edge.accuracy import _complete
    idx = sessions('2026-06-01', '2026-06-30')
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6, 'open_unknown': False}, index=idx)
    assert _complete(f, idx)
    f.loc[idx[3], 'open_unknown'] = True
    assert not _complete(f, idx)


def test_the_research_reader_does_not_depend_on_the_cache(feed):
    """get_history() has not adopted DATA04: after a scan it must return the same rows as a fresh download."""
    feed.frame.iloc[:3] = [2.49, 2.49, 2.49, 2.49, 2.23, 0]
    feed.frame.loc['2026-10-22', 'Open'] = 5.3                 # only the rows before the listing are in question
    fresh = data.get_history('0762.HK', '2026-12-23', db_path=feed.db)
    feed.get()
    assert len(data.get_history('0762.HK', '2026-12-23', db_path=feed.db)) == len(fresh) == len(feed.frame)
