import pandas as pd
import numpy as np
import pytest
from edge.calendar import sessions,last_completed
from edge.data import demo
from edge.strategy import clean,features,signals,Config
from edge.backtest import simulate,metrics,size_position
from test_edge import sample

def test_hk_holiday_and_close():
    assert pd.Timestamp('2026-01-01') not in sessions('2025-12-31','2026-01-05')
    assert last_completed('2026-12-11T15:59:00+08:00')==pd.Timestamp('2026-12-10')
    assert last_completed('2026-12-12T12:00:00+08:00')==pd.Timestamp('2026-12-11')

def test_missing_entry_does_not_shift():
    f,s=sample(); cal=f.index.copy(); f=f.drop(cal[1]); t=simulate(f,s,session_index=cal)
    assert t.empty and t.attrs['audit'].reason.tolist()==['MISSING_ENTRY_BAR']

def test_missing_held_bar_blocks_new_positions():
    f,s=sample(); cal=f.index.copy(); s=pd.concat([s,s.assign(date=cal[4])]); t=simulate(f.drop(cal[2]),s,session_index=cal)
    assert t.empty and t.attrs['audit'].reason.tolist()==['MISSING_HELD_BAR','UNRESOLVED_POSITION']
    assert metrics(t)['unresolved']==1

def test_suspended_expiry_defers_exit():
    f,s=sample(); f.loc[f.index[2],'volume']=0; f.loc[f.index[3],['open','high','low','close']]=[98.,99.,97.5,98.]
    t=simulate(f,s,horizon=2,fee_bps=0,slippage_bps=0,annual_carry=0)
    assert t.reason.tolist()==['DEFERRED_TIME'] and t.exit_date.iloc[0]==f.index[3]

def test_recent_stop_not_dropped_for_short_history():
    f,s=sample(); f=f.iloc[:2]; f.loc[f.index[1],'low']=96
    t=simulate(f,s,horizon=20); assert t.reason.tolist()==['STOP']

def test_open_position_disclosed():
    f,s=sample(); t=simulate(f,s,horizon=20); assert t.empty and metrics(t)['unresolved']==1

def test_missing_price_window():
    raw=demo('0700.HK'); b=demo('^HSI'); f=features(raw.drop(raw.index[-5]),b)
    assert not bool(f.calendar_complete.iloc[-1])

def test_bad_prices_and_config():
    f,s=sample(); f.loc[f.index[0],'high']=np.inf; assert len(clean(f))==len(f)-1
    with pytest.raises(ValueError): Config(reward_r=-1)
    assert size_position(100000,100,95,lot=10,fee_bps=15)<60

def test_cache_no_stale_fallback(monkeypatch,tmp_path):
    import sys,types
    from edge.data import get_prices
    class Ticker:
        def __init__(self,t): pass
        def history(self,**kw):
            d=demo('0700.HK').loc[:'2026-12-10']; return d.assign(**{'Adj Close':d.close})  # yfinance auto_adjust=False shape
    monkeypatch.setitem(sys.modules,'yfinance',types.SimpleNamespace(Ticker=Ticker))
    p=tmp_path/'test.sqlite'; a=get_prices('0700.HK','live',now='2026-12-10T18:00:00+08:00',db_path=p)
    assert a.index[-1]==pd.Timestamp('2026-12-10')
    with pytest.raises(ValueError,match='missing latest'): get_prices('0700.HK','live',now='2026-12-11T18:00:00+08:00',db_path=p)
