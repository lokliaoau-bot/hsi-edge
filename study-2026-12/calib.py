"""SYNTHETIC panels: stylised facts + B3 count vs the archived real count, for several parameter sets."""
from simlib import *
import sys, json
cal = Cal(); YR = 92*6.9
def stats(kw, seeds=range(1, 13), Ns=92):
    rows = []; ex = np.zeros(8); C = np.zeros(16); S = np.zeros(16); facts = []
    for sd in seeds:
        p = Panel(cal, Ns=Ns, seed=sd, **kw); t, c = p.b3(); z, _ = p.b3(cost=ZERO); a, k = p.s01(); C += c; S += k
        ex += np.bincount(t.reason.astype(int), minlength=8)
        g = cal.month[t.entry.astype(int)]; L = t[t.side == 1]; sa = cl(t.r, g); sl = cl(L.r, cal.month[L.entry.astype(int)])
        d38 = a[(a.b >= 0) & (a.b + 38 <= np.searchsorted(cal.idx, pd.Timestamp('2023-12-29')))]
        rows.append([len(t), (t.side == 1).mean(), len(L), len(a), t.r.mean(), z.r.mean(), (t.r > 0).mean(), sa[2], sl[2], t.sp.mean(), a.sp.mean(), len(d38), d38.ctrl.notna().sum(), t.r.std()])
        r = np.diff(np.log(p.C), axis=1); lv = np.log(p.V[:, 1:]); ok = p.est[:, 1:] == 0
        med = pd.DataFrame(p.V.T).rolling(20).median().shift().to_numpy().T[:, 1:]
        x = np.log(p.V[:, 1:]/med); q = ok & np.isfinite(x)
        cc = np.corrcoef(r)[np.triu_indices(Ns, 1)].mean(); v = r.std(1)
        ar = np.abs(r); ac = np.mean([np.corrcoef(ar[i, 1:], ar[i, :-1])[0, 1] for i in range(Ns)]); cv = np.mean([np.corrcoef(ar[i][q[i]], x[i][q[i]])[0, 1] for i in range(Ns)])
        kt = np.mean(pd.DataFrame(r.T).kurt()); rng = ((p.H-p.L)/p.C)[p.est == 0].mean()
        facts.append([np.median(v), np.quantile(v, .1), np.quantile(v, .9), kt, cc, ac, cv, x[q].std(), (x[q] > np.log(1.5)).mean(), rng])
    m = np.mean(rows, 0); sdv = np.std(rows, 0, ddof=1); f = np.mean(facts, 0); n = len(rows)
    res = dict(b3=m[0], b3sd=sdv[0], long=m[1], b3long=m[2], s01=m[3], ratio=m[3]/m[2], net=m[4], gross=m[5], win=m[6], se=m[7], selong=m[8], spB3=m[9], spS01=m[10], s01dev=m[11], pairs=m[12], pairs_sd=sdv[12], sdR=m[13],
      ready=C[0]/n, overlap=C[1]/n, gap=C[2]/n, stopd=C[3]/n, exits={k: round(ex[i]/ex.sum(), 3) for i, k in enumerate(('STOP','GAP','TARGET','TIME'))},
      vol=f[0], v10=f[1], v90=f[2], kurt=f[3], corr=f[4], acabs=f[5], cvol=f[6], sdlv=f[7], p15=f[8], rng=f[9], s01cnt=dict(zip('BRK ADV TOUCH INV EXP UNK TRIG FILL REJGAP REJSTOP REJEST UNRES'.split(), (S[:12]/n).round(1))))
    return res
def show(name, r): print(name, {k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()}, flush=True)
if __name__ == '__main__':
    show('base', stats({}))
    show('vnoise.18', stats(dict(vnoise=.18), range(1, 7)))
    show('vnoise.38', stats(dict(vnoise=.38), range(1, 7)))
    show('vac.4', stats(dict(vac=.4), range(1, 7)))
    show('lowvol', stats(dict(mkt=.0125, sec=.006, idio=.0135), range(1, 7)))
    show('hivol', stats(dict(mkt=.0155, sec=.009, idio=.021), range(1, 7)))
