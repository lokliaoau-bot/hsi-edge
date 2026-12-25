"""X01 calculation against the registered text, its seven examples included. All prices are invented."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from edge import x01
from edge.calendar import half_days, sessions

DAYS = sessions(x01.START, '2012-06-29')


def bars(close, days=DAYS, volume=5e6, **columns):
    close = np.broadcast_to(np.asarray(close, float), len(days))
    f = pd.DataFrame(dict(open=close, high=close * 1.01, low=close * .99, close=close, volume=volume), index=days)
    return f.assign(close_raw=f.close, **columns)


def panel(n=40, seed=1, days=DAYS):
    """n random stocks that all qualify."""
    rng = np.random.default_rng(seed)
    close = 50 * np.exp(np.cumsum(.02 * rng.standard_normal((len(days), n)), axis=0))
    return x01.make_panel({f'S{j:02d}': bars(close[:, j], days, 5e6 * np.exp(.4 * rng.standard_normal(len(days)))) for j in range(n)}, days)


def changed(p, **rows):
    """A copy of the panel with some arrays edited: changed(p, valid=lambda a: ...)."""
    new = {k: getattr(p, k).copy() for k in rows}
    for k, edit in rows.items():
        edit(new[k])
    return replace(p, **new)


def suspend(p, days, stock):
    def off(a): a[days, stock] = False
    def gone(a): a[days, stock] = np.nan
    return changed(p, valid=off, buyable=off, priced=off, open=gone, close=gone, volume=gone, turnover=gone)


# ---- the examples in section 10 ---------------------------------------------------------------

def test_example_1_slope():
    pct = x01.percentile(np.array([5., 4, 3, 2, 1]))
    assert (2 * pct - 1).tolist() == [1, .5, 0, -.5, -1]
    assert x01.slope(pct, np.array([.4, .1, 0, -.1, -.4])) == pytest.approx(.36)


@pytest.mark.parametrize('gap,after', [(.006, .001), (.003, -.002)])
def test_example_2_every_period_pays_a_full_round_trip(gap, after):
    pct = x01.percentile(np.arange(40.))
    r = np.where(x01.is_top(pct), gap / .8, 0.)                 # 8 of 40 stocks: their mean minus the pool's is `gap`
    got = x01.measure(pct, r, np.ones(40), np.ones(40, bool))
    assert (got['x'], got['net'], got['net15']) == (pytest.approx(gap), pytest.approx(after), pytest.approx(gap - .0075))


def test_costs_are_charged_only_for_what_was_bought():
    pct, bought = x01.percentile(np.arange(40.)), np.ones(40, bool)
    bought[-2:] = False                                          # two of the eight in front
    assert x01.measure(pct, np.arange(40.) / 1e4, np.ones(40), bought)['net'] == pytest.approx(.0016 - .0050 * .75)


def test_example_3_half_day_moves_the_ranking_day_but_not_the_exit():
    days, half = sessions(x01.START, x01.DEV_END), set(half_days())
    found = x01.ranking_days(days, half_days(), x01.FIRST)
    assert len(found) == 159 and days[found[0][0]] == pd.Timestamp('2011-01-05')
    assert [exit for _, exit in found] == list(range(x01.FIRST + 20, len(days), 20))
    moved = [(str(days[exit - 20].date()), str(days[t].date())) for t, exit in found if exit - t != 20]
    assert moved == [('2011-02-02', '2011-02-07'), ('2014-12-30', '2015-01-02')]
    assert not any(days[t] in half or days[t + 1] in half for t, _ in found)
    assert max(exit for _, exit in found) < len(days) and all(b[0] >= a[1] for a, b in zip(found, found[1:]))    # no overlap


def test_locked_period_starts_again_from_its_own_first_day():
    days = sessions(x01.START, '2026-12-23')
    p = x01.make_panel({'S': bars(10., days)}, days)
    found = x01.calendar_of(x01.X01, p, half_days(), 'test')
    assert len(found) == 36 and days[found[0][0]] == pd.Timestamp('2024-01-02') and days[found[-1][1]] <= days[-1]


@pytest.mark.parametrize('future', ['other prices', 'no rows', 'suspended'])
def test_example_4_nothing_after_the_ranking_day_changes_the_queue(future):
    p, t = panel(), 300
    if future == 'other prices':
        def edit(a): a[t + 1:] = a[t + 1:][::-1] * 3
        later = changed(p, open=edit, close=edit, volume=edit, turnover=edit)
    elif future == 'no rows':
        later = replace(p, days=p.days[:t + 1], **{k: getattr(p, k)[:t + 1] for k in ('open', 'close', 'volume', 'turnover', 'valid', 'buyable', 'priced')})
    else:
        later = suspend(p, slice(t + 1, None), slice(None))
    (ok, sigma), (ok2, sigma2) = x01.eligible(p, t), x01.eligible(later, t)
    assert ok.sum() == 40 and (ok == ok2).all() and np.array_equal(sigma, sigma2)
    before, after = x01.price_queues(p, t, ok), x01.price_queues(later, t, ok2)
    for name in x01.X01.variants:
        assert all(np.array_equal(a, b) for a, b in zip(before[name], after[name]))


def test_example_5_nobody_moves_up_when_the_front_cannot_be_bought():
    p, t = panel(), 300
    pct = x01.percentile(np.arange(40.))
    front = np.flatnonzero(x01.is_top(pct))
    assert front.tolist() == list(range(32, 40))
    r, how = x01.outcomes(suspend(p, t + 1, front), t, t + 20)
    assert (r[front] == 0).all() and (how[front] == 'cash').all() and (how[:32] == 'closed').all()
    assert x01.measure(pct, r, np.ones(40), how != 'cash')['x'] == pytest.approx(-r.mean())          # still these eight
    assert x01.measure(pct, r, np.ones(40), how != 'cash')['net'] == pytest.approx(-r.mean())        # and nothing to pay


def test_example_6_a_stock_that_never_trades_again_is_a_valuation_not_a_sale():
    t = 300
    p = suspend(panel(), slice(t + 11, None), 0)
    def bought(a): a[t + 1, 0] = 100.
    def valued(a): a[t + 1:t + 11, 0] = 120.
    p = changed(p, open=bought, close=valued)
    r, how = x01.outcomes(p, t, t + 20)
    assert (r[0], how[0]) == (pytest.approx(.20), 'stuck')
    late = changed(p, open=lambda a: a.__setitem__((t + 25, 0), 90.), buyable=lambda a: a.__setitem__((t + 25, 0), True))
    assert x01.outcomes(late, t, t + 20)[0][0] == pytest.approx(-.10) and x01.outcomes(late, t, t + 20)[1][0] == 'late'
    too_late = changed(p, open=lambda a: a.__setitem__((t + 41, 0), 90.), buyable=lambda a: a.__setitem__((t + 41, 0), True))
    assert x01.outcomes(too_late, t, t + 20)[1][0] == 'stuck'


@pytest.mark.parametrize('place,counted_as', [('front', -1.), ('back', 0.)])
def test_example_6_cautious_calculation(monkeypatch, place, counted_as):
    p = panel()
    t, exit = x01.ranking_days(p.days, half_days(), x01.FIRST)[2]
    who, pct = x01.price_queues(p, t, x01.eligible(p, t)[0])['V1']
    stock = who[np.argmax(pct) if place == 'front' else np.argmin(pct)]
    seen, measure = [], x01.measure
    monkeypatch.setattr(x01, 'measure', lambda pct, r, sigma, bought: seen.append(r) or measure(pct, r, sigma, bought))
    rows, _ = x01.periods(x01.X01, suspend(p, slice(t + 11, None), stock), half_days(), 'dev')
    assert rows['V1'][2]['stuck'] == 1 and rows['V1'][2]['b'] != rows['V1'][2]['b_cautious']
    plain, cautious = seen[12], seen[13]                               # 3 variants x (plain, cautious) in each earlier period
    assert np.flatnonzero(plain != cautious).tolist() == [list(who).index(stock)]
    assert cautious[list(who).index(stock)] == counted_as


def test_example_7_equal_scores_are_not_a_comparison():
    assert x01.measure(x01.percentile(np.ones(30)), np.arange(30.), np.ones(30), np.ones(30, bool)) is None
    assert x01.measure(x01.percentile(np.arange(29.)), np.arange(29.), np.ones(29), np.ones(29, bool)) is None      # fewer than 30
    crowded = x01.percentile(np.r_[np.arange(20.), np.full(20, 99.)])       # half the pool shares the first place
    assert crowded.max() < .8 and x01.measure(crowded, np.arange(40.), np.ones(40), np.ones(40, bool)) is None


# ---- who takes part ---------------------------------------------------------------------------

@pytest.mark.parametrize('days_off,takes_part', [
    (range(60, 84), True),          # 24 days missing in the year up to t
    (range(60, 85), False),         # 25
    (range(56, 81), False),         # 24 up to t, but 25 up to t-5
    ([300], False),                 # t itself
    ([282, 299], True), ([282, 290, 299], False),        # 18 and 17 days of the last 20
    (range(243, 248), True),        # five days in a row cost six returns of 60
    (range(243, 249), False),       # six cost seven
])
def test_missing_days(days_off, takes_part):
    p = panel()
    t = 300
    shift = {range(60, 84): 1, range(60, 85): 1}.get(days_off if isinstance(days_off, range) else None, 0)
    off = [d + shift for d in days_off]
    ok, _ = x01.eligible(suspend(p, off, 3), t)
    assert ok[3] == takes_part and ok.sum() == 39 + takes_part


def test_turnover_and_flat_prices():
    p, t = panel(), 300
    def thin(a): a[t - 19:t + 1, 1] = np.r_[np.full(10, 1.9e7), np.full(10, 2.0e7)]       # median 19.5 million
    def enough(a): a[t - 19:t + 1, 2] = np.r_[np.full(9, 1.9e7), np.full(11, 2.0e7)]      # median exactly 20 million
    def flat(a): a[t - 60:t + 1, 4] = 30.
    ok, sigma = x01.eligible(changed(p, turnover=lambda a: (thin(a), enough(a)), close=flat), t)
    assert ok[[1, 2, 4]].tolist() == [False, True, False]
    assert sigma[0] == pytest.approx(pd.Series(np.log(p.close[:, 0])).diff().iloc[t - 59:t + 1].std())


# ---- the three scores, against plain pandas ----------------------------------------------------

def test_scores_are_what_the_registration_says():
    p, t = panel(), 300
    close, volume = pd.DataFrame(p.close), pd.DataFrame(p.volume)
    near = close / close.rolling(240).max()
    busy = np.log(volume.iloc[t - 4:t + 1].mean() / volume.iloc[t - 64:t - 4].median())
    fall = -(close.iloc[t] / close.iloc[t - 5] - 1)
    pct = lambda s: (s.rank() - 1) / 39
    want = dict(V1=pct(near.iloc[t]), V2=pct(busy), V3=pct(((pct(near.iloc[t - 5]) + pct(fall)) / 2).round(9)))        # equal means share a place
    got = x01.price_queues(p, t, np.ones(40, bool))
    for name in x01.X01.variants:
        assert got[name][0].tolist() == list(range(40)) and np.allclose(got[name][1], want[name])


def test_a_stock_leaves_only_the_queue_whose_number_is_missing():
    p, t = panel(), 300
    q = suspend(suspend(p, t - 5, 7), [t - 2, t - 3], 8)
    got = x01.price_queues(q, t, np.ones(40, bool))
    assert [7 in got[v][0] for v in x01.X01.variants] == [True, True, False]
    assert [8 in got[v][0] for v in x01.X01.variants] == [True, False, True]
    assert got['V3'][1].max() == 1 and len(got['V3'][1]) == 39                    # percentiles within its own 39 stocks


# ---- which prices may be used ------------------------------------------------------------------

def test_estimated_and_unknown_days():
    f = bars(50.).assign(est_bar=False, est_uncertain=False, open_unknown=False)
    f.loc[DAYS[10], ['est_bar']] = True                                # half-day, close moved: the close is real
    f.loc[DAYS[11], ['est_bar', 'est_uncertain']] = True               # half-day, close unchanged: perhaps not traded
    f.loc[DAYS[12], 'open_unknown'] = True                             # real day without a usable open
    f.loc[DAYS[13], 'volume'] = 0.                                     # suspended
    p = x01.make_panel({'S': f.drop(DAYS[14])}, DAYS)
    assert [bool(a[d, 0]) for d in range(10, 16) for a in (p.valid, p.buyable, p.priced)] == \
        [False, False, True] + [False] * 3 + [True, False, True] + [False] * 6 + [True] * 3
    with pytest.raises(ValueError, match='未复权'):
        x01.make_panel({'S': f.drop(columns='close_raw')}, DAYS)


def test_exit_on_a_half_day_uses_the_real_close_only():
    t = 300
    p = changed(panel(), valid=lambda a: a.__setitem__((t + 20, 0), False), buyable=lambda a: a.__setitem__((t + 20, 0), False))
    r, how = x01.outcomes(p, t, t + 20)                                # estimated bar whose close moved: sold at it
    assert how[0] == 'closed' and r[0] == pytest.approx(p.close[t + 20, 0] / p.open[t + 1, 0] - 1)
    r, how = x01.outcomes(changed(p, priced=lambda a: a.__setitem__((t + 20, 0), False)), t, t + 20)
    assert how[0] == 'late' and r[0] == pytest.approx(p.open[t + 21, 0] / p.open[t + 1, 0] - 1)


# ---- statistics and gates ----------------------------------------------------------------------

def test_statistics_against_the_textbook():
    v = np.random.default_rng(5).normal(.3, 1, 50)
    v[1:] += .5 * v[:-1]
    s, e, n = x01.series_stats(v), v - v.mean(), 50
    assert s['t'] == pytest.approx(v.mean() / (v.std(ddof=1) / n ** .5))
    kernel = np.array([[max(0, 1 - abs(i - j) / 4) for j in range(n)] for i in range(n)])        # Bartlett, lag 3
    assert s['se_robust'] == pytest.approx(np.sqrt(e @ kernel @ e) / n)
    from edge.research import cluster_stats
    assert s['t'] == pytest.approx(cluster_stats(pd.Series(v), pd.Series(range(n)))['t'])
    for constant in ([], [.1], [.1] * 200):
        assert x01.series_stats(constant)['t'] is None


def records(b, x=.02, period='dev', **more):
    days = [f'{2011 + i * 13 // len(b)}-01-{i % 28 + 1:02d}' if period == 'dev' else f'2024-01-{i % 28 + 1:02d}' for i in range(len(b))]
    noise = np.tile([.01, -.01], len(b))[:len(b)]
    net = x - .005 + noise
    rows = []
    for i, day in enumerate(days):
        row = dict(day=day, b=float(b[i]), x=float(x + noise[i]), net=float(net[i]), net15=float(net[i] - .0025))
        row.update({k + '_cautious': v for k, v in list(row.items()) if k != 'day'}, **{k: 0. for k in ('rank_corr', 'x_done', 'x_sector', 'x_bottom', 'turnover', 'x5', 'x10')},
                   cash=0, late=0, stuck=0)
        rows.append(dict(row, **more))
    return rows


def judged(period='dev', **variants):
    return x01.judge(x01.X01, variants, dict.fromkeys(variants, 0), period)


GOOD = .05 + .1 * np.tile([1., -1], 75)                                # 150 periods, t about 6


def test_all_gates():
    assert judged(V1=records(GOOD))['variants']['V1']['informative']
    failing = dict(
        periods=records(GOOD[:139]),
        b=records(GOOD - .032),                                        # t about 2.2
        x=records(GOOD, x=-.001),
        halves=records(np.r_[GOOD[:75] + .1, GOOD[75:] - .06]),
        b_robust=records(np.r_[np.repeat([.42, -.3], 5), np.tile(np.repeat([.42, -.3], 5), 14)]),
        b_cautious=records(GOOD, b_cautious=-.1))
    for check, rows in failing.items():
        v = judged(V1=rows)['variants']['V1']
        assert not v['informative'] and not v['checks'][check], check
    few_early = [dict(r, day='2011-01-01' if i < 59 else '2019-01-01') for i, r in enumerate(records(GOOD))]
    assert not judged(V1=few_early)['variants']['V1']['checks']['periods']


def test_locked_period_gates():
    good = records(GOOD[:30], period='test')
    assert judged('test', V1=good)['variants']['V1']['informative']
    assert not judged('test', V1=good[:29])['variants']['V1']['informative']
    assert not judged('test', V1=records(GOOD[:30] - .03, period='test'))['variants']['V1']['informative']      # t about 1.1


def test_costs_do_not_choose_the_variant():
    strong_but_dear, weaker_but_paying = records(GOOD, x=.001), records(GOOD - .01)
    res = judged(V1=weaker_but_paying, V2=strong_but_dear, V3=records(-GOOD))
    assert res['selected'] == 'V2' and not res['variants']['V2']['pays'] and res['variants']['V1']['pays']
    assert judged(V1=records(GOOD), V2=records(GOOD))['selected'] == 'V1'                   # a tie goes to the first
    assert judged(V1=records(-GOOD))['selected'] is None


@pytest.mark.parametrize('broken', ['net', 'net15', 'net_cautious', 'net15_cautious'])
def test_paying_its_costs_needs_all_four_numbers(broken):
    assert judged(V1=records(GOOD))['variants']['V1']['pays']
    assert not judged(V1=records(GOOD, **{broken: -.001}))['variants']['V1']['pays']


# ---- whole run on invented prices ---------------------------------------------------------------

@pytest.fixture(scope='module')
def runner():
    import functools
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location('x01_rank', Path(__file__).resolve().parents[1] / 'research' / 'x01_rank.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.demo_panel = functools.cache(module.demo_panel)     # invented, frozen, and only read
    return module


def test_finds_a_planted_edge_and_no_edge_where_there_is_none(runner):
    planted = x01.evaluate(x01.X01, runner.demo_panel('dev', edge=.02), half_days(), 'dev')
    v = planted['variants']['V1']
    assert planted['selected'] == 'V1' and v['informative'] and v['plain']['x']['mean'] == pytest.approx(.02, abs=.006)
    nothing = x01.evaluate(x01.X01, runner.demo_panel('dev', seed=2), half_days(), 'dev')       # of seeds 1-120 without any edge, one passes: 1
    assert nothing['selected'] is None and all(abs(v['plain']['x']['mean']) < .005 for v in nothing['variants'].values())
    words = x01.plain_summary(x01.X01, nothing)
    assert '没有足够证据' in words and '没有优势' not in words and '买入' not in words
    again = x01.judge(x01.X01, {k: v['periods'] for k, v in planted['variants'].items()}, {k: v['skipped'] for k, v in planted['variants'].items()}, 'dev')
    assert again['selected'] == 'V1' and again['variants'] == planted['variants']


def test_too_few_periods_stop_before_any_return(monkeypatch):
    days = sessions(x01.START, x01.DEV_END)
    late = days[days >= '2014-01-01']
    p = x01.make_panel({f'S{j}': bars(50 * np.exp(.02 * np.random.default_rng(j).standard_normal(len(late)).cumsum()), late) for j in range(35)}, days)
    monkeypatch.setattr(x01, 'outcomes', lambda *a: pytest.fail('a return was computed'))
    with pytest.raises(ValueError, match='不计算收益'):
        x01.evaluate(x01.X01, p, half_days(), 'dev')


@pytest.mark.parametrize('usable,early,ok', [(140, 67, True), (139, 67, False), (140, 59, False), (140, 81, False)])
def test_coverage_limits(usable, early, ok):
    assert x01.enough(x01.X01, dict(usable=usable, before_2018=early), 'dev') == ok
    assert [x01.enough(x01.X01, dict(usable=n, before_2018=0), 'test') for n in (30, 29)] == [True, False]


# ---- the sentence for the owner -------------------------------------------------------------------

def told(period='dev', final=None, **variants):
    res = dict(judged(period, **variants), coverage=dict(usable=150, fewest=50, most=60))
    return x01.plain_summary(x01.X01, res, final)


def test_one_period_is_never_called_a_result():
    words = told(V1=records(GOOD))
    assert '只过一期还不是结论' in words and '先问用户' in words
    assert not any(claim in words for claim in ('够付成本', '成立', '有信息', '买入'))


def test_a_failed_locked_test_is_missing_evidence_not_a_disproof():
    words = told('test', dict(informative=False, pays=False), V1=records(-GOOD[:30], period='test'))
    assert '没有足够证据' in words and '不成立' not in words and '没有优势' not in words
    assert '不够付成本，不能当买入提示' in told('test', dict(informative=True, pays=False), V1=records(GOOD[:30], period='test'))


def test_too_few_periods_are_called_untestable():
    words = told(V1=records(GOOD[:100]))
    assert '没法检验' in words and '20 天里' not in words
