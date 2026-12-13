"""Experimental S01 first-pullback lifecycle; no orders, scores or B3 changes.

An upstream detector supplies the breakout and prior-known zone. This module
only governs causal transitions, session expiry, and one technical trigger.
All numeric choices must be explicit, and only synthetic tests are authorized.
"""
from dataclasses import dataclass, replace
import hashlib
import math
import numpy as np
import pandas as pd
from .calendar import sessions
from .meta_zone import Zone, day
from .backtest import _valid_bar

VERSION='S01-lifecycle-demo-v1'
TERMINAL=frozenset(('TRIGGERED','INVALIDATED','EXPIRED','DATA_UNKNOWN'))


@dataclass(frozen=True)
class Setup:
    setup_id: str
    ticker: str
    breakout: pd.Timestamp
    anchor: float
    zone: Zone
    max_age: int
    invalidation: float
    state: str
    last_session: pd.Timestamp
    touched_at: pd.Timestamp|None=None
    reason: str=''


def begin(ticker, *, breakout, anchor, zone, max_age, invalidation):
    d=day(breakout)
    if not isinstance(ticker,str) or not ticker.strip() or not isinstance(zone,Zone):
        raise ValueError('invalid setup identity or zone')
    if len(sessions(d,d))!=1:
        raise ValueError('breakout must be a scheduled session')
    if not (zone.formed_at<=d<=zone.valid_through):
        raise ValueError('zone not known on breakout date')
    if not all(math.isfinite(x) for x in (anchor,invalidation)) or not 0<invalidation<min(anchor,zone.low):
        raise ValueError('invalid anchor or invalidation')
    if type(max_age) is not int or max_age<1:
        raise ValueError('invalid setup age')
    raw=f'{VERSION}|{ticker}|{d.date()}|{anchor:.12g}|{zone.low:.12g}|{zone.high:.12g}|{zone.evidence_ids}|{max_age}|{invalidation:.12g}'
    sid=hashlib.sha256(raw.encode()).hexdigest()[:24]
    return Setup(sid,ticker,d,anchor,zone,max_age,invalidation,'WAIT_PULLBACK',d)


def advance(s, *, date, bar, trigger=False):
    """Update after close using only this session's observation.

    Touch and trigger must occur on different sessions. Missing data terminates
    the demo setup; a fresh breakout is required, never silent revival.
    """
    d=day(date)
    if d<=s.last_session:
        raise ValueError('setup events must be strictly chronological')
    cal=sessions(s.last_session,d)
    if len(cal)==0 or cal[-1]!=d:
        raise ValueError('event must be a scheduled session')
    if s.state in TERMINAL:
        return s
    age=len(sessions(s.breakout,d))-1
    if age>s.max_age or d>s.zone.valid_through:
        return replace(s,state='EXPIRED',last_session=d,reason='window_ended')
    if len(cal)!=2:
        return replace(s,state='DATA_UNKNOWN',last_session=d,reason='missing_session')
    if (bar is None or not _valid_bar(bar) or float(bar['volume'])<=0 or
        any(flag in bar and (not isinstance(bar[flag],(bool,np.bool_)) or bool(bar[flag]))
            for flag in ('est_bar','est_uncertain'))):
        return replace(s,state='DATA_UNKNOWN',last_session=d,reason='unobserved_bar')
    o,h,l,c=map(float,(bar['open'],bar['high'],bar['low'],bar['close']))
    if c<s.invalidation:
        return replace(s,state='INVALIDATED',last_session=d,reason='close_below_invalidation')
    touched=l<=s.zone.high and h>=s.zone.low
    if s.state=='WAIT_PULLBACK' and touched:
        return replace(s,state='ZONE_TOUCHED',last_session=d,touched_at=d,reason='observed_touch')
    if s.state=='ZONE_TOUCHED' and trigger is True and c>s.zone.high and c>o:
        return replace(s,state='TRIGGERED',last_session=d,reason='technical_confirmation_only')
    return replace(s,last_session=d)
