"""Bundled stock list: the two files must describe the same 95 stocks, and an outdated list must be noticed."""
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from edge import data
from edge.calendar import half_days, sessions
from edge.history import MembershipHistory
from test_phone_page import demo, phone  # noqa: F401  (fixtures)

SECURITIES = pd.read_csv(data.ROOT / 'data' / 'hkex_securities.csv', dtype=str, keep_default_na=False)


def test_both_files_list_the_same_stocks_with_usable_fields():
    u = data.universe()
    assert u.ticker.tolist() == [c.lstrip('0').zfill(4) + '.HK' for c in u.code]
    assert u.sector.nunique() == 7 and u.effective_date.nunique() == 1
    assert SECURITIES.code.is_unique and set(SECURITIES.code) == set(u.code)
    assert SECURITIES.board_lot.str.fullmatch(r'[1-9]\d*').all()
    assert SECURITIES.short_designated.isin(['Y', 'N']).all()
    assert SECURITIES.name_zh.str.strip().ne('').all() and SECURITIES.name_zh.is_unique
    assert SECURITIES.as_of.nunique() == 1


def test_the_phone_page_states_the_date_of_the_bundled_list(demo, phone):
    listed = data.universe().effective_date.iloc[0]
    assert demo['meta']['universe_asof'] == listed
    assert f'恒指 {listed} 快照（95 只）' in phone(demo, "return seen('quality')")


def test_review_dates_match_the_officially_dated_lists():
    listed = [str(s.effective) for s in MembershipHistory.load().snapshots] + [data.universe().effective_date.iloc[0]]
    assert listed == ['2023-12-04', '2024-12-09', '2026-12-07']
    for day in listed:
        assert str(data.next_review(pd.Timestamp(day) - pd.Timedelta(days=1)).date()) == day
        assert data.next_review(day).month == 3


@pytest.mark.parametrize('now, outdated', [('2026-12-23', False), ('2027-03-05', False), ('2027-03-08', True), ('2027-06-01', True)])
def test_a_scan_after_the_next_review_says_the_list_may_be_outdated(monkeypatch, tmp_path, caplog, now, outdated):
    idx = sessions('2026-06-01', now)
    frame = pd.DataFrame(100., index=idx, columns=['Open', 'High', 'Low', 'Close', 'Adj Close', 'Volume'])
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(
        Ticker=lambda t: SimpleNamespace(history=lambda **kw: frame.copy())))
    for ticker in (data.BENCHMARK, '0700.HK'):
        data.get_prices(ticker, 'live', now=f'{now}T18:00:00+08:00', db_path=tmp_path / 'p.sqlite')
    assert caplog.text.count('恒指季检应已在 2027-03-08 生效') == outdated


def test_2027_calendar_matches_the_official_hkex_schedule():
    """HKEX circular SEHK CT 077 2026, "Hong Kong Securities Market Holiday Schedule for Year 2027", read 2026-12-24."""
    year = pd.bdate_range('2027-01-01', '2027-12-31')
    closed = [f'{d:%m-%d}' for d in year.difference(sessions('2027-01-01', '2027-12-31'))]
    assert closed == ['01-01', '02-08', '02-09', '03-26', '03-29', '04-05', '05-13', '06-09', '07-01',
                      '09-16', '10-01', '10-08', '12-27']
    assert [f'{d:%m-%d}' for d in half_days() if d.year == 2027] == ['02-05', '12-24', '12-31']
