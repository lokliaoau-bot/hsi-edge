from pathlib import Path
import sqlite3
from contextlib import closing
from functools import lru_cache
import hashlib
import json
import logging
import os
import numpy as np
import pandas as pd
from .hkex import TOLERANCE, disagreement, hsi_close, ReportMismatch, ReportUnavailable
from .strategy import by_session, clean, numeric_bars
from .calendar import cancel,sessions,last_completed,half_days,unplanned
ROOT=Path(__file__).resolve().parents[1]
BENCHMARK='^HSI'
DB=ROOT/'data'/'prices.sqlite'

class StaleDataError(ValueError):
    """The source has no bar for the latest completed session (never filled from old data).
    `bars`: what is known up to the last confirmed day, or None. Never scanned, but a position in the stock is still open."""
    def __init__(self, reason, bars=None):
        super().__init__(reason)
        self.bars = bars


class Suspended(StaleDataError):
    """No bar because the stock did not trade: HKEX's report says so."""


def no_answer(exc):
    """A timeout, a rate limit, a dropped connection, or an error page where JSON was expected: asking again may help.
    Any other ValueError is about the data itself, and so is Yahoo's reply for a stock that was not listed yet in
    the period asked for: asking again does not change them."""
    return not not_listed_yet(exc) and (not isinstance(exc, ValueError) or isinstance(exc, json.JSONDecodeError))


def not_listed_yet(exc):
    return "Data doesn't exist for startDate" in str(exc)


def forget_answers():
    """Before asking Yahoo again. yfinance keeps every answer about past dates, error pages included, so after
    midnight in Hong Kong a second request would never leave this machine."""
    try:
        from yfinance.data import YfData
        YfData.cache_get.cache_clear()
    except (ImportError, AttributeError): pass


def universe():
    u=pd.read_csv(ROOT/'data/hsi_constituents.csv',dtype={'code':str})
    if len(u)!=95 or u.ticker.nunique()!=95 or u.code.nunique()!=95 or u.isna().any().any() or not u.code.str.fullmatch(r'\d{5}').all(): raise ValueError('Invalid bundled universe snapshot')
    return u

def next_review(effective):
    """When the first quarterly HSI review after `effective` takes effect: the first session after the first
    Friday of March, June, September or December (2023-12-04, 2024-12-09 and 2026-12-07 all fit).
    Changes outside the quarterly reviews cannot be predicted."""
    effective=pd.Timestamp(effective)
    for first in pd.date_range(effective.replace(day=1),periods=5,freq='MS'):
        if first.month%3: continue
        friday=first+pd.Timedelta(days=(4-first.dayofweek)%7)
        day=sessions(friday+pd.Timedelta(days=1),friday+pd.Timedelta(days=14))[0]
        if day>effective: return day


def universe_warning(day):
    """Plain-language reminder once a quarterly review has passed since the bundled list; None before that."""
    listed=universe().effective_date.max(); due=next_review(listed)
    if pd.Timestamp(day)<due: return None
    return f'成分股名单还是 {listed} 的，恒指季检应已在 {due.date()} 生效。请核对恒指公司公告，有变动就更新 data/hsi_constituents.csv 和 data/hkex_securities.csv'


def demo(ticker):
    seed=int.from_bytes(hashlib.sha256(ticker.encode()).digest()[:4],'little'); rng=np.random.default_rng(seed)
    idx=sessions('2024-01-02','2026-12-11')
    c=100*np.exp(np.cumsum(rng.normal(.0004,.014,len(idx))))
    o=c*np.exp(rng.normal(0,.004,len(idx))); h=np.maximum(o,c)*1.008; l=np.minimum(o,c)*.992
    v=rng.integers(800_000,4_000_000,len(idx))
    return pd.DataFrame({'open':o,'high':h,'low':l,'close':c,'volume':v},index=idx)

BASIS='dividend_adjusted_v1'  # OHLC x (Adj Close / Close); close_raw kept unadjusted
PRICE_DECIMALS=4  # yfinance returns float32 noise (24.450001); HK ticks are >= 0.001


def adjust_dividends(raw):
    """Back-adjust OHLC for cash dividends with Yahoo's Adj Close / Close ratio.

    Unadjusted prices turn every ex-dividend drop into a fake breakdown, stop out longs and
    credit shorts with a dividend they would in fact pay. The ratio only rescales bars BEFORE
    an ex-date (the latest bar keeps factor 1), so price ratios inside any window that does
    not cross an ex-date are unchanged. Turnover keeps using close_raw.
    """
    f=by_session(raw)
    if 'adj close' not in f: raise ValueError('行情缺少 Adj Close，无法做分红复权')
    f=numeric_bars(f[['open','high','low','close','volume','adj close']])
    close, adj = f.close, f['adj close']
    usable=np.isfinite(close)&np.isfinite(adj)&(close>0)
    f=f.loc[usable]; factor=adj[usable]/close[usable]
    if (factor<=0).any() or (factor>1.0001).any(): raise ValueError('复权因子异常（不在 0–1 之间）')
    out=f[['open','high','low','close','volume']].copy()
    out['close_raw']=out.close.round(PRICE_DECIMALS)
    for c in ('open','high','low','close'): out[c]=(out[c]*factor).round(PRICE_DECIMALS)
    return out


OPEN_LIMIT = .05  # the largest one since 2020 was 3.5%; anything further out is not a slip in one field


def unknown_opens(raw):
    """Days whose opening price lies outside the day's own high-low range while everything else fits together.

    Yahoo's daily open is sometimes the previous close or a quote from before the opening: 57 rows on the 95
    stocks from 2020 to 23 Dec 2026. Close, high, low and volume are right on those days (Yahoo's hourly bars
    give the same ones, and their first open is always inside the range). Refusing the whole row looked like a
    missing day and kept the stock out of the scan for the next 61 sessions."""
    f = numeric_bars(raw[['open', 'high', 'low', 'close', 'volume']])
    sound = f.volume.gt(0) & f.low.gt(0) & f.low.le(f.close) & f.high.ge(f.close)
    inside = f.open.clip(f.low, f.high)
    return sound & f.open.ne(inside) & (inside / f.open - 1).abs().le(OPEN_LIMIT)


def _validated(raw):
    """Adjusted, validated bars of one stock or the index, as the scan uses them.

    An opening price that cannot be right is not replaced by a guess: open_unknown marks the day, and the close
    stands in its place, so the day counts neither as a rise nor as a fall from the open and is never traded at it."""
    unknown = unknown_opens(raw) if set(DAILY_FIELDS) <= set(raw) else None
    if unknown is None or not unknown.any():
        return clean(adjust_dividends(raw))       # an answer without prices gets its own error there
    f = clean(adjust_dividends(raw.assign(open=raw.open.mask(unknown, raw.close))))
    return f.assign(open_unknown=unknown.reindex(f.index).astype(bool))


def _since_listing(f):
    """Without the zero-volume rows before the first trade: 0300.HK listed on 17 Sep 2024, and Yahoo has a
    price of 2.49 for July. A stock that never traded is returned unchanged."""
    traded = f.volume.gt(0)
    return f.loc[traded.cummax()] if traded.any() else f


SCHEMA_VERSION = 1  # PRAGMA user_version; caches written before it existed read 0. Price basis has its own column.


def _ensure_schema(conn):
    """Create or upgrade the tables in one write transaction, so two first runs cannot both alter them."""
    if conn.execute('PRAGMA user_version').fetchone()[0] >= SCHEMA_VERSION: return
    conn.execute('BEGIN IMMEDIATE')
    conn.execute('CREATE TABLE IF NOT EXISTS bars (ticker TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, PRIMARY KEY(ticker,date))')
    conn.execute('CREATE TABLE IF NOT EXISTS cache_metadata (ticker TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, source TEXT NOT NULL, basis TEXT NOT NULL)')
    cols={r[1] for r in conn.execute('PRAGMA table_info(bars)')}
    if 'adj_close' not in cols: conn.execute('ALTER TABLE bars ADD COLUMN adj_close REAL')  # v0.2 caches are refetched (basis mismatch)
    conn.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
    conn.commit()


MAX_INDEX_GAPS = 5  # one trading week; a longer hole is not a late update and needs a person
INDEX_SOURCES = {'HKEX': '港交所日报', 'YAHOO_1H': 'Yahoo 小时线（已与相邻交易日核对）'}


def _hourly_close(day, known):
    """HSI close of one full session from Yahoo's hourly bars.

    Trusted only when the same download reproduces at least three neighbouring daily closes. The 15:30 bar
    includes the closing auction (prints at 16:08); a half-day has no such bar and is refused. From
    2 Jan to 23 Dec 2026 this equalled the daily close on all 240 full sessions Yahoo had both for."""
    import yfinance as yf
    h = yf.Ticker(BENCHMARK).history(
        start=(day-pd.Timedelta(days=14)).date().isoformat(), end=(day+pd.Timedelta(days=1)).date().isoformat(),
        interval='1h', auto_adjust=False, actions=False, raise_errors=True, timeout=15)
    if getattr(h.index, 'tz', None) is None:
        raise ValueError('没有小时线')
    at = h.index.tz_convert('Asia/Hong_Kong')
    last = pd.Series(pd.to_numeric(h['Close'], errors='coerce').to_numpy(float), index=at)
    last = last[(at.hour == 15) & (at.minute == 30)].dropna()
    last.index = last.index.tz_localize(None).normalize()
    known = known.dropna()
    both = last.index.intersection(known.index)
    if not last.index.is_unique or len(both) < 3 or (last[both] - known[both]).abs().max() >= .01:
        raise ValueError('小时线与相邻交易日的收盘对不上')
    if day not in last.index:
        raise ValueError('小时线没有当天收盘')
    return round(float(last[day]), 2)


def _opened(raw):
    """Without empty rows for days on which HKEX unexpectedly did not open."""
    closed = raw.index.isin(unplanned())
    return raw.loc[~closed | pd.to_numeric(raw.volume, errors='coerce').gt(0)] if closed.any() else raw


def _did_not_open(previous, later):
    """Whether HKEX cancelled a planned session (a storm, a breakdown): a report of the days after it (`later`) still
    calls `previous`, the close before it, the last one. An index does not close on the same cent twice."""
    for after in later:
        try:
            hsi_close(after, previous)
        except ReportUnavailable:
            continue                                  # cancelled as well, or not published yet
        except ReportMismatch:
            return False
        return True
    return False


def _index_closes(raw, validated, expected):
    """Close-only HSI series when Yahoo left recent daily rows blank; None when nothing is missing.

    Yahoo empties the finished session's ^HSI row after midnight Hong Kong time and refills it more than a
    day later, so a late run can lack two sessions or more. Gaps are filled oldest first, each for that
    exact session: from the HKEX daily report, or from Yahoo's hourly bars when the report cannot be read.
    Every value is checked against the closes around it; a report that contradicts them stops the scan.
    A planned session that never took place leaves the calendar as soon as the next report proves it.
    """
    if raw.empty or validated.empty:
        raise StaleDataError(f'^HSI：没有可用行情，预期 {expected.date()}')
    planned = sessions(raw.index[0], expected)
    if not raw.index.isin(planned).all():
        raise ValueError('Unexpected non-session bar in ^HSI')
    # To the cent, an index never closes where it closed the day before: without any volume, that is no session yet.
    again = validated.index[validated.close.eq(validated.close.shift()) & validated.volume.le(0)].intersection(planned[-MAX_INDEX_GAPS:])
    raw, validated = raw.drop(again), validated.drop(again)
    gaps = planned.difference(validated.index)
    if not len(gaps):
        return None  # Unchanged, complete Yahoo OHLCV snapshot.
    if len(gaps) > MAX_INDEX_GAPS or gaps[0] == planned[0]:
        raise StaleDataError(f'^HSI：缺 {len(gaps)} 个交易日（最多补 {MAX_INDEX_GAPS} 个）或无前收可核对，首个缺口 {gaps[0].date()}')
    for day in gaps:
        if day in raw.index and not raw.loc[day, ['close', 'adj close']].isna().all():
            raise StaleDataError(f'^HSI：{day.date()} 日线异常，不能当作收盘缺失处理')
    closes = validated[['close']].reindex(planned)
    repairs = {}
    for day in gaps:
        previous = closes.close.iloc[planned.get_loc(day) - 1]
        try:
            closes.at[day, 'close'], source = hsi_close(day, previous), 'HKEX'
        except ReportMismatch as exc:
            raise StaleDataError(f'HKEX 日报与已有行情矛盾，{day.date()} 的恒指收盘无法核实：{exc}') from exc
        except ReportUnavailable as exc:
            try:
                closes.at[day, 'close'], source = _hourly_close(day, closes.close), 'YAHOO_1H'
            except Exception as hourly:
                if _did_not_open(previous, planned[planned > day]):
                    cancel(day)
                    logging.getLogger(__name__).warning('港交所 %s 临时没有开市，按休市处理', day.date())
                    return _index_closes(_opened(raw), validated, expected)
                raise StaleDataError(f'HKEX 无法核实 {day.date()} 的恒指收盘：{exc}；备用来源也不行：{str(hourly) or type(hourly).__name__}'
                                     '。如果那天临时休市，等下一个交易日的官方日报出来就能确认，会自动恢复') from exc
        repairs[str(day.date())] = source
    closes.attrs.update(source='yfinance+index repair', index_repairs=repairs)
    return closes


# Yahoo's volume against the official one: shows only that both rows are one session. At night on 24 Dec 2026 it was
# 84% to 101.1%; when an index changes, the closing auction alone can be most of the day.
UNFINISHED_VOLUME = [.1, 1.1]


def _official_bars(raw, ticker, official):
    """Give the newest row of a stock the close, high, low and volume of HKEX's report when Yahoo's are not final.

    Yahoo's row of a finished session can lack the last trades. After midnight in Hong Kong it also loses its close,
    for every stock, and in the morning it returns, equal to the report. So the final numbers come from the report of
    that very session and only the open, which it does not print, stays Yahoo's. Prices are rounded the way Yahoo's
    are, so the morning's scan finds the same bar. Yahoo's row must fit inside the official one: one that does not is
    left as it is, and the scan then refuses it.
    A half-day never returns whole: some hours later Yahoo shows one price without volume, and that is the last one
    before the closing auction (24 Dec 2026: not the official close in 65 of 95 stocks). Then the open is unknown too.
    Only the newest row: an older one would need the dividends that followed it. When the next session is an ex-date
    and the scan runs that morning, Yahoo may already have lowered every Adj Close: see _dividend_factor.
    `official(day)` gives {stock code: quote}, or {} when the report cannot be read: then nothing is filled. It answers
    for the newest day only; `official(day, before=True)` reads the report of the session before.
    Returns the rows, what was filled ('BAR', 'BAR_WITHOUT_OPEN' or None) and, when the row had to stay empty, why."""
    if official is None or not set(DAILY_FIELDS) <= set(raw) or raw.empty:
        return raw, None, None
    empty = raw[['close', 'adj close']].isna().all(axis=1)
    day, bar, unfinished = raw.index[-1], raw.iloc[-1], bool(empty.iloc[-1])
    quote = official(day).get(int(ticker[:-3]))
    if not quote or not quote['volume']:                          # nothing proves that it traded
        return raw, None, f'{day.date()} 官方日报没有这只股票的成交，或读不到日报' if unfinished else None
    one_price = day in half_days() and bar.volume == 0 and bar.open == bar.high == bar.low == bar.close
    if not unfinished and not one_price and not disagreement(bar, quote):
        return raw, None, None
    if len(raw) == 1 or empty.iloc[-2]:
        return raw, None, '前一个交易日也没有收盘价，中间有没有除息没法核对'
    high, low = quote['high'] * (1 + TOLERANCE['high']), quote['low'] * (1 - TOLERANCE['low'])
    least, most = (share * quote['volume'] for share in UNFINISHED_VOLUME)
    if not (low <= bar.low <= bar.high <= high and (unfinished or low <= bar.close <= high) and (one_price or least <= bar.volume <= most)):
        return raw, None, (f'{day.date()} Yahoo 剩下的最高 {bar.high:,.6g}、最低 {bar.low:,.6g}、成交量 {bar.volume:,.0f}，'
                         f'和官方的最高 {quote["high"]:,.10g}、最低 {quote["low"]:,.10g}、成交量 {quote["volume"]:,.0f} 对不上')
    factor = _dividend_factor(raw, quote, lambda day: official(day, before=True).get(int(ticker[:-3])))
    if factor is None:
        return raw, None, f'{day.date()} 前后有除息，前一天是半日市，读不到那天的官方收盘价，分不清是哪一天除息'
    close, high, low = (float(np.float32(quote[k])) for k in ('close', 'high', 'low'))
    filled = raw.astype(dict.fromkeys(DAILY_FIELDS, float))
    adjusted = float(np.float32(close * factor))
    filled.loc[day, ['close', 'adj close', 'high', 'low', 'volume']] = close, adjusted, high, low, quote['volume']
    if one_price:
        filled.loc[day, 'open'] = close                           # stands in for it: see _validated
    return filled, 'BAR_WITHOUT_OPEN' if one_price else 'BAR', None


def _dividend_factor(raw, quote, earlier):
    """Adj Close / Close of the newest day: 1 unless Yahoo already knows a dividend that comes after it. None: unclear.

    A row without a close does not show it, but the day before does, once it is clear whether its factor belongs to
    the newest day or to a later one: on an ex-date the previous close in HKEX's report is lowered by the dividend,
    on any other day it is Yahoo's close (26 Oct to 24 Dec 2026: equal 4,164 times of 4,164, lower on all 16 ex-dates).
    Yahoo's close of a half-day is the price before the closing auction, and that can be off by more than a dividend:
    then `earlier(day)`, the official quote of the day before, takes its place."""
    newest, before = raw.iloc[-1], raw.iloc[-2]
    if newest.close > 0:
        return newest['adj close'] / newest.close
    factor = before['adj close'] / before.close
    if not quote['previous'] or not 0 < factor < 1:
        return 1.
    closed = before.close
    if raw.index[-2] in half_days():
        closed = (earlier(raw.index[-2]) or {}).get('close')
        if not closed:
            return None
    ratio = quote['previous'] / closed
    return factor if abs(ratio - 1) < abs(ratio - factor) else 1.


def _was_not_final(cached, ticker, official):
    """Whether HKEX's report, published since the snapshot was stored, has other numbers for its newest day."""
    if official is None or ticker == BENCHMARK:
        return False
    quote = official(cached.index[-1]).get(int(ticker[:-3]))
    return bool(quote and quote['volume'] and disagreement(cached.iloc[-1], quote))


# Yahoo sometimes drops the most recent finished daily row from long-range requests.
# A fresh, differently ranged DAILY request can recover it without fabricating OHLCV or
# changing the adjustment basis. Keep this out of the research reader.
DAILY_RETRY_DAYS = 21
DAILY_RETRY_MAX_GAP = 5
DAILY_RETRY_OVERLAP = 3
DAILY_FIELDS = ['open', 'high', 'low', 'close', 'adj close', 'volume']


def _retry_stock_daily(history, raw, validated, expected):
    """Recover only a blank trailing suffix, from a second bounded Yahoo daily response.

    Require complete real daily bars for the entire missing suffix, and at least three
    consecutive prior sessions identical in *all six raw fields*, including Adj Close.
    Also compare every other overlapping date. Never replace valid or contradictory rows,
    guess an open/volume/adjustment, fetch beyond the frozen cutoff, or reuse stale cache.
    """
    if validated.empty:
        raise ValueError('没有历史日线可核对')
    previous = validated.index[-1]
    start = expected - pd.Timedelta(days=DAILY_RETRY_DAYS)
    planned = sessions(start, expected)
    missing = planned[planned > previous]
    if not 1 <= len(missing) <= DAILY_RETRY_MAX_GAP or previous not in planned:
        raise ValueError('最新日线缺口太长')
    # Do not reinterpret a nonempty but invalid bar as a missing observation.
    for day in missing.intersection(raw.index):
        if not raw.loc[day, ['close', 'adj close']].isna().all():
            raise ValueError('原日线有价格但校验失败，拒绝替换')
    if not raw.index.isin(sessions(raw.index[0], expected)).all():
        raise ValueError('原日线含非交易日')
    overlap_required = planned[planned <= previous][-DAILY_RETRY_OVERLAP:]
    if len(overlap_required) != DAILY_RETRY_OVERLAP or not overlap_required.isin(validated.index).all():
        raise ValueError('原日线近邻不足，无法核对复权口径')
    recent = _opened(by_session(history(start=start.date().isoformat(),
                                        end=(expected + pd.Timedelta(days=1)).date().isoformat(),
                                        interval='1d', auto_adjust=False, actions=False,
                                        raise_errors=True, timeout=15)))
    if not recent.index.isin(planned).all():
        raise ValueError('短区间日线返回范围外或非交易日数据')
    checked = _validated(recent)
    if (not checked.index.equals(recent.index) or
            not missing.isin(checked.index).all() or
            not overlap_required.isin(checked.index).all()):
        raise ValueError('短区间仍缺有效日线或核对日')
    # clean() keeps zero-volume rows, but a recovered day must prove that it traded: Yahoo also prints flat
    # placeholders when it has no quote yet. Accepting those would turn "no data" into "suspended" and get
    # past the release gate. Only a half-day has no volume by design, and then the close must have moved.
    no_trade = checked.volume.le(0) & (~checked.index.isin(half_days()) | checked.close_raw.eq(checked.close_raw.shift()))
    if no_trade.loc[missing].any():
        raise ValueError('短区间的最新日线没有成交量，无法确认是真实行情')
    common = recent.index.intersection(raw.index).difference(missing)
    old_values = numeric_bars(raw.loc[common, DAILY_FIELDS]).to_numpy(dtype=float)
    new_values = numeric_bars(recent.loc[common, DAILY_FIELDS]).to_numpy(dtype=float)
    if not np.array_equal(old_values, new_values):
        raise ValueError('两次 Yahoo 日线的原价、成交量或复权价不一致')
    combined = pd.concat([raw.loc[~raw.index.isin(missing), DAILY_FIELDS],
                          recent.loc[missing, DAILY_FIELDS]]).sort_index()
    clean_combined = _validated(combined)
    if not clean_combined.index.equals(validated.index.append(missing)):
        raise ValueError('合并日线后有效日期不一致')
    return combined, clean_combined, [str(day.date()) for day in missing]


def _rows(ticker, store):
    """Column-wise table rows; the same floats as reading `store` row by row, without a Series per bar."""
    columns = [store[c].astype(float).tolist() for c in ('open', 'high', 'low', 'close', 'volume', 'adj close')]
    return [(ticker, d.date().isoformat(), *values) for d, *values in zip(store.index, *columns)]


def _check_concurrent_snapshot(conn, ticker, expected):
    newest = conn.execute('SELECT MAX(date) FROM bars WHERE ticker=?', (ticker,)).fetchone()[0]
    if newest is not None and pd.Timestamp(newest) > expected:
        raise ValueError(f'{ticker}：下载期间已有更新快照，拒绝覆盖较新缓存')


DAMAGED = (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)  # the file itself is broken, not locked, full or read-only
UNWRITABLE = (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_FULL, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_IOERR)


def _sqlite_code(exc):
    cause = exc if isinstance(exc, sqlite3.Error) else exc.__cause__  # pandas wraps SQLite errors
    return getattr(cause, 'sqlite_errorcode', 0) & 0xFF


@lru_cache(maxsize=None)
def _warn_once(text):                    # a scan reads 96 series
    logging.getLogger(__name__).warning(text)


def _file_id(path):
    try:
        found = os.stat(path)
    except FileNotFoundError:
        return None
    return found.st_dev, found.st_ino


def _set_aside(db, opened, exc):
    """Rename a damaged cache so that a new one can be built. It only holds rows Yahoo serves again.

    `opened` identifies the file that was read: another scan may have replaced it since, and that one is good.
    The check and the rename happen under one lock shared by all processes, or a good new file could be moved
    in between. SQLite itself is the lock, on a file of its own: the system releases it even after a crash.
    """
    db = Path(db)
    kept = db.with_name(f'{db.stem}.damaged.sqlite')
    try:
        with closing(sqlite3.connect(db.with_name(f'{db.stem}.lock.sqlite'), timeout=15)) as lock:
            lock.execute('BEGIN EXCLUSIVE')
            if _file_id(db) != opened:
                return                                     # already set aside, perhaps rebuilt, by another scan
            Path(f'{db}-journal').unlink(missing_ok=True)  # must never be replayed into the new file
            os.replace(db, kept)
    except (OSError, sqlite3.Error) as problem:
        raise ValueError(f'行情缓存文件已损坏，又无法改名（{problem}）。请关闭其他正在运行的扫描，删除 {db} 后再试') from exc
    logging.getLogger(__name__).warning('行情缓存文件已损坏（%s），已改名为 %s，重新下载行情', exc, kept.name)


def get_prices(ticker, mode='demo', refresh=False, *, now=None, db_path=None, official=None):
    """Validated bars. For ^HSI, a repaired gap (_index_closes) returns a close-only frame; for a stock, a row
    whose close Yahoo has emptied is completed from HKEX's report (`official`, see _official_bars).

    A repaired frame is never stored as Yahoo OHLCV or reused in get_history.
    A damaged cache file is set aside once and the prices are downloaded again. A cache that cannot be written (full
    disk, read-only folder) is no reason to refuse prices: they are downloaded and not stored.
    """
    if mode=='demo': return demo(ticker)
    if mode!='live': raise ValueError('Unknown data mode')
    if ticker not in set(universe().ticker)|{BENCHMARK}: raise ValueError('Ticker outside universe')
    expected=last_completed(now); db=DB if db_path is None else db_path
    if ticker==BENCHMARK and (outdated:=universe_warning(expected)):  # the index is read once per scan
        logging.getLogger(__name__).warning(outdated)
    opened = _file_id(db)
    try:
        return _live_prices(ticker, refresh, expected, db, official)
    except (sqlite3.Error, pd.errors.DatabaseError) as exc:
        if _sqlite_code(exc) in DAMAGED: _set_aside(db, opened, exc)
        elif _sqlite_code(exc) in UNWRITABLE:
            _warn_once(f'行情缓存 {db} 写不进去（{exc}），这次下载的行情不保存')
            db=':memory:'
        else: raise
    return _live_prices(ticker, refresh, expected, db, official)


def _live_prices(ticker, refresh, expected, db, official=None):
    with closing(sqlite3.connect(db,timeout=15)) as conn, conn:
        _ensure_schema(conn)
        # A later snapshot can contain revised adjustment factors even in older rows.
        # This cache is latest-only, not a historical point-in-time database.
        newest=conn.execute('SELECT MAX(date) FROM bars WHERE ticker=?',(ticker,)).fetchone()[0]
        if newest is not None and pd.Timestamp(newest)>expected:
            raise ValueError(f'{ticker}：缓存包含晚于 {expected.date()} 的行情；不能用较新快照回放较早时点，也不能覆盖较新缓存')
        meta=conn.execute('SELECT fetched_at,source,basis FROM cache_metadata WHERE ticker=?',(ticker,)).fetchone()
        if not refresh and meta and meta[1:]==('yfinance',BASIS):
            cached=pd.read_sql_query('SELECT date,open,high,low,close,adj_close AS "adj close",volume FROM bars WHERE ticker=? ORDER BY date',conn,params=(ticker,),parse_dates=['date']).set_index('date')
            if not cached.empty:
                try:
                    f=_validated(cached)
                except (ValueError, KeyError, TypeError):
                    f=pd.DataFrame()  # invalid cached snapshot: try a fresh download, never fall back
                # Only validated rows are ever stored, so a row that no longer validates is damage: refetch.
                if (len(f)==len(cached) and f.index[-1]==expected and not _was_not_final(cached, ticker, official)
                        and f.index.isin(sessions(f.index[0],expected)).all()
                        and (ticker != BENCHMARK or f.index.equals(sessions(cached.index[0], expected)))):
                    if ticker != BENCHMARK: f = _since_listing(f)
                    f.attrs.update(fetched_at=meta[0],source=meta[1],basis=meta[2]); return f
        import yfinance as yf
        end=(expected+pd.Timedelta(days=1)).date().isoformat()
        history = yf.Ticker(ticker).history
        raw=_opened(by_session(history(start='2020-01-01',end=end,interval='1d',auto_adjust=False,actions=False,raise_errors=True,timeout=15)))
        if len(raw) and raw.index[-1]>expected:
            raise ValueError(f'{ticker}：数据源返回晚于 {expected.date()} 的行情，拒绝混用不同时点快照')
        repaired = unrepaired = None
        if ticker != BENCHMARK: raw, repaired, unrepaired = _official_bars(raw, ticker, official)
        f=_validated(raw)
        if ticker == BENCHMARK:
            closes = _index_closes(raw, f, expected)
            if closes is not None:
                _check_concurrent_snapshot(conn, ticker, expected)
                return closes
            raw=_opened(raw); f=f.loc[f.index.isin(raw.index)]      # a day may just have proved to be no session
        daily_retry = []
        if f.empty or f.index[-1] != expected:
            reason = f'{ticker}：数据源还没有 {expected.date()} 的行情，不用旧数据代替（missing latest completed session）'
            if ticker == BENCHMARK:
                raise StaleDataError(reason)
            known = _since_listing(f) if len(f) and f.index.isin(sessions(f.index[0], expected)).all() else None
            # After midnight a suspended stock has no close either. In the evening it has the old one without a volume.
            quote = official(expected).get(int(ticker[:-3]), {}) if official is not None else {}
            if (quote is None or quote and not quote['volume']) and not raw.volume.get(expected, 0) > 0:
                if known is not None and len(sessions(known.index[-1], expected)) == 2:
                    last = known.iloc[[-1]].set_axis([expected])
                    known = pd.concat([known, last.assign(open=last.close, high=last.close, low=last.close, volume=0)])
                raise Suspended(f'{expected.date()} {"停牌（港交所官方日报写明）" if quote is None else "没有成交（港交所官方日报）"}', known)
            try:
                raw, f, daily_retry = _retry_stock_daily(history, raw, f, expected)
            except Exception as exc:
                if no_answer(exc): raise  # scan_market retries it
                if unrepaired: reason += f'；用官方日报补不上：{unrepaired}'
                raise StaleDataError(f'{reason}；短区间重取未通过：{str(exc) or type(exc).__name__}', known) from exc
        if not f.index.isin(sessions(f.index[0],expected)).all(): raise ValueError('Unexpected non-session bar')
        fetched=pd.Timestamp.now(tz='UTC').isoformat()
        if repaired:
            _check_concurrent_snapshot(conn, ticker, expected)
            f = _since_listing(f)
            if repaired == 'BAR_WITHOUT_OPEN':
                unknown = f.open_unknown if 'open_unknown' in f else False
                f = f.assign(open_unknown=unknown | (f.index == expected))
            f.attrs.update(fetched_at=fetched, source='yfinance+official bar', basis=BASIS, bar_repair=repaired)
            return f
        store=raw.loc[f.index]  # unadjusted values of exactly the validated rows
        # Re-check under the write lock: another scan may have saved a newer session
        # while this request was downloading. Never overwrite it with an older snapshot.
        rows = _rows(ticker, store)  # built first: the lock is held only for the write itself
        conn.execute('BEGIN IMMEDIATE')
        _check_concurrent_snapshot(conn, ticker, expected)
        conn.execute('DELETE FROM bars WHERE ticker=?',(ticker,))
        conn.executemany('INSERT INTO bars (ticker,date,open,high,low,close,volume,adj_close) VALUES (?,?,?,?,?,?,?,?)', rows)
        conn.execute('INSERT OR REPLACE INTO cache_metadata VALUES (?,?,?,?)',(ticker,fetched,'yfinance',BASIS))
        if ticker != BENCHMARK: f = _since_listing(f)  # after storing: the research reader gets every row
        f.attrs.update(fetched_at=fetched,source='yfinance',basis=BASIS)
        if daily_retry:
            f.attrs['daily_retry'] = daily_retry
            logging.getLogger(__name__).warning('%s：Yahoo 短区间重取并核对日线成功：%s',
                                                ticker, '、'.join(daily_retry))
        return f


def _research_cache(db, ticker, cutoff):
    """Only reuse a validated prefix reaching the cutoff. Never repair or mutate a research cache.

    A shorter provider response may be legitimate (e.g. a delisting). A short
    cache alone cannot establish that, so request the bounded history again.
    """
    path = Path(db)
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=15)) as conn:
            conn.execute('BEGIN')
            meta = conn.execute('SELECT source,basis FROM cache_metadata WHERE ticker=?', (ticker,)).fetchone()
            if meta != ('yfinance', BASIS):
                return None
            prefix = pd.read_sql_query(
                'SELECT date,open,high,low,close,adj_close AS "adj close",volume FROM bars '
                'WHERE ticker=? AND date<=? ORDER BY date', conn,
                params=(ticker, cutoff.date().isoformat()), parse_dates=['date']).set_index('date')
        if prefix.empty or prefix.index[-1] != cutoff:
            return None
        result = clean(adjust_dividends(prefix))
        if not result.index.equals(prefix.index) or not result.index.isin(sessions(result.index[0],cutoff)).all():
            return None
    except (sqlite3.Error, pd.errors.DatabaseError, ValueError, TypeError, KeyError):
        return None
    result.attrs.update(source='yfinance', basis=BASIS, cutoff=str(cutoff.date()))
    return result


def get_history(ticker, cutoff, mode='live', refresh=False, *, db_path=None):
    """Price history for research (H07 and later pre-registered studies), cut at `cutoff` BEFORE
    any adjustment, cleaning or validation.

    The scanner path (get_prices) validates the whole history, so one bad row after the cutoff
    (e.g. a 2026 adjustment factor outside 0-1, a non-session bar) would reject the whole stock and
    change a 2020-2023 sample. Here the download asks Yahoo only for rows up to the cutoff, any row
    after it is dropped anyway, and only then are dividends adjusted, rows cleaned and sessions
    checked; errors can come only from pre-cutoff rows. Nothing is written to the cache. Known limit:
    Yahoo computes Adj Close as of the request date, so pre-cutoff levels still carry later dividends.
    """
    cutoff=pd.Timestamp(cutoff).normalize()
    if mode=='demo': return demo(ticker).loc[:cutoff]
    if mode!='live': raise ValueError('Unknown data mode')
    if ticker not in set(universe().ticker)|{BENCHMARK}: raise ValueError('Ticker outside universe')
    if not refresh:
        cached = _research_cache(DB if db_path is None else db_path, ticker, cutoff)
        if cached is not None:
            return cached
    import yfinance as yf
    end=(cutoff+pd.Timedelta(days=1)).date().isoformat()
    raw=yf.Ticker(ticker).history(start='2020-01-01',end=end,interval='1d',auto_adjust=False,actions=False,raise_errors=True,timeout=15)
    raw=by_session(raw, cutoff=cutoff)                  # cut first: later rows never reach any check
    if raw.empty: raise StaleDataError(f'{ticker}：{cutoff.date()} 以前没有行情')
    f=clean(adjust_dividends(raw))
    if f.empty: raise StaleDataError(f'{ticker}：{cutoff.date()} 以前没有可用行情')
    if not f.index.isin(sessions(f.index[0],cutoff)).all(): raise ValueError(f'{ticker}：{cutoff.date()} 以前有非交易日的 K 线')
    f.attrs.update(source='yfinance',basis=BASIS,cutoff=str(cutoff.date())); return f


def long_history(ticker, cutoff, start):
    """Bars of one stock from `start` for studies registered after DATA04 (X01), always downloaded, never cached.

    Cut at `cutoff` first, like get_history(). Then the scanner's treatment: a day whose opening price alone is
    wrong is kept with open_unknown, and rows before the first trade go. Yahoo also prints empty rows on some
    old holidays: a row without volume on a day the exchange was closed is dropped, one with volume is an error."""
    cutoff=pd.Timestamp(cutoff).normalize()
    if ticker not in set(universe().ticker): raise ValueError('Ticker outside universe')
    import yfinance as yf
    end=(cutoff+pd.Timedelta(days=1)).date().isoformat()
    raw=by_session(yf.Ticker(ticker).history(start=start,end=end,interval='1d',auto_adjust=False,actions=False,raise_errors=True,timeout=30),
                   cutoff=cutoff)
    if raw.empty: raise StaleDataError(f'{ticker}：{cutoff.date()} 以前没有行情')
    closed=~raw.index.isin(sessions(raw.index[0],cutoff))
    raw=raw.loc[~(closed & raw.volume.eq(0))]
    f=_since_listing(_validated(raw))
    if f.empty: raise StaleDataError(f'{ticker}：{cutoff.date()} 以前没有可用行情')
    if not f.index.isin(sessions(f.index[0],cutoff)).all(): raise ValueError(f'{ticker}：{cutoff.date()} 以前有非交易日的 K 线')
    return f
