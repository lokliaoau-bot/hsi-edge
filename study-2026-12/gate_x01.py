"""SYNTHETIC: chance that the drafted X01 gate passes, by true edge E (= realised top-fifth minus pool, % per 20 days). 80 stocks, signal = nearness to 240-day high."""
import warnings; warnings.filterwarnings('ignore')
import power_xs as px
from power_xs import *
cal=Cal('2010-01-04','2026-12-11'); lock=np.searchsorted(cal.idx,pd.Timestamp('2024-01-01')); mid=np.searchsorted(cal.idx,pd.Timestamp('2018-01-01'))
def per(p):
    lr=np.diff(np.log(p.C),axis=1); out=[]; prev=None
    for t in range(251,p.T-21,20):
        x=p.score[:,t+1]; r=100*(p.C[:,t+20]/p.O[:,t+1]-1); v=lr[:,t-60:t].std(1)
        rk=np.argsort(np.argsort(x))/(p.Ns-1); q=rk>=.8; y=(r-r.mean())/(v*100*np.sqrt(20)); z=2*rk-1; ic=(z*y).sum()/(z*z).sum()
        to=1. if prev is None else (q&~prev).sum()/q.sum(); prev=q; g=r[q].mean()-r.mean(); out.append((t,ic,g,g-.5*to,to))
    return np.array(out)
def T(x): return x.mean()/(x.std(ddof=1)/np.sqrt(len(x)))
def job(a):
    k,st,Es=a; o=[]
    for E in Es:
        X=per(Panel(cal,Ns=80,seed=80000+k,score=2,style=st,alpha=E/100/20/.8/.867,**ACC[k%len(ACC)]))
        d=X[X[:,0]+20<lock]; l=X[X[:,0]>=lock]; h=d[:,0]<mid
        dev=T(d[:,1])>=2.4 and d[h,1].mean()>0 and d[~h,1].mean()>0; lk=l[:,1].mean()>0 and T(l[:,1])>=1.5
        o.append((dev,dev and lk,T(d[:,3])>=2.4,dev and lk and T(d[:,3])>=2.4 and T(l[:,3])>=1.5,d[:,1].mean(),T(d[:,1]),d[:,2].mean(),d[:,2].std(ddof=1)/np.sqrt(len(d)),d[:,4].mean(),len(d),len(l),d[:,3].mean()))
    return o
if __name__=='__main__':
    Es=(0.,.2,.4,.6,.8,1.2)
    for st in (.004,.007):
        with Pool(2) as P: R=np.array(P.map(job,[(k,st,Es) for k in range(300)],chunksize=2),float)
        print('style',st); print(pd.DataFrame(R.mean(0),index=[f'E={e}%' for e in Es],columns='dev both signal_dev signal_both slope t gross se turnover nd nl net'.split()).round(3).to_string(),flush=True)
