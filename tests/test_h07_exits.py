"""Synthetic exit-engine regressions. No real prices or experimental outcomes."""
import pandas as pd
import pytest

from edge.backtest import simulate
from edge.calendar import sessions
from edge.h07_exits import simulate_h07_demo
from edge.h07_protocol import paired_report
from edge.research import COSTS


def fixture(side='LONG'):
    idx=sessions('2023-01-01','2023-06-30')
    f=pd.DataFrame(dict(open=100.,high=101.,low=99.,close=100.,volume=1e6,
                        est_bar=False,est_uncertain=False),index=idx)
    f.attrs['data_mode']='synthetic'
    s=pd.DataFrame([dict(date=idx[20],state='READY',side=side,score=90,
                         close=100.,stop=97. if side=='LONG' else 103.)])
    return f,s


def run(f,s,v='E02a',stress=False,cutoff='2023-06-30'):
    return simulate_h07_demo(f,s,variant=v,start='2023-01-01',end='2023-07-02',
                             exit_cutoff=cutoff,stress=stress)


def bar(f,i,o,h,l,c):
    f.loc[f.index[i],['open','high','low','close']]=[o,h,l,c]


@pytest.mark.parametrize('side', ['LONG','SHORT'])
@pytest.mark.parametrize('variant', ['E02a','E02b'])
def test_entry_close_below_or_above_ma_exits_next_open(side,variant):
    f,s=fixture(side)
    if side=='LONG':
        bar(f,21,100.,101.,98.8,99.)
        bar(f,22,101.,102.,99.,100.)
        expected=101.*(1-.001)
    else:
        bar(f,21,100.,101.2,99.,101.)
        bar(f,22,99.,101.,98.,100.)
        expected=99.*(1+.001)
    t,a=run(f,s,variant)
    assert a.reason.tolist()==['ELIGIBLE']
    assert t.reason.tolist()==['MA_EXIT']
    assert t.entry_date.iloc[0]==f.index[21] and t.exit_date.iloc[0]==f.index[22]
    assert t.exit.iloc[0]==pytest.approx(expected)
    assert pd.isna(t.target.iloc[0])


def test_initial_intraday_stop_takes_priority_over_ma_condition():
    f,s=fixture()
    bar(f,21,100.,101.,96.,99.)
    t,_=run(f,s)
    assert t.reason.tolist()==['STOP']
    assert t.exit_date.iloc[0]==f.index[21]


def test_gap_stop_priority_on_queued_ma_exit():
    f,s=fixture()
    bar(f,21,100.,101.,98.8,99.)
    bar(f,22,95.,99.,94.,98.)
    t,_=run(f,s)
    assert t.reason.tolist()==['STOP_GAP']
    assert t.exit.iloc[0]==pytest.approx(95.*.999)


def test_pending_ma_exit_survives_suspension():
    f,s=fixture()
    bar(f,21,100.,101.,98.8,99.)
    f.loc[f.index[22],'volume']=0.
    bar(f,23,101.,102.,99.,100.)
    t,_=run(f,s)
    assert t.reason.tolist()==['MA_EXIT']
    assert t.exit_date.iloc[0]==f.index[23]


def test_pending_ma_exit_does_not_invent_estimated_open():
    f,s=fixture()
    bar(f,21,100.,101.,98.8,99.)
    f.loc[f.index[22],'est_bar']=True
    t,_=run(f,s)
    assert t.empty
    assert t.attrs['audit'].reason.tolist()==['UNKNOWN_TREND_EXIT_OPEN']


def test_missing_held_bar_is_unresolved():
    f,s=fixture()
    bar(f,21,100.,101.,98.8,99.)
    f=f.drop(f.index[22])
    t,_=run(f,s)
    assert t.empty
    assert t.attrs['audit'].reason.tolist()==['MISSING_HELD_BAR']


@pytest.mark.parametrize('variant,days',[('E01',20),('E02a',60),('E02b',60),('E02c',60)])
def test_exact_time_expiry_on_equal_ma(variant,days):
    f,s=fixture()
    t,_=run(f,s,variant)
    assert t.reason.tolist()==['TIME']
    assert t.exit_date.iloc[0]==f.index[20+days]


def test_three_r_five_r_and_no_target_differ_only_in_exit():
    f,s=fixture()
    bar(f,22,100.,110.,99.,100.)
    bar(f,23,100.,117.,99.,100.)
    a,_=run(f,s,'E01')
    b,_=run(f,s,'E02c')
    c,_=run(f,s,'E02a')
    assert a.reason.tolist()==b.reason.tolist()==['TARGET']
    assert a.exit_date.iloc[0]==f.index[22] and b.exit_date.iloc[0]==f.index[23]
    assert c.reason.tolist()==['TIME']
    assert a.entry.iloc[0]==b.entry.iloc[0]==c.entry.iloc[0]
    assert a.stop.iloc[0]==b.stop.iloc[0]==c.stop.iloc[0]
    assert pd.isna(c.target.iloc[0])


@pytest.mark.parametrize('stress',[False,True])
def test_e01_is_exact_baseline(stress):
    f,s=fixture()
    a,audit=run(f,s,'E01',stress)
    costs={k:v*(1.5 if stress else 1.) for k,v in COSTS.items()}
    b=simulate(f,s,horizon=20,session_index=f.index,**costs)
    pd.testing.assert_frame_equal(a,b)
    pd.testing.assert_frame_equal(a.attrs['audit'],b.attrs['audit'])


def test_future_rows_and_supplied_ma_cannot_change_result():
    f,s=fixture()
    bar(f,21,100.,101.,98.8,99.)
    cutoff=f.index[90]
    g=f.copy()
    g.loc[g.index>cutoff,['open','high','low','close']]*=100
    g['ma10']=0.
    a,_=run(f,s,cutoff=cutoff)
    b,_=run(g,s,cutoff=cutoff)
    pd.testing.assert_frame_equal(a,b)
    pd.testing.assert_frame_equal(a.attrs['audit'],b.attrs['audit'])


def test_paired_report_nominal_weekend_end_and_actual_close():
    f,s=fixture()
    a,_=run(f,s,'E01')
    b,_=run(f,s,'E02a')
    a=a.assign(ticker='X.HK'); b=b.assign(ticker='X.HK')
    r=paired_report(a,b,start='2023-01-01',end='2023-07-02',exit_cutoff='2023-06-30')
    assert r['n']==1


def test_prototype_rejects_unmarked_data_and_other_variants():
    f,s=fixture()
    with pytest.raises(ValueError,match='unregistered'):
        run(f,s,'E99')
    f.attrs.clear()
    with pytest.raises(ValueError,match='synthetic fixtures'):
        run(f,s)


def test_late_candidate_rejected_in_pairing_even_if_closed_early():
    f,s=fixture()
    a,_=run(f,s,'E01')
    a=a.assign(ticker='X.HK')
    a.loc[:,['signal_date','entry_date','exit_date']]=[
        f.index[-4],f.index[-3],f.index[-2]]
    with pytest.raises(ValueError,match='60-session'):
        paired_report(a,a,start='2023-01-01',end='2023-07-02',exit_cutoff='2023-06-30')
