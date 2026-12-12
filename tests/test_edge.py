import pandas as pd
import numpy as np
from edge.data import universe, demo
from edge.strategy import features, signals, Config, sector_context
from edge.backtest import simulate, size_position, metrics


def test_universe():
    u=universe(); assert len(u)==95 and u.ticker.nunique()==95
    assert '2382.HK' in set(u.ticker) and '1888.HK' not in set(u.ticker)


def test_no_future_features_signals():
    raw=demo('0700.HK'); bench=demo('^HSI'); cutoff=raw.index[410]
    full=features(raw,bench); prefix=features(raw.loc[:cutoff],bench.loc[:cutoff])
    pd.testing.assert_frame_equal(full.loc[:cutoff],prefix)
    a=signals(full); b=signals(prefix)
    pd.testing.assert_frame_equal(a.loc[a.date<=cutoff].reset_index(drop=True),b.reset_index(drop=True))


def test_breakout_uses_past_volume():
    raw=demo('0700.HK'); f=features(raw,demo('^HSI')); i=100
    assert np.isclose(f.rvol.iloc[i],raw.volume.iloc[i]/raw.volume.iloc[i-20:i].mean())
    assert f.prev_high.iloc[i]==raw.high.iloc[i-20:i].max()


def sample(side='LONG'):
    idx=pd.bdate_range('2026-01-05',periods=7)
    f=pd.DataFrame({'open':[100.]*7,'high':[101.]*7,'low':[99.]*7,'close':[100.]*7,'volume':[1000]*7},index=idx)
    s=pd.DataFrame([dict(date=idx[0],side=side,score=90,state='READY',close=100.,stop=97. if side=='LONG' else 103.)])
    return f,s


def test_next_open_stop_first():
    f,s=sample(); f.loc[f.index[1],['high','low']]=[112.,96.]
    t=simulate(f,s,horizon=5,fee_bps=0,slippage_bps=0,annual_carry=0)
    assert t.entry_date.iloc[0]==f.index[1] and t.reason.iloc[0]=='STOP' and t.net_r.iloc[0]==-1


def test_short_gap_stop():
    f,s=sample('SHORT'); f.loc[f.index[2],['open','high','low','close']]=[108.,109.,107.,108.]
    t=simulate(f,s,horizon=5,fee_bps=0,slippage_bps=0,annual_carry=0)
    assert t.reason.iloc[0]=='STOP_GAP' and t.net_r.iloc[0]<-1


def test_costs_and_sizing():
    f,s=sample(); a=simulate(f,s,horizon=5,fee_bps=0,slippage_bps=0,annual_carry=0); b=simulate(f,s,horizon=5)
    assert b.net_r.iloc[0]<a.net_r.iloc[0]
    assert size_position(100000,100,95,lot=10)==60
    assert metrics(a)['trades']==1


def test_signal_sequence_and_sector():
    u=universe(); f=features(demo('0700.HK'),demo('^HSI')); s=signals(f)
    assert (s.date>=s.break_date).all()
    assert (s.loc[s.state.eq("READY"),"date"]>s.loc[s.state.eq("READY"),"break_date"]).all()
    assert s.score.between(0,100).all()
    assert sector_context({'0700.HK':f},u,f.index[-1]).coverage.sum()==1
