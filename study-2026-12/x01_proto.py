"""SYNTHETIC null check of the drafted X01 signals exactly as written in prereg_draft.md (V1 near high, V2 volume, V3 pullback in strength)."""
import warnings; warnings.filterwarnings('ignore')
from power_xs import *
cal=Cal('2010-01-04','2023-12-29'); full=cal.half==0
pr=lambda x: (np.argsort(np.argsort(x))+0.)/(len(x)-1)
def grid(first,T,step=20):
    g=[]; t=first
    while t+21<T:
        s=t
        while not full[s+1]: s+=1              # entry day must be a full session
        if s+20<T: g.append(s)
        t+=step
    return g
def run(p):
    out={v:[] for v in 'V1 V2 V3'.split()}; prev={}; lr=np.diff(np.log(p.C),axis=1)
    near=lambda t: p.C[:,t]/p.C[:,t-239:t+1].max(1)
    for t in grid(251,p.T):
        ok=np.flatnonzero(full[t-64:t+1])+t-64
        V=p.V; z1=near(t); z2=np.log(np.mean(V[:,[k for k in ok if k>t-5]],1)/np.median(V[:,[k for k in ok if k<=t-5]],1)); z3=(pr(near(t-5))+pr(-(p.C[:,t]/p.C[:,t-5]-1)))/2
        r=100*(p.C[:,t+20]/p.O[:,t+1]-1); y=(r-r.mean())/(lr[:,t-60:t].std(1)*np.sqrt(20)*100)
        for v,z in zip(out,(z1,z2,z3)):
            k=pr(z); q=k>=.8; to=1. if v not in prev else (q&~prev[v]).sum()/q.sum(); prev[v]=q; g=r[q].mean()-r.mean(); z_=2*k-1; out[v].append(((z_*y).sum()/(z_*z_).sum(),g,to,q.sum()))
    return {v:np.array(x) for v,x in out.items()}
def job(k): 
    R=run(Panel(cal,Ns=80,seed=123000+k,**ACC[k%len(ACC)])); return [[x[:,0].mean(),x[:,0].mean()/(x[:,0].std(ddof=1)/np.sqrt(len(x))),x[:,1].mean(),x[:,1].std(ddof=1)/np.sqrt(len(x)),x[:,2].mean(),len(x)] for x in R.values()]
if __name__=='__main__':
    with Pool(2) as P: A=np.array(P.map(job,range(400),chunksize=4))
    for i,v in enumerate(('V1','V2','V3')): print(v,dict(zip('slope t top-pool se turnover periods'.split(),A[:,i].mean(0).round(3))),'share t>=2.4',(A[:,i,1]>=2.4).mean(),'sd of t',A[:,i,1].std().round(2))
    print('any of three t>=2.4 under zero edge',(A[:,:,1]>=2.4).any(1).mean())
