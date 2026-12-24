"""HKEX's daily report, stock by stock: reading it, and stopping a scan whose prices contradict it."""
from types import SimpleNamespace

import pandas as pd
import pytest

from edge import data, scanner
from edge.hkex import ReportMismatch, ReportUnavailable, _parse_quotes, disagreement, stock_quotes
from test_phone_page import demo, live, phone  # noqa: F401  (fixtures)

DAY = pd.Timestamp('2026-12-23')
# The layout of the real report of 23 Dec 2026 (rows shortened to what the parser has to survive).
REPORT = """<html><pre>
                              DAILY QUOTATIONS
                                                                   DATE: 23 DEC 2026
<a href="#quotations">QUOTATIONS</a>
10 MOST ACTIVES (DOLLARS)
 CODE  NAME OF STOCK   CUR        TURNOVER ($)      SHARES TRADED    HIGH      LOW

  700 TENCENT          HKD      14,334,497,268           39,753,549  368.00   350.20
63807 JP#HSI  RP2911I HKD     5,221,660,000          163,464,490    0.04     0.01 
-------------------------------------------------------------------------------
                                  <a name = "quotations">QUOTATIONS</a>

 CODE  NAME OF STOCK    CUR PRV.CLO./    ASK/    HIGH/      SHARES TRADED/
                            CLOSING      BID     LOW        TURNOVER ($)

     1 CKH HOLDINGS     HKD   63.50    64.00    64.70            5,137,200
                              64.00    63.95    63.75          329,571,263
     3 HK &amp; CHINA GAS   HKD    7.15     7.215    7.26           16,937,370
                               7.215    7.21     7.145         122,407,505
*    5 HSBC HOLDINGS    HKD  120.90   123.10   124.60           21,077,484
                             123.00   123.00   121.40        2,606,945,745
    33 INTL GENIUS      HKD TRADING SUSPENDED
    34 KOWLOON DEV      HKD    3.675    3.60     -                      -
                               3.675    3.55     -                      -
</font></pre><pre><font size='1'>*  700 TENCENT          HKD  344.60   360.60   368.00           39,753,549
                             360.60   360.40   350.20       14,334,497,268
   701 CNT GROUP        HKD    0.067    0.074     -                      -
                               0.067    N/A      -                      -
  2331 LI NING          HKD   12.50    12.60    12.70            1,000,000
                              12.60    12.58    12.40           12,550,000
-------------------------------------------------------------------------------
"""


def test_reads_the_two_line_rows_of_the_real_layout():
    got = _parse_quotes(REPORT, DAY, [1, 3, 5, 33, 34, 700, 9999])
    assert got[700] == dict(previous=344.6, close=360.6, high=368., low=350.2, volume=39753549., turnover=14334497268.)
    assert (got[3]['close'], got[5]['low'], got[1]['volume']) == (7.215, 121.4, 5137200.)
    assert got[33] is None                                     # suspended
    assert got[34]['volume'] is None and got[34]['close'] == 3.675
    assert 9999 not in got                                     # not in the report: nothing is claimed about it


@pytest.mark.parametrize('text, day', [
    (REPORT, pd.Timestamp('2026-12-22')),                      # another day's report
    (REPORT.replace('PRV.CLO./', 'PREVIOUS'), DAY),            # a new layout
    (REPORT.replace('368.00           39,753,549', '368.00           39.753.549'), DAY),
    (REPORT + REPORT[REPORT.index('*  700'):], DAY)])          # which of the two rows is it?
def test_an_unclear_report_is_not_read(text, day):
    with pytest.raises(ReportUnavailable):
        _parse_quotes(text, day, [700])


def test_the_download_stops_after_the_last_stock_wanted(monkeypatch):
    """The whole file has every trade of the day and is over 4 MB."""
    import requests
    rows = ''.join(f'{c:>6} STOCK            HKD    1.00     1.00     1.00                1,000\n'
                   '                               1.00     1.00     1.00                1,000\n' for c in range(1, 30000))
    body = (REPORT[:REPORT.index('     1 CKH')] + rows).encode()
    sent = []

    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def raise_for_status(self): pass
        def iter_content(self, chunk_size):
            for i in range(0, len(body), chunk_size):
                sent.append(i)
                yield body[i:i + chunk_size]
    monkeypatch.setattr(requests, 'get', lambda *a, **kw: Response())
    assert set(stock_quotes(DAY, [700, 9999])) == {700, 9999}
    assert len(sent) * 4096 < len(body) * .4


@pytest.mark.parametrize('change, wrong', [
    ({}, []), (dict(close=100.1), ['close']), (dict(high=101.1), ['high']), (dict(volume=990), ['volume']),
    (dict(high=100., low=100., volume=0), []),                 # half-day placeholder: only the close is real
    (dict(high=100.2, low=100.2, close=100.2, volume=0), ['close'])])
def test_disagreement_names_the_wrong_fields(change, wrong):
    quote = dict(close=100., high=101., low=99., volume=1000.)
    assert disagreement({**quote, **change}, quote) == wrong


def test_a_stock_that_did_not_trade_cannot_have_a_bar():
    bar = dict(close=100., high=101., low=99., volume=1000.)
    assert disagreement(bar, None) == disagreement(bar, dict(close=100., high=None, low=None, volume=None)) == ['traded']
    assert disagreement({**bar, 'volume': 0}, None) == []


@pytest.fixture
def feeds(monkeypatch):
    """A live scan of three stocks, and an official report that repeats its prices exactly."""
    bars = {t: data.demo(t).round(2).assign(close_raw=lambda f: f.close) for t in ('0005.HK', '0700.HK', '9988.HK', data.BENCHMARK)}
    for f in bars.values():                                    # an earlier dividend: adjusted differs from quoted
        f.loc[f.index[:-1], ['open', 'high', 'low', 'close']] *= .97
    last = {t: f.iloc[-1] for t, f in bars.items()}
    state = SimpleNamespace(bars=bars, asked=[], index=last[data.BENCHMARK].close, quotes={
        int(t[:-3]): dict(previous=1., turnover=1., **{k: float(r[k]) for k in ('close', 'high', 'low', 'volume')})
        for t, r in last.items() if t != data.BENCHMARK})

    def quotes(day, codes):
        state.asked.append((day, len(codes)))
        if isinstance(state.quotes, Exception):
            raise state.quotes
        return state.quotes
    monkeypatch.setattr(scanner, 'get_prices', lambda t, m, r, now: bars[t])
    monkeypatch.setattr(scanner, 'stock_quotes', quotes)
    monkeypatch.setattr(scanner, 'hsi_close', lambda day, previous: state.index)
    state.scan = lambda: scanner.scan_market('live', tickers=[t for t in bars if t != data.BENCHMARK])
    return state


@pytest.mark.official_report
def test_every_stock_is_compared_with_the_official_report(feeds):
    s = feeds.scan()
    assert feeds.asked == [(pd.Timestamp('2026-12-11'), 95)]
    assert s.official == dict(checked=3, close_only=0, differ={}, unread=None) and not s.errors


@pytest.mark.official_report
def test_a_close_that_contradicts_the_official_one_is_not_used(feeds):
    feeds.quotes[700]['close'] *= 1.01
    feeds.quotes[5]['volume'] *= .9
    s = feeds.scan()
    assert '0700.HK' not in s.features and s.stale == ['0700.HK'] and '官方日报不同' in s.errors['0700.HK']
    assert s.official == dict(checked=2, close_only=0, differ={'0005.HK': ['volume']}, unread=None)


@pytest.mark.official_report
def test_a_placeholder_is_only_confirmed_at_the_close(feeds):
    """Codex on PR #23: one price and no volume was reported as "high, low and volume agree too"."""
    f = feeds.bars['0005.HK']
    f.loc[f.index[-1], ['open', 'high', 'low', 'volume']] = [f.close.iloc[-1]] * 3 + [0]
    s = feeds.scan()
    assert s.official == dict(checked=3, close_only=1, differ={}, unread=None)


@pytest.mark.official_report
def test_a_bar_for_a_suspended_stock_is_not_used(feeds):
    feeds.quotes[9988] = None
    assert feeds.scan().stale == ['9988.HK']


@pytest.mark.official_report
def test_a_wrong_index_close_stops_the_scan(feeds, monkeypatch):
    feeds.index += .05
    with pytest.raises(data.StaleDataError, match='官方日报不同'):
        feeds.scan()

    def contradicts(day, previous):                            # yesterday's close in the history is wrong
        raise ReportMismatch('日报前收、涨跌点数或涨跌幅不一致')
    monkeypatch.setattr(scanner, 'hsi_close', contradicts)
    with pytest.raises(data.StaleDataError, match='前收'):
        feeds.scan()


@pytest.mark.official_report
def test_the_scan_does_not_wait_for_a_report_that_is_not_out(feeds):
    feeds.quotes = ReportUnavailable('HTTPError')
    s = feeds.scan()
    assert len(s.features) == 3 and s.official == dict(checked=0, close_only=0, differ={}, unread='HTTPError')


@pytest.mark.parametrize('official, shown', [
    (dict(checked=94, close_only=0, differ={}, unread=None),
     '恒指和 94 只股票的收盘价，和港交所官方日报一致。最高价、最低价和成交量核对了 94 只，也都一致。'),
    (dict(checked=94, close_only=0, differ={'0005.HK': ['high', 'volume']}, unread=None), '1 只有出入：0005.HK（最高价、成交量）。'),
    (dict(checked=94, close_only=94, differ={}, unread=None), '一致。另外 94 只当天数据源没有给成交量，最高、最低价和成交量没法核对。'),
    (dict(checked=94, close_only=4, differ={}, unread=None), '核对了 90 只，也都一致。另外 4 只当天'),
    (dict(checked=0, close_only=0, differ={}, unread='HTTPError'), '港交所官方日报还没出或读不到，这次没核对')])
def test_the_page_says_whether_the_prices_were_checked(live, phone, official, shown):
    live['quality']['official'] = official
    assert shown in phone(live, "go('#about');return seen('v-about')")


def test_the_page_claims_no_check_without_one(live, phone):
    assert '和官方核对' not in phone(live, "go('#about');return seen('v-about')")
