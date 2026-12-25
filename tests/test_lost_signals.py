"""A signal the page has shown must not disappear without a word when the data source changes its history."""
import csv

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import build_site
from edge import journal
from edge.calendar import sessions
from edge.data import StaleDataError, get_prices
from edge.scanner import scan_market as real_scan
from test_phone_page import candidate, demo, live, phone  # noqa: F401  (fixtures)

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
    def run(*signals, without=(), suspended=(), damage=False, every=False, today=TODAY):
        write_journal(tmp_path / 'journal', *signals)
        if damage:
            with (tmp_path / 'journal' / 'runs.csv').open('a') as fh:
                fh.write('half a row')

        def loader(t, mode, refresh):
            if t in without:
                raise StaleDataError(f'{t} 最新日线不是当天')
            f = get_prices(t).loc[:today]
            if t in suspended:
                f.loc[today, ['open', 'high', 'low', 'close', 'volume']] = [f.close.iloc[-2]] * 4 + [0]
            return f
        monkeypatch.setattr(build_site, 'JOURNAL_DIR', tmp_path / 'journal')
        monkeypatch.setattr(build_site, 'scan_market', lambda mode, refresh=False: real_scan(mode, ['1929.HK', '0700.HK', '9901.HK', '9988.HK'], loader=loader))
        payload = build_site.build('live', False, 0)
        rows = {**{t: s['follow'] for t, s in payload['stocks'].items()}, **payload['left_out']}
        text = phone(payload, "return seen('follow')", now=str(today.date()) + 'T12:00:00Z')
        return {t: [r for r in x if every or r['status'] in ('REVISED', 'NO_DATA', 'NO_ENTRY')] for t, x in rows.items()}, text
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
    assert '12 月 9 日收盘后出现过卖出信号' in text and '这次拿不到它的行情' in text and '如果你照着做空了' in text


def test_only_signals_that_could_still_be_held_are_named(page):
    last = sessions('2026-10-01', TODAY)
    rows, _ = page(('0700.HK', str(last[-21].date()), 'LONG'), ('9988.HK', str(last[-22].date()), 'LONG'))
    assert len(rows['0700.HK']) == 1 and rows['9988.HK'] == []


def test_a_suspended_stock_keeps_its_open_position_too(page):
    rows, _ = page(('9901.HK', '2026-01-06', 'SHORT'), suspended=['9901.HK'], every=True, today=pd.Timestamp('2026-01-09'))
    assert [(r['status'], r['side']) for r in rows['9901.HK']] == [('HELD', 'LONG'), ('REVISED', 'SHORT')]


def test_a_damaged_journal_names_nothing(page):
    rows, _ = page(('0700.HK', '2026-12-09', 'LONG'), damage=True)
    assert not any(rows.values())


# --- one stock, bought at 100 on the day after the signal; what the page still says about it afterwards
DAYS = sessions('2026-09-01', '2026-10-30')


def said(*signals, today=20, edit=None, ready=(), left_out=False, gone=False):
    """lost_signals() for signals announced on days (index) with a history that ends on day `today`."""
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6, 'est_bar': False, 'est_uncertain': False}, index=DAYS)
    if edit:
        edit(f)
    f = f.dropna().iloc[:today + 1]
    sig = pd.DataFrame([dict(date=DAYS[i], side='LONG', state='READY', score=90, close=100., stop=95.) for i in ready],
                       columns=['date', 'side', 'state', 'score', 'close', 'stop'])
    scan = SimpleNamespace(date=DAYS[today + left_out], features={} if gone or left_out else {'0700.HK': f},
                           left_out={'0700.HK': f} if left_out else {}, signals={} if gone or left_out else {'0700.HK': sig})
    build_site_signals, build_site.signals = build_site.signals, lambda _: sig
    try:
        rows = build_site.lost_signals(scan, [dict(ticker='0700.HK', side='LONG', data_date=str(DAYS[i].date()), stop='95', target='115') for i in signals])
    finally:
        build_site.signals = build_site_signals
    return [(r['status'], DAYS.get_loc(r['signal_date'])) for r in rows.get('0700.HK', [])]


def flat(day):
    def edit(f):
        f.loc[DAYS[day], ['high', 'low']] = 100.
        f.loc[DAYS[day], 'est_bar'] = True
    return edit


def stopped(day):
    def edit(f):
        f.loc[DAYS[day], 'low'] = 90.
    return edit


def missing(day):
    def edit(f):
        f.loc[DAYS[day]] = np.nan
    return edit


def test_followed_signals_are_not_named_again():
    assert said(10, ready=[10]) == []                          # held
    assert said(10, 11, ready=[10, 11]) == []                  # two evenings in a row
    assert said(10, 11, ready=[10]) == []                      # the second evening is gone; the position was already followed
    assert said(10, 11, ready=[10], today=30, edit=stopped(14)) == []      # also long after it was stopped out


def test_a_position_whose_entry_day_lost_its_price_is_named_every_day_after():
    """0291.HK: announced on 23 Dec 2026, bought on the half-day of 24 Dec. The page said "still held" that evening;
    once Yahoo keeps only one price for the day the rule has no entry, and the position was gone without a word."""
    assert said(10, ready=[10], today=11, edit=flat(11)) == []             # that evening follow_up() says why
    for today in (12, 13, 20):
        assert said(10, ready=[10], today=today, edit=flat(11)) == [('NO_ENTRY', 10)]
        assert said(10, ready=[10], today=today, edit=missing(11)) == [('NO_ENTRY', 10)]


def test_every_lost_signal_is_named_not_only_the_latest():
    assert said(5, 15, ready=[15]) == [('REVISED', 5)]
    assert said(5, 15) == [('REVISED', 5), ('REVISED', 15)]
    assert said(10, 14, ready=[10], edit=stopped(14)) == [('REVISED', 14)]  # announced on the evening the earlier trade ended


def test_a_signal_whose_entry_day_is_not_confirmed_is_named():
    assert said(20, ready=[20], left_out=True) == [('NO_DATA', 20)]
    assert said(18, ready=[18], left_out=True) == []           # held up to the last confirmed day: follow_up() has it
    assert said(20, ready=[20]) == []                          # announced today
    assert said(18, gone=True) == [('NO_DATA', 18)]


def test_an_odd_price_in_the_journal_does_not_stop_the_page():
    scan = SimpleNamespace(date=DAYS[20], features={}, left_out={}, signals={})
    row, = build_site.lost_signals(scan, [dict(ticker='0700.HK', side='LONG', data_date='2026-09-20', stop='', target='n/a')])['0700.HK']
    assert row['stop'] is None and row['target'] is None


def test_only_signals_not_candidates_are_announced(tmp_path):
    write_journal(tmp_path, ('0700.HK', '2026-12-09', 'LONG'))
    for name, old, new in (('signals.csv', 'READY', 'WATCH'), ('runs.csv', ',1,0,recorded', ',0,1,recorded')):
        (tmp_path / name).write_text((tmp_path / name).read_text().replace(old, new))
    assert journal.problems(tmp_path) == [] and journal.announced(tmp_path, '2026-12-01') == []


def test_bytes_that_are_not_text_are_a_named_problem(tmp_path):
    write_journal(tmp_path, ('0700.HK', '2026-12-09', 'LONG'))
    with (tmp_path / 'signals.csv').open('ab') as fh:
        fh.write(b'\xff\xfe\n')
    assert journal.problems(tmp_path) == ['signals.csv：有无法识别的字符'] and journal.announced(tmp_path, '2026-12-01') == []
    assert 'problem' in journal.summary(tmp_path)


def test_the_page_explains_a_lost_entry_day(live, phone):  # noqa: F811
    live['stocks']['1088.HK']['follow'] = [dict(status='NO_ENTRY', side='LONG', signal_date='2026-12-23', entry_date='2026-12-24', stop=22.2, target=26.9)]
    text = phone(live, "return seen('follow')")
    assert '照规则要看12 月 24 日的开盘价才决定要不要买入，但那个开盘价现在没法确认' in text and '止损价是 22.20' in text and '说不准' in text


def test_a_stock_that_left_the_index_is_said_to_have_left(phone, live):  # noqa: F811
    """On the first evening of a new list the page said "no prices today" and showed the code twice as a name."""
    scan = SimpleNamespace(date=DAYS[20], features={}, left_out={}, signals={})
    said_before = dict(side='SHORT', data_date=str(DAYS[15].date()), stop='67.36', target='57.2')
    rows = build_site.lost_signals(scan, [dict(said_before, ticker=t) for t in ('9876.HK', '0700.HK')])
    assert [rows[t][0]['status'] for t in ('9876.HK', '0700.HK')] == ['LEFT_INDEX', 'NO_DATA']
    live['left_out'] = {'9876.HK': rows['9876.HK']}
    text = phone(live, "return seen('follow')")
    assert '已经不在恒生指数的名单里' in text and '这次拿不到' not in text
    assert text.count('9876') == 1 and '止损价是 67.36' in text and '请自己看行情' in text


# --- a half-day whose real range is gone the next morning
def held_over_a_half_day(side, close):
    """Entered at 100 on day 1; day 2 was a half-day of which only the close is left."""
    f = pd.DataFrame({'open': 100., 'high': 100.5, 'low': 99.5, 'close': 100., 'volume': 1e6, 'est_bar': False, 'est_uncertain': False}, index=DAYS[:4])
    f.loc[DAYS[2]] = [close, close + .5, close - .5, close, 5e5, True, False]
    sig = pd.DataFrame([dict(date=DAYS[0], side=side, state='READY', score=90, close=100., stop=95. if side == 'LONG' else 105.,
                             target=115., failed_gates='', break_date=DAYS[0], anchor=99.)])
    return f, sig, build_site.follow_up(f, build_site.simulate(f, sig, build_site.Config(), build_site.PLAN_DAYS, **build_site.COSTS))


def test_an_open_position_says_on_which_days_the_stop_could_not_be_seen(live, phone):  # noqa: F811
    """The page of 24 December said "stopped out" from real prices, the next one "still held" without them."""
    f, _, (row,) = held_over_a_half_day('LONG', 99.)
    assert row['status'] == 'HELD' and row['close_only'] == [str(DAYS[2].date())]
    f.est_bar = False
    assert 'close_only' not in build_site.follow_up(f, build_site.simulate(f, held_over_a_half_day('LONG', 99.)[1], build_site.Config(), 20, **build_site.COSTS))[0]
    live['stocks']['1088.HK']['follow'] = [dict(row, signal_date='2026-12-22', entry_date='2026-12-23', close_only=['2026-12-24'])]
    for screen in ('follow', 'setup'):
        text = phone(live, f"go('#stock-1088');return seen('{screen}')")
        assert '12 月 24 日的行情现在只有收盘价，看不出盘中有没有碰到这两个价；要是那天的页面说过该卖出，以那天为准' in text
    del live['stocks']['1088.HK']['follow'][0]['close_only']
    assert '只有收盘价' not in phone(live, "return seen('follow')")


@pytest.mark.parametrize('side, close', [('LONG', 94.), ('SHORT', 106.)])
def test_a_stop_seen_only_at_the_close_is_not_called_a_gap_at_the_opening(live, phone, side, close):  # noqa: F811
    f, sig, (row,) = held_over_a_half_day(side, close)
    assert (row['status'], row['reason'], row['exit_date'], row['exit']) == ('CLOSED', 'STOP_CLOSE', str(DAYS[2].date()), close)
    assert sum(t['reason'] == 'STOP_CLOSE' for t in build_site.stock_payload(f.assign(ma10=1., ma20=1., ma50=1.), sig)['bt']['h20_r3']['trades']) == 1
    live['stocks']['1088.HK']['follow'] = [dict(row, signal_date='2026-12-21', entry_date='2026-12-22', exit_date='2026-12-23')]
    follow, head = phone(live, "return[seen('follow'),seen('headline')]")
    assert '12 月 23 日只有收盘价，已经过了止损价，按' in follow and '开盘直接跳过' not in follow + head
    f.est_bar = False                                          # with a real opening it stays a gap
    trades = build_site.simulate(f.assign(open=f.close), sig, build_site.Config(), 20, **build_site.COSTS)
    assert [build_site.exit_reason(f, r) for r in trades.itertuples()] == ['STOP_GAP']


def test_an_exit_of_an_evening_without_a_page_is_announced_first(live, phone):  # noqa: F811
    """The last page had said "still held". The next one, days later, listed the exit last, as long over, and its headline said nothing."""
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6}, index=sessions('2026-11-02', '2026-12-23'))
    f.loc['2026-12-17', 'low'] = 94.
    sig = pd.DataFrame([dict(date=pd.Timestamp('2026-12-01'), side='LONG', state='READY', score=90, close=100., stop=95.)])
    rows = lambda told: build_site.follow_up(f, build_site.simulate(f, sig, build_site.Config(), build_site.PLAN_DAYS, **build_site.COSTS), told)
    held = dict(status='HELD', side='LONG', signal_date='2026-12-21', entry_date='2026-12-22', entry=99., stop=94.5, target=112.5, sessions=2, ret=.01)
    got = {}
    for told in ('2026-12-15', '2026-12-17', None):
        live['stocks']['0700.HK']['follow'], live['stocks']['1088.HK']['follow'] = rows(told), [held]
        got[told] = phone(live, "return[seen('headline'),withClass('follow','past').map(r=>r.seen)]")
    head, (first, second) = got['2026-12-15']
    assert '旧信号该离场了：腾讯控股（12 月 17 日碰到止损价），看下面' in head
    assert '该卖出了' in first and '12 月 17 日碰到止损价，按 95.00 卖出。那天的结果没有更新出来，所以现在才说。' in first and '还拿着' in second
    for told in ('2026-12-17', None):                          # said on that evening: over
        head, (first, second) = got[told]
        assert '旧信号该离场了' not in head and '还拿着' in first and '12 月 17 日已卖出' in second and '现在才说' not in second


def test_an_exit_is_not_announced_for_a_signal_that_no_page_showed(live, phone, monkeypatch):  # noqa: F811
    """Signal, purchase and stop all fell between two pages: "it is time to sell" went to a reader who was never told to buy."""
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6, 'open_unknown': False}, index=sessions('2026-11-02', '2026-12-23'))
    f.loc['2026-12-21', 'low'] = 94.
    sig = pd.DataFrame([dict(date=pd.Timestamp('2026-12-16'), side='LONG', state='READY', score=90, close=100., stop=95.)])
    for unknown, title in ((False, '12 月 21 日已卖出'), (True, '该卖出了')):
        f.loc['2026-12-21', 'open_unknown'] = unknown                         # True: the end is UNSETTLED, not CLOSED
        for told, announced in (('2026-12-15', False), ('2026-12-16', True)):
            tr = build_site.simulate(f, sig, build_site.Config(), build_site.PLAN_DAYS, **build_site.COSTS)
            live['stocks']['0700.HK']['follow'] = rows = build_site.follow_up(f, tr, told)
            head, row = phone(live, "return[seen('headline'),seen('follow')]")
            assert (rows[0].get('unsaid', False), '旧信号该离场了' in head, '现在才说' in row) == (announced,) * 3
            assert announced or title in row
    f.loc['2026-12-21':, ['low', 'open_unknown']] = [[99., False], [99., False], [94., False]]     # the stop falls on the day of this page
    for told, unseen in (('2026-12-15', True), ('2026-12-16', False), (None, False)):
        # The record can miss a page: its step failed that evening. A call to sell that is not needed does less harm than a missing one.
        live['stocks']['0700.HK']['follow'] = build_site.follow_up(f, build_site.simulate(f, sig, build_site.Config(), build_site.PLAN_DAYS, **build_site.COSTS), told)
        head, row = phone(live, "return[seen('headline'),seen('follow')]")
        assert '旧信号该离场了' in head and '该卖出了' in row and '现在才说' not in row and ('你没有照着买入的话，不用理会' in row) == unseen
    # Two days later the stock has no price: what was said on its last evening is not news again.
    told = lambda day: build_site.left_out_follow({'0700.HK': f.assign(est_bar=False)}, pd.Timestamp('2026-12-28'), day)
    monkeypatch.setattr(build_site, 'signals', lambda f: sig)
    assert [told(day)['0700.HK'][0]['unsaid'] for day in ('2026-12-23', '2026-12-22', '2026-12-15')] == [False, True, False]     # the last: no page had the signal


def test_what_happened_while_the_page_was_not_updated_is_told_afterwards(page, monkeypatch):
    """12 runs in a row failed from 16 to 22 December. A position that ended on the first of six such evenings was
    on the last page as "still held" and never mentioned again; so was a signal that was not filled."""
    days = [str(d.date()) for d in sessions('2026-11-02', TODAY)]
    f = get_prices('1929.HK').loc[:TODAY]
    trades = [dict(signal_date=days[-12], entry_date=days[-11], exit_date=days[-7], side='LONG', entry=100., exit=95., reason='STOP', net_return=-.05)]
    skipped = [dict(signal_date=days[-8], entry_date=days[-7], side='LONG', status='SKIPPED', reason='ENTRY_GAP')]
    tr = pd.DataFrame([{k: pd.Timestamp(v) if k.endswith('date') else v for k, v in t.items()} for t in trades])
    tr.attrs.update(open=None, unsettled=None, audit=pd.DataFrame(skipped).assign(entry_date=pd.Timestamp(days[-7]), signal_date=pd.Timestamp(days[-8])))
    told = lambda last: [r['status'] for r in build_site.follow_up(f, tr, last)]
    assert told(days[-8]) == ['CLOSED', 'SKIPPED']             # no page since the day before: both are news
    assert told(days[-7]) == told(days[-2]) == told(None) == []            # already said that evening
    assert build_site.follow_up(f, tr, days[-8])[0]['unsaid'] is True
    tr.attrs['audit']['reason'] = 'ESTIMATED_ENTRY_BAR'
    assert told(days[-8]) == ['CLOSED']                        # lost_signals() says that one
    seen = []
    monkeypatch.setattr(build_site, 'follow_up', lambda f, tr, last=None: seen.append(last) or [])
    page((REAL[0], days[-8], 'LONG'), (REAL[0], days[-1], 'LONG'))         # built for days[-8], and earlier today
    assert set(seen) == {days[-8]}
    page((REAL[0], days[-8], 'LONG'), damage=True)
    assert seen[-1] is None
