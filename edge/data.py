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

def get_prices(ticker, mode='demo', refresh=False, *, now=None, db_path=None):
    if mode=='demo': return demo(ticker)
    if mode!='live': raise ValueError('Unknown data mode')
    if ticker not in set(universe().ticker)|{BENCHMARK}: raise ValueError('Ticker outside universe')
    expected=last_completed(now); db=DB if db_path is None else db_path
    with sqlite3.connect(db,timeout=15) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS bars (ticker TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, PRIMARY KEY(ticker,date))')
        conn.execute('CREATE TABLE IF NOT EXISTS cache_metadata (ticker TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, source TEXT NOT NULL, basis TEXT NOT NULL)')
        meta=conn.execute('SELECT fetched_at,source,basis FROM cache_metadata WHERE ticker=?',(ticker,)).fetchone()
        cached=pd.read_sql_query('SELECT date,open,high,low,close,volume FROM bars WHERE ticker=? ORDER BY date',conn,params=(ticker,),parse_dates=['date'])
        if not refresh and meta and not cached.empty:
            f=clean(cached.set_index('date')).loc[:expected]
            if not f.empty and f.index[-1]==expected and meta[1:] == ('yfinance','unadjusted_dividends'):
                f.attrs.update(fetched_at=meta[0],source=meta[1],basis=meta[2]); return f
        import yfinance as yf
        end=(expected+pd.Timedelta(days=1)).date().isoformat()
        raw=yf.Ticker(ticker).history(start='2020-01-01',end=end,interval='1d',auto_adjust=False,actions=False,raise_errors=True,timeout=15)
        f=clean(raw).loc[:expected]
        if f.empty or f.index[-1]!=expected: raise ValueError(f'{ticker}: missing latest completed session {expected.date()} (no stale fallback)')
        if not f.index.isin(sessions(f.index[0],expected)).all(): raise ValueError('Unexpected non-session bar')
        fetched=pd.Timestamp.now(tz='UTC').isoformat()
        conn.execute('DELETE FROM bars WHERE ticker=?',(ticker,))
        conn.executemany('INSERT INTO bars VALUES (?,?,?,?,?,?,?)',[(ticker,d.date().isoformat(),*map(float,r)) for d,r in zip(f.index,f.itertuples(index=False,name=None))])
        conn.execute('INSERT OR REPLACE INTO cache_metadata VALUES (?,?,?,?)',(ticker,fetched,'yfinance','unadjusted_dividends'))
        f.attrs.update(fetched_at=fetched,source='yfinance',basis='unadjusted_dividends'); return f
