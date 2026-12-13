"""Integration of synthetic META evidence, zone and first-pullback lifecycle."""
import pandas as pd
import pytest
from edge.calendar import sessions
from edge.meta_demo import DemoRules, trace_demo

RULES=DemoRules(atr_window=2,volume_window=3,momentum_window=2,
               anchor_window=5,ma_window=5,max_age=10,min_mm=2,min_rvol=2,
               zone_atr=.75,invalidation_atr=.5,quiet_vs_normal=.8,quiet_vs_breakout=.7)


def fixture():
    idx=sessions('2023-01-03','2023-03-01')[:25]
    f=pd.DataFrame(dict(open=100.,high=101.,low=99.,close=100.,volume=100.,
                        est_bar=False,est_uncertain=False),index=idx)
    f.attrs['data_mode']='synthetic'
    f.loc[idx[10],['open','high','low','close','volume']]=[100.,109.,99.,108.,500.]
    f.loc[idx[11],['open','high','low','close','volume']]=[107.,108.,100.,102.,60.]
    f.loc[idx[12],['open','high','low','close','volume']]=[102.,105.,101.,104.,800.]
    return f


def run(f,end=None):
    return trace_demo(f,ticker='X.HK',breakout=f.index[10],
                      end=f.index[12] if end is None else end,rules=RULES)


def test_synthetic_end_to_end_first_pullback():
    f=fixture(); r=run(f)
    assert r['status']=='TRIGGERED' and not r['production_authorized']
    assert [e['state'] for e in r['events']]==['WAIT_PULLBACK','ZONE_TOUCHED','TRIGGERED']
    assert r['events'][-1]['volume_median']==60
    assert r['setup'].zone.families==('HORIZONTAL','MA')


def test_confirmation_volume_not_in_quiet_measure():
    f=fixture()
    g=f.copy();g.loc[g.index[12],'volume']=100000.
    assert run(f)['events']==run(g)['events']


def test_normal_volume_gate_blocks_false_quiet():
    f=fixture();f.loc[f.index[11],'volume']=200.
    r=run(f)
    assert r['status']=='ZONE_TOUCHED' and not r['events'][-1]['quiet']


def test_future_prices_cannot_change_prefix_events():
    f=fixture();g=f.copy()
    g.loc[g.index[13]:,['open','high','low','close']]*=100
    assert run(f)==run(g)
    before=run(f,end=f.index[11])
    assert before['events']==run(f)['events'][:2]
    assert before['setup'].setup_id==run(f)['setup'].setup_id


def test_estimated_pullback_never_becomes_evidence():
    f=fixture();f.loc[f.index[11],'est_bar']=True
    assert run(f)['status']=='DATA_UNKNOWN'


def test_real_data_marker_refused():
    f=fixture();f.attrs['data_mode']='live'
    with pytest.raises(ValueError,match='synthetic'):
        run(f)


def test_no_breakout_does_not_construct_setup():
    f=fixture();f.loc[f.index[10],'volume']=100.
    r=run(f)
    assert r['status']=='NO_BREAKOUT' and r['setup'] is None
