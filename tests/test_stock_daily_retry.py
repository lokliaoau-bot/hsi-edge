"""Regression for the 2026-12-24 03:20 HKT all-stock daily-data outage."""
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from edge import data, scanner
from edge.calendar import sessions
from build_site import release_problem

DAY = pd.Timestamp('2026-12-23')
NOW = '2026-12-24T03:20:00+08:00'


def daily():
    idx = sessions('2026-06-01', DAY)
    close = 100. + np.arange(len(idx)) / 10
    return pd.DataFrame({'open': close - .1, 'high': close + .5, 'low': close - .5,
                         'close': close, 'adj close': close * .99,
                         'volume': 2000000 + np.arange(len(idx))}, index=idx)


@pytest.fixture
def feed(monkeypatch, tmp_path):
    full = daily()
    state = SimpleNamespace(long=full.iloc[:-1], short=full.loc['2026-12-02':],
                            calls=[], db=tmp_path/'prices.sqlite')

    def history(ticker, **kw):
        state.calls.append((ticker, kw))
        result = state.long if kw['start'] == '2020-01-01' else state.short
        if isinstance(result, Exception):
            raise result
        # Simulate the provider's returned response exactly, including bad rows.
        return result.copy()

    monkeypatch.setattr(data, 'DB', state.db)
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(
        Ticker=lambda t: SimpleNamespace(history=lambda **kw: history(t, **kw))))
    return state


def prices(feed, **kw):
    return data.get_prices('0700.HK', 'live', refresh=True, now=NOW, db_path=feed.db, **kw)


@pytest.mark.parametrize('shape', ['absent', 'blank', 'two_missing'])
def test_all_stock_daily_gap_uses_only_genuine_yahoo_daily_rows(feed, shape):
    full = daily()
    if shape == 'blank':
        feed.long = full.copy()
        feed.long.loc[DAY, ['close', 'adj close']] = np.nan
    elif shape == 'two_missing':
        feed.long = full.iloc[:-2]
    result = prices(feed)
    expected = data.clean(data.adjust_dividends(full))
    pd.testing.assert_frame_equal(result, expected, check_dtype=False)
    assert len(feed.calls) == 2
    for _, call in feed.calls:
        assert call['end'] == '2026-12-24' and call['interval'] == '1d'
        assert not call['auto_adjust'] and not call['actions']
    assert feed.calls[1][1]['start'] == '2026-12-02'
    assert result.attrs['daily_retry'][-1] == '2026-12-23'
    with sqlite3.connect(feed.db) as conn:
        assert conn.execute("SELECT close, adj_close FROM bars WHERE date='2026-12-23'").fetchone() == (
            full.close.iloc[-1], full['adj close'].iloc[-1])


@pytest.mark.parametrize('problem', ['still_missing', 'different_close', 'different_adjustment',
    'different_volume', 'missing_overlap', 'partial_latest', 'bad_latest', 'future',
    'non_session', 'duplicate'])
def test_unverified_retry_stays_stale_and_does_not_write_cache(feed, problem):
    f = feed.short.copy()
    if problem == 'still_missing':
        f = f.iloc[:-1]
    elif problem == 'different_close':
        f.loc[f.index[-2], 'close'] += .1
    elif problem == 'different_adjustment':
        f.loc[f.index[-2], 'adj close'] *= .97
    elif problem == 'different_volume':
        f.loc[f.index[-2], 'volume'] += 1
    elif problem == 'missing_overlap':
        f = f.drop(f.index[-2])
    elif problem == 'partial_latest':
        f.loc[DAY, 'adj close'] = np.nan
    elif problem == 'bad_latest':
        f.loc[DAY, 'high'] = 1.
    elif problem == 'future':
        f.loc[pd.Timestamp('2026-12-24')] = f.iloc[-1]
    elif problem == 'non_session':
        f.loc[pd.Timestamp('2026-12-20')] = f.iloc[-1]
    elif problem == 'duplicate':
        f = pd.concat([f, f.tail(1)])
    feed.short = f
    with pytest.raises(data.StaleDataError, match='missing latest.*短区间重取未通过'):
        prices(feed)
    assert len(feed.calls) == 2
    with sqlite3.connect(feed.db) as conn:
        assert conn.execute('SELECT COUNT(*) FROM bars').fetchone()[0] == 0


def test_known_bad_primary_bar_is_not_replaced(feed):
    feed.long = daily()
    feed.long.loc[DAY, 'high'] = 1.
    with pytest.raises(data.StaleDataError, match='missing latest'):
        prices(feed)
    assert len(feed.calls) == 1


def test_complete_snapshot_does_not_retry(feed):
    feed.long = daily()
    assert prices(feed).index[-1] == DAY
    assert len(feed.calls) == 1


def test_research_download_is_unchanged(feed):
    result = data.get_history('0700.HK', DAY, refresh=True, db_path=feed.db)
    assert result.index[-1] < DAY and len(feed.calls) == 1
    assert not feed.db.exists()


@pytest.mark.parametrize('upstream_recovers', [True, False])
def test_live_scan_release_gate_requires_real_latest_bars(feed, monkeypatch, upstream_recovers):
    # Exercise scanner's real default loader for four stocks; benchmark is real-shaped fixture.
    original = scanner.get_prices
    def get_prices(t, mode, refresh, *, now, **_):
        if t == data.BENCHMARK:
            return data.clean(data.adjust_dividends(daily()))
        return original(t, mode, refresh, now=NOW, db_path=feed.db)
    monkeypatch.setattr(scanner, 'get_prices', get_prices)
    tickers = ['0700.HK', '0005.HK', '9988.HK', '3690.HK']
    if not upstream_recovers:
        feed.short = feed.short.iloc[:-1]
    scan = scanner.scan_market('live', tickers=tickers, refresh=True)
    q = dict(covered=len(scan.features), stale=scan.stale, failed=scan.failed)
    problem = release_problem(dict(meta=dict(mode='live', data_date=str(DAY.date())), quality=q))
    if upstream_recovers:
        assert set(scan.features) == set(tickers) and not scan.stale and not scan.failed
        assert all(f.index[-1] == DAY for f in scan.features.values())
        assert problem is None
    else:
        assert set(scan.stale) == set(tickers) and not scan.features
        assert problem
    assert len(feed.calls) == 2 * len(tickers)


# ---- Review of PR #21 (2026-12-24): a recovered day must prove that the stock traded ----
def rows(day, **changes):
    """Full history up to `day`, with the last row changed; Yahoo's placeholder is flat with volume 0."""
    idx = sessions('2026-06-01', day)
    close = 100. + np.arange(len(idx)) / 10
    f = pd.DataFrame({'open': close - .1, 'high': close + .5, 'low': close - .5, 'close': close,
                      'adj close': close, 'volume': 2000000 + np.arange(len(idx))}, index=idx)
    for column, value in changes.items():
        f.loc[f.index[-1], column] = value
    return f


def flat(price):
    return dict(open=price, high=price, low=price, close=price, **{'adj close': price}, volume=0)


def recover(feed, day, **changes):
    full = rows(day, **changes)
    feed.long, feed.short = full.iloc[:-1], full.loc[pd.Timestamp(day) - pd.Timedelta(days=21):]
    next_day = pd.Timestamp(day) + pd.Timedelta(days=1)
    return data.get_prices('0700.HK', 'live', True, now=f'{next_day.date()}T03:20:00+08:00', db_path=feed.db)


PREVIOUS = rows(DAY).close.iloc[-2]
EVE_PREVIOUS = rows('2026-12-24').close.iloc[-2]


@pytest.mark.parametrize('day, changes', [
    (DAY, flat(PREVIOUS)),                 # full session, unchanged: no quote yet, or suspended
    (DAY, flat(PREVIOUS + 1)),             # full session, moved: the open/high/low would be an estimate
    (DAY, dict(volume=0)),                 # real-looking prices, but nothing traded
    (DAY, dict(volume=np.nan)),
    ('2026-12-24', flat(EVE_PREVIOUS)),    # half-day, unchanged: cannot be told from a suspension
])
def test_a_recovered_day_without_volume_is_not_a_real_bar(feed, day, changes):
    with pytest.raises(data.StaleDataError, match='missing latest.*短区间重取未通过'):
        recover(feed, day, **changes)
    with sqlite3.connect(feed.db) as conn:
        assert conn.execute('SELECT COUNT(*) FROM bars').fetchone()[0] == 0


def test_a_half_day_close_that_moved_is_recovered(feed):
    """Yahoo never has volume for a half-day, so the moved close is all the proof there can be."""
    f = recover(feed, '2026-12-24', **flat(EVE_PREVIOUS + 1))
    assert f.index[-1] == pd.Timestamp('2026-12-24') and f.close.iloc[-1] == EVE_PREVIOUS + 1
    assert f.attrs['daily_retry'] == ['2026-12-24']


@pytest.mark.parametrize('missing, accepted', [(5, True), (6, False)])
def test_at_most_five_trailing_sessions_are_recovered(feed, missing, accepted):
    feed.long = daily().iloc[:-missing]
    if accepted:
        assert prices(feed).index[-1] == DAY
    else:
        with pytest.raises(data.StaleDataError, match='最新日线缺口太长'):
            prices(feed)
        assert len(feed.calls) == 1


@pytest.mark.parametrize('back', [2, 3, 4, 8])
def test_every_overlapping_day_must_agree(feed, back):
    feed.short = feed.short.copy()
    feed.short.iloc[-back, feed.short.columns.get_loc('close')] += .01
    with pytest.raises(data.StaleDataError, match='不一致'):
        prices(feed)


@pytest.mark.parametrize('back', [3, 4])    # the day right before the gap would simply be part of the gap
def test_the_days_before_the_gap_must_all_be_known(feed, back):
    feed.long = daily().iloc[:-1].drop(daily().index[-back])
    with pytest.raises(data.StaleDataError):
        prices(feed)


def test_a_dropped_connection_in_the_second_request_uses_the_scan_retries(feed, monkeypatch):
    """A timeout is not an answer. It must reach scan_market's retry loop, and nothing may be cached."""
    good = feed.short
    feed.short = TimeoutError('offline')
    with pytest.raises(TimeoutError):
        prices(feed)
    with sqlite3.connect(feed.db) as conn:
        assert conn.execute('SELECT COUNT(*) FROM bars').fetchone()[0] == 0
    original, waits = scanner.get_prices, []

    def get_prices(t, mode, refresh, *, now, **_):
        if t == data.BENCHMARK:
            return data.clean(data.adjust_dividends(daily()))
        return original(t, mode, refresh, now=NOW, db_path=feed.db)

    def reconnect(seconds):
        waits.append(seconds)
        feed.short = good
    monkeypatch.setattr(scanner, 'get_prices', get_prices)
    monkeypatch.setattr(scanner.time, 'sleep', reconnect)
    scan = scanner.scan_market('live', tickers=['0700.HK'], refresh=True)
    assert len(waits) == 1 and not scan.stale and scan.features['0700.HK'].index[-1] == DAY
