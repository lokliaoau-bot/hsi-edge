"""Temporary: does Yahoo's hourly or 5-minute data still have the opening price of a half-day?"""
import pandas as pd, yfinance as yf, time
from edge import data
from edge.hkex import stock_quotes
u = data.universe(); half = [pd.Timestamp('2026-12-24')]; full = [pd.Timestamp('2026-12-23'), pd.Timestamp('2026-12-22'), pd.Timestamp('2026-12-21')]
codes = [int(c) for c in u.code]; reports = {d: stock_quotes(d, codes) for d in half + full}
rows = []; first = {}
for t in u.ticker:
    daily = yf.Ticker(t).history(start='2026-12-15', end='2026-12-26', interval='1d', auto_adjust=False, actions=False, timeout=15); daily.index = daily.index.tz_localize(None).normalize()
    for iv, start in (('1h', '2026-12-15'), ('5m', '2026-12-15')):
        try:
            h = yf.Ticker(t).history(start=start, end='2026-12-26', interval=iv, auto_adjust=False, actions=False, timeout=15); at = h.index.tz_convert('Asia/Hong_Kong')
        except Exception as e:
            rows.append((t, iv, 'error', str(e)[:60])); continue
        for d in half + full:
            day = h[at.normalize().tz_localize(None) == d]
            q = reports[d].get(int(t[:-3])) or {}
            if day.empty: rows.append((t, iv, d.date(), 'none')); continue
            o, stamp = float(day.Open.iloc[0]), str(day.index[0].tz_convert('Asia/Hong_Kong').time())
            inside = bool(q) and q['low'] * .9999 <= o <= q['high'] * 1.0001
            same = d in daily.index and abs(o / daily.Open[d] - 1) < 1e-4
            rows.append((t, iv, d.date(), 'open', stamp, inside, same, round(o, 3), round(float(daily.Open[d]), 3) if d in daily.index else None, len(day), round(float(day.High.max()), 3), q.get('high'), round(float(day.Close.iloc[-1]), 3), q.get('close')))
f = pd.DataFrame([r for r in rows if r[3] == 'open'], columns='t iv d k at inside same o daily n h qh c qc'.split())
print('missing', pd.Series([(r[1], str(r[2]), r[3]) for r in rows if r[3] != 'open']).value_counts().to_string())
for (iv, d), g in f.groupby(['iv', 'd']):
    print(iv, d, 'stocks', len(g), 'first bar', g['at'].value_counts().to_dict(), 'inside official range', int(g.inside.sum()), 'equal to the daily open', int(g.same.sum()), 'bars', g.n.value_counts().to_dict())
print(f[(f.d == half[0].date())].groupby('iv').head(6).to_string())
print(f[(f.d != half[0].date()) & ~f.same].groupby('iv').head(12).to_string())
both = f.pivot(index=['t', 'd'], columns='iv', values='o').dropna(); print('1h and 5m the same open', int(((both['1h'] / both['5m'] - 1).abs() < 1e-4).sum()), 'of', len(both))
