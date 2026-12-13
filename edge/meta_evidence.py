"""Experimental META evidence primitives, isolated from production B3.

Formula hypotheses F01/F02/F04 in METHODOLOGY.md. Windows are explicit caller
inputs for synthetic development, not registered trading parameters.
Missing, estimated and suspended bars never count as observed evidence.
"""
from dataclasses import dataclass
import numpy as np
import pandas as pd
from .calendar import sessions
from .backtest import _valid_bar

OHLCV=('open','high','low','close','volume')


def _positive_int(n):
    if type(n) is not int or n<1:
        raise ValueError('window must be a positive integer')
    return n


def observed_bars(frame, *, start, end):
    """Align to exchange sessions without filling missing or synthetic estimates."""
    if not set(OHLCV)<=set(frame.columns):
        raise ValueError('OHLCV required')
    idx=frame.index
    if (not isinstance(idx,pd.DatetimeIndex) or idx.tz is not None or
            idx.hasnans or not idx.is_unique or not idx.is_monotonic_increasing
            or not idx.equals(idx.normalize())):
        raise ValueError('invalid session index')
    cal=sessions(start,end)
    selected=frame.loc[(idx>=pd.Timestamp(start))&(idx<=pd.Timestamp(end))]
    if not selected.index.isin(cal).all():
        raise ValueError('non-session observation')
    f=selected.reindex(cal).copy()
    good=f.apply(lambda r:_valid_bar(r) and float(r.volume)>0,axis=1).astype(bool)
    for flag in ('est_bar','est_uncertain'):
        if flag in f:
            # Explicit false only. Missing or malformed quality flags are unknown.
            good &= f[flag].map(lambda x:isinstance(x,(bool,np.bool_)) and not x)
    f['observed']=good
    for col in OHLCV:
        f[col]=pd.to_numeric(f[col],errors='coerce').where(good)
    return f


def evidence(frame, *, start, end, atr_window, volume_window, momentum_window):
    a,v,k=map(_positive_int,(atr_window,volume_window,momentum_window))
    f=observed_bars(frame,start=start,end=end)
    prev=f.close.shift()
    tr=pd.concat([f.high-f.low,(f.high-prev).abs(),(f.low-prev).abs()],axis=1).max(axis=1)
    tr=tr.where(f.observed & prev.notna())
    f['atr']=tr.rolling(a,min_periods=a).mean()
    f['normal_volume']=f.volume.shift().rolling(v,min_periods=v).median()
    f['rvol']=f.volume/f.normal_volume.where(f.normal_volume>0)
    valid=f.observed.rolling(k+1,min_periods=k+1).sum().eq(k+1)
    prior_atr=f.atr.shift(k)
    f['mm'] = ((f.close-f.close.shift(k))/prior_atr.where(prior_atr>0)).where(valid)
    width=f.high-f.low
    f['clv']=(f.close-f.low)/width.where(width>0)
    return f


@dataclass(frozen=True)
class Pivot:
    kind: str
    pivot_date: pd.Timestamp
    known_at: pd.Timestamp
    price: float


def confirmed_pivots(f, *, left, right):
    """Strict swing highs/lows, emitted on right-side confirmation, never backdated."""
    left,right=map(_positive_int,(left,right))
    out=[]
    for j in range(left+right,len(f)):
        i=j-right
        w=f.iloc[i-left:j+1]
        if not w.observed.all():
            continue
        center=f.iloc[i]
        others=w.drop(f.index[i])
        if center.high>others.high.max():
            out.append(Pivot('HIGH',f.index[i],f.index[j],float(center.high)))
        if center.low<others.low.min():
            out.append(Pivot('LOW',f.index[i],f.index[j],float(center.low)))
    return tuple(out)
