"""B3 audit sidecar. No orders, I/O, model fitting, threshold selection or gate changes.

The feature input must already have been built from a bounded price snapshot.
Never merge outcomes into the feature table. See docs/ACCURACY.md.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .calendar import sessions
from .research import cluster_stats, reconcile  # re-export for v1.1 callers
from .strategy import Config, STRATEGY_VERSION


def _complete(window, expected):
    if not window.index.equals(expected):
        return False
    values = window[['open', 'high', 'low', 'close', 'volume']].to_numpy(dtype=float, na_value=np.nan)
    if not np.isfinite(values).all() or not (values > 0).all():
        return False
    if (window.high < window[['open', 'close', 'low']].max(axis=1)).any() or (
            window.low > window[['open', 'close', 'high']].min(axis=1)).any():
        return False
    return not any(col in window and (window[col].isna().any() or window[col].any())
                   for col in ('est_bar', 'est_uncertain', 'open_unknown'))


def explain_setup(ticker, frame, signal, cfg=Config()):
    """Report conflicts at the signal close. Strict windows are audit-only, not S01.

    One stable identity per B3 breakout and side. The full signal key adds date.
    Pullback phase here is a diagnostic proxy from the prior directional extreme
    to the day before confirmation. It is NOT proof of a first touch.
    """
    b, c = pd.Timestamp(signal.break_date), pd.Timestamp(signal.date)
    side = {'LONG': 1, 'SHORT': -1}[signal.side]
    if not ticker or pd.isna(b) or pd.isna(c) or b > c:
        raise ValueError('invalid identity')
    f = frame.loc[frame.index <= c]
    if not f.index.is_monotonic_increasing or not f.index.is_unique or b not in f.index or c not in f.index:
        raise ValueError('invalid as-of history')
    if cfg != Config():
        raise ValueError('diagnostics require the registered B3 defaults')
    ident = f'{STRATEGY_VERSION}/{ticker}/{signal.side}/{b.date()}'
    evidence = dict(setup_id=ident, asof=str(c.date()), evidence_status='UNKNOWN',
                    b3_quiet=None, phase_quiet=None, ma_hits=None, stop_driver=None,
                    rs_conflict=None, reason=None)
    if signal.state not in ('READY','WATCH'):
        raise ValueError('expected a B3 candidate')
    cal = sessions(f.index[0], c)
    if b not in cal or c not in cal or cal.get_loc(b) < 20 or len(cal) < 61:
        return dict(evidence, reason='SHORT_HISTORY')
    needed_start = min(cal[-61], cal[cal.get_loc(b)-20])
    if not _complete(f.loc[needed_start:c], cal[cal >= needed_start]):
        return dict(evidence, reason='UNCERTAIN_BARS')
    if cal.get_loc(c) - cal.get_loc(b) < 3:
        return dict(evidence, reason='WAITING_PULLBACK')
    if cal.get_loc(c) - cal.get_loc(b) > cfg.max_age:
        return dict(evidence, reason='STALE_SETUP')
    r = f.loc[c]
    needed = ['atr', 'rs20', 'ma10', 'ma20', 'ema20']
    if not np.isfinite(r[needed].to_numpy(dtype=float, na_value=np.nan)).all() or r.atr <= 0:
        return dict(evidence, reason='UNKNOWN_FEATURE')
    anchor = f.at[b, 'prev_high' if side == 1 else 'prev_low']
    if pd.isna(anchor) or not np.isfinite(anchor) or not np.isclose(anchor, signal.anchor, rtol=1e-12, atol=1e-12):
        raise ValueError('anchor mismatch')
    pre = f.loc[:b].iloc[-21:-1]
    path = f.loc[b:c]
    extreme = path.high.iloc[:-1].idxmax() if side == 1 else path.low.iloc[:-1].idxmin()
    advance = path.loc[:extreme]
    pullback = path.loc[extreme:].iloc[1:-1]
    b3_quiet = path.volume.tail(3).mean() <= cfg.pullback_volume_ratio * path.volume.iloc[0]
    # The last bar is excluded from the diagnostic volume comparison.
    baseline = float(pre.volume.median())
    phase = None if pullback.empty else bool(
        pullback.volume.median() <= min(cfg.pullback_volume_ratio * advance.volume.median(), baseline))
    hit = [n for n in ('ma10','ma20','ema20') if abs(r.close-r[n]) <= cfg.zone_atr*r.atr]
    terms = dict(extreme=path.low.iloc[1:].min() if side == 1 else path.high.iloc[1:].max(),
                 anchor=anchor, ma20=r.ma20, ema20=r.ema20)
    bound = (min if side == 1 else max)(terms.values())
    drivers = sorted(k for k,v in terms.items() if v == bound)
    if not np.isclose(signal.stop, bound-side*.25*r.atr, rtol=1e-12, atol=1e-12):
        raise ValueError('stop mismatch')
    absolute = r.close / f.close.iloc[-21] - 1
    return dict(evidence, evidence_status='OBSERVED', b3_quiet=bool(b3_quiet), phase_quiet=phase,
                phase_days=len(pullback), extreme_date=str(extreme.date()),
                ma_hits=hit, stop_driver=drivers,
                unmatched_ma_driver=all(d in ('ma20','ema20') and d not in hit for d in drivers),
                rs_conflict=bool(side*r.rs20 > 0 and side*absolute <= 0),
                negative_or_flat_absolute=bool(side*absolute <= 0),
                absolute_20=float(absolute), pre_volume=baseline)


def quality_report(trades, unresolved=0):
    """Net-R and observed win share. Bounds apply to the win share of entered orders only."""
    if type(unresolved) is not int or unresolved < 0:
        raise ValueError('invalid unresolved count')
    cols = ['ticker','signal_date','side','entry_date','exit_date','net_r']
    f = trades[cols].copy()
    for k in ('signal_date','entry_date','exit_date'):
        f[k] = pd.to_datetime(f[k], errors='raise')
        if f[k].dt.tz is not None or not f[k].eq(f[k].dt.normalize()).all():
            raise ValueError('invalid session date')
    if (f.isna().any().any() or f.duplicated(cols[:3]).any() or not f.side.isin(['LONG','SHORT']).all()
            or not (f.entry_date > f.signal_date).all() or not (f.exit_date >= f.entry_date).all()):
        raise ValueError('invalid completed trade')
    x = pd.to_numeric(f.net_r, errors='raise').astype(float)
    n, total = len(x), len(x) + unresolved
    month = f.entry_date.dt.to_period('M').astype(str)
    stats = cluster_stats(x, month)
    wins = int((x > 0).sum())
    # Delete each whole entry month, not each stock separately.
    by_month = x.groupby(month).agg(['sum','size'])
    other = (x.sum()-by_month['sum'])/(n-by_month['size']) if len(by_month)>1 else None
    return dict(completed=n, unresolved=unresolved, wins=wins, losses=int((x < 0).sum()),
                flat=int((x == 0).sum()), win_fraction=wins/n if n else None,
                win_fraction_bounds=[wins/total,(wins+unresolved)/total] if total else None,
                net_r=stats, median_r=float(x.median()) if n else None,
                worst_r=float(x.min()) if n else None,
                worst_leave_one_month_mean=float(other.min()) if other is not None else None,
                mean_without_best=float((x.sum()-x.max())/(n-1)) if n>1 else None,
                mean_scope='closed_only', sample_below_30=n<30, verified_signal=False)


def blind_agreement(cases, labels, predictions):
    """Evaluate a precommitted case universe, including negatives and abstentions.

    Two independent blind reviews per case. Missing predictions cannot disappear
    from the denominator. This cannot establish that a reviewer actually was blind.
    """
    def index(table, cols):
        if set(table.columns) != set(cols) or not table.columns.is_unique:
            raise ValueError('unexpected columns in blind evaluation')
        if (table.isna().any().any() or table.case_id.duplicated().any() or
                any(not isinstance(v,str) or not v.strip() for v in table.case_id)):
            raise ValueError('missing or duplicate case')
        return table.set_index('case_id')

    base = index(cases, ['case_id','ticker','asof','side'])
    truth = index(labels, ['case_id','review_a','review_b'])
    pred = index(predictions, ['case_id','call'])
    if base.empty or set(base.index)!=set(truth.index) or set(base.index)!=set(pred.index):
        raise ValueError('case universe mismatch')
    if (not base.side.isin(['LONG','SHORT']).all() or
            any(not isinstance(t,str) or not t.strip() for t in base.ticker)):
        raise ValueError('invalid snapshot identity')
    base['asof'] = pd.to_datetime(base['asof'],errors='raise')
    if (base['asof'].dt.tz is not None or not base['asof'].eq(base['asof'].dt.normalize()).all()
            or base.duplicated().any()):
        raise ValueError('invalid or repeated observation')
    allowed = ['YES','NO','UNKNOWN']
    if not truth.isin(allowed).all().all() or not pred.call.isin(allowed).all():
        raise ValueError('label must be YES, NO or UNKNOWN')
    f = base.join(truth).join(pred)
    unknown = f.review_a.eq('UNKNOWN') | f.review_b.eq('UNKNOWN')
    split = ~unknown & f.review_a.ne(f.review_b)
    g = f.loc[~unknown & ~split]
    pos, yes, no = g.review_a.eq('YES'), g.call.eq('YES'), g.call.eq('NO')
    tp, fp = int((pos & yes).sum()), int((~pos & yes).sum())
    tn, fn = int((~pos & no).sum()), int((pos & no).sum())
    classified = tp+fp+tn+fn

    def ratio(num,den):
        return num / den if den else None

    # Cohen's kappa among pairs with two definite votes; keep disagreement in this set.
    both = f.loc[~unknown]
    po = ratio(len(g), len(both))
    kappa = None
    if len(both):
        pa, pb = float(both.review_a.eq('YES').mean()), float(both.review_b.eq('YES').mean())
        pe = pa * pb + (1-pa) * (1-pb)
        if pe < 1.:
            kappa = (po-pe)/(1-pe)
    total_yes = int(f.call.eq('YES').sum())
    unscored = total_yes - tp - fp
    return dict(reviewer_known=len(both), reviewer_agreement=po, reviewer_kappa=kappa,
                precision_all_yes_bounds=[tp/total_yes, (tp+unscored)/total_yes] if total_yes else None,
                cases=len(f), reviewer_unknown=int(unknown.sum()), disagreement=int(split.sum()),
                agreed=len(g), abstained=len(g)-classified, tp=tp, fp=fp, tn=tn, fn=fn,
                precision=ratio(tp,tp+fp), recall_including_abstentions=ratio(tp,int(pos.sum())),
                prediction_coverage=ratio(classified,len(g)),
                precision_unscored_yes=unscored,
                accuracy_on_classified=ratio(tp+tn,classified))
