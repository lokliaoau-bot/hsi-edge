"""Read HKEX's official daily report: the HSI *price index* close, and what each stock closed at and traded.

The index close can fill a session Yahoo left blank (edge/data.py). Stock quotes are only compared with Yahoo's
rows, never written into the price history."""
import html
import re
from decimal import Decimal, InvalidOperation

from .calendar import half_days

_MONTHS = 'JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split()
_HEADER = re.compile(
    r'Morning\s+Afternoon\s+Prev\s+Change\s+%change\s+Closing\s+Closing\s+'
    r'HANG SENG INDEX[ \t]+([0-9]+\.\d{2})[ \t]+([0-9]+\.\d{2}|-)[ \t]+'
    r'([0-9]+\.\d{2})[ \t]+'
    r'([+-]?\d+\.\d{2})[ \t]+([+-]?\d+\.\d{3})[ \t]*$', re.M)


class ReportUnavailable(ValueError):
    """The report could not be read: not published yet, blocked, timed out, or a changed layout."""


class ReportMismatch(ValueError):
    """The report was read and contradicts the previous close or its own arithmetic."""


def _parse_close(text, day, previous=None):
    """Close printed for `day`, checked against the report's own arithmetic and, when given, the `previous` close."""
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
    if (min(close, prev) <= 0 or previous is not None and abs(Decimal(str(previous)) - prev) >= Decimal('0.005')
            or close - prev != delta or abs(100 * delta / prev - pct) > Decimal('0.0005')):
        raise ReportMismatch('日报前收、涨跌点数或涨跌幅不一致')
    return float(close)


def _read(day, enough):
    """The report's text from the start until `enough(text)`. The whole file is over 4 MB: every trade is in it."""
    import requests                       # optional dependency: the offline demo does not install it
    url = f'https://www.hkex.com.hk/eng/stat/smstat/dayquot/d{day:%y%m%d}e.htm'
    try:
        with requests.get(url, stream=True, timeout=(5, 12), allow_redirects=False) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ReportUnavailable('日报响应状态异常')
            body = bytearray()
            for chunk in response.iter_content(chunk_size=4096):
                body.extend(chunk)
                if enough(body):
                    break
    except requests.RequestException as exc:
        raise ReportUnavailable(type(exc).__name__) from exc
    return body.decode('latin-1')


def hsi_close(day, previous=None):
    """Verified close of one session. The report's first 16 KiB contain the required header."""
    return _parse_close(_read(day, lambda body: len(body) >= 16384)[:16384], day, previous)


QUOTES_LIMIT = 3_000_000  # bytes; the ordinary shares end well before 1 MB
_ROW = re.compile(r'^[*#@%+ ]*(\d{1,5}) +(\S.*?) +(HKD|CNY|USD) +(\S+) +(\S+) +(\S+) +(\S+) *\n'
                  r' +(\S+) +(\S+) +(\S+) +(\S+) *$', re.M)
_HALTED = re.compile(r'^[*#@%+ ]*(\d{1,5}) +(\S.*?) +TRADING (?:SUSPENDED|HALTED) *$', re.M)


def _value(text):
    """A printed number; None for "-" and "N/A"."""
    if text in ('-', 'N/A'):
        return None
    try:
        return float(Decimal(text.replace(',', '')))
    except InvalidOperation as exc:
        raise ReportUnavailable(f'日报报价栏有无法识别的数字：{text}') from exc


def _parse_quotes(text, day, codes):
    """{code: dict(previous, close, high, low, volume, turnover)}; None for a stock marked as suspended.
    A code that is not in the report is left out."""
    text = html.unescape(re.sub(r'<[^>]*>', '', text.replace('\r', '')))
    dates = re.findall(r'\bDATE:\s+(\d{1,2}) ([A-Z]{3}) (\d{4})\b', text)
    if not dates or (int(dates[0][0]), dates[0][1], int(dates[0][2])) != (day.day, _MONTHS[day.month - 1], day.year):
        raise ReportUnavailable('日报日期无法确认')
    start = text.find('PRV.CLO./')          # the "most active" tables above it use other columns
    if start < 0:
        raise ReportUnavailable('日报没有报价栏')
    text = text[start:]
    wanted, found = set(codes), {}
    for code, *_ in _HALTED.findall(text):
        if int(code) in wanted:
            found[int(code)] = None
    for code, _, _, previous, _, high, volume, close, _, low, turnover in _ROW.findall(text):
        if int(code) not in wanted:
            continue
        if int(code) in found:
            raise ReportUnavailable(f'日报里 {code} 出现两次')
        found[int(code)] = {k: _value(v) for k, v in dict(previous=previous, close=close, high=high, low=low,
                                                         volume=volume, turnover=turnover).items()}
    return found


def stock_quotes(day, codes):
    """Official close, high, low and volume of ordinary shares (integer codes) for one session."""
    last = max(codes)
    seen = re.compile(rb'\n[*#@%+ ]*(\d{1,5}) +\S[^\n]* (?:HKD|CNY|USD|SUSPENDED|HALTED)')

    def enough(body):                       # quotes are sorted by code: stop two rows after the last one wanted
        rows = seen.findall(body, max(0, len(body) - 6000))
        return len(body) >= QUOTES_LIMIT or (len(body) > 100_000 and len(rows) > 2 and int(rows[-2]) > last)
    return _parse_quotes(_read(day, enough), day, codes)


def disagreement(bar, quote):
    """What Yahoo's unadjusted bar of the day has wrong against the official quote: a list of field names.

    `bar`: close, high, low, volume. High, low and volume are compared only when Yahoo has a volume: a half-day
    placeholder repeats the close in every field."""
    if quote is None or not quote['volume']:
        return ['traded'] if bar['volume'] > 0 else []
    fields = ('close', 'high', 'low', 'volume') if bar['volume'] > 0 else ('close',)
    # Yahoo's prices are 32-bit and rounded to 0.0001; the smallest price step is 0.04% of the price.
    return [k for k in fields if not quote[k] or abs(bar[k] / quote[k] - 1) > 1e-4]
