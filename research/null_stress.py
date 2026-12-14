"""Synthetic null illustration for one-sided monthly t thresholds only. No strategy or real data.
Fixed seed, fixed scenarios. Normal stationary innovations, 3 correlated variants.
Equal observation count per month makes our cluster t identical to a t on monthly means.
"""
import json
import numpy as np


def threshold_rates(months, rho, cutoff, trials=50000, seed=20261214):
    rng = np.random.default_rng(seed)
    counts = np.zeros(2, dtype=np.int64)
    for start in range(0, trials, 1000):
        size = min(trials-start, 1000)
        common = rng.standard_normal((size, months, 1))
        separate = rng.standard_normal((size, months, 3))
        y = np.sqrt(.6)*common + np.sqrt(.4)*separate
        for j in range(1, months):
            y[:,j,:] = rho*y[:,j-1,:] + np.sqrt(1-rho**2)*y[:,j,:]
        t = np.sqrt(months) * y.mean(axis=1)/y.std(axis=1,ddof=1)
        counts += [(t[:,0]>=cutoff).sum(), (t.max(axis=1)>=cutoff).sum()]
    return dict(months=months, ar1=rho, threshold=cutoff, trials=trials, seed=seed,
                variant_correlation=.6, one_rate=float(counts[0]/trials),
                any_of_three_rate=float(counts[1]/trials))


if __name__ == '__main__':
    print(json.dumps(dict(scope='synthetic_null_threshold_only', scenarios=[
        threshold_rates(m,rho,t) for m,t in [(48,2.4),(6,1.5)] for rho in (0.,.5)]),indent=2))
