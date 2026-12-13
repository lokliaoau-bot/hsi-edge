"""Research-only H07 comparison scaffold; does NOT run or load market data.

Do not connect this to a real-data runner until the preregistration is merged into
main, boundary rules are agreed, and the actual exit simulator is implemented.
No B3 execution or production strategy changes here.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .research import cluster_stats
from .calendar import sessions

VARIANTS = ('E02a', 'E02b', 'E02c')
TIE_ORDER = ('E02c', 'E02b', 'E02a')
KEY = ['ticker', 'signal_date', 'side']
REQUIRED = KEY + ['entry_date', 'entry', 'stop', 'exit_date', 'net_r']


def _validate(trades):
    if not set(REQUIRED) <= set(trades.columns):
        raise ValueError('missing paired-trade fields')
    t=trades[REQUIRED].copy()
    # simulate() attaches an audit DataFrame in attrs. Pandas merge compares
    # attrs dictionaries and cannot reduce a DataFrame equality to one bool.
    # Remove metadata only from this private copy; preserve caller's audit.
    t.attrs = {}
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
    # The nominal period may end on a weekend after its last market close.
    start,end,cutoff=_window(start,end,exit_cutoff)
    c,v=map(_validate,(control,variant))
    for t in (c,v):
        if not t.signal_date.between(start,end).all() or not t.exit_date.le(cutoff).all():
            raise ValueError('trade crosses the specified research boundary')
        candidate=pd.DataFrame({'date':t.signal_date,'state':'READY'})
        eligible,_=purge_candidates(candidate,start=start,end=end,exit_cutoff=cutoff)
        if len(eligible)!=len(t):
            raise ValueError('trade crosses the registered 60-session candidate boundary')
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


# H07 data isolation supplement, registered 2026-12-13. Shared 60-session
# candidate horizon is deliberately identical for E01 and all three variants.
# No data fetching, strategy parameter search, or real experiment entry point.
H07_MAX_SESSIONS = 60


def _session_date(value):
    d = pd.Timestamp(value)
    if pd.isna(d) or d.tzinfo is not None or d != d.normalize():
        raise ValueError('expected a timezone-naive session date')
    return d


def _window(start, end, exit_cutoff):
    start, end, cutoff = map(_session_date, (start, end, exit_cutoff))
    if not start <= end or cutoff < start:
        raise ValueError('invalid H07 date window')
    return start, end, cutoff


def truncate_price_input(frame, *, exit_cutoff):
    """Return an independent prefix before computing indicators or simulating.

    This isolates in-memory rows only; a future data loader must also enforce
    the acquisition boundary and provenance. Truncation cannot undo historical
    provider revisions or future corporate-action adjustments.
    """
    cutoff = _session_date(exit_cutoff)
    idx = frame.index
    if (not isinstance(idx, pd.DatetimeIndex) or idx.tz is not None or
            idx.hasnans or not idx.is_unique or not idx.is_monotonic_increasing or
            not idx.equals(idx.normalize())):
        raise ValueError('invalid price index')
    return frame.loc[idx <= cutoff].copy(deep=True)


def purge_candidates(signals, *, start, end, exit_cutoff):
    """Keep READY signals with all 60 scheduled holding sessions before cutoff.

    The first holding day is the next scheduled session after the signal.
    Eligibility never depends on prices, early exits or observed stock bars.
    Return a candidate frame and one audit row per input signal.
    """
    start, end, cutoff = _window(start, end, exit_cutoff)
    if not {'date', 'state'} <= set(signals.columns):
        raise ValueError('missing signal fields')
    dates = [_session_date(v) for v in signals.date]
    cal = sessions(start, cutoff)
    positions = {d: i for i, d in enumerate(cal)}
    keep, audit = [], []
    for i, (d, state) in enumerate(zip(dates, signals.state)):
        entry, last = pd.NaT, pd.NaT
        if state != 'READY':
            reason = 'NOT_READY'
        elif d < start or d > end:
            reason = 'OUTSIDE_SIGNAL_PERIOD'
        elif d not in positions:
            reason = 'WINDOW_NOT_FULL' if d > cutoff else 'INVALID_SESSION'
        else:
            p = positions[d]
            if p + 1 < len(cal):
                entry = cal[p + 1]
            if p + H07_MAX_SESSIONS < len(cal):
                last = cal[p + H07_MAX_SESSIONS]
                reason = 'ELIGIBLE'
                keep.append(i)
            else:
                reason = 'WINDOW_NOT_FULL'
        audit.append(dict(row=i, date=d, reason=reason, entry_session=entry,
                          horizon_end=last))
    return signals.iloc[keep].copy(), pd.DataFrame(
        audit, columns=['row','date','reason','entry_session','horizon_end'])


def final_evidence(development_normal, development_stress, locked_normal,
                   development_absolute, development_absolute_stress,
                   locked_absolute, locked_absolute_stress):
    """Evaluate the two preregistered statistical tiers, without authorizing use.

    Inputs are summary dictionaries, not evidence of data provenance or a
    valid one-time run. Locked results must be from the selected variant.
    A missing or nonfinite statistic never passes.
    """
    def positive(summary, threshold=None):
        m = summary.get('mean')
        t = summary.get('t')
        return bool(summary.get('n', 0)>0 and m is not None and
                    np.isfinite(m) and m>0 and
                    (threshold is None or (t is not None and
                     np.isfinite(t) and t>=threshold)))
    dev = development_pass(development_normal, development_stress)
    relative = dev and positive(locked_normal, 1.5)
    absolute = (relative and positive(development_absolute, 2.4)
                and positive(locked_absolute, 1.5)
                and positive(development_absolute_stress)
                and positive(locked_absolute_stress))
    return dict(development_relative_pass=dev,
                relative_hypothesis_pass=relative,
                absolute_statistical_pass=absolute,
                production_authorized=False)
