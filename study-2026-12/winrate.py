"""SYNTHETIC, zero edge: B3 entries with different profit targets: win rate goes up, expectancy does not. Plus cost split."""
import warnings; warnings.filterwarnings('ignore')
from power_xs import ACC
from simlib import *
cal=Cal(); R={}
for k in range(60):
    p=Panel(cal,Ns=95,seed=60000+k,**ACC[k%len(ACC)])
    for rw in (.5,1.,2.,3.,5.):
        for nm,c in (('net',COST),('zero',ZERO),('nocarry',np.array([.0015,.001,0.])),('half',np.array([.00075,.0005,0.]))):
            t,_=p.b3(reward=rw,cost=c); R.setdefault((rw,nm),[]).append((len(t),t.r.mean(),(t.r>0).mean(),t.r.std()))
for k,v in R.items(): v=np.array(v); print('target %.1fR %-8s n %.0f mean %+.3fR (mc se %.3f) win %.1f%%'%(*k,v[:,0].mean(),v[:,1].mean(),v[:,1].std()/np.sqrt(len(v)),100*v[:,2].mean()))
