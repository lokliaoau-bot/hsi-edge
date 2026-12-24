"""SYNTHETIC: power of event-type tests on S01 trades with a planted post-trigger drift.
import warnings; warnings.filterwarnings('ignore')
Each panel uses a random accepted calibration. Common random numbers: same panel with drift 0 and drift>0."""
from simlib import *
import pickle, sys
from multiprocessing import Pool
cal = Cal('2020-01-02', '2023-12-29')                  # development period only
res = pickle.load(open('abc.pkl','rb')); df = pd.read_pickle('abc_df.pkl')
d = df; ov = d.overlap/d.b3; sd_ = d.stopd/d.b3
ACC = [res[i][0] for i in np.where((abs(d.b3/551-1) < .15) & d.long.between(.48,.64) & (d.xGAP < .12) & d.xTIME.between(.16,.28) & ov.between(.4,.8) & sd_.between(.12,.30))[0]]
OUT = ['net','h01','same','bnext','raw20','adj5','adj10','adj20','adj20v','badj20','sec20','ctrl']
def outcomes(p, a, extra=None):
    e = a.entry.astype(int).to_numpy(); s = a.s.astype(int).to_numpy(); o = {}
    o['net'] = a.r.to_numpy(); o['ctrl'] = a.ctrl.to_numpy(); o['h01'] = o['net']-o['ctrl']; o['bnext'] = o['net']-a.bnext.to_numpy()
    o['same'] = o['net'] - p.sameday(np.c_[s, a.c, np.ones(len(a)), a.sp], M=10)
    f = p.B
    for h in (5,10,20):
        F = p.fwd(h); m = np.nanmean(F, 0); x = F[s,e]-(m[e]*p.Ns-F[s,e])/(p.Ns-1); o[f'adj{h}'] = 100*x
        if h == 20:
            o['raw20'] = 100*F[s,e]; o['adj20v'] = x/(a.atrp.to_numpy()*np.sqrt(20))
            o['badj20'] = 100*(F[s,e]-p.beta[s]*m[e]); sec = np.arange(p.Ns)%8
            o['sec20'] = 100*np.array([F[i,j]-np.nanmean(F[(sec==sec[i])&(np.arange(p.Ns)!=i), j]) for i,j in zip(s,e)])
    return o, cal.month[e], a.b.to_numpy(), a.r.to_numpy()
def job(a):
    k, Ns, drifts = a; kw = ACC[k % len(ACC)]; r = {}
    for dr in drifts:
        p = Panel(cal, Ns=Ns, seed=500000+k, **kw); t, c = p.s01(drift=dr/20); t = t[t.b+38 < cal.T]
        if len(t) < 5: r[dr] = None; continue
        o, g, b, _ = outcomes(p, t); q = {}
        for n, x in o.items():
            ok = np.isfinite(x); q[n] = cl(x[ok], g[ok]) + (x[ok].std(),) if ok.sum() > 2 else (0, np.nan, np.nan, np.nan, np.nan)
        # registered dev gate for H01 (without n>=200 and with it), halves, 1.5x cost
        x = o['h01']; ok = np.isfinite(x); half = b < np.searchsorted(cal.idx, pd.Timestamp('2022-01-01')); 
        t15, _ = Panel(cal, Ns=Ns, seed=500000+k, **kw).s01(drift=dr/20, cost=COST15); t15 = t15[t15.b+38 < cal.T]; x15 = (t15.r-t15.ctrl).mean()
        h1, h2 = x[ok & half], x[ok & ~half]; m = q['h01']
        q['gate'] = (m[1] >= .10 and m[3] >= 2.4 and h1.mean() > 0 and h2.mean() > 0 and x15 > 0, m[0] >= 200, len(h1) >= 30 and len(h2) >= 30)
        q['ntrig'] = (int(c[6]),); r[dr] = q
    return r
def run(Ns, npan, drifts, tag):
    with Pool(2) as P: R = P.map(job, [(k, Ns, drifts) for k in range(npan)], chunksize=4)
    pickle.dump(R, open(f'power_{tag}.pkl','wb')); return R
def table(R, drifts):
    rows = []; base = drifts[0]
    for n in OUT:
        g0 = np.array([r[base][n][:5] for r in R if r[base] and r[drifts[-1]]], float); row = dict(outcome=n, n=np.nanmean(g0[:,0]), mean0=np.nanmean(g0[:,1]), sampling_sd=np.nanstd(g0[:,1], ddof=1), mean_cl_se=np.nanmean(g0[:,2]), sd1=np.nanmean(g0[:,4]), size24=np.nanmean((g0[:,3]-0) >= 2.4))
        for dr in drifts[1:]:
            g1 = np.array([r[dr][n][:5] for r in R if r[base] and r[dr]], float); sh = np.nanmean(g1[:,1]-g0[:len(g1),1]); row[f'shift@{dr}'] = sh; row[f'ncp@{dr}'] = sh/row['sampling_sd']; row[f'P(t>2.4)@{dr}'] = np.nanmean(g1[:,3] >= 2.4)
        rows.append(row)
    return pd.DataFrame(rows).set_index('outcome')
if __name__ == '__main__':
    print('accepted calibrations', len(ACC)); drifts = [0., .01, .03]
    R = run(92, int(sys.argv[1]), drifts, 'N92'); print(table(R, drifts).round(3).to_string())
    for dr in drifts:
        G = np.array([r[dr]['gate'] for r in R if r[dr]]); n = np.array([r[dr]['h01'][0] for r in R if r[dr]])
        print('drift', dr, 'pairs mean/sd/max', n.mean().round(1), n.std().round(1), n.max(), 'registered dev gate excluding n>=200:', G[:,0].mean().round(4), 'n>=200:', G[:,1].mean(), 'triggers mean/max', np.mean([r[dr]['ntrig'][0] for r in R if r[dr]]).round(1), max(r[dr]['ntrig'][0] for r in R if r[dr]))
