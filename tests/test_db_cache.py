"""Price cache (data/prices.sqlite): exact values, damaged content, concurrent first runs, crash safety."""
import sqlite3
import subprocess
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


def daily(end=DAY, start='2026-06-01'):
    idx = sessions(start, end)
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


def cut_short(path):
    raw = path.read_bytes()
    path.write_bytes(raw[:len(raw) * 6 // 10])


def lose_pages(path):
    raw = bytearray(path.read_bytes())
    raw[4096 * 3:4096 * 6] = bytes(4096 * 3)
    path.write_bytes(raw)


def not_a_database(path):
    path.write_bytes(b'not a database' * 500)


@pytest.mark.parametrize('refresh', [False, True])
@pytest.mark.parametrize('damage', [cut_short, lose_pages, not_a_database])
def test_a_damaged_cache_file_is_set_aside_and_refetched(feed, caplog, damage, refresh):
    first = prices(feed)
    damage(feed.db)
    (feed.db.parent / 'prices.sqlite-journal').write_bytes(b'left over')
    second = prices(feed, refresh=refresh)
    assert len(feed.calls) == 2
    pd.testing.assert_frame_equal(first, second)
    assert (feed.db.parent / 'prices.damaged.sqlite').is_file() and '已损坏' in caplog.text
    assert not (feed.db.parent / 'prices.sqlite-journal').exists()
    assert execute(feed.db, 'PRAGMA integrity_check') == [('ok',)]
    prices(feed)
    assert len(feed.calls) == 2                             # the new cache works


def test_a_damaged_cache_file_never_hides_a_failed_download(feed):
    prices(feed)
    cut_short(feed.db)
    feed.frame = TimeoutError('offline')
    with pytest.raises(TimeoutError):
        prices(feed)


def test_a_locked_cache_is_not_treated_as_damaged(feed, monkeypatch):
    prices(feed)
    connect = sqlite3.connect
    monkeypatch.setattr(data.sqlite3, 'connect', lambda path, timeout: connect(path, timeout=.05))
    holder = connect(feed.db)
    holder.execute('BEGIN EXCLUSIVE')
    try:
        with pytest.raises(sqlite3.OperationalError, match='locked'):
            prices(feed, refresh=True)
    finally:
        holder.close()
    monkeypatch.undo()
    assert not (feed.db.parent / 'prices.damaged.sqlite').exists()
    assert len(execute(feed.db, 'SELECT date FROM bars')) == len(feed.frame)


@pytest.mark.parametrize('trouble', ['full', 'read-only', 'no folder'])
def test_a_cache_that_cannot_be_written_does_not_stop_the_scan(feed, monkeypatch, caplog, trouble):
    """Prices that had arrived were thrown away: with a full disk 71 of 95 stocks counted as missing, and a read-only
    folder was reported as a lost connection."""
    prices(feed)
    before = execute(feed.db, 'SELECT * FROM bars ORDER BY date')
    connect = sqlite3.connect

    def limited(path, **kw):
        if path == ':memory:':
            return connect(path, **kw)
        conn = connect(path.as_uri() + '?mode=ro', uri=True, **kw) if trouble == 'read-only' else connect(path, **kw)
        if trouble == 'full':
            conn.execute(f"PRAGMA max_page_count={conn.execute('PRAGMA page_count').fetchone()[0]}")
        return conn
    monkeypatch.setattr(data.sqlite3, 'connect', limited)
    if trouble == 'no folder':
        feed.db = feed.db.parent / 'gone' / 'prices.sqlite'
    else:
        assert len(prices(feed)) == len(feed.frame) and len(feed.calls) == 1          # what is stored can still be read
    feed.frame = daily(start='2023-01-02')                          # does not fit any more
    got = prices(feed, refresh=True)
    assert len(got) == len(feed.frame) and '写不进去' in caplog.text
    monkeypatch.undo()
    if trouble != 'no folder':
        assert execute(feed.db, 'SELECT * FROM bars ORDER BY date') == before


def test_a_damaged_cache_that_cannot_be_moved_says_what_to_do(feed, monkeypatch):
    not_a_database(feed.db)
    monkeypatch.setattr(data.os, 'replace', lambda *a: (_ for _ in ()).throw(PermissionError('in use')))
    with pytest.raises(ValueError, match='已损坏.*关闭其他正在运行的扫描'):
        prices(feed)
    assert not feed.calls


def test_a_cache_already_replaced_by_another_scan_is_kept(feed):
    prices(feed)
    not_a_database(feed.db)
    damaged = data._file_id(feed.db)
    prices(feed)                                            # the other scan: moved it and built a new one
    data._set_aside(feed.db, damaged, sqlite3.DatabaseError('file is not a database'))
    assert len(execute(feed.db, 'SELECT date FROM bars')) == len(feed.frame)


def test_two_scans_that_find_the_same_damage_never_move_the_rebuilt_cache(feed, monkeypatch):
    """Codex on PR #22: B has checked that the file is still the damaged one and pauses; A sets it aside and builds
    a new cache; B goes on. B must not move A's good file."""
    prices(feed)
    not_a_database(feed.db)
    unlink, others = data.Path.unlink, []

    def pause(self, missing_ok=False):
        if not others and threading.current_thread() is threading.main_thread():
            others.append(threading.Thread(target=prices, args=(feed,)))
            others[0].start()
            others[0].join(.5)                              # without a lock, A is finished by now (it needs about 0.03 s)
        unlink(self, missing_ok=missing_ok)
    monkeypatch.setattr(data.Path, 'unlink', pause)
    data._set_aside(feed.db, data._file_id(feed.db), sqlite3.DatabaseError('file is not a database'))
    others[0].join(20)
    assert not others[0].is_alive()
    assert len(execute(feed.db, 'SELECT date FROM bars')) == len(feed.frame)
    assert (feed.db.parent / 'prices.damaged.sqlite').read_bytes().startswith(b'not a database')


def test_a_crash_in_the_middle_of_a_write_keeps_the_previous_snapshot(feed):
    """The process dies after the old rows were deleted and half of the new ones written to disk."""
    prices(feed)
    before = execute(feed.db, 'SELECT * FROM bars ORDER BY date')
    code = f'''
import os, sqlite3, sys, types
sys.path[:0] = [{str(data.ROOT)!r}, {str(data.ROOT / 'tests')!r}]
from edge import data
import test_db_cache as t
connect, rows = sqlite3.connect, data._rows
def small_memory(*a, **k):
    conn = connect(*a, **k); conn.execute('PRAGMA cache_size=1'); return conn   # spill to the file at once
def dies(*a):
    whole = rows(*a); yield from whole[:len(whole) // 2]; os._exit(9)
sqlite3.connect, data._rows = small_memory, dies
frame = t.daily().assign(Volume=1)
sys.modules['yfinance'] = types.SimpleNamespace(Ticker=lambda s: types.SimpleNamespace(history=lambda **k: frame))
data.get_prices(t.T, 'live', True, now=t.NOW, db_path={str(feed.db)!r})
'''
    assert subprocess.run([sys.executable, '-W', 'ignore', '-c', code], timeout=120).returncode == 9
    assert (feed.db.parent / 'prices.sqlite-journal').is_file()      # the write really was interrupted
    assert execute(feed.db, 'SELECT * FROM bars ORDER BY date') == before
    prices(feed)
    assert len(feed.calls) == 1                                       # and it is still served
