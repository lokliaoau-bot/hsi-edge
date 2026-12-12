"""Exchange session labels, based on installed exchange_calendars XHKG schedule."""
from functools import lru_cache
import pandas as pd
import exchange_calendars as xc

@lru_cache(maxsize=1)
def calendar():
    return xc.get_calendar('XHKG',start='2010-01-01',end='2035-12-31')

def sessions(start,end):
    if pd.Timestamp(start)>pd.Timestamp(end): return pd.DatetimeIndex([])
    return calendar().sessions_in_range(pd.Timestamp(start).normalize(),pd.Timestamp(end).normalize())

def half_days():
    """Scheduled HKEX half-day sessions (Christmas Eve, New Year's Eve, Lunar New Year's Eve)."""
    return calendar().early_closes

def last_completed(now=None):
    now=pd.Timestamp.now(tz='UTC') if now is None else pd.Timestamp(now)
    if now.tzinfo is None: raise ValueError('now must be timezone-aware')
    day=now.tz_convert('Asia/Hong_Kong').tz_localize(None).normalize()
    cal=calendar(); candidate=cal.date_to_session(day,direction='previous')
    if now < cal.session_close(candidate): candidate=cal.previous_session(candidate)
    return candidate
