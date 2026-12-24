"""Conservative daily-bar execution research. No broker orders."""
import math
from numbers import Real

import numpy as np
import pandas as pd
from .strategy import Config, inside_band
from .calendar import sessions

COLS=['signal_date','entry_date','exit_date','side','score','entry','stop','target','exit','reason','net_r','net_return','days']
AUDIT=['signal_date','side','status','reason','entry_date']
MAX_GAP_PCT=.03   # an open further than this from the signal close is not filled

def _number(v):
    return isinstance(v, Real) and not isinstance(v, (bool, np.bool_))


def _valid_bar(bar):
    """Data-integrity check, not an advance prediction of intraday prices."""
    try:
        values = [bar[k] for k in ('open','high','low','close','volume')]
        if not all(map(_number, values)):
            return False
        if any(not isinstance(bar.get(k, False), (bool, np.bool_))
               for k in ('est_bar','est_uncertain','open_unknown')):
            return False
        o,h,l,c,v = map(float, values)
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    return bool(all(map(math.isfinite, (o,h,l,c,v))) and min(o,h,l,c)>0 and v>=0
                and h>=max(o,l,c) and l<=min(o,h,c))


def session_bars(f, cal, trail=None):
    """bar(k) = the fields of session cal[k] that run_order() reads, or None without a bar that day.

    Plain arrays instead of f.loc[day]: building a pandas row for every bar took most of the run time."""
    fields=[(c,f[c].to_numpy()) for c in ('open','high','low','close','volume','est_bar','est_uncertain','open_unknown',trail) if c in f.columns]
    at=f.index.get_indexer(cal)
    return lambda k: {c:v[at[k]] for c,v in fields} if at[k]>=0 else None


def entry_range(close, stop, side, cfg=Config(), slippage_bps=10., max_gap_pct=MAX_GAP_PCT):
    """(low, high): the next opens that simulate() fills after a signal; it skips any other open.

    The gap from the signal close and the stop distance from the fill both limit it. side: 1 long, -1 short."""
    slip=slippage_bps/10000
    a,b=sorted(stop/(1-side*p)/(1+side*slip) for p in (cfg.min_stop_pct,cfg.max_stop_pct))
    return max(a,close*(1-max_gap_pct)), min(b,close*(1+max_gap_pct))


EXIT_RULES=('fixed','ma10','ma20')

def run_order(bar_at, cal, j, side, close, stop, cfg, horizon, *, fee_bps, slippage_bps, annual_carry, max_gap_pct=MAX_GAP_PCT, trail=None):
    """One order for session cal[j], from the fill to the exit: (status, reason, trade). side: 1 long, -1 short.

    trade: the finished trade (CLOSED), the position still held on the last bar (END_OF_DATA) or due to end on a day
    without a known price for it (UNKNOWN_EXIT_OPEN), otherwise None.
    The rules are in the docstring of simulate(). No tables here, so that thousands of random entries stay cheap."""
    bar=bar_at(j)
    if bar is None: return 'SKIPPED','MISSING_ENTRY_BAR',None
    if not _valid_bar(bar): return 'SKIPPED','INVALID_ENTRY_BAR',None
    raw=float(bar['open']); slip=slippage_bps/10000
    if bar['volume']<=0: return 'SKIPPED','SUSPENDED_ENTRY',None
    # Repaired half-day placeholder: the real open is unknown, so no fill is assumed.
    if bar.get('est_bar',False) or bar.get('est_uncertain',False):
        return 'SKIPPED','ESTIMATED_ENTRY_BAR',None
    if bar.get('open_unknown',False): return 'SKIPPED','UNKNOWN_ENTRY_OPEN',None
    try:
        if any(isinstance(p, (bool, np.bool_)) for p in (close, stop)):
            raise ValueError('boolean price')
        close, stop = float(close), float(stop)
    except (TypeError, ValueError, OverflowError):
        return 'SKIPPED','INVALID_PRICE',None
    if not np.isfinite([raw,close,stop]).all() or min(raw,close,stop)<=0: return 'SKIPPED','INVALID_PRICE',None
    if not inside_band(abs(raw/close-1),0,max_gap_pct): return 'SKIPPED','ENTRY_GAP',None
    entry=raw*(1+side*slip); risk=side*(entry-stop)
    if not inside_band(risk/entry,cfg.min_stop_pct,cfg.max_stop_pct): return 'SKIPPED','STOP_DISTANCE',None
    target=entry+side*cfg.reward_r*risk if trail is None else np.nan   # trend exits have no target
    if trail is None and (not np.isfinite(target) or target<=0): return 'SKIPPED','INVALID_TARGET',None
    expiry=j+horizon-1; exit_raw=None; reason='END_OF_DATA'; trend_exit=False
    for k in range(j,len(cal)):
        bar=bar_at(k)
        if bar is None: reason='MISSING_HELD_BAR'; break
        if not _valid_bar(bar): reason='INVALID_HELD_BAR'; break
        if bar['volume']<=0: continue
        # Unchanged half-day bar may be a suspension: assume no exit that day (as for volume 0).
        if bool(bar.get('est_uncertain',False)): continue
        # Estimated half-day bar: only the close is real; never trade on the estimated range.
        # H07 (same convention as Codex PR #14): a queued trend exit, or a deferred time exit, needs a real
        # opening print; an estimated half-day bar has none, so the trade stays unresolved instead of
        # assuming a price.
        blind=bool(bar.get('open_unknown',False))
        if (trend_exit or k>expiry) and (blind or trail is not None and bool(bar.get('est_bar',False))):
            reason='UNKNOWN_EXIT_OPEN' if trail is None else 'UNKNOWN_TREND_EXIT_OPEN'; break
        o,h,l,c=(bar[x] for x in ('open','high','low','close'))
        if bool(bar.get('est_bar',False)): o=h=l=c
        # Unknown open: a stop touched that day may have been jumped at the opening. No price is assumed for it.
        if blind and side*((l if side==1 else h)-stop)<=0: reason='UNKNOWN_EXIT_OPEN'; break
        if side*(o-stop)<=0: exit_raw=o; reason='STOP_GAP'; break
        if trend_exit: exit_raw=o; reason='TREND'; break
        if side*(o-target)>=0: exit_raw=target; reason='TARGET'; break
        if k>expiry: exit_raw=o; reason='DEFERRED_TIME'; break
        stop_hit=l<=stop if side==1 else h>=stop
        target_hit=h>=target if side==1 else l<=target
        if stop_hit: exit_raw=stop; reason='STOP'; break
        if target_hit: exit_raw=target; reason='TARGET'; break
        if k==expiry: exit_raw=c; reason='TIME'; break
        if trail is not None:
            try: ma=float(bar[trail])
            except (TypeError, ValueError, OverflowError): ma=np.nan   # pd.NA, text: not a usable MA
            if not np.isfinite(ma) or ma<=0: reason='INVALID_TREND_MA'; break
            if side*(c-ma)<0: trend_exit=True
    if exit_raw is None:
        if reason not in ('END_OF_DATA','UNKNOWN_EXIT_OPEN'): return 'UNRESOLVED',reason,None
        at=len(cal)-1 if reason=='END_OF_DATA' else k
        return 'UNRESOLVED',reason,dict(entry=entry,stop=stop,target=target,sessions=at-j+1,date=cal[at])
    exit_price=exit_raw*(1-side*slip); entry_date=cal[j]; exit_date=cal[k]
    days=(exit_date-entry_date).days+1
    cost=(entry+exit_price)*fee_bps/10000+entry*annual_carry*days/365
    pnl=side*(exit_price-entry)-cost
    return 'CLOSED',reason,dict(entry_date=entry_date,exit_date=exit_date,entry=entry,stop=stop,target=target,exit=exit_price,reason=reason,net_r=pnl/risk,net_return=pnl/entry,days=days)


def simulate(f, sig, cfg=Config(), horizon=20, fee_bps=15., slippage_bps=10., annual_carry=0.05, max_gap_pct=MAX_GAP_PCT, start=None, session_index=None, exit_rule='fixed'):
    """T+1 scheduled session; audit every READY. Missing in-position bar blocks subsequent trades.
    Known zero volume is suspension: do not fill; expiry queues next tradable open.
    A day whose opening price is unknown (open_unknown) is never an entry. When a stop is touched that day or an exit is
    due at its open, the price is not guessed: the trade stays unresolved (UNKNOWN_EXIT_OPEN).
    Unresolved trades are not counted as completed, never silently discarded.
    attrs['open'] is the position still held on the last bar, or None. It has no result yet.
    attrs['unsettled'] is the position that ended at an unknown price (UNKNOWN_EXIT_OPEN), or None.

    exit_rule (H07, research/PREREGISTRATION.md): 'fixed' = stop, target cfg.reward_r, time (B3 default).
    'ma10'/'ma20' = no target; after any close beyond the moving average against the trade
    (long: close < MA; short: close > MA), including the entry day, exit at the next tradable
    open (reason TREND). Intraday stop is checked first; time exit at the close of the last day.
    A queued trend exit falling on an estimated half-day bar (no real open), or a missing/invalid MA,
    leaves the trade UNRESOLVED (UNKNOWN_TREND_EXIT_OPEN / INVALID_TREND_MA) rather than assuming a price.
    """
    execution=dict(fee_bps=fee_bps,slippage_bps=slippage_bps,annual_carry=annual_carry,max_gap_pct=max_gap_pct); vals=list(execution.values())
    if exit_rule not in EXIT_RULES: raise ValueError(f'Unknown exit rule: {exit_rule}')
    trail=None if exit_rule=='fixed' else exit_rule
    if trail and trail not in f.columns: raise ValueError(f'{trail} column required for exit rule {exit_rule}')
    if type(horizon) is not int or horizon<1 or not all(map(_number, vals)) or not all(np.isfinite(vals)) or min(vals)<0 or slippage_bps>=10000: raise ValueError('Invalid execution parameters')
    rows=[]; audit=[]; free_at=pd.Timestamp.min; blocked=False; held=unsettled=None
    if not f.index.is_monotonic_increasing or not f.index.is_unique: raise ValueError('Invalid bar index')
    cal=pd.DatetimeIndex(session_index) if session_index is not None else (sessions(f.index[0],f.index[-1]) if len(f) else pd.DatetimeIndex([]))
    if not cal.is_unique or not cal.is_monotonic_increasing: raise ValueError('Invalid session index')
    ready = sig.loc[sig.state.eq('READY')].copy()
    ready['date'] = pd.to_datetime(ready.date, errors='coerce')
    if len(ready)>1:
        if ready.duplicated(['date','side']).any():
            raise ValueError('duplicate READY within one instrument')
        ready = ready.sort_values(['date','score'], ascending=[True,False])
    bar_at=session_bars(f,cal,trail)
    for d,label,score,close,stop in zip(ready.date,ready.side,ready.score,ready.close,ready.stop):
        d=pd.Timestamp(d); side={'LONG':1,'SHORT':-1}.get(label)
        def record(status,reason,entry_date=pd.NaT):
            audit.append(dict(signal_date=d,side=label,status=status,reason=reason,entry_date=entry_date))
        if start is not None and d<pd.Timestamp(start): record('SKIPPED','BEFORE_START'); continue
        if blocked: record('SKIPPED','UNRESOLVED_POSITION'); continue
        if side is None or d not in cal or d not in f.index: record('SKIPPED','INVALID_SIGNAL'); continue
        j=cal.get_loc(d)+1
        if j>=len(cal): record('PENDING','AWAITING_NEXT_SESSION'); continue
        entry_date=cal[j]
        if entry_date<=free_at: record('SKIPPED','OVERLAP',entry_date); continue
        status,reason,trade=run_order(bar_at,cal,j,side,close,stop,cfg,horizon,trail=trail,**execution)
        record(status,reason,entry_date)
        if status=='CLOSED': rows.append(dict(trade,signal_date=d,side=label,score=score)); free_at=trade['exit_date']
        elif status=='UNRESOLVED':
            blocked=True
            if trade:
                position=dict(signal_date=d,entry_date=entry_date,side=label,**trade)
                if reason=='END_OF_DATA': held=position
                else: unsettled=position
    out=pd.DataFrame(rows,columns=COLS); out.attrs.update(audit=pd.DataFrame(audit,columns=AUDIT),open=held,unsettled=unsettled); return out

def metrics(trades):
    audit=trades.attrs.get('audit',pd.DataFrame(columns=AUDIT)); unresolved=int(audit.status.eq('UNRESOLVED').sum())
    result=dict(trades=len(trades),skipped=int(audit.status.eq('SKIPPED').sum()),unresolved=unresolved,pending=int(audit.status.eq('PENDING').sum()),win_rate=None,mean_r=None,profit_factor=None,small_sample=len(trades)<30)
    if not trades.empty:
        x=trades.net_r; loss=-x[x<0].sum()
        result.update(win_rate=float((x>0).mean()),mean_r=float(x.mean()),profit_factor=float(x[x>0].sum()/loss) if loss else None)
    return result

def size_position(equity,entry,stop,risk_fraction=.003,lot=1,max_notional_fraction=1.,fee_bps=0.,slippage_bps=0.):
    """Illustrative cash-position sizing; entry/stop are quoted prices, not guaranteed fills.

    Use the same adverse slippage and fee-on-fill convention as simulate(). Cap both
    quoted and estimated filled entry notional. Cash longs also reserve the entry fee.
    Short figures are not margin estimates. No financing or gap guarantee.
    """
    inputs = (equity, entry, stop, risk_fraction, lot, max_notional_fraction, fee_bps, slippage_bps)
    if any(isinstance(v, (bool, np.bool_)) for v in inputs):
        return 0
    try:
        equity,entry,stop,risk_fraction,lot,max_notional_fraction,fee_bps,slippage_bps = map(float, inputs)
    except (TypeError, ValueError, OverflowError):
        return 0
    vals=[equity,entry,stop,risk_fraction,lot,max_notional_fraction,fee_bps,slippage_bps]
    if not np.isfinite(vals).all() or min(vals[:6])<=0 or entry==stop or risk_fraction>1 or int(lot)!=lot or min(fee_bps,slippage_bps)<0 or slippage_bps>=10000: return 0
    side=1 if stop<entry else -1
    slip=slippage_bps/10000; fee=fee_bps/10000
    entry_fill=entry*(1+side*slip); stop_fill=stop*(1-side*slip)
    per_unit=side*(entry_fill-stop_fill)+(entry_fill+stop_fill)*fee
    risk_budget=equity*risk_fraction; notional_budget=equity*max_notional_fraction
    notional_per_unit=max(entry,entry_fill)
    if not np.isfinite([per_unit,risk_budget,notional_budget,notional_per_unit]).all() or per_unit<=0: return 0
    cash_per_unit = entry_fill * (1+fee) if side == 1 else notional_per_unit
    count = min(risk_budget/per_unit, notional_budget/notional_per_unit, equity/cash_per_unit)
    if not np.isfinite(count) or count>2**53-1: return 0  # safe integer parity with the mobile calculator
    units=int(count//lot)*int(lot)
    # Protect against floating-point rounding at a board-lot boundary.
    if units*per_unit>risk_budget or units*notional_per_unit>notional_budget or units*cash_per_unit>equity:
        units-=int(lot)
    return max(0,units)
