"""Weekly aggregated short positions from the Securities and Futures Commission: free, one CSV a week since 31 Aug 2012.

Only for research (X02 in research/PREREGISTRATION.md). Files are read when a study runs and never stored in the
public repository. A position is not public on its own day: see KNOWN_AFTER."""
from __future__ import annotations

import csv
import io
import time

import numpy as np
import pandas as pd

from .calendar import sessions

URL = 'https://www.sfc.hk/-/media/EN/pdf/spr/{0:%Y/%m/%d}/Short_Position_Reporting_Aggregated_Data_{0:%Y%m%d}.csv'
FIRST = pd.Timestamp('2012-08-31')
COLUMNS = ['Date', 'Stock Code', 'Stock Name', 'Aggregated Reportable Short Positions (Shares)', 'Aggregated Reportable Short Positions (HK$)']
KNOWN_AFTER = 10       # planned sessions from the position date until the file may be used; published after about a week
TOO_OLD = 25


class BadFile(ValueError):
    """The file does not say what its name says: none of it is used."""


def reporting_days(end) -> pd.DatetimeIndex:
    """The last planned session of every week, which is the day positions are reported for."""
    days = sessions(FIRST, end)
    week = days.to_period('W-SUN')
    last = days[np.r_[week[1:] != week[:-1], True]] if len(days) else days
    # The last week may still be running: its last session so far is a reporting day only if the week is over.
    return last if not len(last) or sessions(last[-1], last[-1].to_period('W-SUN').end_time.normalize())[-1] == last[-1] else last[:-1]


def parse(text: str, day) -> pd.Series:
    """Short position in HK$ by Yahoo ticker. A stock that is not listed is unknown, not zero."""
    day = pd.Timestamp(day)
    try:
        rows = [r for r in csv.reader(io.StringIO(text.lstrip('\ufeff'))) if any(cell.strip() for cell in r)]
    except csv.Error as e:
        raise BadFile(f'{day.date()}：不是 CSV（{e}）') from e
    if not rows or [c.strip() for c in rows[0]] != COLUMNS:
        raise BadFile(f'{day.date()}：表头不对')
    out = {}
    for r in rows[1:]:
        if len(r) != len(COLUMNS):
            raise BadFile(f'{day.date()}：有一行缺栏')
        date, code, _, shares, value = (c.strip().replace(',', '') for c in r)
        if date != f'{day:%d/%m/%Y}':
            raise BadFile(f'{day.date()}：文件里的日期是 {date}')
        if not (code.isdecimal() and shares.isdigit() and value.isdecimal()):         # isdigit() is also true for ²
            raise BadFile(f'{day.date()}：代号或数字无效（{code}）')
        ticker = f'{int(code):04d}.HK'
        if ticker in out:
            raise BadFile(f'{day.date()}：{ticker} 出现两次')
        out[ticker] = float(value)
    if not out:
        raise BadFile(f'{day.date()}：没有数据')
    return pd.Series(out, dtype=float)


def download(day, tries: int = 4, pause: float = 5.) -> pd.Series | None:
    """The file of one reporting day; None when the SFC has none. A failed connection is tried again, then raised."""
    import requests
    for turn in range(tries):
        try:
            answer = requests.get(URL.format(pd.Timestamp(day)), timeout=30, headers={'User-Agent': 'Mozilla/5.0 (hsi-edge research)'})
            if answer.status_code == 404:
                return None
            answer.raise_for_status()
            return parse(answer.content.decode('utf-8'), day)
        except (requests.RequestException, UnicodeDecodeError):
            if turn == tries - 1:
                raise
            time.sleep(pause)
