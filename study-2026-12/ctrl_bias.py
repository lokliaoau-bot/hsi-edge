"""SYNTHETIC, zero planted edge: why does the registered H01 control lose more than S01? Split the 15 possible control days."""
import warnings; warnings.filterwarnings('ignore')
from power_event import *
A=[]
for k in range(500):
    p=Panel(cal,Ns=92,seed=700000+k,**ACC[k%len(ACC)]); t,_=p.s01(); t=t[t.b+38<cal.T]
    for d in range(1,16):
        q=(t.b+d).astype(int).to_numpy(); s=t.s.astype(int).to_numpy(); en=p.O[s,q+1]*1.001
        r=p.simlist(np.c_[s,q,np.ones(len(t)),en*(1-t.sp.to_numpy())],3.); r0=p.simlist(np.c_[s,q,np.ones(len(t)),p.O[s,q+1]*(1-t.sp.to_numpy())],3.,cost=ZERO)
        A.append(np.c_[np.full(len(t),k),np.full(len(t),d),q-t.c.to_numpy(),r,r0,t.r.to_numpy(),t.c-t.b])
A=pd.DataFrame(np.vstack(A),columns='pan day rel r r0 s01 cb'.split()); A['grp']=np.sign(A.rel).map({-1.:'before trigger c',0.:'on c',1.:'after c'})
g=A.groupby('grp').agg(n=('r','size'),net=('r','mean'),gross=('r0','mean')); g['share']=g.n/len(A); print('S01 net',A.s01.mean().round(3)); print(g.round(3)); print('all-15-day control mean net %.3f, diff %.3f'%(A.r.mean(),A.s01.mean()-A.r.mean())); print('c-b mean',A.cb.mean().round(1))
