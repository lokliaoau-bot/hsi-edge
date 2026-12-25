"""What the phone says about buying, selling and past results must be what the simulation really does."""
import re
import unicodedata
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

import build_site
from edge.backtest import entry_range, run_order, simulate
from edge.calendar import sessions
from edge.data import get_prices, universe
from edge.research import COSTS, verdict
from edge.strategy import Config, clean, features_from_closes, signals

DAYS = sessions('2026-01-05', '2026-03-31')
CFG = Config()


def bars(opens, high=None, low=None, close=None):
    n, o = len(opens), np.asarray(opens, float)
    c = o if close is None else np.asarray(close, float)
    return pd.DataFrame(dict(open=o, high=np.maximum(o, c) if high is None else high, low=np.minimum(o, c) if low is None else low,
                             close=c, volume=1e6, est_bar=False, est_uncertain=False), index=DAYS[:n])


def ready(f, *rows):
    return pd.DataFrame([dict(date=f.index[i], side=side, score=90, state='READY', close=close, stop=stop) for i, side, close, stop in rows])


@pytest.mark.parametrize('side,label', [(1, 'LONG'), (-1, 'SHORT')])
def test_shown_opening_range_is_exactly_what_the_simulation_buys(side, label):
    rng = np.random.default_rng(7)
    limits, day = set(), lambda price: dict(open=price, high=price, low=price, close=price, volume=1e6)
    for n in range(300):
        close = float(rng.uniform(5, 500))
        stop = close * (1 - side * float(rng.uniform(CFG.min_stop_pct, CFG.max_stop_pct)))
        low, high = entry_range(close, stop, side)
        shown = build_site.open_range(close, stop, label)
        assert low <= shown[0] <= shown[1] <= high and shown[0] - low < .01 and high - shown[1] < .01
        for price, inside in ((low * (1 - 1e-6), False), (low * (1 + 1e-6), True), (shown[0], True), (shown[1], True),
                              (high * (1 - 1e-6), True), (high * (1 + 1e-6), False)):
            status, reason, _ = run_order([day(close), day(price)].__getitem__, DAYS[:2], 1, side, close, stop, CFG, 20, **COSTS)
            assert (status == 'UNRESOLVED') is inside, (close, stop, price, reason)
            limits.add(reason)
            if n < 20:                                                 # simulate() decides by the same function
                f = bars([close, price])
                a = simulate(f, ready(f, (0, label, close, stop)), session_index=f.index).attrs['audit'].iloc[0]
                assert (a.status, a.reason) == (status, reason)
    assert limits == {'END_OF_DATA', 'ENTRY_GAP', 'STOP_DISTANCE'}     # both limits were met in the sample


@pytest.mark.parametrize('close, stop, label, shown', [(6.47, 6.627, 'SHORT', [6.28, 6.535]), (.255, .247, 'LONG', [.255, .26]), (.2, .19, 'LONG', [.194, .201]),
                                                       (9.98, 10.4, 'SHORT', [9.825, 10.25]), (100., 95., 'LONG', [97., 100.96])])
def test_the_opening_range_of_a_cheap_stock_is_in_its_own_price_steps(close, stop, label, shown):
    """In whole cents the page told the reader to give up at 6.535, where the rule and its record still go in."""
    assert build_site.open_range(close, stop, label) == shown


def follow(f, sig):
    return build_site.follow_up(f, simulate(f, sig, replace(CFG, reward_r=build_site.PLAN_REWARD), build_site.PLAN_DAYS,
                                            session_index=f.index, **COSTS))


def test_open_position_is_followed_with_the_rules_own_stop_and_target():
    f = bars([100, 101, 102, 103], high=[100, 102, 103, 104.5], low=[99, 100, 101, 102], close=[100, 101, 102, 104])
    row, = follow(f, ready(f, (0, 'LONG', 100., 97.)))
    fill = 101 * 1.001
    assert row == dict(status='HELD', side='LONG', signal_date=str(DAYS[0].date()), entry_date=str(DAYS[1].date()), entry=101.0,
                       stop=97.0, target=round(fill + 3 * (fill - 97), 3), sessions=3, ret=round(104 / 101 - 1, 4))
    short, = follow(f, ready(f, (0, 'SHORT', 100., 105.)))
    assert short['ret'] == round(-(104 / 101 - 1), 4) and short['target'] < 101 < short['stop']


def test_time_exit_comes_on_the_day_the_phone_promises():
    f = bars([100.] * 23)
    sig = ready(f, (0, 'LONG', 100., 97.))
    row, = follow(f.iloc[:20], sig)
    assert row['status'] == 'HELD' and row['sessions'] == 19
    row, = follow(f.iloc[:21], sig)
    assert row['status'] == 'CLOSED' and row['reason'] == 'TIME' and row['exit_date'] == str(DAYS[20].date())   # 20th session held


def test_finished_signal_shows_quoted_prices_and_result_after_costs():
    f = bars([100, 101, 100, 100, 100, 100, 100, 100], low=[99, 100, 96, 99, 99, 99, 99, 99])
    sig = ready(f, (0, 'LONG', 100., 97.))
    for bars_seen, kept in ((3, True), (3 + build_site.RECENT - 1, True), (3 + build_site.RECENT, False)):
        rows = follow(f.iloc[:bars_seen], sig)
        assert bool(rows) is kept, bars_seen                          # stays for RECENT sessions, exit day included
        if kept:
            row, = rows
            assert (row['entry'], row['exit'], row['reason'], row['exit_date']) == (101.0, 97.0, 'STOP', str(DAYS[2].date()))
            assert row['ret'] < 97 / 101 - 1                          # fees and slippage are in the result


def test_signal_not_filled_today_is_reported_once_with_its_reason():
    f = bars([100, 104, 104])
    sig = ready(f, (0, 'LONG', 100., 97.))
    row, = follow(f.iloc[:2], sig)
    assert row == dict(status='SKIPPED', side='LONG', signal_date=str(DAYS[0].date()), entry_date=str(DAYS[1].date()), reason='ENTRY_GAP')
    assert follow(f, sig) == []                                       # old news the day after
    # A repeated signal while the position is open is not a missed trade, also when the position ends that very day.
    for low, status in ((99, 'HELD'), (96, 'CLOSED')):
        g = bars([100, 100, 100], low=[99, 99, low])
        assert [r['status'] for r in follow(g, ready(g, (0, 'LONG', 100., 97.), (1, 'LONG', 100., 97.)))] == [status]


def test_open_position_is_empty_when_nothing_is_held():
    f = bars([100, 101, 90])
    for sig in (ready(f, (0, 'LONG', 100., 97.)), ready(f, (2, 'LONG', 90., 88.)), ready(f)):
        sig = sig if len(sig) else pd.DataFrame(columns=['date', 'side', 'score', 'state', 'close', 'stop'])
        assert simulate(f, sig, session_index=f.index).attrs['open'] is None


def test_a_day_without_a_real_open_gives_no_signal():
    """The phone says so on half-days: take real signal days and leave only the close, as Yahoo does."""
    bench, days = clean(get_prices('^HSI')).close, 0
    for ticker in ('0700.HK', '9988.HK', '1088.HK'):
        raw = get_prices(ticker)
        sig = signals(features_from_closes(raw, bench))
        for d in sig.date[sig.state.eq('READY')][-3:]:
            f = raw.copy()
            f.loc[d, ['open', 'high', 'low', 'close', 'volume']] = [f.at[d, 'close']] * 4 + [0.]
            now = signals(features_from_closes(f, bench, half_days=pd.DatetimeIndex([d])))
            now = now[now.date.eq(d)]
            assert len(now) and not now.state.eq('READY').any() and now.failed_gates.str.contains('trigger').all()
            days += 1
    assert days >= 3


def test_chart_marks_only_the_first_day_of_a_repeated_signal():
    f = bars([100.] * 12)
    sig = ready(f, (1, 'LONG', 100., 97.), (2, 'LONG', 100., 97.), (2, 'SHORT', 100., 103.), (3, 'LONG', 100., 97.), (6, 'LONG', 100., 97.))
    sig.loc[len(sig)] = dict(sig.iloc[0], date=DAYS[9], state='WATCH')
    day = lambda i: str(DAYS[i].date())
    assert build_site.first_days(f, sig, DAYS[0]) == [dict(date=day(1), side='LONG'), dict(date=day(6), side='LONG'), dict(date=day(2), side='SHORT')]
    assert build_site.first_days(f, sig, DAYS[3]) == [dict(date=day(6), side='LONG')]


def test_all_stock_names_are_simplified():
    names = pd.read_csv(build_site.ROOT / 'data' / 'hkex_securities.csv', dtype={'code': str}).set_index('code').name_zh
    simple = {n: unicodedata.normalize('NFKC', n).translate(build_site.SIMPLIFIED) for n in names[universe().code]}
    assert len(simple) == 95 and len(set(simple.values())) == 95
    text = ''.join(simple.values())
    assert not set(text) & set(map(chr, build_site.SIMPLIFIED))        # nothing left to convert
    text.encode('gb2312')                                              # a Traditional character missing from the table fails here
    assert simple['騰訊控股'] == '腾讯控股' and simple['農夫山泉'] == '农夫山泉'


def stat(n=300, mean=-.27, t=-3.6, **more):
    return dict(n=n, mean=mean, t=t, win_rate=.28, clusters=80, ci95=[mean - .1, mean + .1], **more)


@pytest.mark.parametrize('all_,gap,level,title', [
    (stat(), stat(mean=-.07, t=-1.0), 'bad', '过去不赚钱'),
    (stat(t=-1.0), stat(mean=-.3, t=-2.5), 'bad', '还不如随便挑日子'),
    (stat(t=-1.0), stat(mean=-.07, t=-1.0), 'none', '看不出靠得住'),
    (stat(mean=.3, t=3.0), stat(mean=.2, t=2.5), 'good', '过去赚钱，但仍可能是巧合'),
    (stat(mean=.05, t=.5), stat(mean=.2, t=2.5), 'mixed', '比随便挑日子好，但没可靠地赚到钱'),
    (stat(n=12), stat(n=12), 'none', '次数太少，还不能判断'),
    (dict(n=0), dict(n=0), 'none', '还没有成绩'),
])
def test_plain_verdict_says_the_same_as_the_statistics_without_jargon(all_, gap, level, title):
    v = verdict({'all': all_, 'signal_minus_random': gap})
    assert (v['level'], v['title']) == (level, title)
    if all_['n'] >= 30:
        assert re.search(r'照着做过 300 次，每 100 次约有 28 次赚钱', v['plain'])
        money = re.search(r'平均每次(亏|赚) (\d+) 港元', v['plain'])
        assert (money[1] == '赚') is (all_['mean'] > 0) and int(money[2]) == round(abs(all_['mean']) * 1000)
        assert not re.search(r't=|倍风险|R\b|配对|随机', v['plain']), v['plain']


def test_demo_data_gets_no_verdict():
    v = verdict({'all': stat(mean=.3, t=3.), 'signal_minus_random': stat(mean=.2, t=3.)}, mode='demo')
    assert v['level'] == 'none' and '不评价' in v['title']
