import warnings; warnings.filterwarnings('ignore')
from power_event import *
drifts=[0.,.01,.03]; R=pickle.load(open('power_N92.pkl','rb')); pd.set_option('display.width',250)
print(table(R,drifts).round(3).to_string())
for dr in drifts:
    G=np.array([r[dr]['gate'] for r in R if r[dr]]); n=np.array([r[dr]['h01'][0] for r in R if r[dr]]); tr=np.array([r[dr]['ntrig'][0] for r in R if r[dr]]); al=np.array([r[dr]['net'][0] for r in R if r[dr]])
    print('drift',dr,'panels',len(n),'pairs mean %.1f sd %.1f p5 %.0f p95 %.0f max %d'%(n.mean(),n.std(),*np.quantile(n,[.05,.95]),n.max()),'| trades %.1f'%al.mean(),'| triggers mean %.1f p95 %.0f max %d'%(tr.mean(),np.quantile(tr,.95),tr.max()),'| dev gate ignoring n>=200 %.4f'%G[:,0].mean(),'n>=200 %.4f'%G[:,1].mean(),'halves>=30 %.3f'%G[:,2].mean())
