"""Shared orchestration for CLI and UIs; one source of scan rules."""
from dataclasses import dataclass
import pandas as pd
from .data import universe,get_prices,BENCHMARK
from .calendar import sessions
from .strategy import features,signals,sector_context,Config

@dataclass
class Scan:
    mode:str
    date:pd.Timestamp
    requested:list
    features:dict
    signals:dict
    errors:dict
    ranking:pd.DataFrame
    sectors:pd.DataFrame

def scan_market(mode='demo',tickers=None,refresh=False,progress=None,loader=get_prices,cfg=Config()):
    u=universe(); all_tickers=u.ticker.tolist(); selected=all_tickers if tickers is None else list(dict.fromkeys(tickers))
    if mode not in ('demo','live') or not selected or not set(selected)<=set(all_tickers): raise ValueError('Invalid mode or universe selection')
    bench=loader(BENCHMARK,mode,refresh)
    if bench.empty or len(bench)<61: raise ValueError('Benchmark history insufficient')
    date=bench.index[-1]; expected=sessions(bench.index[0],date)
    if not expected.equals(bench.index): raise ValueError('Benchmark has missing/non-session bars')
    fs={}; ss={}; errors={}; rows=[]
    for i,t in enumerate(selected):
        try:
            f=features(loader(t,mode,refresh).loc[:date],bench,cfg)
            if len(f)<65 or f.index[-1]!=date or f.volume.iloc[-1]<=0 or not bool(f.calendar_complete.iloc[-1]): raise ValueError('历史不足、日期不符、停牌或近61日缺失行情')
            s=signals(f,cfg); fs[t]=f; ss[t]=s; latest=s.loc[s.date.eq(date)]
            if latest.empty: rows.append(dict(ticker=t,date=date,side='—',score=0,state='NO_SETUP',close=f.close.iloc[-1],catalyst='UNVERIFIED',failed_gates='no active setup'))
            else: rows.extend(latest.assign(ticker=t).to_dict('records'))
        except Exception as e: errors[t]=str(e)
        if progress: progress((i+1)/len(selected))
    rank=pd.DataFrame(rows) if rows else pd.DataFrame(columns=['ticker','date','side','score','state','close','catalyst','failed_gates'])
    rank=rank.merge(u,on='ticker').assign(data_mode=mode,short_availability='UNVERIFIED').sort_values(['score','ticker','side'],ascending=[False,True,True]).reset_index(drop=True)
    return Scan(mode,date,selected,fs,ss,errors,rank,sector_context(fs,u,date))
