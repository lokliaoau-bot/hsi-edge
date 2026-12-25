"""Pooled research statistics shared by research/pooled_backtest.py and build_site.py.

Question answered: do READY signals beat random entries in the same stock, same side, same
realized stop % at the fill, same target R, same horizon and same costs? Control dates need not share
market conditions. Conditioning on completion and repeated draws can bias the comparison.

Limits: current constituents applied to past data (survivorship bias); single-stock,
non-overlapping trades (not a portfolio); cross-stock trades overlap in time, so standard
errors cluster by entry month.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
import hashlib
import json
from numbers import Integral, Real

import numpy as np
import pandas as pd

from .backtest import run_order, session_bars, simulate
from .calendar import sessions
from .strategy import Config

COSTS = dict(fee_bps=15.0, slippage_bps=10.0, annual_carry=0.05)
CAVEATS = ['用今天的成分股回推 2020 年起的历史，有幸存者偏差（今天还在指数里的股票过去大多表现不差）：做多的成绩会偏好看，做空的会偏难看，所以两边不能直接比',
           '单只股票、不重叠的交易，不是组合收益，没有资金曲线和最大回撤',
           '不同股票的交易在时间上重叠，所以 t 值按进场月份聚类计算；95% 区间为正态近似，不等于样本外验证',
           '全池回测仅包含今天成功扫描的股票，历史样本会受今天的数据可用性影响',
           '零成本组独立重新执行，滑点可改变成交资格及风险距离，不能把两组均值差直接称为手续费',
           '随机对照在全历史有放回抽样，只统计完成交易，重复抽样不能增加独立样本，属于探索性对照，并非预注册的 H01 匹配实验',
           '11 项条件里有 2 项（结构没有破坏、总分）按现在的算法不会单独挡住信号，真正起作用的是 9 项；分数高低也不代表后来涨得多',
           '用美元派息的股票（例如汇丰、网易、新东方），Yahoo 没有把分红换算成港元，历史价格的分红调整偏小']


def cluster_stats(values: pd.Series, clusters: pd.Series) -> dict:
    """Mean with a cluster-robust standard error.

    With fewer than two clusters there is no between-cluster variance to estimate, and a standard
    error that is zero up to rounding is not evidence: in both cases se, t and ci95 are None."""
    if isinstance(values, pd.Series) and isinstance(clusters, pd.Series) and not values.index.equals(clusters.index):
        raise ValueError('cluster labels are not aligned to observations')
    x = np.asarray(values, float)
    labels = pd.Series(clusters)
    if (x.ndim != 1 or len(x) != len(labels) or not np.isfinite(x).all()
            or labels.isna().any() or labels.astype(str).str.strip().isin(['', 'NaT', 'nan']).any()):
        raise ValueError('invalid observations or missing cluster labels')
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


def reconcile(ready, trades):
    """Bind one simulate() audit to one ticker. Refuse silent attrition and orphan exits."""
    audit = trades.attrs['audit']
    source = ready.loc[ready.state.eq('READY')]

    def keyed(dates, sides, values):
        table = dict(zip(zip(dates, sides), values))
        if len(table) != len(dates) or any(pd.isna(d) or pd.isna(s) for d, s in table):
            raise ValueError('missing or duplicate signal')
        return table

    signals = keyed(source.date, source.side, source.side)
    logged = keyed(audit.signal_date, audit.side, zip(audit.status, audit.entry_date))
    filled = keyed(trades.signal_date, trades.side, trades.entry_date)
    closed = {key: entry for key, (status, entry) in logged.items() if status == 'CLOSED'}
    if (signals.keys() != logged.keys() or closed.keys() != filled.keys()
            or not audit.status.isin(['CLOSED','UNRESOLVED','SKIPPED','PENDING']).all()):
        raise ValueError('execution ledger mismatch')
    if any(pd.isna(entry) or entry != closed[key] for key, entry in filled.items()):
        raise ValueError('entry mismatch')
    return Counter(audit.status)


def all_trades(scan, horizon: int, cfg: Config, *, audit_counts=None, runs=None, **costs):
    """Run simulate() for every covered stock; return (trades, unresolved, skipped counts).
    `runs`: a dict that receives each stock's simulate() result, for a page that shows the same trades one by one."""
    costs = {**COSTS, **costs}
    parts, unresolved, skipped = [], 0, {}
    pending = ready = 0
    for t, f in scan.features.items():
        tr = simulate(f, scan.signals[t], cfg, horizon, **costs)
        audit = tr.attrs['audit']
        if len(audit) != scan.signals[t].state.eq('READY').sum() or audit.reason.isna().any():
            raise ValueError(f'{t}: READY audit does not reconcile')
        counts = reconcile(scan.signals[t], tr)
        if runs is not None:
            runs[t] = tr
        ready += len(audit)
        unresolved += counts['UNRESOLVED']
        pending += counts['PENDING']
        if counts['SKIPPED']:
            for k, v in audit.loc[audit.status.eq('SKIPPED'), 'reason'].value_counts().items():
                skipped[k] = skipped.get(k, 0) + int(v)
        if len(tr):
            parts.append(pd.DataFrame(tr).assign(ticker=t))      # without attrs: the audit table in them breaks pd.concat
    trades = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    if audit_counts is not None:
        audit_counts.update(pending=pending, ready=ready)
    return trades, unresolved, skipped


def control_signal(bar_at, j: int, side: int, stop_pct: float, slippage_bps: float = COSTS['slippage_bps']):
    """(close, stop) of a random entry filled on session j, whose stop sits `stop_pct` from the control's
    own fill (that open plus slippage, exactly as run_order() fills), so the realized stop %, the
    target R and the costs match the real trade and only the timing differs.
    The control is a research comparison, not a tradable rule, so placing the stop from the known
    next open is allowed. None when there is no next-session bar to fill on."""
    bar = bar_at(j)
    if bar is None:
        return None
    entry = float(bar['open']) * (1 + side * slippage_bps / 10000)
    return float(bar_at(j - 1)['close']), entry * (1 - side * stop_pct)


CONTROL_VERSION = 'exploratory-calendar-v2'


def _count(n):
    return isinstance(n, Integral) and not isinstance(n, bool) and n >= 0


def _draw_stream(seed, tr):
    # No hash() salt, row index, unrelated symbol or process-local state.
    key = [CONTROL_VERSION, int(seed), str(tr.ticker), pd.Timestamp(tr.signal_date).isoformat(), tr.side]
    digest = hashlib.sha256(json.dumps(key, separators=(',', ':')).encode()).digest()
    return np.random.default_rng(int.from_bytes(digest[:16], 'big'))


def random_control(scan, trades: pd.DataFrame, horizon: int, cfg: Config, reps: int, seed: int) -> pd.DataFrame:
    """Exploratory, date-unmatched draws with replacement, conditional on a completed fill.
    A full horizon includes the entry session. Record failures and repeated dates explicitly.
    This is neither an executable control nor the H01/S01 test.
    """
    if not all(map(_count, (reps, seed, horizon))) or not horizon:
        raise ValueError('invalid repetitions, seed or horizon')
    if not trades.empty and (not trades.index.is_unique or trades.index.hasnans or
            trades.duplicated(['ticker', 'side', 'signal_date']).any() or
            not trades.side.isin(['LONG', 'SHORT']).all() or
            trades[['ticker', 'signal_date']].isna().any().any()):
        raise ValueError('invalid control pairing keys')
    rows, windows = [], {}
    rejected = Counter()
    attempts = no_window = 0
    fills = set()
    for tr in trades.itertuples():
        f = scan.features[tr.ticker]
        if tr.ticker not in windows:
            cal = sessions(f.index[0], f.index[-1])
            # Keep 60 observations for warm-up. Count future time by scheduled sessions.
            pool = f.index[60:]
            pool = pool[pool <= cal[-horizon-1]] if len(cal) > horizon else pool[:0]
            pool = cal.get_indexer(pool)
            if (pool < 0).any():
                raise ValueError(f'{tr.ticker}: bar outside the session calendar')
            windows[tr.ticker] = cal, pool, session_bars(f, cal)
        cal, pool, bar_at = windows[tr.ticker]
        if not len(pool):
            no_window += 1
            continue
        rng = _draw_stream(seed, tr)
        side = 1 if tr.side == 'LONG' else -1
        stop_pct = side * (tr.entry - tr.stop) / tr.entry
        got = 0
        for _ in range(reps * 3):
            if got >= reps:
                break
            attempts += 1
            j = int(pool[rng.integers(len(pool))]) + 1       # signal on the drawn session, fill on the next
            signal = control_signal(bar_at, j, side, stop_pct)
            if signal is None:
                rejected['MISSING_ENTRY_BAR'] += 1
                continue
            status, reason, done = run_order(bar_at, cal, j, side, *signal, cfg, horizon, **COSTS)
            if status != 'CLOSED':
                rejected[reason] += 1
                continue
            fills.add((tr.Index, done['entry_date']))
            rows.append(dict(trade_id=tr.Index, ticker=tr.ticker, side=tr.side,
                             entry_date=done['entry_date'], net_r=float(done['net_r'])))
            got += 1
    result = pd.DataFrame(rows)
    result.attrs['audit'] = dict(version=CONTROL_VERSION, seed=int(seed), attempts=attempts,
                                 rejected=dict(rejected), no_window=no_window, distinct_fills=len(fills))
    return result


def friction_breakdown(trades: pd.DataFrame) -> dict:
    """On the *same realized paths*, in units of the original filled risk.
    The quote move is before friction at the existing trigger prices. No counterfactual re-entry.
    """
    if trades.empty:
        return dict(n=0)
    side = trades.side.map({'LONG': 1., 'SHORT': -1.}).to_numpy(float)
    e, x, stop, days, net = trades[['entry','exit','stop','days','net_r']].to_numpy(float).T
    risk = side * (e - stop)
    if (not np.isfinite([risk, e, x, days, net]).all() or (risk <= 0).any() or
            (e <= 0).any() or (x <= 0).any() or (days < 1).any()):
        raise ValueError('invalid filled trade')
    slip = COSTS['slippage_bps'] / 10000
    quote_e = e / (1 + side * slip)
    quote_x = x / (1 - side * slip)
    move = side * (quote_x - quote_e) / risk
    slippage = slip * (quote_e + quote_x) / risk
    fee = (e + x) * COSTS['fee_bps'] / 10000 / risk
    carry = e * COSTS['annual_carry'] * days / 365 / risk
    if not np.allclose(move - slippage - fee - carry, net, atol=1e-10, rtol=1e-10):
        raise ValueError('costs do not reconcile to reported net R')
    return dict(n=len(trades), quote_move_r=float(move.mean()), slippage_r=float(slippage.mean()),
                fee_r=float(fee.mean()), carry_r=float(carry.mean()), net_r=float(net.mean()))


def pooled(scan, horizon: int, reward: float, reps: int = 20, cfg: Config = Config(), runs=None) -> dict:
    if not _count(reps):
        raise ValueError('repetitions must be a non-negative integer')
    cfg = replace(cfg, reward_r=reward)
    audit = {}
    trades, unresolved, skipped = all_trades(scan, horizon, cfg, audit_counts=audit, runs=runs)
    res = dict(horizon=horizon, reward=reward, all=summarize(trades), unresolved=unresolved, skipped=skipped, **audit)
    if trades.empty:
        return res
    gross, _, _ = all_trades(scan, horizon, cfg, fee_bps=0.0, slippage_bps=0.0, annual_carry=0.0)
    res['gross'] = summarize(gross)  # independent zero-cost replay; not a same-trade cost attribution
    res['long'] = summarize(trades[trades.side == 'LONG'])
    res['short'] = summarize(trades[trades.side == 'SHORT'])
    res['same_trades'] = {name: friction_breakdown(group) for name, group in (
        ('all', trades), ('long', trades[trades.side == 'LONG']), ('short', trades[trades.side == 'SHORT']))}
    res['by_year'] = {str(y): summarize(g) for y, g in trades.groupby(trades.entry_date.dt.year)}
    if reps > 0:
        ctrl = random_control(scan, trades, horizon, cfg, reps, seed=horizon * 10 + int(reward))
        res['random_control_audit'] = ctrl.attrs.get('audit')
        res['random_control_missing'] = len(trades)
        res['random_control_requested'] = len(trades) * reps
        res['random_control_completed'] = len(ctrl)
        if not ctrl.empty:
            res['random_control'] = summarize(ctrl)
            paired = trades.net_r - ctrl.groupby('trade_id').net_r.mean().reindex(trades.index)
            ok = paired.notna()
            res['random_control_missing'] = int((~ok).sum())   # trades with no room for a random entry
            groups = trades.entry_date.dt.to_period('M').astype(str)
            res['signal_minus_random'] = cluster_stats(paired[ok], groups[ok])
            res['paired_by_side'] = {}
            for side in ('LONG','SHORT'):
                within = trades.side.eq(side)
                matched = within & ok
                res['paired_by_side'][side] = dict(
                    total=int(within.sum()), missing=int((within & ~ok).sum()),
                    gap=cluster_stats(paired[matched], groups[matched]))
    return res


def _valid_stat(stat):
    n, m, t = stat.get('n', 0), stat.get('mean'), stat.get('t')
    if not _count(n):
        return False
    if not n:
        return m is None and t is None
    if any(isinstance(x, bool) or not isinstance(x, Real) or not np.isfinite(x)
           for x in ([m] if t is None else [m, t])):
        return False
    return t is None or np.sign(t) == np.sign(m)


def verdict(res: dict, *, mode='live') -> dict:
    """Plain-language reading of one pooled result. Thresholds fixed here, before any new data.

    `title` and `plain` say the same as `text` to a reader who knows no statistics (1,000 HKD = 1R)."""
    a, gap = res.get('all', {}), res.get('signal_minus_random', {})
    n, mean, t = a.get('n', 0), a.get('mean'), a.get('t')
    gt = gap.get('t')

    def say(level, title, text, plain=None):
        return dict(level=level, title=title, text=text, plain=plain or text)

    if mode != 'live':
        return say('none', '演示数据，不评价', '合成演示或未知数据来源，只核对流程，不评价盈利或择时。')
    if (not _valid_stat(a) or not _valid_stat(gap) or gap.get('n', 0) > n
            or not _count(res.get('unresolved', 0))):
        return say('none', '统计有问题，先不判断', '统计字段无效或配对数量不一致，暂停判断。')
    if not n or mean is None:
        return say('none', '还没有成绩', '历史上没有完成的交易，无法评估。')
    if n < 30:
        return say('none', '次数太少，还不能判断', f'只有 {n} 笔历史交易，样本太少，不下结论。')
    if t is None:
        k = a.get('clusters') or 0
        reason = '独立的月份太少' if k < 2 else '无法得到有效的聚类标准误'
        return say('none', '还不能判断', f'{n} 笔交易分布在 {k} 个月里，{reason}，不下结论（平均每笔 {mean:+.2f} 倍风险）。')
    # Apply the existing minimum sample rule to the paired comparison, not just all trades.
    paired_n = gap.get('n', 0)
    if gt is not None and paired_n < 30:
        return say('none', '还不能判断', f'历史上平均每笔 {mean:+.2f} 倍风险；只有 {paired_n}/{n} 笔交易具有有效随机对照，配对样本太少，不下择时结论。')
    win = a.get('win_rate')
    # The page shows the same numbers with Math.round() of six decimals: 22.5 is 23 there, but 22 with round().
    whole = lambda x, scale: int(np.floor(round(x, 6) * scale + .5))
    money = (f'照着做过 {n} 次' + ('' if win is None else f'，每 100 次约有 {whole(win, 100)} 次赚钱') +
             f'。要是每次最多准备亏 1,000 港元，算上手续费平均每次{"亏" if mean < 0 else "赚"} {whole(abs(mean), 1000):,} 港元')
    beats_random = gt is not None and gt >= 2
    profitable = t is not None and t >= 2 and mean > 0
    if beats_random and res.get('unresolved', 0):
        return say('none', '还不能判断', '还有持仓结果未确定，只展示已完成样本，不作正面判断。')
    if profitable and beats_random:
        return say('good', '过去赚钱，但仍可能是巧合', f'历史上平均每笔赚 {mean:+.2f} 倍风险，且在 {paired_n}/{n} 笔有效配对中明显好于随机进场（t={gt:.1f}）。探索统计有幸存者偏差，只用于观察。',
                   money + '，也比随便挑日子进场好。不过用的都是现在还在指数里的股票，成绩会偏好看。')
    if beats_random:
        return say('mixed', '比随便挑日子好，但没可靠地赚到钱', f'在 {paired_n}/{n} 笔有效配对中择时比随机进场好（t={gt:.1f}），但扣成本后平均每笔 {mean:+.2f} 倍风险，尚无可靠盈利证据。',
                   money + '。比随便挑日子进场好，但还没有可靠地赚到钱。')
    loses = t is not None and t <= -2
    if gt is not None:
        worse = gt <= -2
        comparison = '明显差于随机进场' if worse else '与随机进场没有可靠差别'
        return say('bad' if loses or worse else 'none', '过去不赚钱' if loses else '还不如随便挑日子' if worse else '看不出靠得住',
                   f'历史上平均每笔 {mean:+.2f} 倍风险' + ('（明显亏钱）' if loses else '') +
                   f'；在 {paired_n}/{n} 笔有效配对中{comparison}（差 {gap.get("mean", 0):+.2f}，t={gt:.1f}）。目前只能当观察工具，不能照着买卖。',
                   money + ('，还不如随便挑日子进场。' if worse else '，和随便挑日子进场没有可靠差别。'))
    return say('bad' if loses else 'none', '过去不赚钱' if loses else '还不能判断',
               f'历史上平均每笔 {mean:+.2f} 倍风险，随机对照不足以给出可靠检验结果。', money + '。没有足够的随机对照，不知道是不是运气。')
