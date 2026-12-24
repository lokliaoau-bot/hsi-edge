import pandas as pd, numpy as np
d = pd.read_pickle('abc_df.pkl'); d['ov'] = d.overlap/d.b3; d['sd_'] = d.stopd/d.b3
real = dict(b3=551, long=.559, xSTOP=.581, xGAP=.074, xTARGET=.129, xTIME=.216, ov=.586, sd_=.207, win=.285, se=.0742, selong=.118)
print('synthetic all-draw medians vs REAL archived'); print(pd.DataFrame({'real': real, 'syn_med': d[list(real)].median(), 'p10': d[list(real)].quantile(.1), 'p90': d[list(real)].quantile(.9)}).round(3))
def keep(d, w): return d[(abs(d.b3/551-1) < w) & d.long.between(.48,.64) & (d.xGAP < .12) & d.xTIME.between(.16,.28) & d.ov.between(.4,.8) & d.sd_.between(.12,.30)]
for w in (.10,.15,.25):
    k = keep(d, w); print(f'accepted w={w}: {len(k)}'); print(k[['b3','b3long','s01','ratio','s01dev','pairs','spB3','spS01','vol','v10','v90','corr','cvol','sdlv','on','acabs','xGAP','xTIME','se','selong','win']].quantile([.05,.25,.5,.75,.95]).round(3).to_string())
k = keep(d,.15); print('max dev pairs', k.pairs.max(), 'over all draws', d.pairs.max()); print(k.describe().loc[['mean']].T.round(3).to_string())
