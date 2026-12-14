"""H07 trend exits (research/PREREGISTRATION.md, sections "H07" and "H07 数据隔离与口径补充").

Same B3 entries, four exits: E01 fixed 3R / 20 days (control), E02a close beyond MA10, E02b MA20
(both: no target, 60 days max), E02c fixed 5R / 60 days. Main comparison: per signal entered by
both the control and the variant, delta = variant R - control R, t clustered by entry month.

Isolation (no test-period prices in the development period):
- dev: every price after 2023-12-31 is cut off before simulating;
- a signal counts only if the 60th session after its entry is on or before the period's last
  session (development: 2023-12-29; test: the latest close). Calendar only, never prices.
Nothing here chooses parameters: variants, gates and periods are fixed by the pre-registration.
"""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pandas as pd

from .backtest import simulate
from .h07_protocol import _validate, paired_report
from .calendar import sessions
from .research import COSTS, cluster_stats, summarize
from .strategy import Config

HYPOTHESIS = 'H07'
DEV_START, DEV_END, TEST_START = '2020-01-01', '2023-12-31', '2024-01-01'
HALVES = {'2020-2021': ('2020-01-01', '2021-12-31'), '2022-2023': ('2022-01-01', '2023-12-31')}
MAX_HOLD = 60                       # longest holding period of any variant: sets the purge line for all
CONTROL = 'E01'
VARIANTS = {
    'E01': dict(exit_rule='fixed', reward=3.0, horizon=20, zh='固定 3R 目标，最多 20 天（对照）'),
    'E02a': dict(exit_rule='ma10', reward=3.0, horizon=60, zh='收盘跌破 10 日均线次日开盘走，最多 60 天'),
    'E02b': dict(exit_rule='ma20', reward=3.0, horizon=60, zh='收盘跌破 20 日均线次日开盘走，最多 60 天'),
    'E02c': dict(exit_rule='fixed', reward=5.0, horizon=60, zh='固定 5R 目标，最多 60 天'),
}
SIMPLER_FIRST = ['E02c', 'E02b', 'E02a']   # tie-break when t is equal
GATE = dict(min_delta=0.10, dev_t=2.4, min_n=200, test_t=1.5, test_min_n=30, cost_mult=1.5)  # test_min_n: AGENTS.md rule 4
ISOLATION_MARK = 'H07 数据隔离与口径补充'  # must be on origin/main before a real-data run


def period_bounds(period: str, data_date) -> tuple[pd.Timestamp, pd.Timestamp]:
    """(first signal day, last session whose prices may be used)."""
    data_date = pd.Timestamp(data_date).normalize()
    if period == 'dev':
        start, cap = pd.Timestamp(DEV_START), min(pd.Timestamp(DEV_END), data_date)
    elif period == 'test':
        start, cap = pd.Timestamp(TEST_START), data_date
    else:
        raise ValueError(f'未知期间：{period}')
    cal = sessions(start - pd.Timedelta(days=30), cap)
    if not len(cal) or cal[-1] < start:
        raise ValueError(f'{period} 期间还没有行情（数据截至 {data_date.date()}）')
    return start, cal[-1]


def last_eligible_signal(cal: pd.DatetimeIndex, end: pd.Timestamp):
    """Latest signal day whose entry (next session) plus MAX_HOLD-1 more sessions ends by `end`."""
    pos = int(cal.searchsorted(end, side='right')) - 1 - MAX_HOLD
    return cal[pos] if pos >= 0 else None


def eligible(sig: pd.DataFrame, start, end, cal: pd.DatetimeIndex) -> pd.DataFrame:
    last = last_eligible_signal(cal, end)
    if last is None:
        return sig.iloc[0:0]
    d = pd.to_datetime(sig.date)
    return sig.loc[(d >= start) & (d <= last)]


def run_variant(features: dict, signals: dict, name: str, period: str, data_date,
                cost_mult: float = 1.0, cfg: Config = Config()):
    """Trades of one variant over one period. Returns (trades, unresolved, skipped, window)."""
    v = VARIANTS[name]
    start, end = period_bounds(period, data_date)
    costs = {k: x * cost_mult for k, x in COSTS.items()}
    vcfg = replace(cfg, reward_r=v['reward'])
    parts, unresolved, skipped, n_signals = [], [], {}, 0
    for t, f in features.items():
        f = f.loc[:end]                      # label cutoff: later prices are never read
        if len(f) < 2:
            continue
        cal = sessions(f.index[0], end)
        sig = eligible(signals[t].loc[lambda s: s.state.eq('READY')], start, end, cal)
        n_signals += len(sig)
        tr = simulate(f, sig, vcfg, v['horizon'], start=start, session_index=cal,
                      exit_rule=v['exit_rule'], **costs)
        audit = tr.attrs['audit']
        for a in audit.loc[audit.status.eq('UNRESOLVED')].itertuples():
            unresolved.append(dict(ticker=t, signal_date=str(pd.Timestamp(a.signal_date).date()), side=a.side, reason=a.reason))
        for k, c in audit.loc[audit.status.eq('SKIPPED'), 'reason'].value_counts().items():
            skipped[k] = skipped.get(k, 0) + int(c)
        if len(tr):
            part = tr.assign(ticker=t)
            part.attrs = {}
            parts.append(part)
    trades = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=['ticker', 'signal_date', 'side', 'entry_date', 'net_r', 'days', 'reason'])
    last = last_eligible_signal(sessions(start - pd.Timedelta(days=30), end), end)
    window = dict(first_signal=str(start.date()), last_eligible_signal=None if last is None else str(last.date()),
                  price_cutoff=str(end.date()), eligible_signals=n_signals)
    return trades, unresolved, skipped, window


def own_stats(tr: pd.DataFrame) -> dict:
    """Secondary report for one variant's own sample."""
    if tr.empty:
        return dict(n=0)
    s = summarize(tr)
    x = tr.net_r.sort_values(ascending=False)
    k = max(1, math.ceil(len(x) * 0.05))
    total = float(x.sum())
    s.update(mean_days=float(tr.days.mean()), total_r=total, top5pct_r=float(x.iloc[:k].sum()),
             top5pct_share=float(x.iloc[:k].sum() / total) if total > 0 else None)
    return s


KEY = ['ticker', 'signal_date', 'side']


def paired(control: pd.DataFrame, variant: pd.DataFrame) -> pd.DataFrame:
    """Signals completed by both: delta = variant R - control R (same entry, so only the exit differs)."""
    if control.empty or variant.empty:
        return pd.DataFrame(columns=KEY + ['entry_date', 'delta'])
    m = control[KEY + ['entry_date', 'net_r']].merge(variant[KEY + ['net_r']], on=KEY, suffixes=('_c', '_v'))
    return m.assign(delta=m.net_r_v - m.net_r_c)[KEY + ['entry_date', 'delta']]


def delta_stats(p: pd.DataFrame) -> dict:
    if p.empty:
        return dict(n=0, mean=None, se=None, t=None, ci95=None, clusters=0)
    return cluster_stats(p.delta, pd.to_datetime(p.entry_date).dt.to_period('M').astype(str))


def evaluate(features: dict, signals: dict, period: str, data_date, cfg: Config = Config(),
             names: list | None = None) -> dict:
    """Variants (default all; the locked test period runs only the control and the selected one)
    at 1x and 1.5x costs: own statistics and paired deltas vs the control."""
    names = list(VARIANTS) if names is None else [CONTROL] + [n for n in names if n != CONTROL]
    _check_scope(period, names)
    if len(set(names)) != len(names):
        raise ValueError('repeated H07 variant')
    out = dict(hypothesis=HYPOTHESIS, period=period, variants={})
    runs = {}
    for name in names:
        for mult in (1.0, GATE['cost_mult']):
            runs[name, mult] = run_variant(features, signals, name, period, data_date, mult, cfg)
    out['window'] = runs[CONTROL, 1.0][3]
    for name in names:
        v = VARIANTS[name]
        tr, unres, skipped, _ = runs[name, 1.0]
        tr15, unres15, skipped15, _ = runs[name, GATE['cost_mult']]
        rec = dict(rule=v['zh'], own=own_stats(tr), own_cost15=own_stats(tr15), unresolved=len(unres),
                   unresolved_list=unres[:50], skipped=skipped,
                   unresolved_cost15=len(unres15), skipped_cost15=skipped15)
        if name != CONTROL:
            p = paired(runs[CONTROL, 1.0][0], tr)
            rec['delta'] = delta_stats(p)
            rec['delta_cost15'] = delta_stats(paired(runs[CONTROL, GATE['cost_mult']][0], tr15))
            d = pd.to_datetime(p.signal_date)
            rec['delta_halves'] = {h: delta_stats(p.loc[(d >= a) & (d <= b)]) for h, (a, b) in HALVES.items()} if period == 'dev' else None
            rec['integrity'] = integrity_check(runs[CONTROL, 1.0][0], tr, out['window'], rec['delta'])
            rec['integrity_cost15'] = integrity_check(runs[CONTROL, GATE['cost_mult']][0], tr15, out['window'],
                                                      rec['delta_cost15'])
        out['variants'][name] = rec
    out['decision'] = decide(out)
    return out


def _check_side(trades: pd.DataFrame, window: dict) -> None:
    """One side on its own: valid fields, unique signal keys, inside the signal window and price cutoff."""
    if trades.empty:
        return
    t = _validate(trades)
    if (not t.signal_date.between(pd.Timestamp(window['first_signal']), pd.Timestamp(window['last_eligible_signal'])).all()
            or not t.exit_date.le(pd.Timestamp(window['price_cutoff'])).all()):
        raise ValueError('H07 trade crosses the research boundary')


def integrity_check(control: pd.DataFrame, variant: pd.DataFrame, window: dict, delta: dict) -> dict | None:
    """Independent cross-check with edge.h07_protocol (Codex, PR #12), run for both cost levels: every
    trade must have valid fields and stay inside the signal window and the price cutoff (checked on each
    side alone, even when the other side is empty); every pair must share the entry date, entry price and
    initial stop; both implementations must give the same pair count and mean delta. Raises otherwise."""
    if window.get('last_eligible_signal') is None:
        if len(control) or len(variant):
            raise ValueError('H07 trades exist although no signal is eligible')
        return None
    _check_side(control, window)
    _check_side(variant, window)
    if control.empty or variant.empty:
        if delta.get('n'):
            raise ValueError('H07 两套配对计算结果不一致')
        return dict(control_completed=len(control), variant_completed=len(variant),
                    control_unpaired=len(control), variant_unpaired=len(variant))
    rep = paired_report(control, variant, start=window['first_signal'], end=window['last_eligible_signal'],
                        exit_cutoff=window['price_cutoff'])
    if rep['n'] != delta.get('n') or (rep['n'] and not np.isclose(rep['mean'], delta['mean'], rtol=1e-12, atol=1e-12)):
        raise ValueError('H07 两套配对计算结果不一致')
    return {k: rep[k] for k in ('control_completed', 'variant_completed', 'control_unpaired', 'variant_unpaired')}


def _pos(x):
    return x is not None and x > 0


def _validate_stats(stat):
    n = stat.get('n')
    if type(n) is not int or n < 0:
        raise ValueError('invalid H07 count')
    for k in ('mean', 't'):
        v = stat.get(k)
        if v is None:
            if k == 'mean' and n:
                raise ValueError('missing H07 mean')
            continue
        if not n or type(v) not in (int, float) or not math.isfinite(v):
            raise ValueError('invalid H07 statistic')


def _check_scope(period, names):
    keys = set(names)
    if period == 'dev' and keys == set(VARIANTS):
        return
    if period == 'test' and CONTROL in keys and len(keys) == 2 and keys <= set(VARIANTS):
        return
    raise ValueError('H07 requires the complete development set or one locked comparison')


def decide(res: dict) -> dict:
    """Apply the pre-registered two-level gates. No thresholds are computed from the data."""
    period, rows, passed = res['period'], {}, []
    _check_scope(period, res['variants'])
    _validate_stats(res['variants'][CONTROL]['own'])
    for name, rec in res['variants'].items():
        if name == CONTROL:
            continue
        d, d15, own, own15 = rec['delta'], rec['delta_cost15'], rec['own'], rec['own_cost15']
        for stat in (d, d15, own, own15):
            _validate_stats(stat)
        if period == 'dev':
            for stat in (rec.get('delta_halves') or {}).values():
                _validate_stats(stat)
            halves = rec.get('delta_halves') or {}
            hyp = (d.get('n', 0) >= GATE['min_n'] and d.get('mean') is not None and d['mean'] >= GATE['min_delta']
                   and d.get('t') is not None and d['t'] >= GATE['dev_t']
                   and all(_pos(halves.get(h, {}).get('mean')) for h in HALVES) and _pos(d15.get('mean')))
            sig = (hyp and _pos(own.get('mean')) and own.get('t') is not None and own['t'] >= GATE['dev_t']
                   and _pos(own15.get('mean')))
        else:
            hyp = (d.get('n', 0) >= GATE['test_min_n'] and _pos(d.get('mean'))
                   and d.get('t') is not None and d['t'] >= GATE['test_t'])
            sig = (hyp and own.get('n', 0) >= GATE['test_min_n'] and _pos(own.get('mean'))
                   and own.get('t') is not None and own['t'] >= GATE['test_t'] and _pos(own15.get('mean')))
        rows[name] = dict(hypothesis=bool(hyp), signal=bool(sig))
        if hyp:
            passed.append(name)
    selected = None
    if passed:
        best = max(res['variants'][n]['delta']['t'] for n in passed)
        selected = next(n for n in SIMPLER_FIRST if n in passed and res['variants'][n]['delta']['t'] == best)
    return dict(scope='single_period', period=period, per_variant=rows, passed=passed, selected=selected)


def final_verdict(dev_decision: dict, test_decision: dict, selected: str) -> dict:
    """The pre-registered conclusion needs BOTH periods: "假设成立" = development gate and locked-test gate;
    "可当信号" = development and locked-test absolute gates (each including 1.5x costs). One period alone
    is never a conclusion."""
    if selected not in SIMPLER_FIRST:
        raise ValueError(f'未登记的变体：{selected}')
    if dev_decision.get('selected') != selected:
        raise ValueError('locked variant differs from development selection')
    if (dev_decision.get('period') != 'dev' or test_decision.get('period') != 'test'
            or set(test_decision['per_variant']) != {selected}):
        raise ValueError('incorrect H07 decision scope')
    dv, tv = dev_decision['per_variant'][selected], test_decision['per_variant'][selected]
    hypothesis = dv['hypothesis'] is True and tv['hypothesis'] is True
    return dict(scope='final', variant=selected, hypothesis=hypothesis,
                signal=hypothesis and dv['signal'] is True and tv['signal'] is True,
                parts=dict(dev=dv, test=tv))


def plain_summary(res: dict) -> str:
    """One plain-Chinese paragraph; reports failure as failure."""
    dec, per = res['decision'], res['period']
    label = '开发期（2020–2023）' if per == 'dev' else '锁定检验期（2024 年起）'
    lines = [f'H07 趋势离场 · {label}：']
    for name, rec in res['variants'].items():
        o = rec['own']
        mean = '—' if o.get('mean') is None else f"{o['mean']:+.2f}R"
        t = '—' if o.get('t') is None else f"{o['t']:.1f}"
        s = f"{name}（{rec['rule']}）：{o.get('n', 0)} 笔，平均每笔 {mean}（t {t}）"
        if name != CONTROL:
            d = rec['delta']
            dm = '—' if d.get('mean') is None else f"{d['mean']:+.2f}R"
            dt = '—' if d.get('t') is None else f"{d['t']:.1f}"
            s += f"；同一批进场比对照多赚 {dm}（{d.get('n', 0)} 对，t {dt}）"
            s += '，达到门槛' if dec['per_variant'][name]['hypothesis'] else '，未达门槛'
        lines.append('- ' + s)
    fin = res.get('final')
    if per == 'test' and fin:
        name = fin['variant']
        if fin['hypothesis']:
            lines.append(f"最终结论：{name} 在开发期和锁定检验期都通过，“趋势离场改善结果”这个假设成立。"
                         + ('而且策略本身扣成本后两期都赚钱，达到“可当信号”的门槛。' if fin['signal']
                            else '但策略本身扣成本后还谈不上赚钱，手机版继续写“只能当观察工具”。'))
        else:
            lines.append(f"最终结论：{name} 在锁定检验期没有通过（样本不足 {GATE['test_min_n']} 对也算没通过），假设不成立。")
    elif dec['selected']:
        lines.append(f"本期结论：{dec['selected']} 通过开发期“假设成立”门槛，可以按预注册跑一次锁定检验期。这还不是最终结论。")
    else:
        most = max((rec['delta'].get('n', 0) for n, rec in res['variants'].items() if n != CONTROL), default=0)
        if per == 'dev' and most < GATE['min_n']:
            lines.append(f"结论：能配对比较的交易最多只有 {most} 对，不到预注册要求的 {GATE['min_n']} 对，按规则判为未通过。"
                         '这只说明样本不够，不等于证明趋势离场没用。按规则不跑锁定检验期。')
        else:
            lines.append('结论：没有变体通过预注册门槛——在 B3 的进场上，换成这几种离场方式没有可靠的改善。'
                         + ('按规则不跑锁定检验期。' if per == 'dev' else ''))
    return '\n'.join(lines)
