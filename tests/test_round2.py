import pandas as pd
import pytest
from fastapi.testclient import TestClient
from edge.scanner import scan_market
from edge.data import demo
from edge.strategy import features,signals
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
    token=r.json()['snapshot_id']; assert c.get('/api/stock/0700.HK',params={'snapshot_id':token}).json()['mode']=='demo'
    b=c.post('/api/backtest',json={'ticker':'0700.HK','exploratory':True,'snapshot_id':token});assert b.status_code==200 and 'audit' in b.json()
    assert c.get('/api/export',params={'snapshot_id':token}).status_code==200
    assert c.post('/api/backtest',json={'ticker':'0700.HK','horizon':1,'snapshot_id':token}).status_code==422
    assert c.post('/api/scan',json={'tickers':['BAD']}).status_code==400
    assert c.get('/api/stock/0700.HK',params={'snapshot_id':token}).status_code==404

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


def test_api_snapshot_cannot_mix_concurrent_tabs():
    """Another scan with overlapping tickers must not silently change an older tab's data/export."""
    a, b = TestClient(webapp.app), TestClient(webapp.app)
    first = a.post('/api/scan', json={'tickers': ['0700.HK']}).json()
    first_id = first.get('snapshot_id', 'first-scan')  # old server ignored this supplied identifier
    second = b.post('/api/scan', json={'tickers': ['0700.HK', '9988.HK']}).json()
    second_id = second.get('snapshot_id', 'second-scan')
    assert first_id != second_id
    assert a.get('/api/stock/0700.HK', params={'snapshot_id': first_id}).status_code == 409
    assert a.post('/api/backtest', json={'ticker': '0700.HK', 'snapshot_id': first_id}).status_code == 409
    assert a.get('/api/export', params={'snapshot_id': first_id}).status_code == 409
    assert b.get('/api/stock/0700.HK', params={'snapshot_id': second_id}).status_code == 200
    assert b.post('/api/backtest', json={'ticker': '0700.HK', 'snapshot_id': second_id}).status_code == 200
    export = b.get('/api/export', params={'snapshot_id': second_id})
    assert export.status_code == 200 and '9988.HK' in export.text


def test_api_snapshot_id_required_and_failed_scan_invalidates():
    c = TestClient(webapp.app)
    r = c.post('/api/scan', json={'tickers':['0700.HK']})
    token = r.json().get('snapshot_id', 'original-scan')
    assert c.get('/api/stock/0700.HK').status_code == 422
    assert c.post('/api/backtest', json={'ticker': '0700.HK'}).status_code == 422
    assert c.get('/api/export').status_code == 422
    assert c.post('/api/scan', json={'tickers':['BAD']}).status_code == 400
    assert c.get('/api/stock/0700.HK', params={'snapshot_id': token}).status_code == 404
    assert c.get('/api/export', params={'snapshot_id': token}).status_code == 404


def test_desktop_page_binds_requests_and_clears_stale_scan():
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is optional outside CI')
    html = (Path(__file__).resolve().parents[1] / 'web/index.html').read_text(encoding='utf-8')
    source = html.split('<script>', 1)[1].split('</script>', 1)[0]
    harness = """
const assert=require('node:assert/strict');
const elements=new Map(),calls=[];
global.document={getElementById(id){
    if(!elements.has(id))elements.set(id,{value:'',min:0,max:1000,valueAsNumber:15,hidden:false,replaceChildren(){this.textContent=''},
        removeAttribute(name){delete this[name]}, getContext(){return {clearRect(){}}}});
    return elements.get(id);
}};
global.addEventListener=()=>{};
global.fetch=async(path,opts)=>{calls.push([path,opts]);return {ok:false,status:409,
    json:async()=>({detail:'扫描快照已失效，请重新扫描'})}};
"""
    check = """
const token='scan +/测试';
function seed(){result={snapshot_id:token};$('ticker').value='0700.HK';$('export').hidden=false;}
function cleared(){assert.equal(result,null);assert.equal($('export').hidden,true);
    assert.match($('status').textContent,/重新扫描/);}
(async()=>{
    seed();await detail();assert.equal(calls[0][0],'/api/stock/0700.HK?snapshot_id='+encodeURIComponent(token));cleared();
    seed();await bt();assert.equal(JSON.parse(calls[1][1].body).snapshot_id,token);cleared();
    seed();let prevented=false;await exportScan({preventDefault(){prevented=true}});assert(prevented);
    assert.equal(calls[2][0],'/api/export?snapshot_id='+encodeURIComponent(token));cleared();
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run([node, '-e', harness + source + check], check=True, capture_output=True, text=True, timeout=15)
