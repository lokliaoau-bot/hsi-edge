"""HKEX's daily report, stock by stock: reading it, and stopping a scan whose prices contradict it."""
from types import SimpleNamespace

import pandas as pd
import pytest

import build_site
from edge import data, hkex, scanner
from edge.hkex import ReportUnavailable, _parse_quotes, disagreement, stock_quotes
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
    35 FE CONSORT INTL  HKD TRADING HALTED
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
    got = _parse_quotes(REPORT, DAY, [1, 3, 5, 33, 34, 35, 700, 9999])
    assert got[700] == dict(previous=344.6, close=360.6, high=368., low=350.2, volume=39753549., turnover=14334497268.)
    assert (got[3]['close'], got[5]['low'], got[1]['volume']) == (7.215, 121.4, 5137200.)
    assert got[33] is None and got[35] is None                 # suspended, halted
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
    for last in range(1200, 1240):                             # wherever a 4 KB piece happens to end; reading stops there
        assert last in stock_quotes(DAY, [700, last])


@pytest.mark.parametrize('junk', ['<' * 100_000, '1 x' + ' ' * 30_000 + 'y', '1 x' + ' HKD' * 25_000, '1 ' + 'x' * 100_000])
def test_a_broken_report_is_refused_quickly(junk):
    import time
    start = time.process_time()                                # its own work: another program on the machine does not count
    assert _parse_quotes(REPORT[:REPORT.index('PRV.CLO./') + 9] + '\n' + junk + '\n', DAY, [1]) == {}
    assert time.process_time() - start < 1


def test_a_server_that_trickles_does_not_stop_the_scan(monkeypatch):
    """No single wait is long, so the timeouts of `requests` never fire: the try as a whole must end."""
    import threading
    import time

    import requests
    asked, over = [], threading.Event()

    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def raise_for_status(self): pass
        def iter_content(self, chunk_size):
            asked.append(1)
            while not over.wait(.05):            # not time.sleep: other tests replace it, and this thread may outlive the test
                yield b'x'
    monkeypatch.setattr(requests, 'get', lambda *a, **kw: Response())
    monkeypatch.setattr(hkex, 'LIMIT', .2, raising=False)
    monkeypatch.setattr(hkex, 'PAUSE', 0)
    start = time.monotonic()
    with pytest.raises(ReportUnavailable, match='还没下载完'):
        hkex.hsi_close(DAY)
    over.set()
    assert time.monotonic() - start < 5 and len(asked) == hkex.TRIES      # asked again, like after a dropped connection


@pytest.mark.parametrize('change, wrong', [
    ({}, []), (dict(close=100.1), ['close']), (dict(high=101.1), ['high']), (dict(volume=980), ['volume']),
    (dict(volume=995), []),                                    # a late trade report
    (dict(high=100., low=100., volume=0), ['high', 'low', 'volume'])])
def test_disagreement_names_the_wrong_fields(change, wrong):
    quote = dict(close=100., high=101., low=99., volume=1000.)
    assert disagreement({**quote, **change}, quote) == wrong


@pytest.mark.parametrize('close, wrong', [(100., []), (100.2, ['close'])])
def test_a_half_day_placeholder_is_compared_at_the_close_only(close, wrong):
    bar = dict(close=close, high=close, low=close, volume=0)
    assert disagreement(bar, dict(close=100., high=101., low=99., volume=1000.), half_day=True) == wrong


@pytest.mark.parametrize('old, new', [
    ('360.60   360.40   350.20', '-        360.40   350.20'), ('360.60   360.40   350.20', '0.00     360.40   350.20'),
    ('360.60   360.40   350.20', '360.60   360.40   370.20')])
def test_a_row_without_usable_prices_confirms_nothing(old, new):
    assert 700 not in _parse_quotes(REPORT.replace(old, new), DAY, [700])


@pytest.mark.parametrize('word', ['NaN', 'Infinity', '1e5', '-3.2'])
def test_only_plain_numbers_are_read(word):
    """Codex on PR #23: float("NaN") passed, and a comparison with it found no difference."""
    with pytest.raises(ReportUnavailable):
        _parse_quotes(REPORT.replace('360.60   360.40   350.20', f'{word}   360.40   350.20'), DAY, [700])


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
        int(t[:-3]): dict(previous=round(bars[t].close_raw.iloc[-2] * .97, 2), turnover=1., **{k: float(r[k]) for k in ('close', 'high', 'low', 'volume')})
        for t, r in last.items() if t != data.BENCHMARK})

    def quotes(day, codes):
        state.asked.append((day, len(codes)))
        if isinstance(state.quotes, Exception):
            raise state.quotes
        return state.quotes
    monkeypatch.setattr(scanner, 'get_prices', lambda t, m, r, **_: bars[t])
    monkeypatch.setattr(scanner, 'stock_quotes', quotes)
    monkeypatch.setattr(scanner, 'hsi_close', lambda day: state.index)
    state.scan = lambda: scanner.scan_market('live', tickers=[t for t in bars if t != data.BENCHMARK])
    return state


@pytest.mark.official_report
def test_every_stock_is_compared_with_the_official_report(feeds):
    s = feeds.scan()
    assert feeds.asked == [(pd.Timestamp('2026-12-11'), 95)]
    assert s.official == dict(checked=3, close_only=0, unread=None) and not s.errors


@pytest.mark.official_report
def test_a_close_that_contradicts_the_official_one_is_not_used(feeds):
    feeds.quotes[700]['close'] *= 1.01
    s = feeds.scan()
    assert '0700.HK' not in s.features and s.stale == ['0700.HK'] and '官方日报不同' in s.errors['0700.HK']
    assert s.official == dict(checked=2, close_only=0, unread=None)


@pytest.mark.official_report
@pytest.mark.parametrize('field, factor', [('high', 1.2), ('low', .9), ('volume', 1.1)])
def test_nothing_the_official_report_contradicts_goes_into_a_signal(feeds, field, factor):
    """Codex on PR #23: a high of 120 against the official 103 was only counted, and then used for the range and the stop."""
    feeds.quotes[700][field] /= factor
    s = feeds.scan()
    assert '0700.HK' not in s.features and s.stale == ['0700.HK'] and '官方日报不同' in s.errors['0700.HK']
    assert s.official['checked'] == 2


@pytest.mark.official_report
def test_more_than_two_contradicted_stocks_stop_the_release(feeds):
    for code in feeds.quotes:
        feeds.quotes[code]['high'] *= 1.1
    s = feeds.scan()
    quality = dict(covered=92, stale=s.stale, failed=s.failed, no_volume=s.no_volume)
    assert len(s.stale) == 3
    assert '无法确认' in build_site.release_problem(dict(meta=dict(mode='live', data_date=str(s.date.date())), quality=quality))


def flat(f, price):
    f.loc[f.index[-1], ['open', 'high', 'low', 'close', 'close_raw', 'volume']] = [price] * 5 + [0]


@pytest.mark.official_report
@pytest.mark.parametrize('half_day', [True, False])
def test_a_placeholder_is_only_confirmed_at_the_close(feeds, monkeypatch, half_day):
    """One price without a volume: on a half-day the close can still be confirmed; on a full day the volume was lost."""
    f = feeds.bars['0005.HK']
    flat(f, f.close.iloc[-1])
    monkeypatch.setattr(scanner, 'half_days', lambda: pd.DatetimeIndex([f.index[-1]] if half_day else []))
    s = feeds.scan()
    assert s.stale == ([] if half_day else ['0005.HK']) and ('0005.HK' in s.features) is half_day
    assert s.official == dict(checked=3 if half_day else 2, close_only=int(half_day), unread=None)


@pytest.mark.official_report
def test_a_bar_for_a_suspended_stock_is_not_used(feeds):
    feeds.quotes[9988] = None
    assert feeds.scan().stale == ['9988.HK']


@pytest.mark.official_report
def test_a_stock_suspended_in_both_sources_is_not_counted_as_confirmed(feeds):
    f = feeds.bars['9988.HK']
    flat(f, f.close_raw.iloc[-2])
    feeds.quotes[9988] = None
    s = feeds.scan()
    assert not s.stale and '疑似停牌' in s.errors['9988.HK'] and s.official['checked'] == 2


@pytest.mark.official_report
@pytest.mark.parametrize('half_day, moved, stale', [(True, False, 0), (True, True, 3), (False, False, 3), (False, True, 3)])
def test_contradicted_placeholders_count_against_the_release(feeds, monkeypatch, half_day, moved, stale):
    """Codex on PR #23: on a half-day three wrong closes without volume were neither stale nor "no volume", and the page
    went out. Only yesterday's price repeated on a half-day is ordinary: it has a gate of its own."""
    day = feeds.bars['0005.HK'].index[-1]
    monkeypatch.setattr(scanner, 'half_days', lambda: pd.DatetimeIndex([day] if half_day else []))
    for t in ('0005.HK', '0700.HK', '9988.HK'):
        flat(feeds.bars[t], feeds.bars[t].close_raw.iloc[-2] * (1.2 if moved else 1))
    s = feeds.scan()
    assert len(s.errors) == 3 and len(s.stale) == stale and not s.features
    assert len(s.no_volume) == (0 if half_day and moved else 3)


@pytest.mark.official_report
@pytest.mark.parametrize('rows', [1, 2, 70])
def test_a_contradicted_stock_with_a_short_history_does_not_break_the_page(feeds, monkeypatch, rows):
    """Codex on PR #23: with nothing confirmed there is no position to follow, and the build ended in an IndexError."""
    feeds.bars['9988.HK'] = feeds.bars['9988.HK'].iloc[-rows:]
    feeds.quotes[9988]['close'] *= 1.01
    scan = feeds.scan()
    assert scan.stale == ['9988.HK'] and ('9988.HK' in scan.left_out) is (rows > 1)
    monkeypatch.setattr(build_site, 'scan_market', lambda mode, refresh=False: scan)
    payload = build_site.build('live', False, 0)
    assert set(payload['stocks']) == {'0005.HK', '0700.HK'} and build_site.release_problem(payload) is None


@pytest.mark.official_report
def test_a_wrong_index_close_stops_the_scan(feeds):
    feeds.index += .01                                         # a cent of rounding is not a wrong price
    assert feeds.scan().features
    feeds.index += .01
    with pytest.raises(data.StaleDataError, match='官方日报不同'):
        feeds.scan()


INDEX = """ Morning  Afternoon  Prev  Change  %change
 Closing  Closing
HANG SENG INDEX {close:.2f} {close:.2f} {previous:.2f} {change:+.2f} {percent:+.3f}
"""


@pytest.mark.official_report
@pytest.mark.parametrize('off, stops', [(0, False), (.01, False), (.5, True)])
def test_the_whole_report_is_read_and_compared(monkeypatch, feeds, off, stops):
    """From the printed page to the scan. Yesterday's index close may differ by a cent: only today's is in question."""
    from edge import hkex
    index = feeds.bars[data.BENCHMARK].close
    close, previous = round(float(index.iloc[-1]) + off, 2), round(float(index.iloc[-2]) + .01, 2)
    text = 'DATE: 11 DEC 2026\n' + INDEX.format(close=close, previous=previous, change=close - previous, percent=100 * (close - previous) / previous)
    text += REPORT[REPORT.index(' CODE  NAME OF STOCK    CUR PRV'):REPORT.index('     1 CKH')]
    for code, q in sorted(feeds.quotes.items()):
        text += (f'{code:>6} STOCK            HKD {q["previous"]:8.2f} {q["close"]:8.2f} {q["high"]:8.2f} {q["volume"]:20,.0f}\n'
                 f'                            {q["close"]:8.2f} {q["close"]:8.2f} {q["low"]:8.2f} {1e6:20,.0f}\n')
    monkeypatch.setattr(hkex, '_read', lambda day, enough: text)
    monkeypatch.setattr(scanner, 'hsi_close', hkex.hsi_close)
    monkeypatch.setattr(scanner, 'stock_quotes', hkex.stock_quotes)
    if stops:
        with pytest.raises(data.StaleDataError, match='官方日报不同'):
            feeds.scan()
    else:
        assert feeds.scan().official == dict(checked=3, close_only=0, unread=None)


@pytest.mark.official_report
def test_the_scan_does_not_wait_for_a_report_that_is_not_out(feeds):
    feeds.quotes = ReportUnavailable('HTTPError')
    s = feeds.scan()
    assert len(s.features) == 3 and s.official == dict(checked=0, close_only=0, unread='HTTPError')


@pytest.mark.parametrize('official, shown', [
    (dict(checked=94, close_only=0, unread=None), '恒指收盘，和 94 只股票的收盘价、最高价、最低价、成交量，都和港交所官方日报一致。'),
    (dict(checked=94, close_only=94, unread=None), '94 只当天只有收盘价，收盘价和官方一致，最高价、最低价和成交量没法核对。'),
    (dict(checked=94, close_only=4, unread=None), '90 只股票的收盘价、最高价、最低价、成交量，都和港交所官方日报一致。4 只当天只有收盘价'),
    (dict(checked=0, close_only=0, unread='HTTPError'), '港交所官方日报还没出或读不到，这次没核对')])
def test_the_page_says_whether_the_prices_were_checked(live, phone, official, shown):
    live['quality']['official'] = official
    assert shown in phone(live, "go('#about');return seen('v-about')")


def test_the_page_claims_no_check_without_one(live, phone):
    assert '和官方核对' not in phone(live, "go('#about');return seen('v-about')")
