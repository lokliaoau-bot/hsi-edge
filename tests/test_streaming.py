"""Chronology, state reset and invariant tests for the B3 streaming evaluator."""
import numpy as np
import pandas as pd
import pytest
from edge.strategy import Config, features, signals
from edge.data import demo


def fixture():
    return features(demo('0700.HK'), demo('^HSI'))


@pytest.mark.parametrize('side', ['long','short'])
def test_last_breakout_supersedes_prior_setup_with_fresh_window(side):
    f = fixture().iloc[:94].copy()
    f[['long_break','short_break']] = False
    f[['prev_high','prev_low','close','ma10','ma20','ema20']] = 100.
    f['high'],f['low'],f['atr'] = 101.,99.,1.
    f.loc[f.index[[60,75]], side+'_break'] = True
    f.loc[f.index[73], ['high','low']] = [115.,85.]
    got = signals(f)
    second = got[got.date >= f.index[75]]
    assert second.break_date.eq(f.index[75]).all()
    assert second.date.tolist() == list(f.index[75:91])
    assert second.iloc[:3].failed_gates.eq('waiting_pullback').all()
    assert second.iloc[3:].stop.eq(98.75 if side=='long' else 101.25).all()


@pytest.mark.parametrize('cfg',[Config(),Config(breakout_window=7,max_age=5,volume_multiple=1.1)])
def test_arbitrary_prefix_does_not_change_state_or_stop(cfg):
    f=features(demo('3692.HK'),demo('^HSI'),cfg)
    full=signals(f,cfg)
    for n in (70,99,173,309,414,650):
        part=signals(f.iloc[:n],cfg)
        pd.testing.assert_frame_equal(full.loc[full.date<f.index[n]].reset_index(drop=True),
                                      part,check_exact=True,check_dtype=not part.empty)
    assert (full.state.eq('READY')==full.failed_gates.eq('')).all()
    assert full.loc[full.state.eq('READY'),'score'].ge(80).all()


@pytest.mark.parametrize('bad', ['descending','duplicate'])
def test_invalid_feature_order_is_refused(bad):
    f=fixture()
    damaged=f.iloc[::-1] if bad=='descending' else pd.concat([f,f.tail(1)])
    with pytest.raises(ValueError):
        signals(damaged)


def test_unusable_day_still_updates_pullback_extreme():
    f=fixture().tail(100).copy()
    f[['long_break','short_break']]=False
    f.loc[f.index[-6],'long_break']=True
    f[['prev_high','close','ma20','ema20']]=100.
    f['low']=99.
    f['atr']=1.
    f.loc[f.index[-2],['low','rs20']]=[92.,np.nan]
    got=signals(f)
    assert f.index[-2] not in set(got.date)
    assert got.stop.iloc[-1]==91.75
