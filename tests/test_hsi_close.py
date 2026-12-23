"""Offline regressions for the failed 2026-12-16 scheduled mobile refresh."""
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import requests

from edge import data, scanner
from edge.calendar import sessions

DAY = pd.Timestamp('2026-12-15')
NOW = '2026-12-16T12:51:46+08:00'
REPORT = """THE STOCK EXCHANGE OF HONG KONG LIMITED
EXCHANGE SQUARE, HONG KONG  TEL: 25221122  DATE: 15 DEC 2026 (TUESDAY)
                                  MARKET HIGHLIGHTS
                                           Today
                                    Morning  Afternoon Prev    Change %change
                                    Closing  Closing
                  HANG SENG INDEX   22056.41 22126.36 22332.37   -206.01  -0.922
"""


def bars():
    idx = sessions('2026-08-03', DAY)
    f = pd.DataFrame(dict(open=22330., high=22400., low=22200., close=22332.369141,
                          volume=1000000.), index=idx)
    f['Adj Close'] = f.close
    # Actual failure shape. Do not combine this high/low with the official close.
    f.loc[DAY] = [21807.98, 22004.60, 21714.37, np.nan, 0, np.nan]
    return f


@pytest.fixture
def feed(monkeypatch, tmp_path):
    state = SimpleNamespace(raw=bars(), report=REPORT, calls=[], db=tmp_path/'bars.sqlite')
    monkeypatch.setattr(data, 'DB', state.db)
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(
        Ticker=lambda _: SimpleNamespace(history=lambda **kw: state.raw.copy())))

    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def raise_for_status(self): pass
        def iter_content(self, chunk_size):
            yield state.report.encode('ascii')

    def fetch(url, **kwargs):
        state.calls.append(url)
        assert kwargs['stream'] and kwargs['timeout'] and not kwargs['allow_redirects']
        if isinstance(state.report, Exception):
            raise state.report
        response = Response()
        response.status_code = getattr(state, 'status', 200)
        return response

    monkeypatch.setattr(requests, 'get', fetch)
    return state


def prices(ticker='^HSI', now=NOW):
    return data.get_prices(ticker, 'live', refresh=True, now=now)


def test_exact_hsi_gap_uses_only_verified_close_without_cache_write(feed):
    result = prices()
    assert list(result) == ['close']
    assert result.index.equals(feed.raw.index)
    assert result.at[DAY, 'close'] == 22126.36
    assert result.attrs['hkex_close_date'] == '2026-12-15'
    assert feed.calls == ['https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261215e.htm']
    with sqlite3.connect(feed.db) as conn:
        for table in ('bars', 'cache_metadata'):
            assert conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0


@pytest.mark.parametrize('report', [
    REPORT.replace('15 DEC', '14 DEC'), REPORT.replace('HANG SENG INDEX', 'HSCEI'),
    REPORT.replace('Afternoon', 'Evening'), REPORT.replace('22332.37', '22333.37'),
    REPORT.replace('-206.01', '+206.01'), REPORT.replace('22126.36', '22056.41'),
    REPORT * 2, 'unavailable', requests.Timeout(),
])
def test_unverifiable_report_blocks_refresh(feed, report):
    feed.report = report
    with pytest.raises(data.StaleDataError, match='HKEX.*2026-12-15'):
        prices()


def test_no_stock_or_research_fallback(feed):
    with pytest.raises(data.StaleDataError, match='missing latest'):
        prices('0700.HK')
    history = data.get_history('^HSI', DAY, refresh=True, db_path=feed.db)
    assert history.index[-1] < DAY and not feed.calls


def test_same_gap_inside_a_later_snapshot(feed):
    nxt = pd.Timestamp('2026-12-16')
    feed.raw.loc[nxt] = [22100, 22500, 21900, 22200, 900000, 22200]
    result = prices(now='2026-12-16T18:40:00+08:00')
    assert list(result) == ['close']
    assert result.at[DAY, 'close'] == 22126.36 and result.at[nxt, 'close'] == 22200
    assert feed.calls[0].endswith('d261215e.htm')


@pytest.mark.parametrize('case', ['multiple', 'future', 'non_session', 'bad_high', 'partial', 'inf'])
def test_other_defects_do_not_trigger_close_recovery(feed, case):
    if case == 'multiple':
        feed.raw = feed.raw.drop(feed.raw.index[-3])
    elif case == 'future':
        feed.raw.loc[DAY + pd.Timedelta(days=1)] = feed.raw.iloc[0]
    elif case == 'non_session':
        feed.raw.loc[pd.Timestamp('2026-12-13')] = feed.raw.iloc[0]
    elif case == 'bad_high':
        feed.raw.loc[DAY, ['close', 'Adj Close']] = 22126.36
    elif case == 'partial':
        feed.raw.loc[DAY, 'close'] = 22126.36
    else:
        feed.raw.loc[DAY, ['close', 'Adj Close']] = np.inf
    with pytest.raises(ValueError):
        prices()
    assert not feed.calls


def test_older_incomplete_cache_is_refetched(feed):
    feed.raw.loc[DAY] = feed.raw.iloc[0]
    prices()
    with sqlite3.connect(feed.db) as conn:
        conn.execute("DELETE FROM bars WHERE date='2026-12-08'")
    feed.raw.loc[DAY] = bars().loc[DAY]
    result = data.get_prices('^HSI', 'live', now=NOW)
    assert result.index.equals(feed.raw.index) and result.at[DAY, 'close'] == 22126.36


def test_concurrent_newer_cache_still_wins_during_hkex_check(feed, monkeypatch):
    def concurrent(day, previous):
        with sqlite3.connect(feed.db) as conn:
            conn.execute("INSERT INTO bars (ticker,date,close) VALUES ('^HSI','2026-12-16',22200)")
        return 22126.36
    monkeypatch.setattr(data, 'hsi_close', concurrent)
    with pytest.raises(ValueError, match='较新缓存'):
        prices()


def test_absent_row_can_be_verified_and_normal_yahoo_stays_unchanged(feed):
    feed.raw = feed.raw.iloc[:-1]
    assert prices().at[DAY, 'close'] == 22126.36
    feed.raw.loc[DAY] = feed.raw.iloc[0]
    result = prices()
    assert result.attrs['source'] == 'yfinance' and 'open' in result
    assert len(feed.calls) == 1


def test_scan_cleans_one_common_benchmark_and_preserves_features(monkeypatch):
    from edge import strategy
    bench = data.demo('^HSI')
    tickers = ['0700.HK', '9988.HK']
    expected = {t: strategy.features(data.demo(t), bench) for t in tickers}
    calls = []
    original = strategy.clean

    def count(f):
        if f.equals(bench):
            calls.append(f)
        return original(f)

    monkeypatch.setattr(scanner, 'clean', count)
    monkeypatch.setattr(strategy, 'clean', count)
    result = scanner.scan_market('demo', tickers)
    assert len(calls) == 1
    for ticker in tickers:
        pd.testing.assert_frame_equal(result.features[ticker], expected[ticker], check_exact=True)
        pd.testing.assert_frame_equal(result.signals[ticker], strategy.signals(expected[ticker]), check_exact=True)


def test_official_close_drives_both_rs_horizons_and_source_label(feed, monkeypatch):
    import build_site
    close_only = prices()
    stock = bars().drop(columns='Adj Close')
    stock.loc[DAY] = stock.iloc[0]
    monkeypatch.setattr(scanner, 'get_prices',
                        lambda t, *args, **kw: close_only if t == '^HSI' else stock)
    result = scanner.scan_market('live', ['0700.HK'])
    for n in (20, 60):
        assert result.features['0700.HK'][f'rs{n}'].iloc[-1] == pytest.approx(1 - 22126.36 / 22332.3691)
    assert result.hkex_close_date == '2026-12-15'
    assert '2026-12-15 恒指收盘取自港交所日报' in result.source
    monkeypatch.setattr(build_site, 'scan_market', lambda *a, **kw: result)
    payload = build_site.build('live', True, reps=1)
    assert payload['meta']['source'] == result.source
    assert payload['quality']['hkex_close_date'] == result.hkex_close_date
    assert build_site.release_problem(payload) is None


def test_redirect_body_is_never_treated_as_an_official_report(feed):
    feed.status = 302
    with pytest.raises(data.StaleDataError, match='响应状态异常'):
        prices()
