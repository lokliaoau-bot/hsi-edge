"""Equal-work benchmark on deterministic local data. Run each revision separately via python -m qa.benchmark_scan."""
from time import perf_counter
import hashlib, json, platform, statistics, sys
import numpy as np
import pandas as pd
from edge.scanner import scan_market
from edge.data import demo
from edge.strategy import features,signals

# Warm up calendars/imports, not the full scan.
signals(features(demo('0700.HK'),demo('^HSI')))
trials=[]
for _ in range(3):
    start=perf_counter()
    s=scan_market(mode='demo')
    wall=perf_counter()-start
    assert not s.errors and len(s.signals)==95
    digest=hashlib.sha256()
    for k in sorted(s.signals):
        sig=s.signals[k]
        digest.update(k.encode())
        digest.update(sig.to_csv(index=False, date_format='%Y-%m-%d',float_format='%.17g').encode())
    trials.append(dict(seconds=wall,signals_sha256=digest.hexdigest(),
                       signals=sum(map(len,s.signals.values())),prices=sum(map(len,s.features.values()))))
    print(trials[-1],file=sys.stderr,flush=True)
print(json.dumps(dict(python=platform.python_version(),numpy=np.__version__,pandas=pd.__version__,
                      median_seconds=statistics.median(t['seconds'] for t in trials), trials=trials),indent=2))
