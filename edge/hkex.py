"""Read the HSI *price index* close from HKEX's daily report, never an OHLC bar or a broker quote."""
import re
from decimal import Decimal

from .calendar import half_days

_MONTHS = 'JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split()
_HEADER = re.compile(
    r'Morning\s+Afternoon\s+Prev\s+Change\s+%change\s+Closing\s+Closing\s+'
    r'HANG SENG INDEX[ \t]+([0-9]+\.\d{2})[ \t]+([0-9]+\.\d{2}|-)[ \t]+'
    r'([0-9]+\.\d{2})[ \t]+'
    r'([+-]?\d+\.\d{2})[ \t]+([+-]?\d+\.\d{2,3})[ \t]*$', re.M)


class ReportUnavailable(ValueError):
    """The report could not be read: not published yet, blocked, timed out, or a changed layout."""


class ReportMismatch(ValueError):
    """The report was read and contradicts the previous close or its own arithmetic."""


def _parse_close(text, day, previous):
    dates = re.findall(r'\bDATE:\s+(\d{1,2}) ([A-Z]{3}) (\d{4})\b', text)
    rows = _HEADER.findall(text.replace('\r', ''))
    if (len(dates) != 1 or len(rows) != 1 or
            (int(dates[0][0]), dates[0][1], int(dates[0][2])) !=
            (day.day, _MONTHS[day.month - 1], day.year)):
        raise ReportUnavailable('日报日期或恒指收市栏无法确认')
    morning, afternoon, *rest = rows[0]
    # A half-day has no afternoon session: the report prints "-" and the morning close is the close
    # (24 Dec 2013: 23179.55 - 22921.56 +257.99). On a full day "-" is not a close.
    if afternoon == '-' and day not in half_days():
        raise ReportUnavailable('不是半日市，但日报没有午后收市')
    close, prev, delta, pct = map(Decimal, [morning if afternoon == '-' else afternoon, *rest])
    unit = Decimal(1).scaleb(pct.as_tuple().exponent)       # last printed digit: three decimals, but two on a half-day
    if (min(close, prev) <= 0 or abs(Decimal(str(previous)) - prev) >= Decimal('0.005')
            or close - prev != delta or abs(100 * delta / prev - pct) > unit / 2):
        raise ReportMismatch('日报前收、涨跌点数或涨跌幅不一致')
    return float(close)


def hsi_close(day, previous):
    """Verified close of one session. The report is large; its first 16 KiB contain the required header."""
    import requests                       # optional dependency: the offline demo does not install it
    url = f'https://www.hkex.com.hk/eng/stat/smstat/dayquot/d{day:%y%m%d}e.htm'
    try:
        with requests.get(url, stream=True, timeout=(5, 12), allow_redirects=False) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ReportUnavailable('日报响应状态异常')
            header = bytearray()
            for chunk in response.iter_content(chunk_size=4096):
                header.extend(chunk)
                if len(header) >= 16384:
                    break
    except requests.RequestException as exc:
        raise ReportUnavailable(type(exc).__name__) from exc
    return _parse_close(header[:16384].decode('latin-1'), day, previous)
