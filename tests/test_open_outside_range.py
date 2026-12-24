"""Yahoo's opening price is sometimes outside the day's own range. One wrong field must not cost a stock 61 sessions."""
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from edge import data
from edge.calendar import sessions
from edge.data import repair_opens
from edge.scanner import exclusion_reason
from edge.strategy import features_from_closes

FIELDS = ['open', 'high', 'low', 'close', 'volume']
# Real rows: Yahoo's daily bar, and the first open and range of Yahoo's hourly bars of that day.
REAL = {('0762.HK', '2026-10-22'): ((5.37, 5.36, 5.245, 5.265, 24404701), 5.36),
        ('1044.HK', '2026-09-28'): ((19.71, 20., 19.77, 19.84, 2901500), 19.77),
        ('0316.HK', '2026-10-26'): ((149.1, 153.7, 150.6, 153.1, 476368), 150.6),
        ('3692.HK', '2025-11-19'): ((38.02, 39.44, 38.52, 38.84, 6147224), 38.52)}


def row(*values):
    return pd.DataFrame([values], columns=FIELDS, index=[pd.Timestamp('2026-10-22')])


@pytest.mark.parametrize('bar, opened', REAL.values())
def test_only_the_open_changes_and_only_to_the_edge_of_the_range(bar, opened):
    got = repair_opens(row(*bar)).iloc[0]
    assert tuple(got) == (opened, *bar[1:])


@pytest.mark.parametrize('bar', [
    (10., 10.5, 9.8, 10.2, 1000),                  # nothing wrong
    (12., 11., 10., 10.5, 1000),                   # 9% outside: not a slip in one field
    (10.1, 10., 9.8, 9.7, 1000),                   # the close is outside too
    (10.1, 10., 9.8, 9.9, 0),                      # no trade
    (np.nan, 10., 9.8, 9.9, 1000)])
def test_every_other_row_is_left_alone(bar):
    pd.testing.assert_frame_equal(repair_opens(row(*bar)), row(*bar))


@pytest.fixture
def feed(monkeypatch, tmp_path):
    """Yahoo's answer for 0762.HK with the real row of 22 Oct 2026, 43 sessions before the last bar."""
    idx = sessions('2026-01-02', '2026-12-23')
    close = 5.3 + np.sin(np.arange(len(idx))) / 20
    frame = pd.DataFrame({'Open': close, 'High': close + .05, 'Low': close - .05, 'Close': close,
                          'Adj Close': close * .98, 'Volume': 2e7}, index=idx)
    (o, h, l, c, v), _ = REAL['0762.HK', '2026-10-22']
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
    assert day.open == day.high and day.close_raw == 5.265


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
    assert f.index[-1] == pd.Timestamp('2026-12-23') and f.open.iloc[-1] == f.high.iloc[-1] and feed.calls == 1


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
