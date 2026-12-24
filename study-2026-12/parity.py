"""Check the C port of B3 against the repo's own Python on SYNTHETIC panels."""
from simlib import *
from edge.strategy import features_from_closes, signals, Config
from edge.backtest import simulate
cal = Cal(); tot = 0; bad = 0
for seed in (1, 2):
    p = Panel(cal, Ns=30, seed=seed); t, cnt = p.b3()
    for s in range(30):
        f = pd.DataFrame(dict(open=p.O[s], high=p.H[s], low=p.L[s], close=p.C[s], volume=p.V[s]), index=cal.idx)
        h = cal.half == 1; 
        f.loc[h, ['open','high','low']] = np.repeat(p.C[s][h][:, None], 3, 1); f.loc[h, 'volume'] = 0
        ft = features_from_closes(f, pd.Series(p.B, cal.idx), Config(min_turnover=0)); sg = signals(ft, Config(min_turnover=0))
        tr = simulate(ft, sg, Config(min_turnover=0), 20)
        mine = t[t.s == s]; tot += len(tr)
        a = [(cal.idx.get_loc(x.entry_date), cal.idx.get_loc(x.exit_date), 1 if x.side == 'LONG' else -1, round(x.net_r, 6)) for x in tr.itertuples()]
        b = [(int(x.entry), int(x.exit), int(x.side), round(x.r, 6)) for x in mine.itertuples()]
        if a != b: bad += 1; print('DIFF', seed, s, set(a) ^ set(b))
print('trades compared', tot, 'stocks with any difference', bad)
