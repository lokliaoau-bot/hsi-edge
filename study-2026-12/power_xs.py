"""SYNTHETIC: cross-sectional ranking test on every stock, rebalanced each 20 sessions. Edge: top-fifth stocks earn E% more than the pool per 20 days."""
import warnings; warnings.filterwarnings('ignore')
import sys, pickle
from simlib import *
from multiprocessing import Pool
d=pd.read_pickle('abc_df.pkl'); res=pickle.load(open('abc.pkl','rb')); ov=d.overlap/d.b3; sd_=d.stopd/d.b3
ACC=[res[i][0] for i in np.where((abs(d.b3/551-1)<.15)&d.long.between(.48,.64)&(d.xGAP<.12)&d.xTIME.between(.16,.28)&ov.between(.4,.8)&sd_.between(.12,.30))[0]]
CAL={}
def getcal(y0): 
    if y0 not in CAL: CAL[y0]=Cal(f'{y0-1}-01-04','2023-12-29')      # one warm-up year
    return CAL[y0]
def xs(p, start, step=20, nsec=8):
    lr=np.diff(np.log(p.C),axis=1); out=[]; sec=np.arange(p.Ns)%nsec
    for t in range(start,p.T-step-1,step):
        x=p.score[:,t+1]; ok=np.isfinite(x)                       # score[:,t+1] uses closes up to t
        r=100*(p.C[:,t+step]/p.O[:,t+1]-1); v=lr[:,t-60:t].std(1)*np.sqrt(20)*100
        rk=np.argsort(np.argsort(x[ok]))/(ok.sum()-1); rr=r[ok]; q5=rk>=.8; q1=rk<=.2
        z=2*rk-1; rs=rr-np.array([rr[sec[ok]==s].mean() for s in sec[ok]]); vz=(rr-rr.mean())/v[ok]
        ic=np.corrcoef(z,np.argsort(np.argsort(vz)))[0,1]
        w=1/v[ok]; topv=(rr[q5]*w[q5]).sum()/w[q5].sum()-(rr*w).sum()/w.sum()
        out.append((rr[q5].mean()-rr.mean(), rr[q5].mean()-rr[q1].mean(), rs[q5].mean()-rs.mean(), topv, ic, np.average(vz,weights=None) if 0 else (z*vz).mean()/(z*z).mean()))
    return np.array(out)
def job(a):
    k,Ns,y0,score,style,E=a; cal=getcal(y0); r=[]
    for e in (0.,E):
        p=Panel(cal,Ns=Ns,seed=900000+k,score=score,style=style,alpha=e/100/20/.8,**ACC[k%len(ACC)]); X=xs(p,np.searchsorted(cal.idx,pd.Timestamp(f'{y0}-01-01')))
        r.append((X.mean(0),X.std(0,ddof=1)/np.sqrt(len(X)),len(X),X.std(0,ddof=1)))
    return r
NM=['top20%-pool','top-bottom','top sector-adj','top vol-wtd','rankIC','slope/vol']
def run(n,Ns,y0,score,style,E=1.):
    with Pool(2) as P: R=P.map(job,[(k,Ns,y0,score,style,E) for k in range(n)],chunksize=2)
    m0=np.array([r[0][0] for r in R]); m1=np.array([r[1][0] for r in R]); sh=(m1-m0).mean(0); sd=m0.std(0,ddof=1); t0=np.array([r[0][0]/r[0][1] for r in R]); t1=np.array([r[1][0]/r[1][1] for r in R])
    o=pd.DataFrame(dict(null_mean=m0.mean(0),shift=sh,sampling_sd=sd,ncp_per_1pct=sh/sd,size=(t0>=2.4).mean(0),power1pct=(t1>=2.4).mean(0),monthly_sd=np.mean([r[0][3] for r in R],0)),index=NM); o.insert(0,'cfg',f'N{Ns} {y0}- sc{score} st{style} T{R[0][0][2]}'); return o
if __name__=='__main__':
    pd.set_option('display.width',220); allr=[]
    CF={'a':[(200,92,2020,3,.007),(200,92,2011,3,.002),(200,92,2011,3,.004),(200,92,2011,3,.007),(80,250,2011,3,.002),(80,250,2011,3,.004),(80,250,2011,3,.007),(120,250,2020,3,.004),(40,460,2011,3,.004)],
        'b':[(150,92,2011,1,.004),(150,92,2011,2,.004)]}[sys.argv[1]]
    for cfg in CF:
        o=run(*cfg); allr.append(o); print(o.round(3).to_string(),flush=True)
    pd.concat(allr).to_pickle(f'xs_{sys.argv[1]}.pkl')
