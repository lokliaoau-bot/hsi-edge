"""Offline regressions for the scheduled mobile refreshes that failed from 2026-12-16 to 2026-12-22."""
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import requests

from edge import data, hkex, scanner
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
    state = SimpleNamespace(raw=bars(), report=REPORT, hourly=None, calls=[], db=tmp_path/'bars.sqlite')
    monkeypatch.setattr(data, 'DB', state.db)
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(
        Ticker=lambda _: SimpleNamespace(history=lambda **kw: (
            state.hourly if kw['interval'] == '1h' and state.hourly is not None else state.raw).copy())))

    class Response:
        status_code = 200
        body = ''
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def raise_for_status(self): pass
        def iter_content(self, chunk_size):
            yield self.body.encode('ascii')

    def fetch(url, **kwargs):
        state.calls.append(url)
        assert kwargs['stream'] and kwargs['timeout'] and not kwargs['allow_redirects']
        report = state.report.get(url[-12:-5], requests.HTTPError()) if isinstance(state.report, dict) else state.report
        if isinstance(report, Exception):
            raise report
        response = Response()
        response.body = report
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
    assert result.attrs['index_repairs'] == {'2026-12-15': 'HKEX'}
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


@pytest.mark.parametrize('case', ['too_many', 'future', 'non_session', 'bad_high', 'partial', 'inf'])
def test_other_defects_do_not_trigger_close_recovery(feed, case):
    if case == 'too_many':
        feed.raw = feed.raw.drop(feed.raw.index[-data.MAX_INDEX_GAPS-1:-1])   # six blank sessions with DAY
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
    assert result.index_repairs == {'2026-12-15': 'HKEX'}
    assert '2026-12-15 恒指收盘取自港交所日报' in result.source
    monkeypatch.setattr(build_site, 'scan_market', lambda *a, **kw: result)
    payload = build_site.build('live', True, reps=1)
    assert payload['meta']['source'] == result.source
    assert payload['quality']['index_repairs'] == result.index_repairs
    assert build_site.release_problem(payload) is None


def test_redirect_body_is_never_treated_as_an_official_report(feed):
    feed.status = 302
    with pytest.raises(data.StaleDataError, match='响应状态异常'):
        prices()


# ---- 2026-12-23: a late run can lack two sessions; half-days print no afternoon close -----------------

def report(day, close, previous, *, afternoon=None):
    """The real layout; a half-day shows the close in the morning column and '-' in the afternoon one."""
    day, delta = pd.Timestamp(day), round(close-previous, 2)
    months = 'JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split()
    cells = f'{close:.2f}     -   ' if afternoon == '-' else f'22000.00 {close:.2f}'
    return (f'DATE: {day.day} {months[day.month-1]} {day.year} (TUESDAY)\n'
            '                                    Morning  Afternoon Prev    Change %change\n'
            '                                    Closing  Closing\n'
            f'                  HANG SENG INDEX   {cells} {previous:.2f}   {delta:+.2f}  {100*delta/previous:+.3f}\n')


def blank(feed, *days):
    feed.raw.loc[pd.DatetimeIndex(days)] = [22000., 22100., 21900., np.nan, 0, np.nan]


def hourly(raw, *extra, last='15:30'):
    """Yahoo's 60-minute bars: the one starting 15:30 ends with the closing auction."""
    closes = raw.close.dropna()
    for d, c in extra:
        closes.loc[pd.Timestamp(d)] = c
    at = [pd.Timestamp(f'{d:%Y-%m-%d} {t}', tz='Asia/Hong_Kong') for d in closes.index[-9:] for t in ('10:30', last)]
    return pd.DataFrame({'Close': [v for c in closes.iloc[-9:] for v in (c-50, c)]}, index=pd.DatetimeIndex(at))


def test_two_blank_sessions_are_filled_in_order_and_chained(feed):
    # 2026-12-23 evening: the 22nd was still blank when the 23rd was blanked too.
    blank(feed, '2026-12-14')
    feed.report = {'d261214': report('2026-12-14', 22332.37, 22332.37), 'd261215': REPORT}
    result = prices()
    assert result.close.iloc[-2:].tolist() == [22332.37, 22126.36] and result.close.notna().all()
    assert list(result.attrs['index_repairs'].items()) == [('2026-12-14', 'HKEX'), ('2026-12-15', 'HKEX')]


def test_chain_stops_when_the_second_report_contradicts_the_first(feed):
    blank(feed, '2026-12-14')
    feed.report = {'d261214': report('2026-12-14', 22300.00, 22332.37), 'd261215': REPORT}  # REPORT: previous 22332.37
    feed.hourly = hourly(feed.raw, ('2026-12-14', 22300.), ('2026-12-15', 22126.36))
    with pytest.raises(data.StaleDataError, match='HKEX.*2026-12-15'):
        prices()                                                   # a contradiction never falls back


def test_half_day_report_uses_the_morning_close(feed):
    eve = pd.Timestamp('2026-12-24')
    idx = sessions('2026-08-03', eve)
    feed.raw = pd.DataFrame([bars().iloc[0]] * len(idx), index=idx)
    blank(feed, eve)
    feed.report = report(eve, 22400.12, 22332.37, afternoon='-')
    result = prices(now='2026-12-25T02:00:00+08:00')
    assert result.index[-1] == eve and result.close.iloc[-1] == 22400.12


# As printed on 24 Dec 2026: a half-day gives the change in percent with two decimals, the 43 full days before it with three.
EVE = """EXCHANGE SQUARE, HONG KONG      TEL: 25221122       DATE: 24 DEC 2026 (THURSDAY)

                                    Morning  Afternoon Prev    Change %change
                                    Closing  Closing
                  HANG SENG INDEX   22697.41     -    22593.49   +103.92   +0.46
"""


def test_the_real_half_day_report_is_read(feed):
    eve = pd.Timestamp('2026-12-24')
    assert hkex._parse_close(EVE, eve, 22593.49) == 22697.41
    idx = sessions('2026-08-03', eve)
    feed.raw = pd.DataFrame([bars().iloc[0]] * len(idx), index=idx)
    feed.raw.loc[idx[-2]] = [22600., 22700., 22500., 22593.49, 1000000., 22593.49]
    blank(feed, eve)
    feed.report = EVE
    result = prices(now='2026-12-25T03:15:00+08:00')
    assert result.close.iloc[-1] == 22697.41 and result.attrs['index_repairs'] == {'2026-12-24': 'HKEX'}


@pytest.mark.parametrize('old,new', [('+0.46', '+0.47'), ('+0.46', '-0.46'), ('22697.41', '22697.42'), ('+0.46', '+0.462')])
def test_two_decimals_do_not_loosen_the_check(old, new):
    """0.45996% may be printed as 0.46 or 0.460, and as nothing else."""
    with pytest.raises(hkex.ReportMismatch):
        hkex._parse_close(EVE.replace(old, new), pd.Timestamp('2026-12-24'), 22593.49)
    assert hkex._parse_close(EVE.replace('+0.46', '+0.460'), pd.Timestamp('2026-12-24'), 22593.49) == 22697.41


def test_missing_afternoon_close_on_a_full_day_is_refused(feed):
    feed.report = report(DAY, 22126.36, 22332.37, afternoon='-')
    with pytest.raises(data.StaleDataError, match='不是半日市'):
        prices()


@pytest.mark.parametrize('failure', [requests.Timeout(), requests.HTTPError('404'), 'changed layout'])
def test_unreadable_report_falls_back_to_checked_hourly_bars(feed, failure):
    feed.report, feed.hourly = failure, hourly(feed.raw, (DAY, 22126.359375))
    result = prices()
    assert result.at[DAY, 'close'] == 22126.36
    assert result.attrs['index_repairs'] == {'2026-12-15': 'YAHOO_1H'}


@pytest.mark.parametrize('case', ['neighbours_differ', 'too_few_neighbours', 'day_absent', 'half_day_bar_only'])
def test_unproven_hourly_bars_are_refused(feed, case):
    feed.report = requests.Timeout()
    feed.hourly = hourly(feed.raw, (DAY, 22126.36), last='11:30' if case == 'half_day_bar_only' else '15:30')
    if case == 'neighbours_differ':
        feed.hourly.iloc[-5, 0] += 1
    elif case == 'too_few_neighbours':
        feed.hourly = feed.hourly.iloc[-6:]                        # two neighbours and the day itself
    elif case == 'day_absent':
        feed.hourly = feed.hourly.iloc[:-2]
    with pytest.raises(data.StaleDataError, match='HKEX.*2026-12-15.*备用来源也不行'):
        prices()


def test_close_is_not_final_until_the_auction_has_settled():
    from edge.calendar import last_completed
    for before, after, day in [('16:29:59', '16:30:00', '2026-12-23'), ('12:29:59', '12:30:00', '2026-12-24')]:
        assert last_completed(f'{day}T{before}+08:00') < pd.Timestamp(day) == last_completed(f'{day}T{after}+08:00')


def test_scan_retries_network_errors_only_and_with_a_budget(monkeypatch):
    calls, waits = [], []
    monkeypatch.setattr(scanner.time, 'sleep', waits.append)

    def flaky(ticker, mode, refresh, now, **_):
        calls.append(ticker)
        if ticker == '0700.HK' and calls.count(ticker) == 1:
            raise ConnectionError('dropped')
        if ticker == '9988.HK':
            raise ConnectionError('down')
        if ticker == '0005.HK':
            raise data.StaleDataError('no bar yet')
        return data.demo(ticker)

    monkeypatch.setattr(scanner, 'get_prices', flaky)
    result = scanner.scan_market('live', ['0700.HK', '0005.HK', '9988.HK'])
    assert '0700.HK' in result.features and set(result.stale) == {'0005.HK', '9988.HK'}
    assert calls.count('0005.HK') == 1                             # the source answered: no retry
    assert len(waits) == scanner.RETRIES and calls.count('9988.HK') == scanner.RETRIES


def test_unverifiable_index_reports_one_plain_reason_and_publishes_nothing(monkeypatch, tmp_path, capsys):
    import build_site
    monkeypatch.setattr(build_site, 'build', lambda *a: (_ for _ in ()).throw(data.StaleDataError('^HSI 缺 2 天\n原因')))
    monkeypatch.setattr(build_site, 'OUT', tmp_path/'site')
    monkeypatch.setattr(sys, 'argv', ['build_site.py', '--mode', 'live'])
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    assert build_site.main() == 1 and not (tmp_path/'site').exists()
    out = capsys.readouterr().out
    assert 'NOT PUBLISHED | ^HSI 缺 2 天' in out
    assert out.strip().splitlines()[-1].startswith('::error title=') and '%0A原因' in out


@pytest.mark.parametrize('defect,said', [('twice', 'duplicate trading date'), ('holiday', 'non-session bar'), ('factor', '复权因子异常')])
def test_a_malformed_index_answer_is_one_plain_line_too(feed, monkeypatch, capsys, defect, said):
    """These ended in a traceback: the alert sends the owner to the run page for the reason, and there was none."""
    import build_site
    if defect == 'twice':
        feed.raw = pd.concat([feed.raw, feed.raw.iloc[[5]]])
    elif defect == 'holiday':
        feed.raw.loc[pd.Timestamp('2026-12-13')] = feed.raw.iloc[0]
    else:
        feed.raw.loc[feed.raw.index[5], 'Adj Close'] = 99999.
    get = data.get_prices
    monkeypatch.setattr(scanner, 'get_prices', lambda t, m, r, **kw: get(t, m, r, **{**kw, 'now': NOW}))
    monkeypatch.setattr(sys, 'argv', ['build_site.py', '--mode', 'live'])
    assert build_site.main() == 1
    out = capsys.readouterr().out
    assert out.startswith('NOT PUBLISHED | 恒指行情有问题，这次不扫描') and said in out


def test_offline_install_does_not_need_requests():
    # An installation from before 25 Dec 2026 has neither requests nor yfinance: requirements-core.txt did not list them.
    code = "import sys; sys.modules['requests'] = None; from edge.data import get_prices; print(len(get_prices('^HSI')))"
    r = subprocess.run([sys.executable, '-c', code], cwd=data.ROOT, capture_output=True, text=True)
    assert r.returncode == 0 and int(r.stdout) > 700, r.stderr


def test_asking_again_really_asks_again(monkeypatch):
    """The installed yfinance keeps answers about past dates, a 502 page too: every retry got the same page back."""
    from yfinance.data import YfData
    from edge import scanner
    pages = iter(['<html>502</html>', '<html>502</html>'])
    monkeypatch.setattr(YfData, 'get', lambda self, url, params=None, timeout=30: next(pages, '{}'))
    YfData.cache_get.cache_clear()

    def get_prices(ticker, *a, **k):
        return data.json.loads(YfData().cache_get('chart/' + ticker)) or data.demo(ticker)
    monkeypatch.setattr(scanner, 'get_prices', get_prices)
    monkeypatch.setattr(scanner.time, 'sleep', lambda s: None)
    try:
        scan = scanner.scan_market('demo', ['0700.HK'], refresh=True)
    finally:
        YfData.cache_get.cache_clear()
    assert '0700.HK' in scan.features and next(pages, None) is None


def test_a_stock_that_was_not_listed_yet_is_not_asked_for_again():
    from yfinance.exceptions import YFPricesMissingError
    assert not data.no_answer(YFPricesMissingError('0300.HK', '', yahoo_reason="Data doesn't exist for startDate = 1262534400"))
    assert data.no_answer(YFPricesMissingError('0700.HK', '(Yahoo status_code = 502)'))


def test_every_eve_from_2010_to_2028_is_a_half_day():
    from exchange_calendars.lunisolar_holidays import chinese_lunar_new_year_dates
    from edge.calendar import calendar, half_days
    new_year = [d for d in map(pd.Timestamp, chinese_lunar_new_year_dates) if 2010 <= d.year <= 2028]
    eves = [d - pd.Timedelta(days=1) for d in new_year] + [pd.Timestamp(y, 12, d) for y in range(2010, 2029) for d in (24, 31)]
    assert [d for d in eves if calendar().is_session(d) and d not in half_days()] == []


@pytest.mark.parametrize('trouble,asked', [(requests.Timeout(), 3), (requests.ConnectionError(), 3), (503, 3), (404, 1), (403, 1)])
def test_a_dropped_connection_to_the_report_is_tried_again(monkeypatch, trouble, asked):
    """One blip at night left all 95 stocks without a close. A report that is not out yet is not asked for again."""
    calls = []

    class Answer:
        def __init__(self, status): self.status_code = status
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def raise_for_status(self):
            if self.status_code >= 400: raise requests.HTTPError(response=self)
        def iter_content(self, chunk_size): yield EVE.encode()

    def get(url, **kw):
        calls.append(url)
        if len(calls) < 3:
            if isinstance(trouble, Exception): raise trouble
            return Answer(trouble)
        return Answer(200)
    monkeypatch.setattr(requests, 'get', get)
    if asked == 3:
        assert hkex.hsi_close(pd.Timestamp('2026-12-24')) == 22697.41
    else:
        with pytest.raises(hkex.ReportUnavailable):
            hkex.hsi_close(pd.Timestamp('2026-12-24'))
    assert len(calls) == asked
