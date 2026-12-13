"""Synthetic-only H07 development report; no live data or trial ledger access."""
import math

import pandas as pd

from .backtest import COLS
from .h07_exits import POLICIES, simulate_h07_demo
from .h07_protocol import VARIANTS, paired_report, select_variant
from .research import summarize

DEVELOPMENT = dict(start='2020-01-01', end='2023-12-31', exit_cutoff='2023-12-29')


def _summarize_policy(trades, execution_audit, candidate_audit):
    """Report closed-trade statistics, with separate counts of omitted outcomes."""
    result = summarize(trades)
    n = len(trades)
    result.update(
        median_r=float(trades.net_r.median()) if n else None,
        mean_calendar_days=float(trades.days.mean()) if n else None,
        win_rate=float(trades.net_r.gt(0).mean()) if n else None,
        top_5pct_n=math.ceil(n*.05),
        top_5pct_share=None,
        total_net_r=float(trades.net_r.sum()) if n else None,
        candidate_counts=candidate_audit.reason.value_counts().to_dict(),
        execution_counts=execution_audit.status.value_counts().to_dict(),
        execution_reasons=execution_audit.reason.value_counts().to_dict(),
    )
    # When total net R <= 0, a positive-contribution share of net profit is
    # undefined; do not manufacture a percentage from a losing sample.
    total = result['total_net_r']
    if total is not None and total > 0:
        result['top_5pct_share'] = float(
            trades.net_r.nlargest(result['top_5pct_n']).sum()/total)
    eligible = result['candidate_counts'].get('ELIGIBLE', 0)
    if len(execution_audit) != eligible or result['execution_counts'].get('CLOSED', 0) != n:
        raise ValueError('H07 execution audit does not reconcile')
    return result


def _policy(fixtures, variant, stress):
    trade_parts, exec_parts, candidate_parts = [], [], []
    for ticker, (frame, signals) in sorted(fixtures.items()):
        trades, candidate = simulate_h07_demo(frame, signals, variant=variant,
                                              stress=stress, **DEVELOPMENT)
        execution = trades.attrs['audit'].copy()
        # Strip DataFrame-valued metadata from concat inputs, not original results.
        part = trades.assign(ticker=ticker)
        part.attrs = {}
        trade_parts.append(part)
        exec_parts.append(execution.assign(ticker=ticker))
        candidate_parts.append(candidate.assign(ticker=ticker))
    closed = pd.concat(trade_parts, ignore_index=True)
    execution = pd.concat(exec_parts, ignore_index=True)
    candidate = pd.concat(candidate_parts, ignore_index=True)
    if closed.empty:
        # Empty merge keys still need datetime dtypes in the comparison layer.
        closed = pd.DataFrame(columns=COLS+['ticker'])
    return closed, execution, candidate


def development_demo(fixtures):
    """Run all four registered policies at normal and stressed costs on fixtures.

    Returns synthetic diagnostics and a hypothetical selection only. Does not
    open a locked-period runner, write TRIALS.csv, or authorize trading.
    """
    if not fixtures or any(not isinstance(t, str) or not t.strip() for t in fixtures):
        raise ValueError('nonempty synthetic fixture mapping required')
    if any(frame.attrs.get('data_mode') != 'synthetic' for frame,_ in fixtures.values()):
        raise ValueError('all H07 fixtures must be explicitly synthetic')
    report = dict(data_mode='synthetic', hypothesis='H07', period='development_demo',
                  window=DEVELOPMENT.copy(), results={}, hypothetical_selection=None,
                  real_experiment_authorized=False)
    comparisons = {v: [] for v in VARIANTS}
    reference = None
    for label, stress in [('normal', False), ('stress_1_5x', True)]:
        groups = {v:_policy(fixtures,v,stress) for v in POLICIES}
        control = groups['E01'][0]
        section = {}
        for variant,(trades,execution,candidates) in groups.items():
            # Every policy and cost case must start with identical candidate audit.
            if reference is None:
                reference = candidates.copy()
            elif not reference.equals(candidates):
                raise ValueError('H07 policies received different candidate sets')
            item = _summarize_policy(trades,execution,candidates)
            if variant in VARIANTS:
                comparison = paired_report(control,trades,**DEVELOPMENT)
                item['paired_vs_E01'] = comparison
                comparisons[variant].append(comparison)
            section[variant] = item
        report['results'][label] = section
    report['hypothetical_selection'] = select_variant(comparisons)
    return report
