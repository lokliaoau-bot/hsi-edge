"""Run with python -m research.accuracy_demo. Synthetic only, no persistent state."""
from collections import Counter
import json
import pandas as pd

from edge.accuracy import explain_setup, quality_report, reconcile
from edge.backtest import simulate
from edge.scanner import scan_market
from edge.strategy import STRATEGY_VERSION


def run():
    scan = scan_market('demo')
    if scan.errors or len(scan.features) != len(scan.requested):
        raise ValueError('demo scan incomplete')
    flow, flags, scores = Counter(), Counter(), Counter()
    details, completed = [], []
    skips, side_counts = Counter(), Counter()
    score_misses = Counter()
    for ticker, f in scan.features.items():
        sig = scan.signals[ticker]
        tr = simulate(f,sig)
        flow.update(reconcile(sig,tr))
        audit = tr.attrs['audit']
        skips.update(audit.loc[audit.status.eq('SKIPPED'), 'reason'])
        if len(tr):
            part = tr.assign(ticker=ticker)
            part.attrs.clear()
            completed.append(part)
        for s in sig.itertuples():
            if s.state != 'READY':
                if s.score >= 70:
                    flags['watch_despite_score_ge_70'] += 1
                    score_misses.update(s.failed_gates.split('; '))
                continue
            side_counts[s.side] += 1
            scores[int(s.score)] += 1
            d = explain_setup(ticker,f,s)
            details.append(d)
            flags[d['evidence_status']] += 1
            if d['phase_quiet'] is None:
                flags['phase_unknown'] += 1
            elif not d['phase_quiet']:
                flags['phase_not_quiet'] += 1
            else:
                flags['phase_quiet'] += 1
            for k in ('rs_conflict','unmatched_ma_driver'):
                if d.get(k):
                    flags[k] += 1
    if not completed:
        raise ValueError('no completed fixture trades')
    closed = pd.concat(completed,ignore_index=True)
    return dict(mode='demo', version=STRATEGY_VERSION, date=str(scan.date.date()), covered=len(scan.features),
                ready_rows=len(details), unique_setups=len({d['setup_id'] for d in details}),
                scores=dict(scores), flags=dict(flags), execution=dict(flow),
                skips=dict(skips), watch_flags=dict(score_misses), ready_by_side=dict(side_counts),
                completed_by_side={side:len(g) for side,g in closed.groupby('side')},
                outcomes=quality_report(closed,flow['UNRESOLVED']),
                examples=details[:3])


if __name__ == '__main__':
    print(json.dumps(run(),ensure_ascii=False,indent=2,sort_keys=True,allow_nan=False))
