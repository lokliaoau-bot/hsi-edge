"""Synthetic-only S01 integration example, NOT a registered trading strategy.

One explicitly supplied breakout, rolling high and pre-breakout SMA bands.
The real detector, structural taxonomy and H01-H03 preregistration remain
separate tasks. No prices fetched, orders placed, or results written to TRIALS.
"""
from dataclasses import dataclass
import math

import pandas as pd

from .calendar import calendar, sessions
from .meta_evidence import evidence, _positive_int
from .meta_zone import Band, confluence, day
from .meta_lifecycle import begin, advance, TERMINAL


@dataclass(frozen=True)
class DemoRules:
    atr_window: int
    volume_window: int
    momentum_window: int
    anchor_window: int
    ma_window: int
    max_age: int
    min_mm: float
    min_rvol: float
    zone_atr: float
    invalidation_atr: float
    quiet_vs_normal: float
    quiet_vs_breakout: float

    def __post_init__(self):
        for n in (self.atr_window,self.volume_window,self.momentum_window,
                  self.anchor_window,self.ma_window,self.max_age):
            _positive_int(n)
        for n in (self.min_mm,self.min_rvol,self.zone_atr,self.invalidation_atr,
                  self.quiet_vs_normal,self.quiet_vs_breakout):
            if not math.isfinite(n) or n<=0:
                raise ValueError('invalid demo threshold')


def trace_demo(frame, *, ticker, breakout, end, rules):
    """Connect evidence, frozen zone and lifecycle on a marked synthetic fixture.

    All choices are experimental and explicit; never interpret TRIGGERED as
    executable. This narrow prototype uses a single breakout-volume reference,
    not yet the multi-day impulse model described in F05.
    """
    if frame.attrs.get('data_mode')!='synthetic':
        raise ValueError('only explicitly synthetic fixtures are accepted')
    if not isinstance(rules,DemoRules):
        raise ValueError('explicit demo rules required')
    if frame.empty:
        raise ValueError('empty fixture')
    d,end=day(breakout),day(end)
    if end<d or d<frame.index[0]:
        raise ValueError('invalid demo window')
    f=evidence(frame,start=frame.index[0],end=end,atr_window=rules.atr_window,
               volume_window=rules.volume_window,momentum_window=rules.momentum_window)
    if d not in f.index:
        raise ValueError('breakout must be a scheduled session')
    p=f.index.get_loc(d)
    r=f.iloc[p]
    pre=f.iloc[:p]
    a=pre.high.tail(rules.anchor_window)
    m=pre.close.tail(rules.ma_window)
    atr=pre.atr.iloc[-1] if len(pre) else float('nan')
    if (len(a)!=rules.anchor_window or len(m)!=rules.ma_window or a.isna().any()
        or m.isna().any() or not r.observed or
        not all(math.isfinite(x) for x in (atr,r.mm,r.rvol,r.normal_volume))
        or atr<=0):
        return dict(data_mode='synthetic',status='DATA_UNKNOWN',events=(),setup=None)
    anchor=float(a.max()); ma=float(m.mean())
    if not (r.close>anchor and r.close>r.open and r.mm>=rules.min_mm and r.rvol>=rules.min_rvol):
        return dict(data_mode='synthetic',status='NO_BREAKOUT',events=(),setup=None)
    # Known exchange schedule, not future stock observations, sets expiry.
    cal=calendar()
    expires=cal.session_offset(d,rules.max_age)
    expires=pd.Timestamp(expires).tz_localize(None)
    radius=atr*rules.zone_atr
    bands=(Band('rolling_high','HORIZONTAL',anchor-radius,anchor+radius,d,expires),
           Band('pre_break_sma','MA',ma-radius,ma+radius,d,expires))
    zone=confluence(bands,as_of=d,reference_price=anchor,minimum_families=2)
    if zone is None:
        return dict(data_mode='synthetic',status='NO_CONFLUENCE',events=(),setup=None)
    invalidation=min(anchor,zone.low)-rules.invalidation_atr*atr
    s=begin(ticker,breakout=d,anchor=anchor,zone=zone,max_age=rules.max_age,
            invalidation=invalidation)
    events=[dict(date=d,state=s.state,quiet=False,volume_median=None)]
    for j in range(p+1,len(f)):
        row=f.iloc[j]
        # The confirmation session's volume is deliberately not in the quiet
        # measure. Every earlier post-breakout observation must be available.
        pullback=f.iloc[p+1:j]
        median=float(pullback.volume.median()) if len(pullback) and pullback.observed.all() else None
        quiet=(median is not None and median<=rules.quiet_vs_normal*r.normal_volume
               and median<=rules.quiet_vs_breakout*r.volume)
        trigger=bool(quiet and row.observed and row.close>f.close.iloc[j-1])
        # Pass just OHLCV: quality was already determined by observed_bars.
        bar=row.to_dict() if row.observed else None
        s=advance(s,date=f.index[j],bar=bar,trigger=trigger)
        events.append(dict(date=f.index[j],state=s.state,quiet=quiet,volume_median=median))
        if s.state in TERMINAL:
            break
    return dict(data_mode='synthetic',status=s.state,events=tuple(events),setup=s,
                production_authorized=False)
