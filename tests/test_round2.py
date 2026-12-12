import pandas as pd
import pytest
from fastapi.testclient import TestClient
from edge.scanner import scan_market
from edge.data import demo
from edge.strategy import sector_context,Config,features,signals
from edge.backtest import simulate
from test_edge import sample
import webapp

def test_scan_partial_failure():
    def load(t,*args):
        if t=='9988.HK': raise ValueError('mock missing')
        return demo(t)
    r=scan_market(tickers=['0700.HK','9988.HK'],loader=load)
    assert len(r.features)==1 and '9988.HK' in r.errors and r.sectors.coverage.sum()==1
    assert r.ranking.data_mode.eq('demo').all()

def test_benchmark_gap_fails():
    def load(t,*a):
        f=demo(t);return f.drop(f.index[-2])
    with pytest.raises(ValueError,match='Benchmark'):scan_market(tickers=['0700.HK'],loader=load)

def test_all_failed_schema():
    def load(t,*a):
        if t!='^HSI':raise ValueError('bad')
        return demo(t)
    r=scan_market(tickers=['0700.HK'],loader=load);assert r.ranking.empty and r.errors

def test_overlap_audited():
    f,s=sample();s=pd.concat([s,s.assign(date=f.index[1])]);t=simulate(f,s,horizon=5)
    assert t.attrs['audit'].reason.tolist()==['TIME','OVERLAP']

def test_api_workflow():
    c=TestClient(webapp.app); assert c.get('/').status_code==200
    assert len(c.get('/api/universe').json())==95
    r=c.post('/api/scan',json={'tickers':['0700.HK','9988.HK']});assert r.status_code==200 and r.json()['covered']==2
    assert c.get('/api/stock/0700.HK').json()['mode']=='demo'
    b=c.post('/api/backtest',json={'ticker':'0700.HK','exploratory':True});assert b.status_code==200 and 'audit' in b.json()
    assert c.get('/api/export').status_code==200
    assert c.post('/api/backtest',json={'ticker':'0700.HK','horizon':1}).status_code==422
    assert c.post('/api/scan',json={'tickers':['BAD']}).status_code==400
    assert c.get('/api/stock/0700.HK').status_code==404

def test_host_rejected():
    c=TestClient(webapp.app);assert c.get('/',headers={'host':'evil.example'}).status_code==400

def setup_prices(side):
    import numpy as np
    idx=demo('0700.HK').index[:120]; c=np.linspace(90,110,len(idx)); c[-5:]=[110,113,111.8,110.3,110.8]; o=c-.2; o[-4]=110.5; o[-3:-1]=[112.5,111.5]; o[-1]=110.1
    if side=='SHORT': c=200-c;o=200-o
    v=np.ones(len(idx))*1e6;v[-4]=3e6
    f=pd.DataFrame(dict(open=o,high=np.maximum(c,o)+.3,low=np.minimum(c,o)-.3,close=c,volume=v),index=idx)
    b=f.copy();b[['open','high','low','close']]=[100,101,99,100];return f,b

@pytest.mark.parametrize('side',['LONG','SHORT'])
def test_full_setup_ready(side):
    f,b=setup_prices(side); s=signals(features(f,b)); a=s[s.side.eq(side)]
    assert a.iloc[0].state=='WATCH' and a.iloc[0].date==a.iloc[0].break_date
    assert a.iloc[-1].state=='READY' and a.iloc[-1].score==100
    assert a.iloc[-1].date==f.index[-1]
    assert not a.iloc[-1].failed_gates

def test_failed_breakout_cannot_revive():
    f,b=setup_prices('LONG'); d=f.index[-2];f.loc[d,['open','high','low','close']]=[109,110,106,107]
    a=signals(features(f,b)); assert not ((a.date==f.index[-1])&(a.side=='LONG')).any()
