"""Price cache (data/prices.sqlite): exact values, damaged content, concurrent first runs, crash safety."""
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from edge import data
from edge.calendar import sessions

NOW = '2026-12-23T18:00:00+08:00'
DAY = '2026-12-23'
T = '0700.HK'


def daily(end=DAY):
    idx = sessions('2026-06-01', end)
    close = 100. + np.arange(len(idx)) / 7
    return pd.DataFrame({'Open': close - .1, 'High': close + .5, 'Low': close - .5, 'Close': close,
                         'Adj Close': close * .99, 'Volume': 2_000_000 + np.arange(len(idx))}, index=idx)


@pytest.fixture
def feed(monkeypatch, tmp_path):
    state = SimpleNamespace(frame=daily(), calls=[], db=tmp_path / 'prices.sqlite')

    def history(ticker, **kw):
        state.calls.append(ticker)
        if isinstance(state.frame, Exception):
            raise state.frame
        return state.frame.copy()

    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(
        Ticker=lambda t: SimpleNamespace(history=lambda **kw: history(t, **kw))))
    return state


def prices(feed, ticker=T, refresh=False):
    return data.get_prices(ticker, 'live', refresh, now=NOW, db_path=feed.db)


def execute(db, sql, *args):
    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


@pytest.mark.parametrize('kind', ['plain', 'float32', 'text'])
def test_stored_rows_are_exactly_the_provider_values(feed, kind):
    if kind == 'float32':
        feed.frame = feed.frame.astype({c: 'float32' for c in ('Open', 'High', 'Low', 'Close', 'Adj Close')})
    elif kind == 'text':
        feed.frame = feed.frame.astype(str)
    prices(feed)
    expected = [(T, d.date().isoformat(), *(float(r[c]) for c in ('Open', 'High', 'Low', 'Close', 'Volume', 'Adj Close')))
                for d, r in feed.frame.iterrows()]
    assert execute(feed.db, 'SELECT ticker,date,open,high,low,close,volume,adj_close FROM bars ORDER BY date') == expected


@pytest.mark.parametrize('damage', ['close=-1', 'close=NULL', "close='abc'", 'high=low/2', 'volume=-5', 'adj_close=NULL'])
def test_a_damaged_cached_row_is_refetched_not_dropped(feed, damage):
    first = prices(feed)
    execute(feed.db, f"UPDATE bars SET {damage} WHERE date='2026-11-20'")
    second = prices(feed)
    assert len(feed.calls) == 2
    pd.testing.assert_frame_equal(first, second)
    prices(feed)
    assert len(feed.calls) == 2                             # repaired, so the cache serves again


def test_a_damaged_cached_row_never_hides_a_failed_download(feed):
    prices(feed)
    execute(feed.db, "UPDATE bars SET close=-1 WHERE date='2026-11-20'")
    feed.frame = TimeoutError('offline')
    with pytest.raises(TimeoutError):
        prices(feed)
