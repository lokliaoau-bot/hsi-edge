"""Synthetic-only tests of the preregistered H07 calendar purge."""
import numpy as np
import pandas as pd
import pytest

from edge.calendar import sessions
from edge.h07_protocol import purge_candidates, truncate_price_input


def test_boundary_uses_exact_sixty_scheduled_sessions():
    cal = sessions('2020-01-01', '2023-12-31')
    d0, d1 = cal[-61], cal[-60]
    sig = pd.DataFrame({'date':[d0,d1,cal[-1]], 'state':['READY']*3})
    eligible, audit = purge_candidates(sig,start='2020-01-01',
                                       end='2023-12-31',exit_cutoff='2023-12-29')
    assert eligible.date.tolist()==[d0]
    assert audit.reason.tolist()==['ELIGIBLE','WINDOW_NOT_FULL','WINDOW_NOT_FULL']
    assert audit.entry_session.iloc[0]==cal[-60]
    assert audit.horizon_end.iloc[0]==cal[-1]


def test_eligibility_does_not_depend_on_signal_prices():
    cal = sessions('2022-01-01','2023-12-29')
    a = pd.DataFrame({'date':[cal[0],cal[-61],cal[-60]],'state':['READY']*3,
                      'close':[100.,100.,100.]})
    b = a.copy()
    b['close']=[1.,100000.,float('nan')]
    args=dict(start='2022-01-01',end='2023-12-31',exit_cutoff='2023-12-29')
    keep1,audit1=purge_candidates(a,**args)
    keep2,audit2=purge_candidates(b,**args)
    assert keep1.date.tolist()==keep2.date.tolist()
    pd.testing.assert_frame_equal(audit1,audit2)


def test_purge_audits_non_ready_weekend_and_outside_signals():
    sig=pd.DataFrame({'date':pd.to_datetime(['2022-01-03','2023-01-07','2023-01-03','2024-01-02']),
                      'state':['READY','READY','WATCH','READY']})
    out,audit=purge_candidates(sig,start='2023-01-01',end='2023-12-31',exit_cutoff='2023-12-29')
    assert out.empty
    assert audit.reason.tolist()==['OUTSIDE_SIGNAL_PERIOD','INVALID_SESSION','NOT_READY','OUTSIDE_SIGNAL_PERIOD']


def test_truncation_is_invariant_to_later_prices_and_independent_copy():
    idx=sessions('2023-08-01','2024-03-01')
    a=pd.DataFrame({'close':np.linspace(100.,110.,len(idx))},index=idx)
    b=a.copy()
    b.loc['2024-01-01':,'close']*=100
    x=truncate_price_input(a,exit_cutoff='2023-12-29')
    y=truncate_price_input(b,exit_cutoff='2023-12-29')
    pd.testing.assert_frame_equal(x,y)
    assert x.index[-1]==pd.Timestamp('2023-12-29')
    x.iloc[0,0]=-999.
    assert a.iloc[0,0]==100.


@pytest.mark.parametrize('kind',['duplicate','unsorted','timezone'])
def test_bad_price_index_rejected(kind):
    idx=pd.DatetimeIndex(['2023-12-28','2023-12-29'])
    if kind=='duplicate': idx=idx[[0,0]]
    elif kind=='unsorted': idx=idx[::-1]
    else: idx=idx.tz_localize('Asia/Hong_Kong')
    with pytest.raises(ValueError,match='invalid price index'):
        truncate_price_input(pd.DataFrame({'close':[100.,101.]},index=idx),
                             exit_cutoff='2023-12-29')
