"""SYNTHETIC: random search over plausible panel settings; keep those whose B3 behaviour matches the archived real B3 run."""
from calib import *
import pickle, sys
from multiprocessing import Pool
def draw(rng):
    u = rng.uniform
    return dict(mkt=u(.010,.0155), sec=u(.004,.010), idio=u(.011,.020), idspr=u(.2,.5), svsd=u(.2,.5), svph=u(.93,.985), nu=int(rng.integers(4,10)), on=u(.08,.35),
      vac=u(.2,.6), vnoise=u(.2,.5), vasym=u(0,.10), vslow=u(.15,.45), betasd=u(.2,.45), spike=u(0,.04), vph=u(.2,.6))
def job(k):
    rng = np.random.default_rng(777000+k); kw = draw(rng); r = stats(kw, range(1000+2*k, 1002+2*k)); return kw, r
if __name__ == '__main__':
    with Pool(2) as P: res = P.map(job, range(int(sys.argv[1])), chunksize=8)
    pickle.dump(res, open('abc.pkl', 'wb'))
    df = pd.DataFrame([{**k, **{a: b for a, b in r.items() if not isinstance(b, dict)}, **{'x'+a: b for a, b in r['exits'].items()}} for k, r in res]); df.to_pickle('abc_df.pkl')
    print(df[['b3','ratio','s01dev','long','vol','corr','cvol','sdlv','p15','xGAP','xTIME','win','net','gross']].describe().round(3))
    print(df.corr(numeric_only=True)['b3'].sort_values().round(2).to_string()); print(df.corr(numeric_only=True)['ratio'].sort_values().round(2).to_string())
