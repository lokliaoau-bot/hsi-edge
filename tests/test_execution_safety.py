import json
from pathlib import Path
import shutil
import subprocess
import numpy as np
import pandas as pd
import pytest
from edge.backtest import simulate, size_position
from test_edge import sample


@pytest.mark.parametrize('params',[
    dict(fee_bps=15.), dict(fee_bps=15.,slippage_bps=10.),dict(fee_bps=30.,max_notional_fraction=2.)])
def test_long_cash_limit_includes_fees(params):
    units=size_position(10000,100,98,.1,lot=1,**params)
    cost=100*(1+params.get('slippage_bps',0)/1e4)*(1+params['fee_bps']/1e4)
    assert 0 < units*cost <= 10000 < (units+1)*cost


def test_mobile_does_not_exceed_equity_after_fees():
    node=shutil.which('node')
    if not node:
        pytest.skip('optional node parity')
    html=(Path(__file__).parents[1]/'web/mobile.html').read_text(encoding='utf8')
    src=html[html.index('function positionEstimate('):html.index('function sizer(')]
    js=src+'\nconsole.log(JSON.stringify(positionEstimate(10000,.1,100,98,1,15,0)))'
    result=json.loads(subprocess.check_output([node,'-e',js],timeout=10))
    assert result['units']==99==size_position(10000,100,98,.1,fee_bps=15)


@pytest.mark.parametrize('val',[True,np.bool_(True)])
def test_lot_must_not_be_boolean(val):
    assert size_position(10000,100,98,.1,lot=val)==0


@pytest.mark.parametrize('field,value',[('volume','1000'),('est_bar',pd.NA),('est_bar','False'),
    ('est_uncertain',np.nan),('open',True)])
@pytest.mark.parametrize('i,reason',[(1,'INVALID_ENTRY_BAR'),(2,'INVALID_HELD_BAR')])
def test_invalid_fields_cannot_force_a_fill_or_exit(field,value,i,reason):
    f,s=sample()
    if field not in f:
        f[field]=False
    f[field]=f[field].astype(object)
    f.loc[f.index[i],field]=value
    out=simulate(f,s,horizon=2)
    assert not len(out)
    assert out.attrs['audit'].reason.item()==reason


def test_uncertain_open_cannot_enter_without_est_bar_flag():
    f,s=sample()
    f['est_uncertain']=False
    f.loc[f.index[1],'est_uncertain']=True
    t=simulate(f,s,horizon=2)
    assert t.empty and t.attrs['audit'].reason.item()=='ESTIMATED_ENTRY_BAR'


def test_duplicate_ready_cannot_be_counted_as_a_second_signal():
    f,s=sample()
    with pytest.raises(ValueError,match='duplicate'):
        simulate(f,pd.concat([s,s]),horizon=2)


def test_missing_score_date_is_recorded():
    f,s=sample()
    s.loc[0,'date']=pd.NaT
    assert simulate(f,s).attrs['audit'].reason.item()=='INVALID_SIGNAL'


@pytest.mark.parametrize('arg',[dict(horizon=True),dict(annual_carry='x'),dict(max_gap_pct=False),dict(fee_bps=None)])
def test_malformed_execution_params(arg):
    f,s=sample()
    with pytest.raises(ValueError):
        simulate(f,s,**arg)
