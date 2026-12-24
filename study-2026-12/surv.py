"""SYNTHETIC, zero edge: how much does picking today's 92 biggest of 460 stocks and looking back distort each test?"""
import warnings; warnings.filterwarnings('ignore')
import power_xs as px
from power_xs import *
cal=Cal('2010-01-04','2026-12-11'); a11=np.searchsorted(cal.idx,pd.Timestamp('2011-01-01')); a20=np.searchsorted(cal.idx,pd.Timestamp('2020-01-01')); e23=np.searchsorted(cal.idx,pd.Timestamp('2024-01-01'))
def sub(p,ix):
    q=object.__new__(Panel); q.cal=p.cal; q.Ns=len(ix); q.T=p.T; q.seed=p.seed; q.B=p.B
    for k in 'OHLCV': setattr(q,k,np.ascontiguousarray(getattr(p,k)[ix]))
    q.est=np.ascontiguousarray(p.est[ix]); q.score=np.ascontiguousarray(p.score[ix]); q.beta=p.beta[ix]; return q
def cut(p,end):
    c=object.__new__(Cal); c.idx=p.cal.idx[:end]; c.T=end; q=object.__new__(Panel); q.cal=c; q.Ns=p.Ns; q.T=end
    for k in 'OHLC': setattr(q,k,p.__dict__[k][:,:end])
    q.score=p.score[:,:end]; return q
def job(k):
    rng=np.random.default_rng(k); out=[]
    for sc in (1,2):
        p=Panel(cal,Ns=460,seed=40000+k,score=sc,style=0.,**ACC[k%len(ACC)])
        cap=1.2*rng.standard_normal(460)+np.log(p.C[:,-1]/p.C[:,0]); top=np.sort(np.argsort(-cap)[:92]); rnd=np.sort(rng.choice(460,92,False))
        for nm,ix in (('today-top92',top),('random92',rnd)):
            q=sub(p,ix); r=dict(sc=sc,pool=nm)
            c=cut(q,e23); X=xs(c,a11); Y=xs(c,a20); r.update(x11=X[:,0].mean(),ic11=X[:,4].mean(),x20=Y[:,0].mean(),ic20=Y[:,4].mean())
            if sc==1:
                t,_=q.b3(); t=t[(t.side==1)&(t.sig<e23)]; F=q.fwd(20); 
                for l,a in (('11',a11),('20',a20)):
                    u=t[t.sig>=a]; e=u.entry.astype(int).to_numpy(); s=u.s.astype(int).to_numpy(); r['b3L'+l]=u.r.mean(); r['b3raw'+l]=100*F[s,e].mean(); r['b3adj'+l]=100*(F[s,e]-np.nanmean(F,0)[e]).mean(); r['drift20d_'+l]=100*np.nanmean(F[:,a:e23-20])
            out.append(r)
    return out
if __name__=='__main__':
    with Pool(2) as P: R=pd.DataFrame(sum(P.map(job,range(80),chunksize=2),[]))
    pd.set_option('display.width',250); g=R.groupby(['sc','pool']); print(g.mean().round(3).T.to_string()); print('se of these means'); print((g.std()/np.sqrt(80)).round(3).T.to_string())
