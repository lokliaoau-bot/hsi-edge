"""Pooled research statistics shared by research/pooled_backtest.py and build_site.py.

Question answered: do READY signals beat random entries in the same stock, same side, same
realized stop % at the fill, same target R, same horizon and same costs? The random control keeps
the payoff shape fixed and removes only the signal's timing.

Limits: current constituents applied to past data (survivorship bias); single-stock,
non-overlapping trades (not a portfolio); cross-stock trades overlap in time, so standard
errors cluster by entry month.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from .backtest import simulate
from .calendar import sessions
from .strategy import Config

COSTS = dict(fee_bps=15.0, slippage_bps=10.0, annual_carry=0.05)
CAVEATS = ['用今天的成分股回推 2020 年起的历史，有幸存者偏差（今天还在指数里的股票过去大多表现不差）',
           '单只股票、不重叠的交易，不是组合收益，没有资金曲线和最大回撤',
           '不同股票的交易在时间上重叠，所以 t 值按进场月份聚类计算；95% 区间为正态近似，不等于样本外验证',
           '全池回测仅包含今天成功扫描的股票，历史样本会受今天的数据可用性影响',
           '零成本组独立重新执行，滑点可改变成交资格及风险距离，不能把两组均值差直接称为手续费',
           '随机对照使用全历史可选日期且只统计完成交易，属于探索性对照，并非预注册的 H01 匹配实验']


def cluster_stats(values: pd.Series, clusters: pd.Series) -> dict:
    """Mean with a cluster-robust standard error.

    With fewer than two clusters there is no between-cluster variance to estimate, and a standard
    error that is zero up to rounding is not evidence: in both cases se, t and ci95 are None."""
    x = np.asarray(values, float)
    n = len(x)
    k = int(pd.Series(clusters).nunique())
    m = float(x.mean()) if n else None
    none = dict(n=n, mean=m, se=None, t=None, ci95=None, clusters=k)
    if n < 2 or k < 2:
        return none
    g = pd.Series(x - m).groupby(np.asarray(clusters)).sum().to_numpy()
    se = float(np.sqrt((g ** 2).sum() * len(g) / (len(g) - 1)) / n)
    if not np.isfinite(se) or se <= 1e-12 * max(1.0, abs(m)):
        return none
    return dict(n=n, mean=m, se=se, t=m / se, ci95=[m - 1.96 * se, m + 1.96 * se], clusters=k)


def summarize(tr: pd.DataFrame) -> dict:
    if tr.empty:
        return dict(n=0)
    s = cluster_stats(tr.net_r, tr.entry_date.dt.to_period('M').astype(str))
    loss = -tr.net_r[tr.net_r < 0].sum()
    s.update(win_rate=float((tr.net_r > 0).mean()), median_r=float(tr.net_r.median()),
             profit_factor=float(tr.net_r[tr.net_r > 0].sum() / loss) if loss else None,
             exits=tr.reason.value_counts().to_dict() if 'reason' in tr else None)
    return s


def all_trades(scan, horizon: int, cfg: Config, *, audit_counts=None, **costs):
    """Run simulate() for every covered stock; return (trades, unresolved, skipped counts)."""
    costs = {**COSTS, **costs}
    parts, unresolved, skipped = [], 0, {}
    pending = 0
    for t, f in scan.features.items():
        tr = simulate(f, scan.signals[t], cfg, horizon, **costs)
        audit = tr.attrs['audit']
        unresolved += int(audit.status.eq('UNRESOLVED').sum())
        pending += int(audit.status.eq('PENDING').sum())
        for k, v in audit.loc[audit.status.eq('SKIPPED'), 'reason'].value_counts().items():
            skipped[k] = skipped.get(k, 0) + int(v)
        if len(tr):
            part = tr.assign(ticker=t)
            part.attrs = {}  # the audit DataFrame in attrs breaks pd.concat
            parts.append(part)
    trades = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    if audit_counts is not None:
        audit_counts.update(pending=pending, ready=len(trades)+unresolved+pending+sum(skipped.values()))
    return trades, unresolved, skipped


def control_signal(f: pd.DataFrame, cal: pd.DatetimeIndex, d, side_label: str, stop_pct: float,
                   slippage_bps: float = COSTS['slippage_bps']):
    """A random-entry READY signal on day d whose stop sits `stop_pct` from the control's own fill
    (next session open plus slippage, exactly as simulate() fills), so the realized stop %, the
    target R and the costs match the real trade and only the timing differs.
    The control is a research comparison, not a tradable rule, so placing the stop from the known
    next open is allowed. None when there is no next-session bar to fill on."""
    side = 1 if side_label == 'LONG' else -1
    j = int(cal.searchsorted(d)) + 1
    if j >= len(cal) or cal[j] not in f.index:
        return None
    entry = float(f.at[cal[j], 'open']) * (1 + side * slippage_bps / 10000)
    return pd.DataFrame([dict(date=d, side=side_label, score=0, state='READY', close=float(f.at[d, 'close']),
                              stop=entry * (1 - side * stop_pct))])


def random_control(scan, trades: pd.DataFrame, horizon: int, cfg: Config, reps: int, seed: int) -> pd.DataFrame:
    """For each real trade: `reps` random entry days in the same stock, same side and realized stop %.
    A trade whose stock has no room for a random entry (short history, early exit) gets no control
    rows; pooled() reports how many, instead of failing the whole build."""
    rng = np.random.default_rng(seed)
    rows, cal_cache = [], {}
    for tr in trades.itertuples():
        f = scan.features[tr.ticker]
        cal = cal_cache.setdefault(tr.ticker, sessions(f.index[0], f.index[-1]))
        side = 1 if tr.side == 'LONG' else -1
        stop_pct = side * (tr.entry - tr.stop) / tr.entry
        pool = f.index[60:-horizon - 1]
        if len(pool) == 0:
            continue
        got = 0
        for _ in range(reps * 3):
            if got >= reps:
                break
            sig = control_signal(f, cal, pool[rng.integers(len(pool))], tr.side, stop_pct)
            if sig is None:
                continue
            out = simulate(f, sig, cfg, horizon, session_index=cal, **COSTS)
            if len(out):
                rows.append(dict(trade_id=tr.Index, ticker=tr.ticker, side=tr.side,
                                 entry_date=out.entry_date.iloc[0], net_r=float(out.net_r.iloc[0])))
                got += 1
    return pd.DataFrame(rows)


def pooled(scan, horizon: int, reward: float, reps: int = 20, cfg: Config = Config()) -> dict:
    cfg = replace(cfg, reward_r=reward)
    audit = {}
    trades, unresolved, skipped = all_trades(scan, horizon, cfg, audit_counts=audit)
    res = dict(horizon=horizon, reward=reward, all=summarize(trades), unresolved=unresolved, skipped=skipped, **audit)
    if trades.empty:
        return res
    gross, _, _ = all_trades(scan, horizon, cfg, fee_bps=0.0, slippage_bps=0.0, annual_carry=0.0)
    res['gross'] = summarize(gross)  # independent zero-cost replay; not a same-trade cost attribution
    res['long'] = summarize(trades[trades.side == 'LONG'])
    res['short'] = summarize(trades[trades.side == 'SHORT'])
    res['by_year'] = {str(y): summarize(g) for y, g in trades.groupby(trades.entry_date.dt.year)}
    if reps > 0:
        ctrl = random_control(scan, trades, horizon, cfg, reps, seed=horizon * 10 + int(reward))
        res['random_control_missing'] = len(trades)
        res['random_control_requested'] = len(trades) * reps
        res['random_control_completed'] = len(ctrl)
        if not ctrl.empty:
            res['random_control'] = summarize(ctrl)
            paired = trades.net_r - ctrl.groupby('trade_id').net_r.mean().reindex(trades.index)
            ok = paired.notna()
            res['random_control_missing'] = int((~ok).sum())   # trades with no room for a random entry
            res['signal_minus_random'] = cluster_stats(paired[ok], trades.entry_date[ok].dt.to_period('M').astype(str))
    return res


def verdict(res: dict) -> dict:
    """Plain-language reading of one pooled result. Thresholds fixed here, before any new data."""
    a, gap = res.get('all', {}), res.get('signal_minus_random', {})
    n, mean, t = a.get('n', 0), a.get('mean'), a.get('t')
    gt = gap.get('t')
    if not n or mean is None:
        return dict(level='none', text='历史上没有完成的交易，无法评估。')
    if n < 30:
        return dict(level='none', text=f'只有 {n} 笔历史交易，样本太少，不下结论。')
    if t is None:
        k = a.get('clusters') or 0
        reason = '独立的月份太少' if k < 2 else '无法得到有效的聚类标准误'
        return dict(level='none', text=f'{n} 笔交易分布在 {k} 个月里，{reason}，不下结论（平均每笔 {mean:+.2f} 倍风险）。')
    # Apply the existing minimum sample rule to the paired comparison, not just all trades.
    paired_n = gap.get('n', 0)
    if gt is not None and paired_n < 30:
        return dict(level='none', text=f'历史上平均每笔 {mean:+.2f} 倍风险；只有 {paired_n}/{n} 笔交易具有有效随机对照，配对样本太少，不下择时结论。')
    beats_random = gt is not None and gt >= 2
    profitable = t is not None and t >= 2 and mean > 0
    if profitable and beats_random:
        return dict(level='good', text=f'历史上平均每笔赚 {mean:+.2f} 倍风险，且在 {paired_n}/{n} 笔有效配对中明显好于随机进场（t={gt:.1f}）。注意幸存者偏差。')
    if beats_random:
        return dict(level='mixed', text=f'在 {paired_n}/{n} 笔有效配对中择时比随机进场好（t={gt:.1f}），但扣成本后平均每笔 {mean:+.2f} 倍风险，尚无可靠盈利证据。')
    loses = t is not None and t <= -2
    if gt is not None:
        comparison = '明显差于随机进场' if gt <= -2 else '与随机进场没有可靠差别'
        return dict(level='bad' if loses or gt <= -2 else 'none',
                    text=f'历史上平均每笔 {mean:+.2f} 倍风险' + ('（明显亏钱）' if loses else '') +
                         f'；在 {paired_n}/{n} 笔有效配对中{comparison}（差 {gap.get("mean", 0):+.2f}，t={gt:.1f}）。目前只能当观察工具，不能当买卖信号。')
    return dict(level='bad' if loses else 'none',
                text=f'历史上平均每笔 {mean:+.2f} 倍风险，随机对照不足以给出可靠检验结果。')
