"""Research-only H07 comparison scaffold; does NOT run or load market data.

Do not connect this to a real-data runner until the preregistration is merged into
main, boundary rules are agreed, and the actual exit simulator is implemented.
No B3 execution or production strategy changes here.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .research import cluster_stats

VARIANTS = ('E02a', 'E02b', 'E02c')
TIE_ORDER = ('E02c', 'E02b', 'E02a')
KEY = ['ticker', 'signal_date', 'side']
REQUIRED = KEY + ['entry_date', 'entry', 'stop', 'exit_date', 'net_r']


def _validate(trades):
    if not set(REQUIRED) <= set(trades.columns):
        raise ValueError('missing paired-trade fields')
    t=trades[REQUIRED].copy()
    if t[KEY].isna().any().any() or t.duplicated(KEY).any():
        raise ValueError('missing or duplicate signal keys')
    if not t.side.isin(['LONG','SHORT']).all():
        raise ValueError('invalid trade side')
    for col in ('signal_date','entry_date','exit_date'):
        t[col]=pd.to_datetime(t[col],errors='raise')
        if t[col].isna().any() or t[col].dt.tz is not None or not t[col].eq(t[col].dt.normalize()).all():
            raise ValueError('invalid session date')
    if not ((t.signal_date<t.entry_date)&(t.entry_date<=t.exit_date)).all():
        raise ValueError('invalid trade chronology')
    if t.duplicated(KEY).any():
        raise ValueError('duplicate normalized signal keys')
    for col in ('entry','stop','net_r'):
        t[col]=pd.to_numeric(t[col],errors='raise')
    if not np.isfinite(t[['entry','stop','net_r']].to_numpy(dtype=float)).all():
        raise ValueError('non-finite trade values')
    risk=(t.entry-t.stop)*t.side.map({'LONG':1,'SHORT':-1})
    if not ((t.entry>0)&(t.stop>0)&(risk>0)).all():
        raise ValueError('invalid initial risk')
    return t


def paired_report(control, variant, *, start, end, exit_cutoff):
    """Pair closed trades by immutable signal identity; refuse changed entries or period bleed.

    The caller must separately report entered-but-unresolved and skipped trades.
    The result is only completed-pair evidence, never a full portfolio P&L.
    """
    start,end,cutoff=map(pd.Timestamp,(start,end,exit_cutoff))
    if not start<=end<=cutoff:
        raise ValueError('invalid research window')
    c,v=map(_validate,(control,variant))
    for t in (c,v):
        if not t.signal_date.between(start,end).all() or not t.exit_date.le(cutoff).all():
            raise ValueError('trade crosses the specified research boundary')
    p=c.merge(v,on=KEY,how='inner',suffixes=('_control','_variant'),validate='one_to_one')
    if len(p) and (not p.entry_date_control.eq(p.entry_date_variant).all() or
                    not np.allclose(p.entry_control,p.entry_variant,rtol=1e-12,atol=1e-12) or
                    not np.allclose(p.stop_control,p.stop_variant,rtol=1e-12,atol=1e-12)):
        raise ValueError('H07 paired trade changed entry or initial stop')
    delta=p.net_r_variant-p.net_r_control
    stat=cluster_stats(delta,p.entry_date_control.dt.to_period('M').astype(str))
    stat.update(control_completed=len(c),variant_completed=len(v),
                control_unpaired=len(c)-len(p),variant_unpaired=len(v)-len(p))
    stat['subperiods']={}
    for name,lo,hi in [('2020_2021','2020-01-01','2021-12-31'),
                       ('2022_2023','2022-01-01','2023-12-31')]:
        mask=p.signal_date.between(lo,hi)
        stat['subperiods'][name]=float(delta[mask].mean()) if mask.any() else None
    return stat


def development_pass(normal, stressed):
    """Existing preregistered H07 relative-improvement gate, no parameter optimization."""
    def positive(x):
        return x is not None and np.isfinite(x) and x>0
    mean,t=normal.get('mean'),normal.get('t')
    return bool(normal.get('n',0)>=200 and mean is not None and np.isfinite(mean) and mean>=.10
                and t is not None and np.isfinite(t) and t>=2.4
                and all(positive(normal.get('subperiods',{}).get(k)) for k in ('2020_2021','2022_2023'))
                and positive(stressed.get('mean')))


def select_variant(development):
    """Choose at most one of the three registered variants for later locked review.

    This function does not authorize or execute the locked period.
    """
    if set(development)!=set(VARIANTS):
        raise ValueError('all and only registered variants must be evaluated')
    passed=[]
    for variant in TIE_ORDER:
        normal,stressed=development[variant]
        if development_pass(normal,stressed):
            passed.append(variant)
    return max(passed,key=lambda k:development[k][0]['t']) if passed else None
