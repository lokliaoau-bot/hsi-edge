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
        return Response()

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
