"""Exchange session labels, based on installed exchange_calendars XHKG schedule."""
from functools import lru_cache
import pandas as pd
from exchange_calendars.exchange_calendar_xhkg import XHKGExchangeCalendar

# Sessions HKEX cancelled that the installed exchange_calendars does not list yet, as 'YYYY-MM-DD'. edge/data.py finds
# such a day by itself, but only while HKEX still serves the reports (about two months); the page asks to add it here.
UNPLANNED=()
cancelled=set()      # found by this process

def unplanned():
    return sorted({*map(pd.Timestamp,UNPLANNED),*cancelled})


class _Calendar(XHKGExchangeCalendar):
    @property
    def adhoc_holidays(self):
        return [*super().adhoc_holidays,*unplanned()]

@lru_cache(maxsize=1)
def calendar():
    return _Calendar(start='2010-01-01',end='2035-12-31')

def cancel(day):
    """Take a planned session out of the calendar: the exchange did not open that day."""
    cancelled.add(pd.Timestamp(day)); calendar.cache_clear()

def sessions(start,end):
    if pd.Timestamp(start)>pd.Timestamp(end): return pd.DatetimeIndex([])
    return calendar().sessions_in_range(pd.Timestamp(start).normalize(),pd.Timestamp(end).normalize())

def half_days():
    """Scheduled HKEX half-day sessions (Christmas Eve, New Year's Eve, Lunar New Year's Eve).
    exchange_calendars lacks the Lunar New Year's Eve of 2011; it has every other one from 2010 to 2028."""
    return calendar().early_closes.union([pd.Timestamp('2011-02-02')])

SETTLE=pd.Timedelta(minutes=30)


def last_completed(now=None):
    """Latest session whose closing price is final.

    For half an hour after the close the daily bar still holds the last trade before the closing auction:
    on 2026-12-23 the index read 22613.31 at 16:05 and closed at 22593.49 at 16:08, and quotes are delayed.
    A build in that window would publish, and journal for good, a wrong close."""
    now=pd.Timestamp.now(tz='UTC') if now is None else pd.Timestamp(now)
    if now.tzinfo is None: raise ValueError('now must be timezone-aware')
    day=now.tz_convert('Asia/Hong_Kong').tz_localize(None).normalize()
    cal=calendar(); candidate=cal.date_to_session(day,direction='previous')
    if now < cal.session_close(candidate)+SETTLE: candidate=cal.previous_session(candidate)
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
