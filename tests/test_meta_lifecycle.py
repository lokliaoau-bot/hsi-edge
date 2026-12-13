import pytest
from edge.calendar import sessions
from edge.meta_zone import Band, confluence
from edge.meta_lifecycle import begin, advance

CAL=sessions('2023-01-03','2023-02-28')
def setup(max_age=10):
    z=confluence([Band('a','HORIZONTAL',99,101,CAL[0],CAL[15]),
                  Band('b','MA',100,102,CAL[0],CAL[15])],
                 as_of=CAL[0],reference_price=105,minimum_families=2)
    return begin('X.HK',breakout=CAL[0],anchor=100,zone=z,max_age=max_age,invalidation=98)

def bar(o=104,h=105,l=103,c=104,v=100,**kw):
    return dict(open=o,high=h,low=l,close=c,volume=v,**kw)

def test_touch_then_later_confirmation_only():
    s=setup()
    a=advance(s,date=CAL[1],bar=bar(102,105,100,104),trigger=True)
    assert a.state=='ZONE_TOUCHED' and a.touched_at==CAL[1]
    b=advance(a,date=CAL[2],bar=bar(101,105,100,104),trigger=True)
    assert b.state=='TRIGGERED'
    assert advance(b,date=CAL[3],bar=bar(),trigger=True)==b

def test_invalidated_setup_cannot_revive():
    s=advance(setup(),date=CAL[1],bar=bar(99,100,96,97))
    assert s.state=='INVALIDATED'
    assert advance(s,date=CAL[2],bar=bar(102,105,100,104),trigger=True)==s

def test_age_uses_exchange_sessions_even_if_data_missing():
    s=advance(setup(max_age=2),date=CAL[3],bar=bar())
    assert s.state=='EXPIRED'

def test_missing_session_terminates_setup():
    assert advance(setup(),date=CAL[2],bar=bar()).state=='DATA_UNKNOWN'

@pytest.mark.parametrize('bad',[None,bar(v=0),bar(est_bar=True),bar(est_uncertain=True)])
def test_unknown_bar_never_creates_touch(bad):
    assert advance(setup(),date=CAL[1],bar=bad).state=='DATA_UNKNOWN'

def test_deterministic_identity_and_no_duplicate_event():
    a=setup(); b=setup()
    assert a.setup_id==b.setup_id
    assert setup(max_age=9).setup_id!=a.setup_id
    with pytest.raises(ValueError,match='chronological'):
        advance(a,date=CAL[0],bar=bar())

def test_breakout_date_cannot_precede_zone():
    s=setup()
    from dataclasses import replace
    with pytest.raises(ValueError,match='not known'):
        begin('X.HK',breakout=CAL[0],anchor=100,
              zone=replace(s.zone,formed_at=CAL[1]),max_age=10,invalidation=98)
