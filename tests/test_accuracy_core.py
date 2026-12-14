"""Offline counterexamples for mathematically inclusive gates and input integrity."""
import numpy as np
import pandas as pd
import pytest

from edge.backtest import simulate
from edge.research import cluster_stats
from edge.scanner import scan_market


def simulate_one(opening=100., stop=96., close=100., side='LONG'):
    dates = pd.to_datetime(['2023-01-03', '2023-01-04'])
    bars = pd.DataFrame({col: [100., opening] for col in ('open','high','low','close')}, index=dates)
    bars['volume'] = 100
    sig = pd.DataFrame([dict(date=dates[0], state='READY', side=side, score=80, close=close, stop=stop)])
    out = simulate(bars, sig, horizon=1, slippage_bps=0, session_index=dates)
    return out.attrs['audit'].reason.item()


@pytest.mark.parametrize('opening,stop', [(103., 99.), (97., 94.)])
def test_exact_gap_is_allowed(opening, stop):
    assert simulate_one(opening, stop) == 'TIME'


@pytest.mark.parametrize('opening,stop', [(103.0001, 99.), (96.9999, 94.)])
def test_outside_gap_is_rejected(opening, stop):
    assert simulate_one(opening, stop) == 'ENTRY_GAP'


@pytest.mark.parametrize('side,direction', [('LONG', 1), ('SHORT', -1)])
@pytest.mark.parametrize('ratio', [.015, .06])
def test_stop_limits(side, direction, ratio):
    price = 10.
    stop = price*(1-direction*ratio)
    assert simulate_one(price, stop, price, side) == 'TIME'
    bad = stop + direction*(.0001 if ratio == .015 else -.0001)
    assert simulate_one(price, bad, price, side) == 'STOP_DISTANCE'


@pytest.mark.parametrize('bad', [None, pd.NA, np.inf, 'unknown', True])
def test_missing_signal_price_is_audited(bad):
    assert simulate_one(stop=bad) == 'INVALID_PRICE'


def test_score_stop_check_uses_the_same_inclusive_limits():
    from edge.strategy import inside_band
    assert inside_band((10-9.4)/10, .015, .06)
    assert not inside_band(.060000001, .015, .06)
    assert not inside_band(np.nan, .015, .06)


def test_watch_has_relative_strength():
    s = scan_market(tickers=['3692.HK'])
    r = s.ranking.iloc[0]
    assert r.failed_gates == 'waiting_pullback'
    for k in ('rs20','rs60'):
        assert r[k] == s.features[r.ticker][k].iloc[-1]


@pytest.mark.parametrize('x,g', [([1,2,3],['a','b',None]),([1,np.inf],['a','b']),
                                ([1],[]),([1,np.nan],['a','b']),([1,2],['a','NaT'])])
def test_cluster_inputs_are_not_silently_dropped(x,g):
    with pytest.raises(ValueError):
        cluster_stats(pd.Series(x),pd.Series(g))


def test_cluster_index_must_line_up():
    with pytest.raises(ValueError):
        cluster_stats(pd.Series([1,2], index=[2,3]),pd.Series(['a','b'], index=[3,2]))
