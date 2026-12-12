"""Shared orchestration for CLI and UIs; one source of scan rules."""
from dataclasses import dataclass, field
import pandas as pd
from .data import universe,get_prices,BENCHMARK,StaleDataError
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
    stale:list=field(default_factory=list)   # stocks with no bar for the scan date (source not updated)
    failed:list=field(default_factory=list)  # loader raised (timeout, rate limit, unparsable): latest bar could not be verified

def exclusion_reason(f, date, bench_index):
    """Plain-language reason a stock cannot be scanned today; None when it can.
    Same conditions as before, but a data-source gap is no longer reported as a suspension."""
    if len(f)<65: return f'历史不足（{len(f)} 根日线，至少需要 65 根）'
    if f.index[-1]!=date: raise StaleDataError(f'最新行情是 {f.index[-1].date()}，不是 {date.date()}')
    if f.volume.iloc[-1]<=0: return f'{date.date()} 成交量为 0（疑似停牌）'
    if bool(f['est_uncertain'].iloc[-1]) if 'est_uncertain' in f else False:
        return f'{date.date()} 是半日市，收盘价没变也没有成交数据，分不清是正常交易还是停牌，今天不扫描'
    if bool(f.calendar_complete.iloc[-1]): return None
    window=bench_index[bench_index<=date][-61:]
    missing=window.difference(f.index)
    if len(missing): return f'近 61 个交易日缺 {len(missing)} 天行情（数据源漏数据，不代表走弱）：'+'、'.join(d.date().isoformat() for d in missing[:5])
    zero=f.index[f.index.isin(window)&f.volume.le(0).to_numpy()]
    if len(zero): return f'近 61 个交易日有 {len(zero)} 天零成交（疑似停牌）：'+'、'.join(d.date().isoformat() for d in zero[:5])
    return '近 61 个交易日行情不完整'

def scan_market(mode='demo',tickers=None,refresh=False,progress=None,loader=get_prices,cfg=Config()):
    u=universe(); all_tickers=u.ticker.tolist(); selected=all_tickers if tickers is None else list(dict.fromkeys(tickers))
    if mode not in ('demo','live'): raise ValueError(f'未知数据模式：{mode}')
    if not selected: raise ValueError('没有选择股票')
    outside=[t for t in selected if t not in set(all_tickers)]
    if outside: raise ValueError('不在恒指 95 只成分股名单内：'+'、'.join(outside[:10]))
    bench=loader(BENCHMARK,mode,refresh)
    if bench.empty or len(bench)<61: raise ValueError('Benchmark history insufficient')
    date=bench.index[-1]; expected=sessions(bench.index[0],date)
    if not expected.equals(bench.index): raise ValueError('Benchmark has missing/non-session bars')
    fs={}; ss={}; errors={}; stale=[]; failed=[]; rows=[]
    for i,t in enumerate(selected):
        try:
            try: raw=loader(t,mode,refresh)
            except StaleDataError: raise
            except Exception: failed.append(t); raise
            f=features(raw.loc[:date],bench,cfg)
            reason=exclusion_reason(f,date,bench.index) if len(f) else '没有行情数据'
            if reason: raise ValueError(reason)
            s=signals(f,cfg); fs[t]=f; ss[t]=s; latest=s.loc[s.date.eq(date)]
            if latest.empty: rows.append(dict(ticker=t,date=date,side='—',score=0,state='NO_SETUP',close=f.close.iloc[-1],rs20=f.rs20.iloc[-1],rs60=f.rs60.iloc[-1],catalyst='UNVERIFIED',failed_gates='no active setup'))
            else: rows.extend(latest.assign(ticker=t).to_dict('records'))
        except Exception as e:
            errors[t]=str(e)
            if isinstance(e,StaleDataError): stale.append(t)
        if progress: progress((i+1)/len(selected))
    rank=pd.DataFrame(rows) if rows else pd.DataFrame(columns=['ticker','date','side','score','state','close','catalyst','failed_gates'])
    rank=rank.merge(u,on='ticker').assign(data_mode=mode,short_availability='UNVERIFIED').sort_values(['score','ticker','side'],ascending=[False,True,True]).reset_index(drop=True)
    return Scan(mode,date,selected,fs,ss,errors,rank,sector_context(fs,u,date),stale,failed)
