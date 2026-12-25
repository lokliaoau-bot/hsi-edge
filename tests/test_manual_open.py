"""The box for the reader's own opening price, on a day whose open nobody gave (24 Dec 2026: a half-day)."""
import json
import re

import pytest

import build_site
from edge.data import demo as prices
from edge.strategy import features_from_closes, signals
from test_phone_page import DAY, candidate, demo, live, phone  # noqa: F401  (fixtures)

TYPE = "go('#stock-1088');const box=$('setup').all(e=>e.attrs.id==='myOpen')[0];box.value=%s;box.fire('input');return seen('setup')"


def last_rows(bars, index):
    """The features and the rows of the newest day, for a history that ends there."""
    f = features_from_closes(bars, index)
    s = signals(f)
    return f, {r.side: r for r in s[s.date == f.index[-1]].itertuples()}


def compare(ticker, days, index):
    """Hide the newest open, as on a half-day. Whatever the real one was: is the answer that of the program that knows it?"""
    whole, seen = prices(ticker), dict(signal=0, no_signal=0, wrong_side=0, nothing=0)
    for day in days:
        bars = whole.loc[:day].iloc[-260:]
        _, truth = last_rows(bars, index)
        hidden = bars.assign(open_unknown=bars.index == bars.index[-1])
        hidden.loc[hidden.index[-1], 'open'] = hidden.close.iloc[-1]
        f, rows = last_rows(hidden, index)
        ready = {side for side, r in truth.items() if r.state == 'READY'}
        for side, r in rows.items():
            assert r.state != 'READY'
            then, up, bar = build_site.only_the_open(f, r), 1 if side == 'LONG' else -1, bars.iloc[-1]
            right = up * (bar.close - bar.open) > 0
            if then is None:
                assert side not in ready
                seen['nothing'] += 1
            elif right:
                assert then['gates'] == [g for g in truth[side].failed_gates.split('; ') if g], (ticker, day, side)
                assert (side in ready) == (not then['gates']) == (then['open_range'] is not None)
                seen['signal' if side in ready else 'no_signal'] += 1
            else:
                assert side not in ready
                seen['wrong_side'] += 1
        assert ready <= set(rows)                                         # none that the page would not even mention
    return seen


def test_it_says_what_the_program_says_when_it_knows_the_open():
    """Every signal of three stocks and the days around it. A wider run on 25 Dec 2026 is in IMPLEMENTATION_STATUS.md."""
    index, seen = prices('^HSI').close, {}
    for ticker in ('0066.HK', '0291.HK', '0700.HK'):
        s = signals(features_from_closes(prices(ticker), index))
        at = prices(ticker).index
        near = {at[at.get_loc(d) + k] for d in s[s.state == 'READY'].date[-8:] for k in (-1, 0, 1) if at.get_loc(d) + k < len(at)}
        for k, n in compare(ticker, sorted(near), index).items():
            seen[k] = seen.get(k, 0) + n
    assert min(seen.values()) > 0, seen


def test_the_day_may_itself_be_a_new_breakout():
    """Then the rule starts again and waits three days. compare() checks the same answer against the program."""
    index, day = prices('^HSI').close, '2026-10-26'                          # 0006 broke out six sessions before, and again
    compare('0006.HK', [day], index)
    bars = prices('0006.HK').loc[:day].iloc[-260:]
    bars = bars.assign(open_unknown=bars.index == bars.index[-1], open=bars.open.where(bars.index != bars.index[-1], bars.close))
    f, rows = last_rows(bars, index)
    assert build_site.only_the_open(f, rows['LONG']) == dict(gates=['waiting_pullback'], open_range=None)


def test_a_known_open_leaves_nothing_to_fill_in():
    index = prices('^HSI').close
    bars = prices('0066.HK').loc[:'2026-05-28'].iloc[-260:].copy()
    bars.loc[bars.index[-1], 'open'] = bars.high.iloc[-1]                   # it closed below its open, and above the day before
    f, rows = last_rows(bars, index)
    assert f.close.iloc[-1] > f.close.iloc[-2] and rows['LONG'].failed_gates == 'trigger'
    assert build_site.only_the_open(f, rows['LONG']) is None
    f, rows = last_rows(bars.assign(open_unknown=bars.index == bars.index[-1]), index)
    assert build_site.only_the_open(f, rows['LONG'])['gates'] == []


def waiting(live, side='LONG', gates=(), close=100., before=99., low=98., high=101., half=True, **more):  # noqa: F811
    """1088 waits for its third step on a day without an open."""
    up = side == 'LONG'
    then = dict(gates=list(gates), open_range=None if gates else [97.5, 102.] if up else [98., 102.5])
    row = candidate('1088.HK', side, gates=['trigger', *(g for g in gates if g != 'waiting_pullback')], if_open=then, name='中国神华')
    live['rank'] = [r for r in live['rank'] if r['ticker'] != '1088.HK'] + [{**row, **more}]
    b = live['stocks']['1088.HK']['bars']
    for k, v in dict(c=close, raw=close, h=high, l=low, o=None).items():
        b[k][-1] = v
    b['c'][-2] = before
    live['meta']['half_day'] = half
    return live


@pytest.mark.parametrize('side, before, typed, said', [
    ('LONG', 99., '99.5', '收盘 100.00 高过开盘价，这一步完成了。11 项都满足，照规则，12 月 23 日收盘后就是买入信号。规则会在 12 月 24 日开盘时买入：开盘价要在 97.50 到 102.00 之间'),
    ('LONG', 99., '100', '收盘 100.00 没有高过开盘价，这一步没完成，所以没有信号'), ('LONG', 99., '100.5', '这一步没完成，所以没有信号'),
    ('SHORT', 100.9, '100.5', '收盘 100.00 低过开盘价，这一步完成了。11 项都满足，照规则，12 月 23 日收盘后就是卖出信号。规则会在 12 月 24 日开盘时做空'),
    ('SHORT', 100.9, '99.5', '收盘 100.00 没有低过开盘价，这一步没完成，所以没有信号')])
def test_the_reader_fills_in_the_open(live, phone, side, before, typed, said):  # noqa: F811
    text = phone(waiting(live, side, before=before), TYPE % json.dumps(typed))
    assert f'按你填的 {float(typed):.2f} 算：' in text and said in text and not re.search('undefined|NaN|null', text)
    assert '这天只开半天，数据源过后不留真实的开盘价，所以程序没法判断' in text and '开盘价不对' not in text
    if '11 项都满足，' in said:                                         # AGENTS.md rule 8
        assert ('照这套规则买过 308 次' if side == 'LONG' else '照这套规则做空过 245 次') in text and '以上只是按你填的价试算，不是买卖建议' in text
        assert '不会放到“信号”页，也不算进战绩' in text


def test_other_conditions_and_an_older_position_still_count(live, phone):  # noqa: F811
    assert '不过还差 1 项：大方向还没转上，所以还是没有信号' in phone(waiting(live, gates=['trend']), TYPE % '"99.5"')
    assert '这天本身又是一次放量突破，规则要从头再等 3 天，所以还没有信号' in phone(waiting(live, gates=['waiting_pullback']), TYPE % '"99.5"')
    live = waiting(live)
    live['stocks']['1088.HK']['follow'] = [dict(status='HELD', side='LONG', signal_date='2026-12-21', entry_date='2026-12-22', entry=99., stop=95., target=111., sessions=2, ret=.01)]
    text = phone(live, TYPE % '"99.5"')
    assert '不过规则手上还有之前那笔，那笔结束以前不会再买入' in text and '规则会在' not in text


@pytest.mark.parametrize('typed, said', [('99.5', '按你填的 99.50 算'), ('９９．５', '按你填的 99.50 算'), ('98', '按你填的 98.00 算'), ('97.9', '不在这天的最低价 98.00 和最高价 101.00 之间'),
                                         ('995', '请看有没有打错'), ('99,5', '请只填数字'), ('abc', '请只填数字'), ('-1', '请只填数字'), ('0', '请只填数字'), ('', None)])
def test_what_is_typed(live, phone, typed, said):  # noqa: F811
    text = phone(waiting(live), TYPE % json.dumps(typed))
    assert said in text if said else not re.search('按你填的|请只填|打错', text)
    assert ('这一步完成了' in text) == ('按你填的' in (said or ''))


def test_the_box_is_only_there_when_the_open_decides(live, phone):  # noqa: F811
    """The reader's own case, 0291 on 24 Dec 2026: it closed at 23.32 after 23.38, so no open could complete the step, but the page blamed the open."""
    look = "go('#stock-1088');return[$('setup').all(e=>e.attrs.id==='myOpen').length,seen('setup'),seen('headline')]"
    live = waiting(live, close=23.32, before=23.38, low=23.2, high=23.6, if_open=None)
    boxes, text, head = phone(live, look)
    assert boxes == 0 and '还没有：12 月 23 日收盘 23.32，比前一天的 23.38 低。要等一天收涨，而且收盘高于开盘，通常说明买的人又占上风了。' in text and '没法判断' not in text
    assert '只差开盘价' not in head
    live = waiting(live, close=100., before=99.)
    assert phone(live, look)[0] == 1 and '只差开盘价：中国神华。点进去，可以自己填那天的开盘价' in phone(live, look)[2]
    assert '只差开盘价' not in phone(waiting(live, gates=['trend']), look)[2]
    live = waiting(live, if_open=None)                                    # the open is known: which half is missing?
    live['stocks']['1088.HK']['bars']['o'][-1] = 100.5
    boxes, text, _ = phone(live, look)
    assert boxes == 0 and '还没有：12 月 23 日收盘 100.00，比前一天的 99.00 高，但没有高过当天的开盘价 100.50' in text


def test_the_price_stays_on_the_phone_for_that_day_only(live, phone, monkeypatch):  # noqa: F811
    live, show = waiting(live), "go('#stock-1088');return[seen('setup'),seen('v-radar')]"
    before = phone(live, show)
    monkeypatch.setenv('HSI_OPEN', json.dumps(dict(day=DAY, v={'1088.HK': 99.5})))
    text, first_page = phone(live, show)
    assert '按你填的 99.50 算' in text and first_page == before[1]
    for other in (dict(day='2026-12-22', v={'1088.HK': 99.5}), dict(day=DAY), dict(day=DAY, v=7), None, []):
        monkeypatch.setenv('HSI_OPEN', json.dumps(other))
        assert phone(live, show) == before
