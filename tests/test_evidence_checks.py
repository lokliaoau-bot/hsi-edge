import math
import pytest
import numpy as np
import pandas as pd
from edge.research import cluster_stats
from research.review_evidence import payout, opening_interval, archive
from research.null_stress import threshold_rates


def test_derived_payout_includes_flat_outcome():
    # +2, -1, -2, 0
    p=payout(dict(n=4, mean=-.25, win_rate=.25, profit_factor=2/3))
    assert p['mean_win_r'] == pytest.approx(2)
    assert p['mean_nonwin_r'] == pytest.approx(-1)
    assert p['fixed_payout_break_even'] == pytest.approx(1/3)


@pytest.mark.parametrize('key,value',[('n',0),('win_rate',.33),('mean',math.inf),
                                       ('profit_factor',1),('profit_factor',.5)])
def test_impossible_or_unidentified_payout(key,value):
    d=dict(n=4, mean=.1, win_rate=.25, profit_factor=2)
    d[key]=value
    with pytest.raises(ValueError):
        payout(d)


def test_interval_uses_fill_in_denominator():
    lo,hi = opening_interval(100,97)
    assert 1-97/(lo*1.001) == pytest.approx(.015)
    assert hi == 103
    assert opening_interval(100,80) is None
    assert opening_interval(100,97,slip=0,gap=0) == [100,100]


def test_archive_verified():
    d=archive()
    assert len(d['results']) == 6
    assert d['results']['h20_r3']['long_payout']['wins'] == 91
    assert d['results']['h20_r3']['ready_residual'] == 0


def test_monthly_reduction_matches_cluster_estimator():
    g = pd.Series([.1,-.6,.05,.8,.4,.2])
    assert cluster_stats(g.repeat(5),pd.Series(g.index.repeat(5),index=g.index.repeat(5)))['t'] == pytest.approx(
        np.sqrt(6)*g.mean()/g.std())
    a=threshold_rates(6,.5,1.5,trials=103)
    assert a == threshold_rates(6,.5,1.5,trials=103)
    assert 0 <= a['one_rate'] <= a['any_of_three_rate'] <= 1
