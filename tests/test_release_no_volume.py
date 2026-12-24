"""A source that answers with placeholders is not ready; a broken connection must say so in plain words."""
import json
import sys

import pandas as pd
import pytest

import build_site
from edge import data, scanner
from edge.data import BENCHMARK
from test_phone_page import demo, live, phone  # noqa: F401  (fixtures)

DAY = pd.Timestamp('2026-12-11')
STOCKS = data.universe().ticker.tolist()


def bars(ticker, blank, moved=False, day=DAY):
    f = data.demo(ticker).assign(close_raw=lambda x: x.close).loc[:day]
    if ticker in blank:                                      # Yahoo's placeholder: one price, no volume
        price = f.close.iloc[-2] * (1.01 if moved else 1)
        f.loc[f.index[-1], ['open', 'high', 'low', 'close', 'close_raw', 'volume']] = [price] * 5 + [0]
    return f


def scan(blank, tickers=None, **kw):
    return scanner.scan_market('live', tickers, loader=lambda t, m, r: bars(t, blank, **kw))


def problem(s):
    q = dict(covered=len(s.features), stale=s.stale, failed=s.failed, no_volume=s.no_volume)
    return build_site.release_problem(dict(meta=dict(mode='live', data_date=str(s.date.date())), quality=q))


@pytest.mark.parametrize('moved', [False, True])             # called "suspended" / silently estimated
def test_many_stocks_without_volume_are_not_published(moved):
    limit = build_site.MAX_NO_VOLUME
    asked = STOCKS[:limit + 3]                               # the gate counts stocks without volume; more healthy ones change nothing
    few, many = scan(STOCKS[:limit], asked, moved=moved), scan(STOCKS[:limit + 1], asked, moved=moved)
    assert few.no_volume == STOCKS[:limit] and not few.stale and problem(few) is None
    assert many.no_volume == STOCKS[:limit + 1] and not many.stale
    assert '没有成交量' in problem(many)


def test_a_half_day_without_any_moved_price_is_not_published():
    """60 stocks at the previous close on 24 December: placeholders, although a half-day never has volume."""
    eve, limit = pd.Timestamp('2025-12-24'), build_site.MAX_NO_VOLUME_HALF_DAY
    asked = STOCKS[:limit + 3]
    assert problem(scan(STOCKS[:limit], asked, day=eve)) is None      # quiet stocks do close unchanged on a half-day
    many = scan(STOCKS[:limit + 1], asked, day=eve)
    assert many.no_volume == STOCKS[:limit + 1] and '收盘价完全没变' in problem(many)


@pytest.mark.parametrize('day', [DAY, pd.Timestamp('2025-12-24')])
def test_yesterdays_index_close_is_not_todays(day):
    """A flat ^HSI bar at the previous close would shift the relative strength of every stock."""
    with pytest.raises(data.StaleDataError, match='和前一个交易日完全相同'):
        scan([BENCHMARK], day=day)
    assert scan([BENCHMARK], STOCKS[:3], moved=True, day=pd.Timestamp('2025-12-24')).features


def test_an_error_page_is_retried_like_a_dropped_connection(monkeypatch):
    """A 502 page raises JSONDecodeError, which is a ValueError; it used to end the whole build."""
    broken, waits = {BENCHMARK, '0005.HK'}, []

    def get_prices(ticker, mode, refresh, *, now, **_):
        if ticker in broken:
            broken.remove(ticker)
            raise json.JSONDecodeError('Expecting value', '<html>502</html>', 0)
        return bars(ticker, [])
    monkeypatch.setattr(scanner, 'get_prices', get_prices)
    monkeypatch.setattr(scanner.time, 'sleep', waits.append)
    s = scanner.scan_market('live', tickers=['0005.HK', '0700.HK'])
    assert len(waits) == 2 and not s.stale and set(s.features) == {'0005.HK', '0700.HK'}


def test_a_half_day_never_has_volume_and_is_still_published():
    eve = pd.Timestamp('2025-12-24')
    s = scan(STOCKS, moved=True, day=eve)
    assert s.date == eve and s.no_volume == [] and len(s.features) > 90 and problem(s) is None


def test_no_connection_for_the_index_is_one_plain_line(monkeypatch, capsys):
    calls = []

    def offline(ticker, *a, **k):
        calls.append(ticker)
        raise ConnectionError('Could not resolve host')
    monkeypatch.setattr(scanner, 'get_prices', offline)
    monkeypatch.setattr(scanner.time, 'sleep', lambda s: None)
    monkeypatch.setattr(sys, 'argv', ['build_site.py', '--mode', 'live'])
    assert build_site.main() == 1
    out = capsys.readouterr().out
    assert out.startswith('NOT PUBLISHED | 读取恒指行情失败') and 'Could not resolve host' in out
    assert calls == [BENCHMARK] * (scanner.RETRIES + 1)


def test_an_outdated_stock_list_is_said_on_the_first_page(live, phone):
    assert live['meta']['universe_asof'] == data.universe().effective_date.iloc[0]
    assert live['meta']['universe_due'] is None              # synthetic build
    assert '股票名单可能旧了' not in phone(live, "return seen('headline')")
    live['meta']['universe_due'] = '2027-03-08'
    assert '股票名单可能旧了：恒生指数 2027 年 3 月 8 日' in phone(live, "return seen('headline')")


@pytest.mark.parametrize('day, due', [('2027-03-05', None), ('2027-03-08', '2027-03-08')])
def test_the_reminder_starts_when_the_next_review_takes_effect(monkeypatch, day, due):
    scanned = scanner.scan_market('demo', tickers=['0700.HK'])
    scanned.mode, scanned.date = 'live', pd.Timestamp(day)
    monkeypatch.setattr(build_site, 'scan_market', lambda *a, **k: scanned)
    monkeypatch.setattr(build_site, 'stock_payload', lambda *a: {})
    assert build_site.build('live', False, 0)['meta']['universe_due'] == due
