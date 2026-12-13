"""H07 research execution prototype: synthetic fixtures only.

No CLI, market-data loader, trial logging, or production integration. The caller
must mark its fixture as synthetic; this is an accidental-use guard, not
authentication of data provenance. Real experiments require a separate runner,
the preregistration merged into main, and review of the execution conventions.
"""
from dataclasses import replace

import pandas as pd

from .backtest import _simulate
from .calendar import sessions
from .h07_protocol import purge_candidates, truncate_price_input, _session_date
from .research import COSTS
from .strategy import Config

POLICIES = {
    'E01': (20, 3., None),
    'E02a': (60, 3., 'ma10'),
    'E02b': (60, 3., 'ma20'),
    'E02c': (60, 5., None),
}


def simulate_h07_demo(frame, signals, *, variant, start, end, exit_cutoff,
                      stress=False):
    """Return (completed trades with execution audit, common candidate audit).

    All variants share the 60-session candidate filter, B3 entry conditions,
    initial stop and cost model. Trends have no profit target.
    """
    if frame.attrs.get('data_mode') != 'synthetic':
        raise ValueError('H07 prototype accepts explicitly marked synthetic fixtures only')
    if variant not in POLICIES or type(stress) is not bool:
        raise ValueError('unregistered H07 variant or stress setting')
    cutoff = _session_date(exit_cutoff)
    f = truncate_price_input(frame, exit_cutoff=cutoff)
    eligible, audit = purge_candidates(signals, start=start, end=end, exit_cutoff=cutoff)
    if not f.empty:
        cal = sessions(min(_session_date(start), f.index[0]), cutoff)
    else:
        cal = sessions(start, cutoff)
    if not f.index.isin(cal).all():
        raise ValueError('non-session price rows in synthetic fixture')
    horizon, reward, ma = POLICIES[variant]
    if ma:
        # Recompute from the isolated prefix, not supplied future-derived features.
        f[ma] = f.close.rolling(int(ma[2:])).mean()
    costs = {k: v * (1.5 if stress else 1.) for k, v in COSTS.items()}
    out = _simulate(f, eligible, replace(Config(), reward_r=reward),
                    horizon, session_index=cal, trend_ma=ma, **costs)
    return out, audit
