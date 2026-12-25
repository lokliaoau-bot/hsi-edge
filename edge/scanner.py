"""Shared orchestration for CLI and UIs; one source of scan rules."""
from dataclasses import dataclass, field
import time
import numpy as np
import pandas as pd
from .data import universe,get_prices,no_answer,forget_answers,BENCHMARK,INDEX_SOURCES,StaleDataError,Suspended
from .calendar import half_days,sessions
from .hkex import disagreement,hsi_close,stock_quotes,ReportMismatch,ReportUnavailable
from .strategy import clean,features_from_closes,signals,sector_context,Config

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
    stale:list=field(default_factory=list)   # latest bar cannot be confirmed
    failed:list=field(default_factory=list)  # unexpected processing errors
    index_repairs:dict=field(default_factory=dict)  # session -> source of an HSI close Yahoo left blank
    no_volume:list=field(default_factory=list)  # latest bar shows no trade (volume 0; on a half-day also an unchanged close)
    official:dict=field(default_factory=dict)  # latest bars against HKEX's daily report: checked, close_only, unread, filled
    bar_repairs:dict=field(default_factory=dict)  # stock -> what HKEX's report completed in the latest bar (edge/data.py _official_bars)
    left_out:dict=field(default_factory=dict)  # features of stocks with a reason in errors: not scanned, but a position in them stays open
    split:list=field(default_factory=list)   # of those, the ones known only up to a split or bonus that Yahoo has not applied

    @property
    def source(self):
        if self.mode == 'demo':
            return '合成模拟行情（非真实）'
        return 'Yahoo Finance（yfinance，非官方接口）' + ''.join(
            f'；{d} 恒指收盘取自{INDEX_SOURCES[s]}' for d, s in self.index_repairs.items()) + (
            f'；{len(self.bar_repairs)} 只股票最新一天的收盘、最高、最低、成交量取自港交所日报（Yahoo 当时的数据不完整）' if self.bar_repairs else '')


def exclusion_reason(f, date, bench_index):
    """Plain-language reason a stock cannot be scanned today; None when it can.
    Same conditions as before, but a data-source gap is no longer reported as a suspension."""
    if f.empty: raise StaleDataError('清洗后无可用行情')
    if f.index[-1]!=date: raise StaleDataError(f'最新行情是 {f.index[-1].date()}，不是 {date.date()}')
    if len(f)<65: return f'历史不足（{len(f)} 根日线，至少需要 65 根）'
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

def official_quotes(date, close, u):
    """HKEX's own numbers for the session, after checking the index close against them.
    {} and the reason when the report cannot be read: it appears in the evening, and the scan does not wait for it."""
    try:
        official=hsi_close(date)
        if round(abs(official-close),2)>.01: raise ReportMismatch(f'官方 {official}，行情 {close:.2f}')
        return stock_quotes(date,[int(c) for c in u.code]),None
    except ReportMismatch as e: raise StaleDataError(f'^HSI：{date.date()} 的收盘和港交所官方日报不同，不采用：{e}') from e
    except ReportUnavailable as e: return {},str(e)


FIELDS_ZH=dict(close='收盘价',high='最高价',low='最低价',volume='成交量')


def check_official(ticker, bars, quotes, official):
    """Why the official report rules out the latest bar; None when it does not. Nothing it contradicts goes into a signal."""
    code=int(ticker[:-3])
    if code not in quotes: return None
    quote,last,date=quotes[code],bars.iloc[-1],bars.index[-1]; half=date in half_days()
    raw=last.close_raw/last.close if 'close_raw' in bars else 1.
    bar=dict(close=last.close*raw,high=last.high*raw,low=last.low*raw,volume=last.volume)
    wrong=disagreement(bar,quote,half)
    if 'traded' in wrong: return f'港交所官方日报 {date.date()} 没有成交，Yahoo 却有，当天的行情不采用'
    if wrong: return (f'{date.date()} 的行情和港交所官方日报不同，不采用：'
                      +'、'.join(f'{FIELDS_ZH[k]}官方 {quote[k]:,.10g}、Yahoo {bar[k]:,.6g}' for k in wrong))
    if quote is None or not quote['volume']: return None     # no trade in both: nothing to confirm
    official['checked']+=1
    if last.volume<=0: official['close_only']+=1
    return None


JUMP=.15             # a change from close to close that makes the scan ask the report of that day as well
MAX_UNEXPLAINED=.05  # largest real one on 4,180 stock-days: 1.6%, a dividend in US dollars that Yahoo took for HK dollars

def late_adjustment(bars, ticker, date, report):
    """unadjusted_history() of `date`, today, and of every jump in the last 40 sessions: why, and the rows before that day.
    Yahoo can need more than a day, and the report of the next day no longer shows a split. `report(day)`: its quotes."""
    jumps=bars.index[bars.close.pct_change().abs().gt(JUMP)].intersection(bars.index[-41:])
    for d in [*bars.index[-1:].intersection([date]),*jumps.difference([date])]:
        problem=unadjusted_history(bars.loc[:d],report(d),ticker,earlier=d!=date)
        if problem: return problem,bars.loc[:d].iloc[:-1]
    return None,bars


def without_a_trade(bars, quote):
    """The latest row of a stock that did not trade, by HKEX's report, is the close before it. After a half-day Yahoo's
    row can hold the official close next to its own half-day price: a move without a volume, taken for a traded day."""
    if bars.volume.iloc[-1]>0 or quote and quote['volume'] or len(bars)<2: return bars
    bars=bars.copy(); last=bars.index[-1]; close=bars.iloc[-2]
    bars.loc[last,['open','high','low','close']]=close.close
    if 'close_raw' in bars: bars.loc[last,'close_raw']=close.close_raw
    return bars


def unadjusted_history(bars, quotes, ticker, earlier=False):
    """Why the history before the latest bar is on another basis: a split, bonus or special dividend Yahoo has not
    applied yet. HKEX's report lowers the previous close for it on the first day; Yahoo's own close must then have
    been adjusted by about as much. None when that holds, or when the report cannot tell."""
    quote=quotes.get(int(ticker[:-3])); day=bars.index[-1]
    if not quote or not quote.get('previous') or 'close_raw' not in bars or len(bars)<2: return None
    if bars.index[-2]!=sessions(day-pd.Timedelta(days=20),day)[-2]: return None
    factor=bars.close/bars.close_raw; before=bars.close_raw.iloc[-2]
    known=before*factor.iloc[-2]/factor.iloc[-1]
    split=quote['close']/bars.close_raw.iloc[-1] if earlier and quote.get('close') else 1.     # one after that day that Yahoo has applied to both
    if abs(split-1)<=MAX_UNEXPLAINED: split=1.
    if abs(quote['previous']/split/known-1)<=MAX_UNEXPLAINED: return None
    return (f'{day.date()} 官方的前收盘价是 {quote["previous"]:,.10g}，Yahoo 前一天收盘 {before:,.6g}，差得太多：'
            '多半刚拆股、合股或派送，Yahoo 还没有调整以前的价格，今天不采用')


RETRIES=5     # for the whole scan: rides out a network blip, still fails fast in an outage
RETRY_WAIT=4  # seconds
EARLIER=60    # seconds for reports of earlier days; what is not read by then is not checked, and the build keeps its time

def scan_market(mode='demo',tickers=None,refresh=False,progress=None,loader=None,cfg=Config()):
    # Freeze the exchange-session cutoff for the entire default scan.
    default_loader = loader is None
    if default_loader:
        asof=pd.Timestamp.now(tz='UTC'); left=[RETRIES]; earlier={}; patience=[EARLIER]
        def official_day(day, before=False):
            if day==date: return quotes
            if before and day not in earlier:     # for a dividend right after a half-day, and for a jump (late_adjustment)
                start=time.monotonic()
                try: earlier[day]=stock_quotes(day,[int(c) for c in u.code]) if patience[0]>0 or day in half_days() else {}
                except ReportUnavailable: earlier[day]={}
                patience[0]-=time.monotonic()-start
            return earlier[day] if before else {}
        def loader(t, m, r):
            while True:
                try: return get_prices(t,m,r,now=asof,official=official_day)
                except Exception as e:
                    if not no_answer(e) or not left[0]: raise
                    left[0]-=1; time.sleep(RETRY_WAIT); forget_answers()
    u=universe(); all_tickers=u.ticker.tolist(); selected=all_tickers if tickers is None else list(dict.fromkeys(tickers))
    if mode not in ('demo','live'): raise ValueError(f'未知数据模式：{mode}')
    if not selected: raise ValueError('没有选择股票')
    outside=[t for t in selected if t not in set(all_tickers)]
    if outside: raise ValueError('不在恒指 95 只成分股名单内：'+'、'.join(outside[:10]))
    try: bench=loader(BENCHMARK,mode,refresh)
    except Exception as e:                    # say why nothing can be scanned instead of a traceback
        if not default_loader or isinstance(e,StaleDataError): raise
        if no_answer(e): raise StaleDataError(f'读取恒指行情失败（多半是断线或被限流）：{type(e).__name__}：{e}') from e
        raise StaleDataError(f'恒指行情有问题，这次不扫描：{e}') from e
    if bench.empty or len(bench)<61: raise ValueError('Benchmark history insufficient')
    date=bench.index[-1]; expected=sessions(bench.index[0],date)
    if not expected.equals(bench.index): raise ValueError('Benchmark has missing/non-session bars')
    # A valid session label alone is not proof of a valid index observation.
    repairs = bench.attrs.get('index_repairs', {}) if default_loader and mode == 'live' else {}
    if repairs:
        if (list(bench) != ['close'] or not np.isfinite(bench.close).all() or not (bench.close > 0).all()):
            raise ValueError('Benchmark has invalid index closes')
    else:
        cleaned_bench=clean(bench)
        if not cleaned_bench.index.equals(bench.index): raise ValueError('Benchmark has invalid price/volume bars')
        bench=cleaned_bench
    benchmark_closes = bench.close
    if mode=='live' and str(date.date()) not in repairs and bench.close.iloc[-1]==bench.close.iloc[-2]:
        # To the cent, an index never closes where it closed the day before: this is yesterday's price, not today's.
        raise StaleDataError(f'^HSI：{date.date()} 的收盘和前一个交易日完全相同，像是占位数据，不当作最新行情')
    quotes,unread=official_quotes(date,float(bench.close.iloc[-1]),u) if default_loader and mode=='live' else ({},None)
    official=dict(checked=0,close_only=0,unread=unread) if default_loader and mode=='live' else {}
    report=(lambda day: official_day(day,before=True)) if default_loader and mode=='live' else lambda day: {}
    bar_repairs={}; fs={}; ss={}; errors={}; stale=[]; split=[]; failed=[]; rows=[]; no_volume=[]; left_out={}; full_day=date not in half_days()
    for i,t in enumerate(selected):
        try:
            # Missing data and ordinary exclusions are different release conditions.
            try:
                bars=loader(t,mode,refresh); repaired=bars.attrs.get('bar_repair')
                if mode=='live' and len(bars) and bars.index[-1]>date:
                    raise StaleDataError(f'{t}：行情快照晚于基准 {date.date()}，拒绝混用')
                bars=bars.loc[:date]
                if bars.empty or bars.index[-1]!=date:
                    raise StaleDataError(f'{t}：无法确认 {date.date()} 的最新行情')
            except Exception as e:
                errors[t]=str(e) or type(e).__name__
                (no_volume if isinstance(e,Suspended) else stale).append(t)
                known=getattr(e,'bars',None)      # a position in it is still open: follow it as far as it is known
                if known is not None:
                    problem,known=late_adjustment(known,t,date,report)
                    if problem: split.append(t)
                if known is not None and len(known): left_out[t]=features_from_closes(known,benchmark_closes,cfg)
                continue
            if not bars.index.isin(sessions(bars.index[0],date)).all():
                raise ValueError('股票行情含非交易日记录')
            if repaired: bar_repairs[t]=repaired
            if int(t[:-3]) in quotes: bars=without_a_trade(bars,quotes[int(t[:-3])])
            quote=bars.close_raw if 'close_raw' in bars else bars.close
            if bars.volume.iloc[-1]<=0 and (full_day or quote.iloc[-1]==quote.shift().iloc[-1]):
                no_volume.append(t)           # before the repair estimates one; a half-day never has volume
            problem,known=late_adjustment(bars,t,date,report)
            today=not problem or len(known)==len(bars)-1      # an earlier split says nothing against the newest price
            if problem: split.append(t)
            elif not repaired:                                # a repaired bar proves nothing
                problem=check_official(t,bars,quotes,official); known=bars.iloc[:-1]
            if problem:                       # a position is still open: follow it up to the last confirmed day
                errors[t]=problem
                if len(known): left_out[t]=features_from_closes(known,benchmark_closes,cfg)
                # Only a half-day placeholder that repeats the previous close has its own gate (no_volume).
                if today and (full_day or t not in no_volume): stale.append(t)
                continue
            f=features_from_closes(bars,benchmark_closes,cfg)
            if f.empty:
                raise StaleDataError(f'{t}：清洗后无可用行情')
            reason=exclusion_reason(f,date,bench.index)
            if reason:
                errors[t]=reason; left_out[t]=f
                continue
            s=signals(f,cfg)
            latest=s.loc[s.date.eq(date)]
            if latest.empty:
                stock_rows=[dict(ticker=t,date=date,side='—',score=0,state='NO_SETUP',close=f.close.iloc[-1],rs20=f.rs20.iloc[-1],rs60=f.rs60.iloc[-1],catalyst='UNVERIFIED',failed_gates='no active setup')]
            else:
                # WATCH before day three has no score breakdown but still has observable RS.
                stock_rows=latest.assign(ticker=t,rs20=f.rs20.iloc[-1],rs60=f.rs60.iloc[-1]).to_dict('records')
            fs[t]=f; ss[t]=s; rows.extend(stock_rows)
        except StaleDataError as e:
            errors[t]=str(e)
            stale.append(t)
        except Exception as e:
            errors[t]=str(e) or type(e).__name__
            failed.append(t)
        finally:
            if progress: progress((i+1)/len(selected))
    if bar_repairs: official['filled']=len(bar_repairs)
    rank=pd.DataFrame(rows) if rows else pd.DataFrame(columns=['ticker','date','side','score','state','close','catalyst','failed_gates'])
    rank=rank.merge(u,on='ticker').assign(data_mode=mode,short_availability='UNVERIFIED').sort_values(['score','ticker','side'],ascending=[False,True,True]).reset_index(drop=True)
    return Scan(mode,date,selected,fs,ss,errors,rank,sector_context(fs,u,date),stale,failed,repairs,no_volume,official,bar_repairs,left_out,split)
