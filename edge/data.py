from pathlib import Path
import sqlite3
import hashlib
import numpy as np
import pandas as pd
from .strategy import clean
from .calendar import sessions,last_completed
ROOT=Path(__file__).resolve().parents[1]
BENCHMARK='^HSI'
DB=ROOT/'data'/'prices.sqlite'

class StaleDataError(ValueError):
    """The source has no bar for the latest completed session (never filled from old data)."""


def universe():
    u=pd.read_csv(ROOT/'data/hsi_constituents.csv',dtype={'code':str})
    if len(u)!=95 or u.ticker.nunique()!=95 or u.code.nunique()!=95 or u.isna().any().any() or not u.code.str.fullmatch(r'\d{5}').all(): raise ValueError('Invalid bundled universe snapshot')
    return u

def demo(ticker):
    seed=int.from_bytes(hashlib.sha256(ticker.encode()).digest()[:4],'little'); rng=np.random.default_rng(seed)
    idx=sessions('2024-01-02','2026-12-11')
    c=100*np.exp(np.cumsum(rng.normal(.0004,.014,len(idx))))
    o=c*np.exp(rng.normal(0,.004,len(idx))); h=np.maximum(o,c)*1.008; l=np.minimum(o,c)*.992
    v=rng.integers(800_000,4_000_000,len(idx))
    return pd.DataFrame({'open':o,'high':h,'low':l,'close':c,'volume':v},index=idx)

BASIS='dividend_adjusted_v1'  # OHLC x (Adj Close / Close); close_raw kept unadjusted
PRICE_DECIMALS=4  # yfinance returns float32 noise (24.450001); HK ticks are >= 0.001


def _normalize(raw):
    """Lower-case columns; Hong Kong calendar dates as a naive, sorted, unique index."""
    f=raw.copy(); f.columns=[str(c).lower() for c in f.columns]
    f.index=pd.to_datetime(f.index,errors='raise')
    if f.index.tz is not None: f.index=f.index.tz_convert('Asia/Hong_Kong').tz_localize(None)
    f.index=f.index.normalize().rename(None)
    return f.sort_index().loc[lambda x: ~x.index.duplicated(keep='last')]


def adjust_dividends(raw):
    """Back-adjust OHLC for cash dividends with Yahoo's Adj Close / Close ratio.

    Unadjusted prices turn every ex-dividend drop into a fake breakdown, stop out longs and
    credit shorts with a dividend they would in fact pay. The ratio only rescales bars BEFORE
    an ex-date (the latest bar keeps factor 1), so price ratios inside any window that does
    not cross an ex-date are unchanged. Turnover keeps using close_raw.
    """
    f=_normalize(raw)
    if 'adj close' not in f: raise ValueError('行情缺少 Adj Close，无法做分红复权')
    close=pd.to_numeric(f.close,errors='coerce'); adj=pd.to_numeric(f['adj close'],errors='coerce')
    usable=np.isfinite(close)&np.isfinite(adj)&(close>0)
    f=f.loc[usable]; factor=adj[usable]/close[usable]
    if (factor<=0).any() or (factor>1.0001).any(): raise ValueError('复权因子异常（不在 0–1 之间）')
    out=f[['open','high','low','close','volume']].apply(pd.to_numeric,errors='coerce')
    out['close_raw']=out.close.round(PRICE_DECIMALS)
    for c in ('open','high','low','close'): out[c]=(out[c]*factor).round(PRICE_DECIMALS)
    return out


def _ensure_schema(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS bars (ticker TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, PRIMARY KEY(ticker,date))')
    conn.execute('CREATE TABLE IF NOT EXISTS cache_metadata (ticker TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, source TEXT NOT NULL, basis TEXT NOT NULL)')
    cols={r[1] for r in conn.execute('PRAGMA table_info(bars)')}
    if 'adj_close' not in cols: conn.execute('ALTER TABLE bars ADD COLUMN adj_close REAL')  # v0.2 caches are refetched (basis mismatch)


def get_prices(ticker, mode='demo', refresh=False, *, now=None, db_path=None, require_latest=True):
    """require_latest=False is for history research only (H07): a stock whose source lacks the latest
    session still returns its validated history, so a missing 2026 bar cannot remove it from a 2020–2023
    sample. That incomplete download is never written to the cache and never used by the scanner."""
    if mode=='demo': return demo(ticker)
    if mode!='live': raise ValueError('Unknown data mode')
    if ticker not in set(universe().ticker)|{BENCHMARK}: raise ValueError('Ticker outside universe')
    expected=last_completed(now); db=DB if db_path is None else db_path
    with sqlite3.connect(db,timeout=15) as conn:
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
                    f=clean(adjust_dividends(cached))
                except (ValueError, KeyError, TypeError):
                    f=pd.DataFrame()  # invalid cached snapshot: try a fresh download, never fall back
                if (not f.empty and f.index[-1]==expected
                        and f.index.isin(sessions(f.index[0],expected)).all()):
                    f.attrs.update(fetched_at=meta[0],source=meta[1],basis=meta[2]); return f
        import yfinance as yf
        end=(expected+pd.Timedelta(days=1)).date().isoformat()
        raw=_normalize(yf.Ticker(ticker).history(start='2020-01-01',end=end,interval='1d',auto_adjust=False,actions=False,raise_errors=True,timeout=15))
        if len(raw) and raw.index[-1]>expected:
            raise ValueError(f'{ticker}：数据源返回晚于 {expected.date()} 的行情，拒绝混用不同时点快照')
        f=clean(adjust_dividends(raw))
        if f.empty: raise StaleDataError(f'{ticker}：数据源没有可用行情')
        if not f.index.isin(sessions(f.index[0],expected)).all(): raise ValueError('Unexpected non-session bar')
        if f.index[-1]!=expected:
            if require_latest: raise StaleDataError(f'{ticker}：数据源还没有 {expected.date()} 的行情，不用旧数据代替（missing latest completed session）')
            f.attrs.update(fetched_at=pd.Timestamp.now(tz='UTC').isoformat(),source='yfinance',basis=BASIS,incomplete_latest=True)
            return f   # history only: not cached, never presented as current data
        store=raw.loc[f.index]  # unadjusted values of exactly the validated rows
        fetched=pd.Timestamp.now(tz='UTC').isoformat()
        # Re-check under the write lock: another scan may have saved a newer session
        # while this request was downloading. Never overwrite it with an older snapshot.
        conn.execute('BEGIN IMMEDIATE')
        newest=conn.execute('SELECT MAX(date) FROM bars WHERE ticker=?',(ticker,)).fetchone()[0]
        if newest is not None and pd.Timestamp(newest)>expected:
            raise ValueError(f'{ticker}：下载期间已有更新快照，拒绝覆盖较新缓存')
        conn.execute('DELETE FROM bars WHERE ticker=?',(ticker,))
        conn.executemany('INSERT INTO bars (ticker,date,open,high,low,close,volume,adj_close) VALUES (?,?,?,?,?,?,?,?)',
                         [(ticker,d.date().isoformat(),float(r['open']),float(r['high']),float(r['low']),float(r['close']),float(r['volume']),float(r['adj close'])) for d,r in store.iterrows()])
        conn.execute('INSERT OR REPLACE INTO cache_metadata VALUES (?,?,?,?)',(ticker,fetched,'yfinance',BASIS))
        f.attrs.update(fetched_at=fetched,source='yfinance',basis=BASIS); return f
