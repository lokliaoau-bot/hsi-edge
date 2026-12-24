"""SYNTHETIC: event-type tests, wider pool / longer history / other drift lengths. Prints ncp per 1% planted drift."""
import warnings; warnings.filterwarnings('ignore')
import power_event as pe
from power_event import *
def jobx(a):
    k,Ns,y0,pdays=a; pe.cal=cl_=CAL[y0]; kw=ACC[k%len(ACC)]; r=[]
    lo=np.searchsorted(cl_.idx,pd.Timestamp(f'{y0}-01-01')) if y0>2020 or y0<2020 else 0
    for dr in (0.,.01):
        p=Panel(cl_,Ns=Ns,seed=300000+k,**kw); t,_=p.s01(drift=dr/pdays,pdays=pdays); t=t[(t.b>=lo)&(t.b+38<cl_.T)]
        o,g,b,_=outcomes(p,t); r.append([len(t)]+[np.nanmean(o[n]) for n in OUT])
    return r
CAL={2020:cal}
def go(n,Ns,y0,pdays=20):
    if y0 not in CAL: CAL[y0]=Cal(f'{y0-1}-01-04','2023-12-29')
    with Pool(2) as P: R=np.array(P.map(jobx,[(k,Ns,y0,pdays) for k in range(n)],chunksize=2),float)
    sh=(R[:,1,1:]-R[:,0,1:]).mean(0); sd=R[:,0,1:].std(0,ddof=1)
    o=pd.DataFrame(dict(null=R[:,0,1:].mean(0),shift=sh,sd=sd,ncp=sh/sd),index=OUT); print(f'N{Ns} from {y0} drift over {pdays}d: trades {R[:,0,0].mean():.0f}'); print(o.round(3).T.to_string(),flush=True)
if __name__=='__main__':
    pd.set_option('display.width',220)
    go(400,92,2020,5); go(400,92,2020,60); go(120,250,2020); go(100,460,2020); go(100,92,2011); go(40,460,2011)
