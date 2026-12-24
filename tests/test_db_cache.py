"""Price cache (data/prices.sqlite): exact values, damaged content, concurrent first runs, crash safety."""
import sqlite3
import sys
import threading
import time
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


def test_two_first_runs_can_upgrade_the_same_old_cache(tmp_path):
    """A second process that looks at the table while the first is still adding a column must not add it again."""
    db = tmp_path / 'old.sqlite'
    execute(db, 'CREATE TABLE bars (ticker TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, PRIMARY KEY(ticker,date))')
    execute(db, 'CREATE TABLE cache_metadata (ticker TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, source TEXT NOT NULL, basis TEXT NOT NULL)')
    first = sqlite3.connect(db)
    first.execute('BEGIN IMMEDIATE')
    first.execute('ALTER TABLE bars ADD COLUMN adj_close REAL')
    problems = []

    def second():
        conn = sqlite3.connect(db, timeout=15)
        try:
            data._ensure_schema(conn)
        except sqlite3.Error as exc:
            problems.append(str(exc))
        finally:
            conn.close()

    other = threading.Thread(target=second)
    other.start()
    time.sleep(.5)                                          # it is now waiting for the first one's lock
    first.commit()
    first.close()
    other.join(20)
    assert not other.is_alive() and problems == []
    assert [r[1] for r in execute(db, 'PRAGMA table_info(bars)')].count('adj_close') == 1


def test_schema_version_is_recorded_and_rows_survive_the_upgrade(feed):
    prices(feed)
    assert execute(feed.db, 'PRAGMA user_version') == [(data.SCHEMA_VERSION,)]
    execute(feed.db, 'PRAGMA user_version=0')               # a cache written before the version existed
    prices(feed)
    assert len(feed.calls) == 1 and execute(feed.db, 'PRAGMA user_version') == [(data.SCHEMA_VERSION,)]
