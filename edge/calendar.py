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


def journal_window(day):
    """UTC close and conservative forward-record cutoff for a scheduled session.

    Reserve 30 minutes before the next session open (no opening-auction hindsight).
    This is a journal-integrity rule, not a change to the B3 execution model.
    """
    cal=calendar()
    d=pd.Timestamp(day).normalize()
    if not cal.is_session(d):
        raise ValueError('Journal date is not a scheduled trading session')
    nxt=cal.next_session(d)
    return dict(session_close_utc=cal.session_close(d).isoformat(),
                cutoff_utc=(cal.session_open(nxt)-pd.Timedelta(minutes=30)).isoformat())


def snapshot_window(day):
    """Scheduled validity labels for a dated research snapshot, not a live feed."""
    cal=calendar()
    d=pd.Timestamp(day).normalize()
    if not cal.is_session(d):
        raise ValueError('Snapshot date is not a scheduled trading session')
    nxt=cal.next_session(d)
    return dict(next_session=str(nxt.date()),
                next_open_utc=cal.session_open(nxt).isoformat(),
                next_close_utc=cal.session_close(nxt).isoformat())
