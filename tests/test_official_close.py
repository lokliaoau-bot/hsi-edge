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


@pytest.fixture
def night(request, monkeypatch, tmp_path):
    """Three stocks and the index as Yahoo had them in the evening; `blank()` is what it does after midnight."""
    last = getattr(request, 'param', DAY)
    now = last + pd.Timedelta(days=1, hours=3) if last == EVE else NOW
    days = sessions('2025-01-02', last)
    full = {t: yahoo(t, days) for t in [*STOCKS, data.BENCHMARK]}
    state = SimpleNamespace(full=full, now={t: f.copy() for t, f in full.items()}, asked=[], db=tmp_path / 'bars.sqlite')

    def quotes(day, codes):
        state.asked.append(day)
        if state.unread:
            raise ReportUnavailable('HTTPError')
        return {int(t[:-3]): dict(previous=1., turnover=1., close=round(f.Close[day], 2), high=round(f.High[day], 2),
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
