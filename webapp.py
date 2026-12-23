"""Local-only alternative UI. Run python webapp.py; never expose publicly."""
from pathlib import Path
from threading import Lock
from dataclasses import replace
import json
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse,Response
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel,Field
from typing import Literal
from edge.scanner import scan_market
from edge.data import universe
from edge.backtest import simulate,metrics
from edge.strategy import Config
app=FastAPI(title='HSI Edge',docs_url=None,redoc_url=None)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=['localhost','127.0.0.1','testserver'])
ROOT=Path(__file__).parent; lock=Lock(); snapshot=None
class ScanRequest(BaseModel):
    mode:Literal['demo','live']='demo'
    tickers:list[str]|None=None
    refresh:bool=False
class BacktestRequest(BaseModel):
    ticker:str
    horizon:Literal[5,10,20]=20
    reward:Literal[3,5]=3
    fee:float=Field(15,ge=0,le=1000)
    slip:float=Field(10,ge=0,le=1000)
    carry:float=Field(5,ge=0,le=100)
    exploratory:bool=False

def records(frame): return json.loads(frame.to_json(orient='records',date_format='iso'))
@app.get('/',response_class=HTMLResponse)
def index(): return (ROOT/'web'/'index.html').read_text(encoding='utf-8')
@app.get('/api/universe')
def get_universe(): return records(universe())
@app.post('/api/scan')
def scan(req:ScanRequest):
    global snapshot
    if not lock.acquire(blocking=False): raise HTTPException(409,'已有扫描执行中')
    try:
        snapshot=None
        result=scan_market(req.mode,req.tickers,req.refresh); snapshot=result
        return {'mode':result.mode,'date':str(result.date.date()),'requested':len(result.requested),'covered':len(result.features),'source':result.source,'hkex_close_date':result.hkex_close_date,'errors':result.errors,'rank':records(result.ranking),'sectors':records(result.sectors)}
    except Exception as e: raise HTTPException(400,str(e)) from e
    finally: lock.release()
def current(ticker):
    s=snapshot
    if s is None or ticker not in s.features: raise HTTPException(404,'请先扫描该股票')
    return s
@app.get('/api/stock/{ticker}')
def stock(ticker:str):
    s=current(ticker); f=s.features[ticker].tail(150).rename_axis('date').reset_index(); return {'mode':s.mode,'date':str(s.date.date()),'bars':records(f[['date','open','high','low','close','volume','ma10','ma20','ma50']]),'signals':records(s.signals[ticker].tail(30))}
@app.post('/api/backtest')
def backtest(req:BacktestRequest):
    s=current(req.ticker); t=simulate(s.features[req.ticker],s.signals[req.ticker],replace(Config(),reward_r=req.reward),req.horizon,req.fee,req.slip,req.carry/100,start=None if req.exploratory else '2026-12-07')
    return {'mode':s.mode,'exploratory':req.exploratory,'metrics':metrics(t),'trades':records(t),'audit':records(t.attrs['audit'])}
@app.get('/api/export')
def export():
    s=snapshot
    if s is None: raise HTTPException(404,'请先扫描')
    return Response(s.ranking.to_csv(index=False).encode('utf-8-sig'),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="hsi_scan.csv"'})
if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=8501)
