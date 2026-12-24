"""Independent plain-Python S01-v1 state machine written from PREREGISTRATION.md, compared with the C port. SYNTHETIC only.
Entry/exit goes through the repo's own simulate()."""
from simlib import *
from edge.strategy import Config
from edge.backtest import simulate
import statistics as st
def ref(f, valid, idx):
    O,H,L,C,V = (f[k].to_numpy() for k in ('open','high','low','close','volume')); T=len(f)
    def win(a,b,n):          # valid indices in [a,b]; None when unknown
        if a<0: return None
        ok=[k for k in range(a,b+1) if valid[k]]; return ok if n-len(ok)<=n//10 else None
    def atr(t):
        if not valid[t]: return None
        w=win(t-13,t,14)
        if w is None: return None
        tr=[]
        for k in w:
            x=H[k]-L[k]
            if k>0 and valid[k-1]: x=max(x,abs(H[k]-C[k-1]),abs(L[k]-C[k-1]))
            tr.append(x)
        return sum(tr)/len(tr)
    def anchor(t):
        best=None
        for p in range(max(3,t-60),t-3):
            if not all(valid[p-3:p+4]): continue
            if any(H[k]>=H[p] for k in range(p-3,p+4) if k!=p): continue
            if any(C[k]>H[p] for k in range(p+1,t)): continue
            if best is None or H[p]>=H[best]: best=p
        return None if best is None else H[best]
    trades=[]; b=0; counts={}
    def add(k): counts[k]=counts.get(k,0)+1
    while b<T:
        ok=valid[b] and b>=20 and H[b]>L[b] and (C[b]-L[b])/(H[b]-L[b])>=.5 and valid[b-5]
        if ok:
            w=win(b-20,b-1,20); a5=atr(b-5); ok=w is not None and a5 and V[b]/st.median(V[k] for k in w)>=1.5 and (C[b]-C[b-5])/a5>=2
        if ok: A=anchor(b); ab=atr(b); ok=A is not None and C[b]>A and ab
        if not ok: b+=1; continue
        add('BRK'); Z=.75*ab; state='touch' if H[b]>=A+2*Z else 'adv'; res=None; i=0
        while res is None:
            i+=1; d=b+i
            if d>=T: res='END'; break
            if not valid[d]: res='UNK'; break
            if C[d]<A-Z: res='INV'; break
            if state=='adv':
                if H[d]>=A+2*Z: state='touch'
                if i==14: res='EXP'
                continue
            if state=='touch':
                if L[d]<=A+Z: state='trig'; t=d
                elif i==14: res='EXP'; break
                else: continue
            if C[d]>O[d] and C[d]>C[d-1] and H[d]>L[d] and (C[d]-L[d])/(H[d]-L[d])>=.5: res='TRIG'
            elif d==t+4: res='EXP'
        add(res)
        if res=='END': break
        if res!='TRIG': b=b+i+1; continue
        c=d; stop=min(min(L[t:c+1]),A-Z)-.25*atr(c)
        sig=pd.DataFrame([dict(date=idx[c],side='LONG',score=0,state='READY',close=C[c],stop=stop)])
        tr=simulate(f,sig,Config(),20,session_index=idx); au=tr.attrs['audit'].iloc[0]
        if au.status=='CLOSED':
            x=tr.iloc[0]; e=idx.get_loc(x.exit_date); trades.append((c,e,round(x.net_r,6))); b=e+1
        elif au.status=='SKIPPED': b=c+2
        else: break
    return trades,counts
cal=Cal(); n=bad=0; tot={}
for seed in (11,12):
    p=Panel(cal,Ns=40,seed=seed,vac=.45,vnoise=.36); t,_=p.s01()
    for s in range(40):
        f=pd.DataFrame(dict(open=p.O[s],high=p.H[s],low=p.L[s],close=p.C[s],volume=p.V[s],est_bar=p.est[s]==1),index=cal.idx)
        r,c=ref(f,p.est[s]==0,cal.idx); m=t[t.s==s]; mine=[(int(x.c),int(x.exit),round(x.r,6)) for x in m.itertuples()]
        for k,v in c.items(): tot[k]=tot.get(k,0)+v
        n+=len(r); bad+= r!=mine
        if r!=mine: print('DIFF',seed,s,set(r)^set(mine))
print('S01 trades',n,'stocks differing',bad,tot)
