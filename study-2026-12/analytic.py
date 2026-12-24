"""Power arithmetic from the archived REAL standard errors (no new real-data look)."""
import numpy as np
from math import sqrt, erf
Phi=lambda x:.5*(1+erf(x/sqrt(2))); z80=.8416
src={'B3 r6 both mean R':(593,.071),'B3 r6 long mean R':(327,.113),'B3 r6 minus random':(593,.068),'(old r5) both mean R':(551,.0742),'(old r5) long mean R':(308,.1180),'(old r5) zero cost':(557,.0797),'H07 E02a paired':(270,.0906),'H07 E02b paired':(268,.0792),'H07 E02c paired':(262,.0887)}
print('%-26s %5s %6s %7s %8s | n for +.05 +.10 +.20 (80%%, t>=2.4)'%('test','n','se','sd_eff','MDE80'))
for k,(n,se) in src.items():
    s=se*sqrt(n); print('%-26s %5d %6.4f %7.2f %8.3f |'%(k,n,se,s,(2.4+z80)*se),*[f'{((2.4+z80)*s/e)**2:8.0f}' for e in (.05,.1,.2)])
rng=np.random.default_rng(1)
def both(sd_eff,n1,n2,mu,bias=0.,floor=True,N=4_000_000):
    s1,s2=sd_eff/sqrt(n1),sd_eff/sqrt(n2); h=rng.normal(mu+bias,s1*sqrt(2),(2,N)); d=h.mean(0); d2=rng.normal(mu+bias,s2,N)
    ok=(d/s1>=2.4)&(h>0).all(0)&((d>=.10) if floor else True); return ok.mean(),(ok&(d2/s2>=1.5)).mean()
print('\nRegistered two-period gate, H01-type difference (halves>0, floor .10R). n1 dev, n2 locked')
for lab,sd in (('H07 real sd_eff 1.49',1.488),('synthetic H01 sd_eff 1.12',.133*sqrt(71))):
    for n1,n2 in ((71,60),(200,150),(270,250)):
        print(lab,n1,n2,{mu:tuple(round(x,4) for x in both(sd,n1,n2,mu)) for mu in (0.,.1,.2,.3)},'with +.092 control bias and zero edge:',tuple(round(x,3) for x in both(sd,n1,n2,0.,.092)))
print('\nplain mean net R>0, B3-long r6 sd_eff 2.04:'); 
for n1,n2 in ((71,60),(150,150),(200,150)): print(n1,n2,{mu:tuple(round(x,4) for x in both(2.043,n1,n2,mu,floor=False)) for mu in (0.,.1,.2,.4)})
for nm,m,w,pf in (('all',-.2681,.2849,.6669),('long',-.2228,.2955,.7147),('5d',-.2081,.3779,.6236)):
    L=m/(pf-1); W=pf*L/w; D=L/(1-w); print(nm,'avg win %.2fR avg loss %.2fR break-even win rate %.1f%% actual %.1f%%'%(W,D,100*D/(W+D),100*w))
