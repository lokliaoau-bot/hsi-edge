"""Every limit of B3 (RULE_REGISTRY.yaml) hit exactly, one step inside and one step outside, for buys and shorts.

All numbers are sums of powers of two, so "exactly" is meant literally. A short is the same setup turned upside down."""
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from edge.calendar import sessions
from edge.strategy import Config, _evaluate, features_from_closes, signals

CFG = Config(pullback_volume_ratio=.5, min_stop_pct=.015625, max_stop_pct=.0625)
STEP, TOP = 1 / 64, 256.
PRICES = ('close', 'open', 'ma10', 'ma20', 'ema20', 'ma50', 'weekly_close', 'weekly_ma10', 'prev_close', 'anchor', 'extreme', 'pullback')
SIGNED = ('slope20', 'slope50', 'rs20', 'rs60', 'weekly_slope')
GOOD = dict(close=128., open=127., ma10=127.5, ma20=127., ema20=126.5, ma50=120., weekly_close=125., weekly_ma10=120., prev_close=127., anchor=126.,
            extreme=132., pullback=125., slope20=.01, slope50=.01, rs20=.01, rs60=.01, weekly_slope=.5, atr=4., volume3=400., volume=900.,
            turnover20=20_000_000., calendar_complete=True, broke_on=1000., structure=True)


def judged(side, cfg=CFG, **change):
    v = {**GOOD, **change}
    if side < 0:
        v.update({k: TOP - v[k] for k in PRICES}, **{k: -v[k] for k in SIGNED})
    return _evaluate(SimpleNamespace(**v), SimpleNamespace(volume=v['broke_on']), side, v['prev_close'], v['anchor'], v['extreme'],
                     v['pullback'], v['structure'], cfg)


@pytest.mark.parametrize('side', [1, -1])
@pytest.mark.parametrize('gate, inside, outside', [
    ('retrace', dict(extreme=130.), dict(extreme=130. - STEP)),                                    # half an ATR below the high
    ('quiet', dict(volume3=500.), dict(volume3=501.)),
    ('quiet', dict(volume3=.0), dict(volume3=.0, broke_on=0.)),
    ('ma_near', dict(ma10=125., ma20=120.5, ema20=120.), dict(ma10=125. - STEP, ma20=120.5, ema20=120.)),      # one line is enough
    ('ma_near', dict(ma10=120., ma20=125., ema20=120.), dict(ma10=120., ma20=125. - STEP, ema20=120.)),
    ('ma_near', dict(ma10=120., ma20=120.5, ema20=125.), dict(ma10=120., ma20=120.5, ema20=125. - STEP)),
    ('ma_near', dict(ma10=np.nan, ma20=131., ema20=np.nan), dict(ma10=np.nan, ma20=131. + STEP, ema20=np.nan)),
    ('anchor_near', dict(anchor=125.), dict(anchor=125. - STEP)),
    ('anchor_near', dict(anchor=131.), dict(anchor=131. + STEP)),
    ('structure', dict(structure=True), dict(structure=False)),
    ('trend', dict(slope20=1e-9), dict(slope20=0.)),
    ('trend', dict(ma50=127. - STEP), dict(ma50=127.)),
    ('rs20', dict(rs20=1e-9), dict(rs20=0.)),
    ('trigger', dict(open=128. - STEP), dict(open=128.)),
    ('trigger', dict(prev_close=128. - STEP), dict(prev_close=128.)),
    ('liquid_calendar', dict(turnover20=2e7), dict(turnover20=2e7 - 1)),
    ('liquid_calendar', dict(volume=1.), dict(volume=0.)),
    ('liquid_calendar', dict(calendar_complete=True), dict(calendar_complete=False)),
])
def test_each_gate_opens_exactly_at_its_registered_limit(side, gate, inside, outside):
    assert gate not in judged(side, **inside)['failed_gates'].split('; ')
    assert gate in judged(side, **outside)['failed_gates'].split('; ')
    assert judged(side)['state'] == 'READY' and judged(side)['failed_gates'] == '' and judged(side, **outside)['state'] == 'WATCH'


@pytest.mark.parametrize('side', [1, -1])
def test_the_stop_is_behind_the_worst_of_four_prices(side):
    price = lambda v: v if side > 0 else TOP - v
    base = dict(pullback=126., anchor=126., ma20=126.5, ema20=126.25)
    for worst in base:
        got = judged(side, **{**base, worst: 124.})
        assert got['stop'] == price(123.) and got['target'] == price(128. + 3 * 5) and got['stop_pct'] == 5 / price(128.)     # a quarter ATR further
    for lowest, state in ((125., True), (127., True), (127. + STEP, False), (121., True), (121. - STEP, False)):               # 2 and 8 of 128
        got = judged(side, pullback=lowest, anchor=lowest, ma20=lowest, ema20=lowest)
        assert ('stop_range' not in got['failed_gates']) == state, lowest


@pytest.mark.parametrize('side', [1, -1])
def test_the_score_adds_up_and_needs_seventy(side):
    lost = {'quiet': 15, 'meta': 20, 'trend': 10, 'medium': 5, 'rs20': 10, 'rs60': 5, 'weekly': 10, 'trigger': 5}
    broken = {'quiet': dict(volume3=501.), 'meta': dict(anchor=124.), 'trend': dict(slope20=0.), 'medium': dict(slope50=0.), 'rs20': dict(rs20=0.),
              'rs60': dict(rs60=0.), 'weekly': dict(weekly_close=120.), 'trigger': dict(open=128.)}
    assert judged(side)['score'] == 100
    for part, change in broken.items():
        assert judged(side, **change)['score'] == 100 - lost[part], part
    assert judged(side, weekly_slope=0.)['score'] == 90 and not judged(side, weekly_slope=0.)['weekly']
    exact = dict(slope50=0., rs60=0., weekly_close=120.)                                        # 80 with every other gate open
    assert judged(side, replace(CFG, min_score=80), **exact)['state'] == 'READY'
    assert judged(side, replace(CFG, min_score=81), **exact)['failed_gates'] == 'score'


def feature_rows(closes_after, side=1, n=100, at=70):
    """Features of a flat stock with one breakout on row `at`, then the given closes. The level is 128, the ATR 4."""
    f = pd.DataFrame({k: [GOOD[k]] * n for k in ('close', 'open', 'ma10', 'ma20', 'ema20', 'ma50', 'weekly_close', 'weekly_ma10', *SIGNED, 'atr',
                                                  'volume3', 'volume', 'turnover20', 'calendar_complete')}, index=sessions('2025-02-03', '2025-12-30')[:n])
    f['prev_high'] = f['prev_low'] = 128.
    f['high'], f['low'], f['rvol'] = 132., 125., 2.
    f['long_break'] = f['short_break'] = False
    f.loc[f.index[at], 'long_break' if side > 0 else 'short_break'] = True
    f.iloc[at + 1:at + 1 + len(closes_after), f.columns.get_loc('close')] = closes_after
    return f


@pytest.mark.parametrize('side, label', [(1, 'LONG'), (-1, 'SHORT')])
def test_a_breakout_waits_three_days_and_lives_fifteen(side, label):
    rows = signals(feature_rows([], side), CFG)
    assert set(rows.side) == {label} and len(rows) == 16                                      # its own day and 15 more
    assert (rows.failed_gates == 'waiting_pullback').tolist() == [True] * 3 + [False] * 13


@pytest.mark.parametrize('side', [1, -1])
def test_a_close_through_the_level_by_more_than_the_zone_ends_it(side):
    for beyond, days in ((3., 16), (3. + STEP, 5)):                                           # 0.75 ATR is still allowed
        closes = [128.] * 4 + [128. - side * beyond] + [128.] * 5
        assert len(signals(feature_rows(closes, side), CFG)) == days, beyond


@pytest.mark.parametrize('side, label', [(1, 'long_break'), (-1, 'short_break')])
def test_a_breakout_needs_a_close_beyond_the_level_on_enough_volume(side, label):
    days = sessions('2025-02-03', '2025-06-30')[:70]
    mirror = lambda v: v if side > 0 else TOP - v
    f = pd.DataFrame(dict(open=128., high=130., low=126., close=128., volume=1000.), index=days)
    last = dict(open=129., close=130. + STEP, volume=1500.)                                    # the level is the highest high: 130
    for change, broken in (({}, True), (dict(close=130.), False), (dict(volume=1499.), False), (dict(open=130. + STEP), False)):
        day = {**last, **change}
        g = f.copy()
        g.loc[days[-1]] = [mirror(day['open']), mirror(126.) if side < 0 else 131., 126. if side > 0 else mirror(131.), mirror(day['close']), day['volume']]
        out = features_from_closes(g, pd.Series(20000., index=days))
        assert bool(out[label].iloc[-1]) == broken and out[['long_break', 'short_break']].iloc[-1].sum() == broken, change
