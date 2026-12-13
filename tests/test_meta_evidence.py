import numpy as np
import pandas as pd
import pytest
from edge.calendar import sessions
from edge.meta_evidence import evidence, confirmed_pivots, observed_bars


def sample():
    idx=sessions('2023-01-03','2023-02-28')[:15]
    return pd.DataFrame(dict(open=100.,high=101.,low=99.,close=100.,volume=100.,
                             est_bar=False,est_uncertain=False),index=idx)


def ev(f):
    return evidence(f,start=f.index[0],end=f.index[-1],atr_window=2,
                    volume_window=3,momentum_window=2)


def test_momentum_uses_prior_atr_and_volume_excludes_current():
    f=sample()
    f.loc[f.index[6],['open','high','low','close','volume']]=[100.,112.,99.,110.,500.]
    out=ev(f)
    assert out.rvol.iloc[6]==5
    assert out.mm.iloc[6]==5
    assert out.atr.iloc[6]>2


def test_estimates_and_suspensions_do_not_count_as_quiet():
    f=sample()
    f.loc[f.index[6],'est_bar']=True
    f.loc[f.index[7],'volume']=0.
    out=ev(f)
    assert not out.observed.iloc[6:8].any()
    assert out.volume.iloc[6:8].isna().all()
    assert pd.isna(out.rvol.iloc[9]) and pd.isna(out.mm.iloc[8])


def test_missing_exchange_session_remains_unknown():
    f=sample()
    missing=f.index[5]
    out=ev(f.drop(missing))
    assert missing in out.index and not out.loc[missing,'observed']
    assert pd.isna(out.loc[f.index[6],'rvol'])


def test_pivot_only_known_after_right_confirmation():
    f=sample()
    f.loc[f.index[5],'high']=110.
    a=ev(f.iloc[:7]); b=ev(f.iloc[:8])
    assert not confirmed_pivots(a,left=2,right=2)
    p=confirmed_pivots(b,left=2,right=2)
    assert len(p)==1 and p[0].pivot_date==f.index[5]
    assert p[0].known_at==f.index[7]


def test_features_prefix_invariant():
    f=sample()
    f.loc[f.index[8],'volume']=10000.
    pd.testing.assert_frame_equal(ev(f).iloc[:8],ev(f.iloc[:8]))


def test_bad_quality_flag_unknown():
    f=sample()
    f['est_bar']=f.est_bar.astype(object)
    f.loc[f.index[4],'est_bar']='false'
    assert not ev(f).observed.iloc[4]


def test_non_session_rejected():
    f=sample()
    f.loc[pd.Timestamp('2023-01-07')]=f.iloc[0]
    f=f.sort_index()
    with pytest.raises(ValueError,match='non-session'):
        ev(f)
