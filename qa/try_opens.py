"""Temporary: does the first hourly price of a day answer "close above the open" like the daily open?"""
import pandas as pd, yfinance as yf
from edge import data
from edge.calendar import sessions
from edge.hkex import stock_quotes
u = data.universe(); T = pd.Timestamp; day = T('2026-12-24'); q = stock_quotes(day, [int(c) for c in u.code]); rows = []; now = []
for t in u.ticker:
    d = yf.Ticker(t).history(start='2026-08-20', end='2026-12-26', interval='1d', auto_adjust=False, actions=False, timeout=15); d.index = d.index.tz_localize(None).normalize()
    h = yf.Ticker(t).history(start='2026-08-20', end='2026-12-26', interval='1h', auto_adjust=False, actions=False, timeout=15); at = h.index.tz_convert('Asia/Hong_Kong').tz_localize(None).normalize()
    first = h.Open.groupby(at).first(); prev = d.Close.shift()
    now.append((t, round(float(first[day]), 3), q[int(t[:-3])]['close'], round(float(d.Close[:'2026-12-23'].iloc[-1]), 3)))
    for x in sessions('2026-08-21', '2026-12-23'):
        if x in d.index and x in first.index and d.Volume[x] > 0: rows.append((t, x, float(first[x]), float(d.Open[x]), float(d.Close[x]), float(prev[x])))
f = pd.DataFrame(rows, columns='t d first open close prev'.split()); gap = (f['first'] / f.open - 1).abs()
print('stock-days', len(f), 'same', round((gap < 1e-4).mean(), 3), 'median gap', round(gap.median(), 5), '95%', round(gap.quantile(.95), 5), 'max', round(gap.max(), 4))
for side in (1, -1):
    up = side * (f.close - f.prev) > 0; a = side * (f.close - f.open) > 0; b = side * (f.close - f['first']) > 0
    print('side', side, 'close on the right side of yesterday', int(up.sum()), 'different answer', int((up & (a != b)).sum()), round((up & (a != b)).sum() / up.sum(), 4))
print('ALL', ' '.join(f'{t}:{o}/{c}/{p}' for t, o, c, p in now))
