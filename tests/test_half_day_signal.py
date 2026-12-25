"""Yahoo has the open of a half-day that evening only. A signal the page showed with it must still be there before the next session."""
import re

import pandas as pd
import pytest

import build_site
from edge import journal
from edge.data import demo as prices
from edge.scanner import scan_market
from test_phone_page import demo, phone  # noqa: F401  (fixtures)

TICKERS = ['0066.HK', '0291.HK', '0700.HK']
DAY = pd.Timestamp('2026-05-28')                                          # 0066 shows a buy signal


@pytest.fixture
def page(monkeypatch, tmp_path):
    """The payload of a session; `gone`: days whose open Yahoo has dropped. The journal grows as on GitHub."""
    monkeypatch.setattr(build_site, 'JOURNAL_DIR', tmp_path)

    def build(end, gone=(), record=False, change=None):
        def load(name, *_):
            b = prices(name).loc[:end]
            if name == '^HSI':
                return b
            hide = b.index.isin(pd.DatetimeIndex(gone))
            b = b.assign(open_unknown=hide, open=b.open.where(~hide, b.close))
            return change(b) if change else b
        monkeypatch.setattr(build_site, 'scan_market', lambda mode, refresh=False: scan_market(mode, TICKERS, loader=load))
        payload = build_site.build('live', False, 0)
        payload['meta']['half_day'] = pd.Timestamp(end) in gone
        if record:
            inp, at = journal.make_input(payload), f'{str(end)[:10]}T12:00:00+00:00'
            states = [c['state'] for c in inp['candidates']]
            same = dict(data_date=inp['data_date'], strategy_version=inp['strategy_version'], code_sha='x')
            journal._append(tmp_path / 'signals.csv', journal.SIGNAL_COLS, [dict(same, recorded_utc=at, **c) for c in inp['candidates']])
            journal._append(tmp_path / 'runs.csv', journal.RUN_COLS, [dict(same, run_utc=at, mode='live', requested=3, covered=3, status='recorded',
                                                                          n_ready=states.count('READY'), n_watch=states.count('WATCH'))])
            assert not journal.problems(tmp_path)
        return payload
    return build


def row(payload):
    return next(r for r in payload['rank'] if r['ticker'] == '0066.HK' and r['side'] == 'LONG')


def test_the_signal_of_the_evening_is_still_there_in_the_morning(page, phone):  # noqa: F811
    unseen = page(DAY, gone=[DAY])
    evening = page(DAY, record=True)
    morning = page(DAY, gone=[DAY])
    assert row(evening)['state'] == 'READY' and row(morning) == dict(row(evening), kept=True)          # the same prices, stop and target
    assert morning['stocks']['0066.HK']['follow'] == []                                                # not also "gone"
    assert all(morning['stocks']['0066.HK'][k] == evening['stocks']['0066.HK'][k] for k in ('signals', 'first_days'))      # table, day count, arrows
    assert morning['research'] == unseen['research']                                                   # the statistics do not know it
    assert [r for r in unseen['rank'] if r != row(unseen)] == [r for r in morning['rank'] if r != row(morning)]
    ready = lambda p: [c for c in journal.make_input(p)['candidates'] if c['state'] == 'READY']
    assert ready(morning) == ready(evening)
    head, card, stock = phone(morning, "const a=[seen('headline'),seen('ready')];go('#stock-0066');return a.concat(seen('setup'))", now='2026-05-28T22:30:00Z')
    assert '1 只股票出现买入信号' in head and '5 月 28 日只开半天，数据源过后删了开盘价。下面是还有真实开盘价的时候算出来的信号。' in head
    for text in (card, stock):
        assert '5 月 28 日只开半天，数据源过后删了开盘价。这是还有真实开盘价的时候算出来的信号，战绩不会算这一次。' in text
        assert '不是买卖建议' in text and not re.search('undefined|NaN|null|规则有一笔旧的', text)


@pytest.mark.parametrize('later', [1, 5, 25])
def test_it_is_followed_like_any_other(page, phone, later):  # noqa: F811
    end = prices('^HSI').index[prices('^HSI').index.get_loc(DAY) + later]
    page(DAY, record=True)
    lost, whole = page(end, gone=[DAY]), page(end)
    follow = lost['stocks']['0066.HK']['follow']
    assert [dict(x) for x in whole['stocks']['0066.HK']['follow']] == [{k: v for k, v in x.items() if k != 'kept'} for x in follow]
    assert all(x.get('kept', False) == (x['signal_date'] == '2026-05-28') for x in follow) and (follow or later == 25)
    if later == 1:
        assert '所以战绩没有算这一次' in phone(lost, "return seen('follow')", now=f'{end.date()}T12:00:00Z')
        trades = lambda p: [a['signal'] for a in p['stocks']['0066.HK']['bt']['h20_r3']['audit']]
        assert '2026-05-28' in trades(whole) and '2026-05-28' not in trades(lost)                      # the record stays without it


@pytest.mark.parametrize('later', [1, 2, 5])
def test_it_is_followed_when_only_one_price_is_left_of_that_day(page, later):
    """From the next session on Yahoo has one price of the half-day, from before the closing auction, and no volume."""
    end = prices('^HSI').index[prices('^HSI').index.get_loc(DAY) + later]
    page(DAY, record=True)

    def one_price(share, dividend=0.):
        def change(b):
            if dividend:                                                   # ex on the last day: every earlier price is lowered
                b['close_raw'] = b.close
                b.loc[b.index < end, ['open', 'high', 'low', 'close']] *= 1 - dividend
            b['volume'] = b.volume.astype(float)
            b.loc[DAY, ['open', 'high', 'low', 'close']] = b.close[DAY] * share
            if dividend:
                b.loc[DAY, 'close_raw'] *= share
            b.loc[DAY, 'volume'] = 0
            return b
        return page(end, change=change)['stocks']['0066.HK']['follow']
    got, = one_price(1.002)
    whole, = page(end)['stocks']['0066.HK']['follow']
    assert got.pop('kept') and got.keys() == whole.keys()
    for k, v in whole.items():                                             # the journal rounds to four decimals
        assert got[k] == (pytest.approx(v, abs=.002) if isinstance(v, float) else v), k
    if later == 2:
        assert one_price(1.002, .02)[0]['stop'] == pytest.approx(whole['stop'] * .98, abs=.002)
    assert [x['status'] for x in one_price(1.03)] == ['REVISED']           # another price altogether: a split, or corrected


def test_only_what_was_shown_and_only_for_the_missing_open(page):
    assert row(page(DAY, gone=[DAY]))['state'] == 'WATCH'                                              # no page ever showed it
    page(DAY, record=True)

    def below_yesterday(b):                                                                            # the close was corrected: no open makes it a signal
        b.loc[DAY, ['close', 'open']] = b.close.shift()[DAY] * .999
        return b

    def opened_above(b):                                                                               # the open is there, and is not the one of that evening
        b.loc[DAY, 'open'] = b.high[DAY]
        return b
    def another_close(b):                                                  # higher than that evening: still, nobody knows on which side it opened
        b.loc[DAY, ['close', 'open']] = b.close[DAY] * 1.001
        return b

    def loud(b):                                                           # the volume was corrected: it fell back on heavy trading
        b['volume'] = b.volume.where(b.index != DAY, b.volume * 9)
        return b
    for gone, change in (([DAY], below_yesterday), ([], opened_above), ([DAY], another_close), ([DAY], loud)):
        now = page(DAY, gone=gone, change=change)
        assert row(now)['state'] == 'WATCH' and not row(now)['kept']
        assert [x['status'] for x in now['stocks']['0066.HK']['follow']] == ['REVISED']


def test_it_is_followed_through_a_suspension_and_beside_a_new_signal(page, phone):  # noqa: F811
    end = prices('^HSI').index[prices('^HSI').index.get_loc(DAY) + 3]
    page(DAY, record=True)

    def suspended(b):
        b.loc[end, ['open', 'high', 'low', 'close']] = b.close.shift()[end]
        b.loc[end, 'volume'] = 0
        return b
    away = page(end, gone=[DAY], change=suspended)
    held, = away['left_out']['0066.HK']
    assert '0066.HK' not in away['stocks'] and (held['status'], held['signal_date'], held['kept']) == ('HELD', '2026-05-28', True)
    now = page(end, gone=[DAY])
    now['rank'].insert(0, dict(row(page(DAY)), kept=False))                 # the same side is there again
    text = phone(now, "go('#stock-0066');return seen('setup')", now=f'{end.date()}T12:00:00Z')
    assert '规则 5 月 29 日开盘已经买了' in text and '。现在才买，结果会不一样。' in text and '战绩按那次算' not in text


@pytest.mark.parametrize('away', [0, 6])
def test_its_time_exit_is_still_told_afterwards(page, away):
    """Codex, PR #40: the journal was read back for the days of a position only, so the exit was gone the day after it."""
    at = prices('^HSI').index
    first = at.get_loc(DAY) + 1
    last = first + 19                                                      # the 20th session
    page(DAY, record=True)

    def quiet(b):                                                          # neither the stop nor the target is touched
        b['volume'] = b.volume.astype(float)
        level = b.close[DAY] * 1.001
        b.loc[b.index.isin(at[first:]), ['open', 'high', 'low', 'close']] = [level, level * 1.002, level * .998, level]
        closed = b.index.isin(at[last:last + away])                        # suspended from its last day on: out at the next opening
        b.loc[closed, ['open', 'high', 'low', 'close']], b.loc[closed, 'volume'] = level, 0
        return b

    def told(payload):
        rows = {**payload['left_out'], **{t: s['follow'] for t, s in payload['stocks'].items()}}['0066.HK']
        return [x for x in rows if x['signal_date'] == '2026-05-28']
    for later in (0, 1, 2):
        end = at[last + away + later]
        got, = told(page(end, gone=[DAY], change=quiet))
        real, = told(page(end, change=quiet))
        assert got == dict(real, kept=True) and (got['status'], got['exit_date']) == ('CLOSED', str(at[last + away].date())), later
