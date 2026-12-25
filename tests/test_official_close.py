"""After midnight Yahoo empties the close of the finished session and what is left of it is unfinished.
HKEX's report completes the row."""
import sqlite3
from types import SimpleNamespace
import sys

import numpy as np
import pandas as pd
import pytest
from test_phone_page import demo, live, phone  # noqa: F401  (fixtures)

import build_site
from edge import data, scanner
from edge.calendar import sessions
from edge.hkex import ReportUnavailable

pytestmark = pytest.mark.official_report
DAY = pd.Timestamp('2026-12-23')
NOW = pd.Timestamp('2026-12-24T03:15:00+08:00')
STOCKS = ['0005.HK', '0700.HK', '9988.HK']


def yahoo(ticker, days):
    """Yahoo's columns and its rounding: prices are 32-bit numbers."""
    f = data.demo(ticker).iloc[-len(days):].set_axis(days)
    f = f.round(2).astype(np.float32).astype(float).rename(columns=str.title)
    return f.assign(**{'Adj Close': f.Close}, Volume=f.Volume.round())


EVE = pd.Timestamp('2026-12-24')
MONDAY = pd.Timestamp('2026-12-28')              # the session after the half-day


@pytest.fixture
def night(request, monkeypatch, tmp_path):
    """Three stocks and the index as Yahoo had them in the evening; `blank()` is what it does after midnight."""
    last = getattr(request, 'param', DAY)
    now = NOW if last == DAY else last + pd.Timedelta(days=1, hours=3)
    days = sessions('2025-01-02', last)
    full = {t: yahoo(t, days) for t in [*STOCKS, data.BENCHMARK]}
    state = SimpleNamespace(full=full, now={t: f.copy() for t, f in full.items()}, asked=[], db=tmp_path / 'bars.sqlite')

    def quotes(day, codes):
        state.asked.append(day)
        if state.unread:
            raise ReportUnavailable('HTTPError')
        return {int(t[:-3]): dict(previous=round(f.Close.shift()[day], 2), turnover=1., close=round(f.Close[day], 2), high=round(f.High[day], 2),
                                  low=round(f.Low[day], 2), volume=f.Volume[day]) for t, f in full.items() if t in STOCKS}

    def blank(*days, tickers=STOCKS):
        for t in tickers:
            state.now[t].loc[list(days), ['Close', 'Adj Close']] = np.nan
            state.now[t].loc[list(days), 'Volume'] *= dict(zip(STOCKS, (.84, 1.011, .97)))[t]        # as seen on 24 Dec 2026
        f = state.now['9988.HK']
        for day in days:                                          # the last tick made the high
            f.loc[day, 'High'] = max(f.Open[day], f.High[day] * .9995)
    state.unread, state.quotes, state.blank = False, quotes, blank
    monkeypatch.setattr(data, 'DB', state.db)
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(
        Ticker=lambda t: SimpleNamespace(history=lambda **kw: state.now[t].loc[kw['start']:].copy())))
    monkeypatch.setattr(scanner, 'stock_quotes', lambda day, codes: state.quotes(day, codes))
    monkeypatch.setattr(scanner, 'hsi_close', lambda day: full[data.BENCHMARK].Close[day])
    real = data.get_prices
    monkeypatch.setattr(scanner, 'get_prices', lambda t, m, r, **kw: real(t, m, r, **dict(kw, now=now if now.tz else now.tz_localize('Asia/Hong_Kong'))))
    state.scan = lambda: scanner.scan_market('live', STOCKS, refresh=True)
    return state


def test_the_night_run_finds_exactly_what_the_evening_run_found(night):
    evening = night.scan()
    night.blank(DAY)
    late = night.scan()
    assert not late.errors and list(late.features) == STOCKS and late.official['checked'] == 0
    for t in STOCKS:
        pd.testing.assert_frame_equal(late.features[t], evening.features[t], check_exact=True)
        pd.testing.assert_frame_equal(late.signals[t], evening.signals[t], check_exact=True)
    assert late.bar_repairs == dict.fromkeys(STOCKS, 'BAR') and late.official['filled'] == 3
    assert '3 只股票最新一天的收盘、最高、最低、成交量取自港交所日报' in late.source and '港交所日报' not in evening.source and 'filled' not in evening.official


def test_an_evening_row_that_lacks_the_last_trades_is_completed(night):
    """The close is there, the volume and the high are not final. This used to count as a contradiction."""
    complete = night.scan()
    for t, share in zip(STOCKS, (.9, .3, .97)):                   # 0.3: a closing auction on the day an index changes
        f = night.now[t]
        f.loc[DAY, 'Volume'] = np.floor(f.Volume[DAY] * share)
        f.loc[DAY, 'High'] = max(f.Open[DAY], f.Close[DAY])
    night.now['9988.HK'].loc[DAY, ['Close', 'Adj Close']] = night.full['9988.HK'].Low[DAY]      # still the price before the auction
    scan = night.scan()
    assert not scan.errors and scan.official['filled'] == 3
    for t in STOCKS:
        pd.testing.assert_frame_equal(scan.features[t], complete.features[t], check_exact=True)


@pytest.mark.parametrize('night', [DAY, EVE], indirect=True)
def test_an_early_snapshot_is_read_again_once_the_report_disagrees(night, monkeypatch):
    """The desktop version reads its cache unless told to refresh. A snapshot stored before the last trades were in it
    then contradicted the report for every stock, that evening and until somebody ticked the box."""
    last = night.full['0700.HK'].index[-1]
    scan = lambda refresh=False: scanner.scan_market('live', STOCKS, refresh=refresh)
    asked, ticker = [], sys.modules['yfinance'].Ticker
    monkeypatch.setattr(sys.modules['yfinance'], 'Ticker', lambda t: asked.append(t) or ticker(t))
    night.unread = True
    for t in STOCKS:
        night.now[t].loc[last, 'Volume'] = np.floor(night.full[t].Volume[last] * .95)
    assert not scan().errors and len(asked) == 4
    night.unread, night.now = False, {t: f.copy() for t, f in night.full.items()}
    late = scan()
    assert not late.errors and late.official['checked'] == 3 and len(asked) == 7
    again = scan()                                                # now final: served from the cache
    assert not again.errors and len(asked) == 7
    for t in STOCKS:
        pd.testing.assert_frame_equal(late.features[t], scan(refresh=True).features[t], check_exact=True)


def test_a_complete_row_stays_yahoos_own(night):
    scan = night.scan()
    assert not scan.bar_repairs and scan.official == dict(checked=3, close_only=0, unread=None)
    with sqlite3.connect(night.db) as conn:
        assert conn.execute("SELECT COUNT(DISTINCT ticker) FROM bars WHERE ticker != '^HSI'").fetchone() == (3,)


def test_an_open_outside_the_official_range_stays_unknown(night):
    night.blank(DAY, tickers=['0700.HK'])
    night.now['0700.HK'].loc[DAY, 'Open'] = night.full['0700.HK'].High[DAY] * 1.01
    f = night.scan().features['0700.HK']
    assert bool(f.open_unknown.iloc[-1]) and f.close.iloc[-1] == pytest.approx(night.full['0700.HK'].Close[DAY])


def dividend(night, ticker, first_day, share):
    """Yahoo after an ex-date: every Adj Close before `first_day` is lower. HKEX: the previous close of that day is."""
    f = night.now[ticker]
    f['Adj Close'] = (f.Close * np.where(f.index < first_day, 1 - share, 1.)).astype(np.float32).astype(float)
    good = night.quotes

    def quotes(day, codes):
        q = good(day, codes)
        if day == first_day:
            q[int(ticker[:-3])]['previous'] *= 1 - share
        return q
    night.quotes = quotes


@pytest.mark.parametrize('first_day', [DAY, DAY + pd.Timedelta(days=1)], ids=['today', 'tomorrow'])
def test_a_dividend_around_the_empty_day_goes_where_it_belongs(night, first_day):
    """Read as a rise or fall by the size of the dividend, it moved the ranking and closed positions at their target."""
    dividend(night, '0700.HK', first_day, .03)
    complete = night.scan().features['0700.HK']
    night.blank(DAY)
    late = night.scan()
    assert late.bar_repairs['0700.HK'] == 'BAR'
    for k in ('close', 'high', 'low', 'atr', 'ma20', 'rs20', 'rvol'):
        np.testing.assert_allclose(late.features['0700.HK'][k], complete[k], rtol=2e-6)


@pytest.mark.parametrize('night', [EVE], indirect=True)
def test_a_dividend_of_the_next_session_stays_in_a_completed_half_day(night):
    evening = night.scan()
    one_price(night, *STOCKS)
    for t in STOCKS:
        night.now[t]['Adj Close'] = (night.now[t].Close * .97).astype(np.float32).astype(float)
    late = night.scan()
    assert late.bar_repairs == dict.fromkeys(STOCKS, 'BAR_WITHOUT_OPEN')
    for t in STOCKS:
        was, now = (s.features[t].close.pct_change().iloc[-1] for s in (evening, late))
        assert now == pytest.approx(was, abs=2e-5)


@pytest.mark.parametrize('night', [MONDAY], indirect=True)
@pytest.mark.parametrize('off', [-.003, .003])
@pytest.mark.parametrize('first_day', [MONDAY, MONDAY + pd.Timedelta(days=1)], ids=['today', 'tomorrow'])
def test_a_small_dividend_right_after_a_half_day(night, first_day, off):
    """Yahoo's close of the half-day is the price before the auction: here 0.3% off, more than the dividend of 0.2%."""
    one_price(night, *STOCKS)
    f = night.now['0700.HK']
    f.loc[EVE, ['Open', 'High', 'Low', 'Close', 'Adj Close']] = night.full['0700.HK'].Close[EVE] * (1 + off)
    dividend(night, '0700.HK', first_day, .002)
    complete = night.scan().features['0700.HK']
    night.blank(MONDAY)
    night.asked.clear()
    late = night.scan()
    assert not late.errors and night.asked == [MONDAY, EVE]             # the earlier report once, for the one that needs it
    np.testing.assert_allclose(late.features['0700.HK'].close, complete.close, rtol=2e-6)

    good = night.quotes

    def quotes(day, codes):
        if day == EVE:
            raise ReportUnavailable('HTTPError')
        return good(day, codes)
    night.quotes = quotes
    late = night.scan()                                                 # not to be told apart: this stock waits
    assert late.stale == ['0700.HK'] and '半日市' in late.errors['0700.HK'] and list(late.features) == ['0005.HK', '9988.HK']


@pytest.mark.parametrize('blank', [False, True])
def test_a_split_that_yahoo_has_not_applied_keeps_the_stock_out(night, blank):
    """One into two: today's prices are halved, the history is not. It looked like a fall of 50% and a stop-out."""
    for f in (night.full['0700.HK'], night.now['0700.HK']):
        f.loc[DAY, ['Open', 'High', 'Low', 'Close', 'Adj Close']] = (f.loc[DAY, ['Open', 'High', 'Low', 'Close', 'Adj Close']] / 2).round(2)
        f.loc[DAY, 'Volume'] *= 2
    good = night.quotes

    def quotes(day, codes):
        q = good(day, codes)
        q[700]['previous'] = round(night.full['0700.HK'].Close.iloc[-2] / 2, 2)
        return q
    night.quotes = quotes
    if blank:
        night.blank(DAY)
    scan = night.scan()
    assert scan.stale == ['0700.HK'] and '拆股' in scan.errors['0700.HK'] and list(scan.features) == ['0005.HK', '9988.HK']
    assert scan.left_out['0700.HK'].index[-1] == pd.Timestamp('2026-12-22')                  # a position stays visible


@pytest.mark.parametrize('share,known', [(.0187, .0024), (.17, .17), (0, 0)])
def test_dividends_do_not_look_like_a_split(night, share, known):
    """Real cases of 2026: one in US dollars that Yahoo counted as HK dollars (9901), and a special dividend of 17% (2331)."""
    dividend(night, '0700.HK', DAY, share)
    f = night.now['0700.HK']
    f['Adj Close'] = (f.Close * np.where(f.index < DAY, 1 - known, 1.)).astype(np.float32).astype(float)
    scan = night.scan()
    assert '0700.HK' in scan.features and not scan.errors


def one_price(night, *tickers, shift=.0):
    """What Yahoo leaves of a half-day by the next morning: the last price before the closing auction, and no volume."""
    for t in tickers:
        f = night.now[t]
        price = min(max(f.Close[EVE] * (1 + shift), f.Low[EVE]), f.High[EVE])
        f.loc[EVE, ['Open', 'High', 'Low', 'Close', 'Adj Close']] = price
        f.loc[EVE, 'Volume'] = 0


@pytest.mark.parametrize('night', [EVE], indirect=True)
def test_a_half_day_reduced_to_one_price_gets_the_official_bar_without_an_open(night):
    evening = night.scan()
    one_price(night, *STOCKS, shift=.002)
    late = night.scan()
    assert not late.errors and not late.no_volume and late.official['filled'] == 3 and set(late.bar_repairs.values()) == {'BAR_WITHOUT_OPEN'}
    for t in STOCKS:
        was, now = evening.features[t], late.features[t]
        same = ['high', 'low', 'close', 'close_raw', 'volume', 'est_bar', 'atr', 'ma20', 'rs20', 'rvol']
        pd.testing.assert_frame_equal(now[same], was[same], check_exact=True)
        assert bool(now.open_unknown.iloc[-1]) and not now.open_unknown.iloc[:-1].any() and now.open.iloc[-1] == now.close.iloc[-1]
        assert now.close.iloc[-1] == pytest.approx(night.full[t].Close[EVE]) != night.now[t].Close[EVE]


@pytest.mark.parametrize('night', [EVE], indirect=True)
def test_one_price_without_a_report_or_outside_it_is_treated_as_before(night):
    one_price(night, *STOCKS, shift=.002)
    night.unread = True
    scan = night.scan()
    assert not scan.bar_repairs and scan.official['unread'] == 'HTTPError' and len(scan.features) == 3       # an estimated bar
    night.unread = False
    night.now['0700.HK'].loc[EVE, ['Open', 'High', 'Low', 'Close', 'Adj Close']] = night.full['0700.HK'].High[EVE] * 1.01
    scan = night.scan()
    assert '不采用' in scan.errors['0700.HK'] and '0700.HK' not in scan.bar_repairs and len(scan.bar_repairs) == 2


@pytest.mark.parametrize('row', ['empty', 'absent'])
def test_a_suspended_stock_is_no_gap_in_the_data_at_night_either(night, row):
    """In the evening its row has the old price and no volume; after midnight nothing. Counted as missing, it used up one
    of the two stocks that may be missing before the whole page stops."""
    for f in (night.full['0700.HK'], night.now['0700.HK']):
        f.loc[DAY, ['Open', 'High', 'Low', 'Close', 'Adj Close']] = f.Close.iloc[-2]
        f.loc[DAY, 'Volume'] = 0
    good = night.quotes
    night.quotes = lambda day, codes: {**good(day, codes), 700: None}
    evening = night.scan()
    night.blank(DAY)
    if row == 'absent':
        night.now['0700.HK'] = night.now['0700.HK'].iloc[:-1]
    late = night.scan()
    for scan in (evening, late):
        assert not scan.stale and scan.no_volume == ['0700.HK'] and '停牌' in scan.errors['0700.HK'] and list(scan.features) == ['0005.HK', '9988.HK']
    night.unread = True                                                 # without the report nothing proves it
    assert '0700.HK' in night.scan().stale


@pytest.mark.parametrize('night', [DAY, EVE], indirect=True)
@pytest.mark.parametrize('report', ['suspended', 'no trade'])
def test_a_position_in_a_suspended_stock_is_followed_at_night_as_in_the_evening(night, report):
    """The page of that night forgot it, or called it unclear, while the stock had not traded at all."""
    day = night.full['0700.HK'].index[-1]
    for f in (night.full['0700.HK'], night.now['0700.HK']):
        f.loc[day, ['Open', 'High', 'Low', 'Close', 'Adj Close']] = f.Close.iloc[-2]
        f.loc[day, 'Volume'] = 0
    good = night.quotes
    night.quotes = lambda day, codes: {**good(day, codes), 700: None if report == 'suspended' else dict(good(day, codes)[700], volume=None)}
    evening = night.scan()
    night.blank(day)
    late = night.scan()
    night.now['0700.HK'] = night.now['0700.HK'].iloc[:-1]
    absent = night.scan()
    for scan in (evening, late, absent):
        assert not scan.stale and scan.no_volume == ['0700.HK']
        pd.testing.assert_frame_equal(scan.left_out['0700.HK'], evening.left_out['0700.HK'], check_exact=True, check_dtype=False)


def test_a_position_is_followed_up_to_the_last_day_with_a_price(night):
    before = night.scan().features['0700.HK'].iloc[:-3]
    night.now['0700.HK'] = night.now['0700.HK'].iloc[:-3]
    scan = night.scan()                                                 # three days without a row and without a reason
    assert scan.stale == ['0700.HK'] and '0700.HK' not in scan.features
    pd.testing.assert_series_equal(scan.left_out['0700.HK'].close, before.close, check_freq=False)
    good = night.quotes
    night.quotes = lambda day, codes: {**good(day, codes), 700: None}
    scan = night.scan()                                                 # suspended today; nobody says what it did on the two days before
    assert scan.no_volume == ['0700.HK'] and scan.left_out['0700.HK'].index[-1] == before.index[-1]


def test_one_price_without_volume_on_a_full_day_is_not_completed(night):
    """There it means that Yahoo has no quote, or that the stock did not trade."""
    f = night.now['0700.HK']
    f.loc[DAY, ['Open', 'High', 'Low', 'Adj Close']] = f.Close[DAY]
    f.loc[DAY, 'Volume'] = 0
    scan = night.scan()
    assert not scan.bar_repairs and '0700.HK' not in scan.features


def test_a_second_empty_day_is_refused(night):
    """Quoted 100, then 90 ex dividend: Yahoo's adjusted closes are 90 and 90. The report alone would make them 100 and 90."""
    night.blank(DAY, pd.Timestamp('2026-12-22'), tickers=['0700.HK'])
    night.blank(DAY, tickers=['0005.HK', '9988.HK'])
    scan = night.scan()
    assert scan.stale == ['0700.HK'] and '除息没法核对' in scan.errors['0700.HK'] and list(scan.bar_repairs) == ['0005.HK', '9988.HK']


def test_the_report_is_read_once_for_all_stocks(night):
    night.blank(DAY)
    night.scan()
    assert night.asked == [DAY]


@pytest.mark.parametrize('field,factor', [('high', .98), ('low', 1.02), ('volume', .9), ('volume', 11)])
def test_a_row_that_does_not_fit_the_report_is_not_completed(night, field, factor):
    night.blank(DAY)
    good = night.quotes

    def quotes(day, codes):
        q = good(day, codes)
        q[700][field] *= factor
        return q
    night.quotes = quotes
    scan = night.scan()
    assert scan.stale == ['0700.HK'] and '用官方日报补不上' in scan.errors['0700.HK'] and '对不上' in scan.errors['0700.HK']
    assert list(scan.bar_repairs) == ['0005.HK', '9988.HK']


@pytest.mark.parametrize('case', ['report unread', 'not in the report', 'no trade in the report', 'no volume at Yahoo', 'only one close empty', 'row absent'])
def test_nothing_is_filled_without_proof(night, case):
    night.blank(DAY)
    good = night.quotes
    if case == 'report unread':
        night.unread = True
    elif case == 'not in the report':
        night.quotes = lambda day, codes: {c: q for c, q in good(day, codes).items() if c != 700}
    elif case == 'no trade in the report':
        night.quotes = lambda day, codes: dict(good(day, codes), **{}) | {700: None}
    elif case == 'no volume at Yahoo':
        night.now['0700.HK'].loc[DAY, 'Volume'] = 0
    elif case == 'only one close empty':
        night.now['0700.HK'].loc[DAY, 'Close'] = 1.
    else:
        night.now['0700.HK'] = night.now['0700.HK'].drop(DAY)
    scan = night.scan()
    assert '0700.HK' in scan.stale and '0700.HK' not in scan.features and '0700.HK' not in scan.bar_repairs


def test_an_empty_day_in_the_middle_is_left_alone(night):
    night.blank(pd.Timestamp('2026-12-18'), tickers=['0700.HK'])
    scan = night.scan()
    assert '缺 1 天行情' in scan.errors['0700.HK'] and not scan.bar_repairs


def test_a_completed_row_is_never_stored_as_yahoo_prices(night):
    night.blank(DAY)
    assert night.scan().bar_repairs
    with sqlite3.connect(night.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM bars WHERE ticker != '^HSI'").fetchone() == (0,)


def test_the_page_says_where_the_close_comes_from(night, live, phone, monkeypatch):  # noqa: F811
    night.blank(DAY)
    scan = night.scan()
    monkeypatch.setattr(build_site, 'scan_market', lambda *a, **kw: scan)
    payload = build_site.build('live', True, reps=1)
    assert build_site.release_problem(payload) is None
    assert payload['quality']['official']['filled'] == 3 and '港交所日报' in payload['meta']['source']
    live['quality']['official'] = payload['quality']['official']
    shown = phone(live, "go('#about');return seen('v-about')")
    assert '3 只股票最新一天的收盘价、最高价、最低价、成交量直接取自官方日报' in shown
    live['quality']['official'] = dict(checked=3, close_only=0, unread=None)
    assert '直接取自官方日报' not in phone(live, "go('#about');return seen('v-about')")


def halve(f, rows, by=2):
    """A split of one share into `by`, on the rows given."""
    f.loc[rows, ['Open', 'High', 'Low', 'Close', 'Adj Close']] = (f.loc[rows, ['Open', 'High', 'Low', 'Close', 'Adj Close']] / by).round(3)


def previous_close(night, day, price):
    """HKEX's report of `day` prints this previous close for 0700."""
    good = night.quotes

    def quotes(d, codes):
        q = good(d, codes)
        if d == day:
            q[700]['previous'] = price
        return q
    night.quotes = quotes


@pytest.mark.parametrize('ago', [1, 7])
def test_a_split_that_yahoo_applies_days_late_keeps_the_stock_out_until_then(night, ago):
    """On the second day the report no longer shows it: the halved price passed as a fall of 50%, a sell candidate and a stop-out."""
    first = night.full['0700.HK'].index[-1 - ago]
    before = night.full['0700.HK'].Close.iloc[-2 - ago]
    for f in (night.full['0700.HK'], night.now['0700.HK']):
        halve(f, f.index >= first)
    previous_close(night, first, round(before / 2, 3))
    scan = night.scan()
    assert '拆股' in scan.errors['0700.HK'] and scan.split == ['0700.HK'] and night.asked == [DAY, first]
    assert not scan.stale                                                # its newest price is confirmed: no reason to stop the page for weeks
    assert scan.left_out['0700.HK'].index[-1] < first                     # a position is followed up to the day before
    halve(night.now['0700.HK'], night.now['0700.HK'].index < first)      # Yahoo has caught up
    night.asked.clear()
    assert '0700.HK' in night.scan().features and night.asked == [DAY]


@pytest.mark.parametrize('today', ['missing', 'suspended', 'report not out'])
def test_a_late_split_makes_no_false_exit_when_today_is_missing_as_well(night, today):
    """Codex, PR #36: the history that a missing stock brings along was followed without this check."""
    first = night.full['0700.HK'].index[-4]
    before = night.full['0700.HK'].Close.iloc[-5]
    for f in (night.full['0700.HK'], night.now['0700.HK']):
        halve(f, f.index >= first)
    previous_close(night, first, round(before / 2, 3))
    good = night.quotes
    if today != 'report not out':
        night.now['0700.HK'] = night.now['0700.HK'].iloc[:-1]
        night.quotes = lambda day, codes: {**good(day, codes), **({700: None} if today == 'suspended' and day == DAY else {})}
    else:
        def quotes(day, codes):
            if day == DAY:
                raise ReportUnavailable('HTTPError')
            return good(day, codes)
        night.quotes = quotes
    scan = night.scan()
    assert '0700.HK' not in scan.features and list(scan.features) == ['0005.HK', '9988.HK']
    left = scan.left_out['0700.HK']
    assert left.index[-1] < first and left.close.pct_change().min() > -.2 and first in night.asked and scan.split == ['0700.HK']


def test_a_real_crash_is_no_split_even_when_a_split_follows(night):
    """The report of the crash prints prices from before the split; Yahoo has divided them all by now."""
    crash, split = night.full['0700.HK'].index[-9], night.full['0700.HK'].index[-3]
    for f in (night.full['0700.HK'], night.now['0700.HK']):
        halve(f, f.index >= crash, 1.25)
    assert '0700.HK' in night.scan().features and night.asked == [DAY, crash]                 # minus 20%, and the report agrees
    before = night.full['0700.HK'].copy()
    good = night.quotes
    night.quotes = lambda d, codes: {**good(d, codes), 700: dict(good(d, codes)[700], previous=round(before.Close.shift()[d] / (2 if d == split else 1), 3))} if d <= split else good(d, codes)
    halve(night.now['0700.HK'], slice(None))                             # Yahoo has applied the split to the whole history
    halve(night.full['0700.HK'], night.full['0700.HK'].index >= split)   # HKEX prints each day as it was
    scan = night.scan()
    assert not scan.errors and '0700.HK' in scan.features


def test_slow_reports_of_earlier_days_do_not_use_up_the_time_of_the_build(night, monkeypatch):
    clock = [0.]
    monkeypatch.setattr(scanner, 'time', SimpleNamespace(sleep=lambda s: None, monotonic=lambda: clock[0]))
    good = night.quotes

    def quotes(day, codes):
        clock[0] += 50 * (day != DAY)
        return good(day, codes)
    night.quotes = quotes
    for f in (night.full['0700.HK'], night.now['0700.HK']):              # up and down by a fifth, eight days running
        for d in f.index[-10:-2:2]:
            halve(f, [d], 1.25)
    scan = night.scan()
    assert '0700.HK' in scan.features and len(night.asked) == 1 + 2 and clock[0] == 100      # the 60 seconds are over in the second


@pytest.mark.parametrize('night', [MONDAY], indirect=True)
def test_a_stock_suspended_right_after_a_half_day_is_not_scanned(night):
    """Its row has the official close and no volume, the half-day before it Yahoo's own price: a move without a volume,
    which counted as a traded day. The stock was scanned with an invented volume."""
    one_price(night, *STOCKS)
    f = night.now['0700.HK']
    f.loc[EVE, ['Open', 'High', 'Low', 'Close', 'Adj Close']] = night.full['0700.HK'].Close[EVE] * 1.003
    for f in (night.full['0700.HK'], night.now['0700.HK']):
        f.loc[MONDAY, ['Open', 'High', 'Low', 'Close', 'Adj Close']] = night.full['0700.HK'].Close[EVE]
        f.loc[MONDAY, 'Volume'] = 0
    night.unread = True
    assert '0700.HK' in night.scan().features                            # without the report it cannot be told apart
    good, night.unread = night.quotes, False
    for quote in (None, dict(good(MONDAY, [])[700], volume=None)):
        night.quotes = lambda day, codes, quote=quote: {**good(day, codes), 700: quote}
        scan = night.scan()
        assert '0700.HK' not in scan.features and scan.no_volume == ['0700.HK'] and not scan.stale
        assert scan.left_out['0700.HK'].index[-1] == MONDAY and '0005.HK' in scan.features


@pytest.mark.parametrize('night', [MONDAY + pd.Timedelta(days=3)], indirect=True)
def test_a_split_on_a_half_day_is_found_the_next_day(night):
    """Yahoo's half-day row has no volume, and only rows with one were looked at."""
    before = night.full['0700.HK'].Close[pd.Timestamp('2026-12-23')]
    one_price(night, *STOCKS)
    for f in (night.full['0700.HK'], night.now['0700.HK']):
        halve(f, f.index >= EVE)
    previous_close(night, EVE, round(before / 2, 3))
    scan = night.scan()
    assert scan.split == ['0700.HK'] and scan.left_out['0700.HK'].index[-1] == pd.Timestamp('2026-12-23')


@pytest.mark.parametrize('night', [MONDAY], indirect=True)
def test_the_half_day_report_is_read_even_when_the_time_for_others_is_over(night, monkeypatch):
    """Without it a dividend cannot be placed, and every stock with one counts as missing on Monday night."""
    clock = [0.]
    monkeypatch.setattr(scanner, 'time', SimpleNamespace(sleep=lambda s: None, monotonic=lambda: clock[0]))
    one_price(night, *STOCKS)
    good = night.quotes

    def quotes(day, codes):
        clock[0] += 70 * (day != MONDAY)
        return good(day, codes)
    night.quotes = quotes
    jump = night.full['0005.HK'].index[-10]
    for f in (night.full['0005.HK'], night.now['0005.HK']):              # the first stock of the scan uses up the time
        for c in ('Open', 'High', 'Low', 'Close', 'Adj Close'):
            f.loc[jump, c] = round(f.loc[jump, c] / 1.3, 2)
    dividend(night, '9988.HK', MONDAY, .02)
    night.blank(MONDAY)
    scan = night.scan()
    assert not scan.errors and night.asked[:2] == [MONDAY, jump] and EVE in night.asked


def test_a_wrong_newest_close_is_not_called_a_split(night):
    """The conversion for a later split belongs to earlier days only; here it blamed a previous close that agrees."""
    night.now['0700.HK'].loc[DAY, ['Close', 'Adj Close']] = night.full['0700.HK'].Low[DAY] * .94
    night.now['0700.HK'].loc[DAY, 'Low'] = night.full['0700.HK'].Low[DAY] * .94
    scan = night.scan()
    assert '拆股' not in scan.errors['0700.HK'] and '收盘价官方' in scan.errors['0700.HK'] and not scan.split and scan.stale == ['0700.HK']


@pytest.mark.parametrize('ago, days, said', [(1, 9, '不能和现在的价比'), (13, 21, '现在已经过了，该卖出了'), (18, 26, None)])
def test_a_position_from_before_a_late_split_says_that_its_prices_are_old(live, phone, ago, days, said):  # noqa: F811
    """"请看有没有跌到 139.26" stood there while the split stock traded at 74.90; the reader would think that the stop was hit."""
    index = sessions('2026-10-02', DAY)
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6, 'est_bar': False, 'open_unknown': False}, index=index)
    sig = pd.DataFrame([dict(date=index[-days - 1], side='LONG', state='READY', score=90, close=100., stop=95.)])
    with pytest.MonkeyPatch.context() as m:
        m.setattr(build_site, 'signals', lambda f: sig)
        rows = build_site.left_out_follow({'0700.HK': f.iloc[:-ago]}, DAY, None, ['0700.HK'])
        plain = build_site.left_out_follow({'0700.HK': f.iloc[:-ago]}, DAY, None)
    assert bool(rows) == bool(said)
    if not said:
        return
    live['stocks']['0700.HK']['follow'], live['left_out'] = [], {}
    live['stocks'].pop('0700.HK'); live['rank'] = [r for r in live['rank'] if r['ticker'] != '0700.HK']
    live['left_out'] = rows
    text = phone(live, "return seen('follow')")
    assert rows['0700.HK'][0]['today'] == days and said in text and '拆股' in text and '有没有跌到' not in text
    live['left_out'] = plain
    assert '有没有跌到 95.00' in phone(live, "return seen('follow')")
