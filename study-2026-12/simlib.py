"""SYNTHETIC-DATA research prototype wrapper (ctypes). No real prices anywhere."""
import ctypes, sys, os
import numpy as np, pandas as pd
sys.path.insert(0, '/home/claude/swarm/study')
from edge.calendar import sessions, half_days
D = os.path.dirname(os.path.abspath(__file__)); lib = ctypes.CDLL(D + '/sim.so')
dp = np.ctypeslib.ndpointer(np.float64, flags='C'); u8 = np.ctypeslib.ndpointer(np.uint8, flags='C'); ip = np.ctypeslib.ndpointer(np.int32, flags='C'); lp = np.ctypeslib.ndpointer(np.int64, flags='C')
I, U64, Db = ctypes.c_int, ctypes.c_uint64, ctypes.c_double
lib.gen_panel.argtypes = [dp, U64, I, I, I, u8] + [dp]*6 + [u8, dp, dp]
lib.b3.argtypes = [dp]*6 + [u8, ip, ip, I, I, Db, I, dp, dp, I, lp]
lib.s01.argtypes = [dp]*5 + [u8, ip, I, I, dp, Db, I, Db, I, I, U64, dp, I, lp]
lib.sameday.argtypes = [dp]*4 + [u8, ip, I, I, dp, Db, I, dp, I, I, U64, dp]
lib.simlist.argtypes = [dp]*4 + [u8, ip, I, dp, Db, I, dp, I, dp]
NAMES = 'mkt sec idio idspr svsd svph nu on vac vnoise vasym vslow betasd drift alpha style score gapk spike vph'.split()
BASE = dict(mkt=.0145, sec=.0075, idio=.0165, idspr=.30, svsd=.35, svph=.97, nu=5, on=.30, vac=.25, vnoise=.28, vasym=.04, vslow=.30, betasd=.25, drift=0, alpha=0, style=0, score=0, gapk=1, spike=0, vph=.5)
COST = np.array([.0015, .001, .05]); COST15 = COST*1.5; ZERO = np.zeros(3)
class Cal:
    def __init__(s, start='2020-01-02', end='2026-12-11'):
        s.idx = sessions(start, end); s.T = len(s.idx)
        s.half = s.idx.isin(pd.DatetimeIndex(half_days())).astype(np.uint8)
        s.dayno = ((s.idx - pd.Timestamp('1990-01-01')).days).to_numpy().astype(np.int32)
        w = s.idx.to_period('W-FRI').end_time.normalize(); s.week = (((w - w[0]).days)//7).to_numpy().astype(np.int32)
        s.month = np.asarray(s.idx.year*12 + s.idx.month - 1)
class Panel:
    def __init__(s, cal, Ns=92, seed=1, nsec=8, **kw):
        p = {**BASE, **kw}; s.cal, s.Ns, s.T, s.seed = cal, Ns, cal.T, seed
        s.O, s.H, s.L, s.C, s.V = (np.empty((Ns, cal.T)) for _ in range(5)); s.B = np.empty(cal.T); s.est = np.zeros((Ns, cal.T), np.uint8)
        s.score = np.full((Ns, cal.T), np.nan); s.beta = np.empty(Ns)
        lib.gen_panel(np.array([float(p[k]) for k in NAMES]), seed, Ns, cal.T, nsec, cal.half, s.O, s.H, s.L, s.C, s.V, s.B, s.est, s.score, s.beta)
    def b3(s, reward=3., hor=20, cost=COST):
        out = np.empty((60000, 9)); cnt = np.zeros(16, np.int64)
        n = lib.b3(s.O, s.H, s.L, s.C, s.V, s.B, s.est, s.cal.dayno, s.cal.week, s.Ns, s.T, reward, hor, cost, out, len(out), cnt)
        return pd.DataFrame(out[:n], columns='s side sig entry exit reason r sp ok'.split()), cnt
    def s01(s, reward=3., hor=20, cost=COST, drift=0., pdays=20, b_only=0):
        out = np.empty((60000, 14)); cnt = np.zeros(16, np.int64)
        n = lib.s01(s.O, s.H, s.L, s.C, s.V, s.est, s.cal.dayno, s.Ns, s.T, cost, reward, hor, drift, pdays, b_only, s.seed, out, len(out), cnt)
        return pd.DataFrame(out[:n], columns='s b c entry exit reason r sp ctrl nc bnext quiet conf atrp'.split()), cnt
    def sameday(s, ev, M=10, reward=3., hor=20, cost=COST):
        ev = np.ascontiguousarray(ev, float); out = np.empty(len(ev))
        lib.sameday(s.O, s.H, s.L, s.C, s.est, s.cal.dayno, s.Ns, s.T, cost, reward, hor, ev, len(ev), M, s.seed, out); return out
    def simlist(s, ev, reward, hor=20, cost=COST):
        ev = np.ascontiguousarray(ev, float); out = np.empty(len(ev))
        lib.simlist(s.O, s.H, s.L, s.C, s.est, s.cal.dayno, s.T, cost, reward, hor, ev, len(ev), out); return out
    def fwd(s, h):
        """open(j) -> close(j+h-1) return for every stock-day j."""
        f = np.full((s.Ns, s.T), np.nan); f[:, :s.T-h+1] = s.C[:, h-1:]/s.O[:, :s.T-h+1] - 1; return f
def cl(x, g):
    """Same formula as edge.research.cluster_stats."""
    x = np.asarray(x, float); n = len(x); u, inv = np.unique(g, return_inverse=True); k = len(u); m = x.mean()
    if n < 2 or k < 2: return n, m, np.nan, np.nan
    q = np.bincount(inv, x - m); se = np.sqrt((q**2).sum()*k/(k-1))/n
    return n, m, se, m/se
