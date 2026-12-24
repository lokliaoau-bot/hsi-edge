"""A signal the page has shown must not disappear without a word when the data source changes its history."""
import csv

import pandas as pd
import pytest

import build_site
from edge import journal
from edge.calendar import sessions
from edge.data import StaleDataError, get_prices
from edge.scanner import scan_market as real_scan
from test_phone_page import phone  # noqa: F401  (fixture)

TODAY = pd.Timestamp('2026-12-11')
REAL = ('1929.HK', '2026-11-19', 'LONG')                       # a signal the demo prices do have


def write_journal(folder, *signals):
    """Consistent files as edge/journal.py writes them: (ticker, date, side) per announced signal."""
    folder.mkdir(exist_ok=True)
    days = sorted({date for _, date, _ in signals})
    base = lambda date: dict(data_date=date, strategy_version='B3', code_sha='abc')
    with (folder / 'signals.csv').open('w', newline='') as fh:
        w = csv.DictWriter(fh, journal.SIGNAL_COLS, lineterminator='\n')
        w.writeheader()
        for ticker, date, side in sorted(signals, key=lambda s: s[1]):
            w.writerow({**dict.fromkeys(journal.SIGNAL_COLS, ''), **base(date), 'recorded_utc': date + 'T10:00:00+00:00', 'ticker': ticker,
                        'code': '0' + ticker[:4], 'side': side, 'state': 'READY', 'score': 100, 'close': 100, 'stop': 95.5, 'target': 113.5})
    with (folder / 'runs.csv').open('w', newline='') as fh:
        w = csv.DictWriter(fh, journal.RUN_COLS, lineterminator='\n')
        w.writeheader()
        for date in days:
            w.writerow({**base(date), 'run_utc': date + 'T10:00:00+00:00', 'mode': 'live', 'requested': 95, 'covered': 95,
                        'n_ready': sum(d == date for _, d, _ in signals), 'n_watch': 0, 'status': 'recorded'})
    assert journal.problems(folder) == []


@pytest.fixture
def page(monkeypatch, tmp_path, phone):
    def run(*signals, without=(), damage=False):
        write_journal(tmp_path / 'journal', *signals)
        if damage:
            with (tmp_path / 'journal' / 'runs.csv').open('a') as fh:
                fh.write('half a row')

        def loader(t, mode, refresh):
            if t in without:
                raise StaleDataError(f'{t} 最新日线不是当天')
            return get_prices(t).loc[:TODAY]
        monkeypatch.setattr(build_site, 'JOURNAL_DIR', tmp_path / 'journal')
        monkeypatch.setattr(build_site, 'scan_market', lambda mode, refresh=False: real_scan(mode, ['1929.HK', '0700.HK', '9988.HK'], loader=loader))
        payload = build_site.build('live', False, 0)
        rows = {**{t: s['follow'] for t, s in payload['stocks'].items()}, **payload['left_out']}
        text = phone(payload, "return seen('follow')", now='2026-12-11T12:00:00Z')
        return {t: [r for r in x if r['status'] in ('REVISED', 'NO_DATA')] for t, x in rows.items()}, text
    return run


def test_a_signal_that_today_s_data_no_longer_has_is_still_named(page):
    rows, text = page(('0700.HK', '2026-12-09', 'LONG'), REAL)
    assert rows['0700.HK'] == [dict(status='REVISED', side='LONG', signal_date='2026-12-09', stop=95.5, target=113.5)]
    assert rows['1929.HK'] == []                               # still there: followed by the rule as before
    assert '12 月 9 日收盘后出现过买入信号' in text and '重新算就不成立了' in text and '止损价是 95.50，目标价是 113.50' in text
    assert '说不准' in text and '如果你照着买入了' in text and 'undefined' not in text


def test_a_signal_of_a_stock_without_data_is_still_named(page):
    rows, text = page(('9988.HK', '2026-12-09', 'SHORT'), without=['9988.HK'])
    assert [r['status'] for r in rows['9988.HK']] == ['NO_DATA']
    assert '12 月 9 日收盘后出现过卖出信号' in text and '今天拿不到它的行情' in text and '如果你照着做空了' in text


def test_only_signals_that_could_still_be_held_are_named(page):
    last = sessions('2026-10-01', TODAY)
    rows, _ = page(('0700.HK', str(last[-21].date()), 'LONG'), ('9988.HK', str(last[-22].date()), 'LONG'))
    assert len(rows['0700.HK']) == 1 and rows['9988.HK'] == []


def test_a_damaged_journal_names_nothing(page):
    rows, _ = page(('0700.HK', '2026-12-09', 'LONG'), damage=True)
    assert not any(rows.values())


@pytest.mark.parametrize('row, named', [
    (dict(status='HELD', side='LONG', signal_date='2026-12-08'), False),
    (dict(status='HELD', side='SHORT', signal_date='2026-12-08'), True),
    (dict(status='CLOSED', side='LONG', signal_date='2026-12-07', exit_date='2026-12-10'), False),
    (dict(status='CLOSED', side='LONG', signal_date='2026-12-01', exit_date='2026-12-08'), True),        # another, earlier trade
    (dict(status='SKIPPED', side='LONG', signal_date='2026-12-10'), True)])
def test_a_signal_already_followed_is_not_named_twice(row, named):
    scan = type('S', (), dict(left_out={}, signals={'0700.HK': pd.DataFrame(dict(date=[], side=[], state=[]))}))
    said = [dict(ticker='0700.HK', side='LONG', data_date='2026-12-09', stop='95.5', target='113.5')]
    assert bool(build_site.lost_signals(scan, {'0700.HK': [row]}, said)) is named
