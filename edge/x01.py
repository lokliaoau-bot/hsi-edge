"""Rank every stock each 20 sessions and see whether the front of the queue does better later (X01, and X02 on short positions).

The rules are in research/PREREGISTRATION.md, sections X01 and X02; numbers here must match that text and nothing else.
Pure calculation: no download, no file, no clock. The runner is research/x01_rank.py."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

START, DEV_END, TEST_START = '2010-01-04', '2023-12-29', '2024-01-02'
FIRST, STEP, HOLD, WAIT = 251, 20, 20, 20         # first ranking session; sessions between two; held; waited for a late exit
HALVES, SPLIT = ('2011–2017', '2018–2023'), '2018-01-01'
MIN_STOCKS, MIN_TURNOVER = 30, 2e7
COST = .0050                                      # 15bp fee + 10bp slippage, bought and sold
T_MIN, T_ROBUST, T_TEST, LAG = 2.4, 2.0, 1.5, 3
WORTH = .008                                      # per 20 sessions: about what +0.10R per trade means


@dataclass(frozen=True)
class Study:
    """What differs between two registered experiments; everything else in this module is common to both."""
    name: str
    title: str
    variants: dict                # in the order that settles a tie
    queue: object                 # (panel, t, who qualifies) -> {variant: (stocks taking part, percentiles)}
    minimum: dict                 # periods needed: dev, half, test
    since: str = START            # ranking days before this are left out


@dataclass(frozen=True)
class Panel:
    """Prices of all stocks on the planned sessions: one row per session, one column per stock."""
    days: pd.DatetimeIndex
    tickers: list
    open: np.ndarray
    close: np.ndarray
    volume: np.ndarray
    turnover: np.ndarray
    valid: np.ndarray             # a real bar with trades
    buyable: np.ndarray           # valid, and the opening price is known
    priced: np.ndarray            # the close is real: valid, or a half-day whose close moved
    sectors: dict


def make_panel(bars: dict, days: pd.DatetimeIndex, sectors: dict | None = None) -> Panel:
    """`bars`: cleaned frames after strategy.repair_volume_defects(), cut at the end of the period."""
    names, cols = list(bars), {k: [] for k in ('open', 'close', 'volume', 'turnover', 'valid', 'buyable', 'priced')}
    for t in names:
        f = bars[t]
        if not f.index.isin(days).all():
            raise ValueError(f'{t} 有不在计划交易日里的 K 线')
        if 'close_raw' not in f:
            raise ValueError(f'{t} 缺少未复权收盘价')
        flag = lambda k: f[k].astype(bool) if k in f else pd.Series(False, index=f.index)
        est, unsure = flag('est_bar'), flag('est_uncertain')
        ok = f[['open', 'high', 'low', 'close']].gt(0).all(axis=1) & f.high.ge(f[['open', 'close', 'low']].max(axis=1)) \
            & f.low.le(f[['open', 'close']].min(axis=1))
        valid = ok & f.volume.gt(0) & ~est & ~unsure
        g = pd.DataFrame(dict(open=f.open, close=f.close, volume=f.volume.astype(float), turnover=f.close_raw * f.volume, valid=valid,
                              buyable=valid & ~flag('open_unknown'), priced=valid | ok & est & ~unsure)).reindex(days)
        for k in cols:
            cols[k].append(g[k].fillna(False).to_numpy(bool) if k in ('valid', 'buyable', 'priced') else g[k].to_numpy(float))
    return Panel(days, names, **{k: np.column_stack(v) for k, v in cols.items()}, sectors=sectors or {})


def ranking_days(days: pd.DatetimeIndex, half_days, first: int) -> list[tuple[int, int]]:
    """(ranking session t, exit session) by position in `days`. t and t+1 must be full days, because a half-day has
    neither a usable bar to rank on nor a real open to buy at: t moves on, the exit stays."""
    half, out = set(pd.DatetimeIndex(half_days)), []
    for planned in range(first, len(days) - HOLD, STEP):
        t = planned
        while days[t] in half or days[t + 1] in half:
            t += 1
        out.append((t, planned + HOLD))
    return out


def eligible(p: Panel, t: int) -> tuple[np.ndarray, np.ndarray]:
    """Which stocks take part, and the standard deviation of their last 60 daily log returns. Uses rows up to t only."""
    enough = lambda end, n, most: (~p.valid[end - n + 1:end + 1]).sum(0) <= most
    ok = p.valid[t] & enough(t, 240, 24) & enough(t - 5, 240, 24) & enough(t, 20, 2)
    turnover = np.where(p.valid[t - 19:t + 1], p.turnover[t - 19:t + 1], np.nan)
    pair = p.valid[t - 59:t + 1] & p.valid[t - 60:t]
    with np.errstate(all='ignore'):
        steps = np.where(pair, np.log(p.close[t - 59:t + 1]) - np.log(p.close[t - 60:t]), np.nan)
    sigma = np.full(len(p.tickers), np.nan)
    for i in np.flatnonzero(ok):
        if not np.median(turnover[:, i][p.valid[t - 19:t + 1, i]]) >= MIN_TURNOVER or pair[:, i].sum() < 54:
            ok[i] = False
            continue
        sigma[i] = np.nanstd(steps[:, i], ddof=1)
    return ok & (sigma > 0), sigma


def nearness(p: Panel, t: int) -> np.ndarray:
    """Close of t over the highest close of the 240 sessions up to t."""
    top = np.where(p.valid[t - 239:t + 1], p.close[t - 239:t + 1], -np.inf).max(0)
    return np.where(p.valid[t] & (top > 0), p.close[t] / top, np.nan)


def percentile(values: np.ndarray) -> np.ndarray:
    """0 for the smallest, 1 for the largest; equal values share their average place."""
    return (pd.Series(values).rank().to_numpy() - 1) / (len(values) - 1)


def price_queues(p: Panel, t: int, ok: np.ndarray) -> dict:
    """X01: {variant: (stocks taking part, percentile of each)}, fixed at the close of t."""
    v1 = nearness(p, t)
    recent, before = slice(t - 4, t + 1), slice(t - 64, t - 4)
    many = (p.valid[recent].sum(0) >= 4) & (p.valid[before].sum(0) >= 54)
    v2 = np.full(len(ok), np.nan)
    for i in np.flatnonzero(ok & many):
        v2[i] = np.log(p.volume[recent, i][p.valid[recent, i]].mean() / np.median(p.volume[before, i][p.valid[before, i]]))
    out = {}
    for name, value in (('V1', v1), ('V2', v2)):
        who = np.flatnonzero(ok & np.isfinite(value))
        out[name] = who, percentile(value[who])
    who = np.flatnonzero(ok & p.valid[t - 5])
    # The registered mean of two percentiles, compared by whole and half ranks: as decimals, equal means differ in the last digit.
    strong, fell = (pd.Series(v).rank().to_numpy() for v in (nearness(p, t - 5)[who], -p.close[t, who] / p.close[t - 5, who]))
    out['V3'] = who, percentile(strong + fell)
    return out


def outcomes(p: Panel, t: int, exit: int) -> tuple[np.ndarray, np.ndarray]:
    """Return of every stock from the open of t+1 to the close of `exit`, and what happened: closed, cash (never bought),
    late (sold at the first real open afterwards) or stuck (not sold; the last real close is only a valuation)."""
    n, last = len(p.tickers), min(exit + WAIT, len(p.days) - 1)
    r, how = np.zeros(n), np.full(n, 'cash', dtype=object)
    for i in np.flatnonzero(p.buyable[t + 1]):
        paid = p.open[t + 1, i]
        if p.priced[exit, i]:
            r[i], how[i] = p.close[exit, i] / paid - 1, 'closed'
            continue
        later = np.flatnonzero(p.buyable[exit + 1:last + 1, i])
        if len(later):
            r[i], how[i] = p.open[exit + 1 + later[0], i] / paid - 1, 'late'
        else:
            seen = np.flatnonzero(p.priced[t + 1:last + 1, i])
            r[i], how[i] = p.close[t + 1 + seen[-1], i] / paid - 1, 'stuck'
    return r, how


def is_top(pct: np.ndarray) -> np.ndarray:
    return pct >= .8 - 1e-12


def slope(pct: np.ndarray, y: np.ndarray) -> float:
    z = 2 * pct - 1
    return float((z * y).sum() / (z ** 2).sum())


def measure(pct: np.ndarray, r: np.ndarray, sigma: np.ndarray, bought: np.ndarray) -> dict | None:
    """Slope b, gap x of the top fifth and x after costs; None when there is nothing to compare."""
    top = is_top(pct)
    if len(r) < MIN_STOCKS or not ((2 * pct - 1) ** 2).sum() > 1e-12 or not top.any():
        return None
    y, x = (r - r.mean()) / (sigma * np.sqrt(HOLD)), float(r[top].mean() - r.mean())
    share = float(bought[top].mean())
    return dict(b=slope(pct, y), x=x, net=x - COST * share, net15=x - 1.5 * COST * share)


def coverage(study: Study, p: Panel, half_days, period: str) -> dict:
    """How many stocks take part on each ranking day. Reads nothing after the ranking day and computes no return."""
    days = []
    for t, _ in calendar_of(study, p, half_days, period):
        ok = eligible(p, t)[0]
        days.append(dict(day=str(p.days[t].date()), stocks=int(ok.sum()), **{v: len(who) for v, (who, _) in study.queue(p, t, ok).items()}))
    usable = [d for d in days if d['stocks'] >= MIN_STOCKS and max(d[v] for v in study.variants) >= MIN_STOCKS]
    stocks = [d['stocks'] for d in days]
    return dict(planned=len(days), usable=len(usable), before_2018=sum(d['day'] < SPLIT for d in usable),
                by_variant={v: sum(d[v] >= MIN_STOCKS for d in usable) for v in study.variants},
                fewest=min(stocks, default=0), most=max(stocks, default=0), days=days)


def calendar_of(study: Study, p: Panel, half_days, period: str) -> list[tuple[int, int]]:
    """The ranking days of one period. Both studies share them; X02 leaves out those before its data begin."""
    if p.days[0] != pd.Timestamp(START):
        raise ValueError(f'时间轴必须从 {START} 开始')
    first = FIRST if period == 'dev' else int(p.days.searchsorted(pd.Timestamp(TEST_START)))
    return [(t, exit) for t, exit in ranking_days(p.days, half_days, first) if p.days[t] >= pd.Timestamp(study.since)]


def periods(study: Study, p: Panel, half_days, period: str) -> tuple[dict, dict]:
    """({variant: one record per ranking day that counts}, {variant: days with too little to compare})."""
    out, skipped, before = {v: [] for v in study.variants}, dict.fromkeys(study.variants, 0), {v: set() for v in study.variants}
    for t, exit in calendar_of(study, p, half_days, period):
        ok, sigma = eligible(p, t)
        if ok.sum() < MIN_STOCKS:
            continue
        r, how = outcomes(p, t, exit)
        early = {h: outcomes_at(p, t, t + h) for h in (5, 10)}
        for name, (who, pct) in study.queue(p, t, ok).items():
            mine, sold = r[who], how[who]
            row = measure(pct, mine, sigma[who], sold != 'cash')
            if row is None:
                skipped[name] += 1
                continue
            top, done = is_top(pct), sold == 'closed'
            cautious = np.where(sold == 'stuck', np.where(top, -1., 0.), mine)
            row.update({k + '_cautious': v for k, v in measure(pct, cautious, sigma[who], sold != 'cash').items()})
            members = {p.tickers[i] for i in who[top]}
            row.update(day=str(p.days[t].date()), exit=str(p.days[exit].date()), stocks=len(who),
                       **{k: int((sold == k).sum()) for k in ('cash', 'late', 'stuck')},
                       rank_corr=float(np.corrcoef(pct, pd.Series(mine).rank())[0, 1]) if np.ptp(mine) > 0 else None,
                       x_done=float(mine[top & done].mean() - mine[done].mean()) if (top & done).any() else None,
                       x_bottom=float(mine[top].mean() - mine[pct <= .2 + 1e-12].mean()),
                       turnover=len(members - before[name]) / len(members) if before[name] else None,
                       **{f'x{h}': float(early[h][who][top].mean() - early[h][who].mean()) for h in early},
                       x_sector=x_in_sector(mine, top, [p.sectors.get(p.tickers[i]) for i in who]), top=sorted(members))
            before[name] = members
            out[name].append(row)
    return out, skipped


def x_in_sector(r: np.ndarray, top: np.ndarray, sectors: list) -> float:
    """Top fifth against the mean of its own sector (secondary report only)."""
    s = pd.Series(r)
    return float((s - s.groupby(pd.Series(sectors, dtype=object).fillna('?').to_numpy()).transform('mean'))[top].mean())


def outcomes_at(p: Panel, t: int, day: int) -> np.ndarray:
    """Return to the last real close up to `day` (secondary report only); 0 when not bought."""
    r = np.zeros(len(p.tickers))
    for i in np.flatnonzero(p.buyable[t + 1]):
        seen = np.flatnonzero(p.priced[t + 1:day + 1, i])
        r[i] = p.close[t + 1 + seen[-1], i] / p.open[t + 1, i] - 1
    return r


def series_stats(values) -> dict:
    """Mean of one number per period; t from the sample standard deviation, and t with Newey-West (Bartlett weights, lag 3)."""
    v = np.asarray(values, float)
    n, none = len(v), dict(n=len(v), mean=float(v.mean()) if len(v) else None, se=None, t=None, se_robust=None, t_robust=None)
    if n < 2 or not np.isfinite(v).all():
        return none
    e = v - v.mean()
    se = float(np.sqrt((e ** 2).sum() / (n - 1) / n))
    long_run = (e ** 2).sum() / n + 2 * sum((1 - k / (LAG + 1)) * (e[k:] * e[:-k]).sum() / n for k in range(1, min(LAG, n - 1) + 1))
    if not se > 1e-12 * max(1., abs(v.mean())):
        return none
    robust = float(np.sqrt(long_run / n)) if long_run > 0 else None
    return dict(n=n, mean=float(v.mean()), se=se, t=float(v.mean() / se),
                se_robust=robust, t_robust=None if robust is None else float(v.mean() / robust))


def summarize(rows: list[dict], period: str) -> dict:
    """Every number the gates need, for the plain and for the cautious calculation."""
    out = {}
    for tag in ('', '_cautious'):
        out['cautious' if tag else 'plain'] = {k: series_stats([r[k + tag] for r in rows]) for k in ('b', 'x', 'net', 'net15')}
    if period == 'dev':
        early = [r for r in rows if r['day'] < SPLIT]
        for name, part in zip(HALVES, (early, rows[len(early):])):
            out.setdefault('halves', {})[name] = dict(n=len(part), **{k: series_stats([r['b' + tag] for r in part])['mean']
                                                                      for k, tag in (('b', ''), ('b_cautious', '_cautious'))})
    x = out['plain']['x']
    if x['se_robust'] is not None:
        out['x_upper'] = x['mean'] + 1.645 * x['se_robust']
    return out


def _above(stat: dict, least: float, key: str = 't') -> bool:
    return stat['mean'] is not None and stat[key] is not None and stat['mean'] > 0 and stat[key] >= least


def informative(s: dict, period: str, least: dict) -> dict:
    """Gate "has information" for one period: {check: passed}."""
    if period == 'test':
        return dict(periods=s['plain']['b']['n'] >= least['test'],
                    **{f'b{tag}': _above(s[k]['b'], T_TEST) for k, tag in (('plain', ''), ('cautious', '_cautious'))})
    checks = dict(periods=s['plain']['b']['n'] >= least['dev'] and all(h['n'] >= least['half'] for h in s['halves'].values()))
    for k, tag in (('plain', ''), ('cautious', '_cautious')):
        checks.update({f'b{tag}': _above(s[k]['b'], T_MIN), f'b_robust{tag}': _above(s[k]['b'], T_ROBUST, 't_robust'),
                       f'x{tag}': (s[k]['x']['mean'] or 0) > 0,
                       f'halves{tag}': all((h['b' + tag] or 0) > 0 for h in s['halves'].values())})
    return checks


def pays(s: dict, period: str) -> bool:
    """Gate "pays its costs" for one period, for the plain and the cautious calculation."""
    least = T_MIN if period == 'dev' else T_TEST
    return all(_above(s[k]['net'], least) and (s[k]['net15']['mean'] or 0) > 0 for k in ('plain', 'cautious'))


def judge(study: Study, rows: dict, skipped: dict, period: str) -> dict:
    """Gates and selection from the per-period records alone, so a stored result can be checked again later."""
    res = dict(hypothesis=study.name, period=period, variants={})
    for name, mine in rows.items():
        s = summarize(mine, period)
        checks = informative(s, period, study.minimum)
        res['variants'][name] = dict(s, checks=checks, informative=all(checks.values()), pays=pays(s, period),
                                     skipped=skipped[name], secondary=secondary(mine), periods=mine)
    if period == 'dev':
        passed = [name for name, v in res['variants'].items() if v['informative']]
        res['selected'] = max(passed, key=lambda name: res['variants'][name]['plain']['b']['t'], default=None)     # costs play no part
    return res


def enough(study: Study, cover: dict, period: str) -> bool:
    """Whether the coverage check allows any return to be computed."""
    halves = (cover['before_2018'], cover['usable'] - cover['before_2018']) if period == 'dev' else (study.minimum['half'],)
    return cover['usable'] >= study.minimum[period] and min(halves) >= study.minimum['half']


def evaluate(study: Study, p: Panel, half_days, period: str, names=None) -> dict:
    """The whole calculation for one period. The runner reserves it first; the coverage check has to allow it."""
    cover = coverage(study, p, half_days, period)
    if not enough(study, cover, period):
        raise ValueError(f'只有 {cover["usable"]} 期达到 {MIN_STOCKS} 只合格股票，不计算收益')
    rows, skipped = periods(study, p, half_days, period)
    return dict(judge(study, {v: rows[v] for v in names or study.variants}, skipped, period), coverage=cover)


def secondary(rows: list[dict]) -> dict:
    """Reported, never used to change a conclusion."""
    mean = lambda k: float(np.mean([r[k] for r in rows if r[k] is not None])) if any(r[k] is not None for r in rows) else None
    years = sorted({r['day'][:4] for r in rows})
    return dict({k: mean(k) for k in ('rank_corr', 'x_done', 'x_sector', 'x_bottom', 'turnover', 'x5', 'x10')} if rows else {},
                x_by_year={y: float(np.mean([r['x'] for r in rows if r['day'][:4] == y])) for y in years},
                **{k: sum(r[k] for r in rows) for k in ('cash', 'late', 'stuck')})


def final_verdict(dev: dict, test: dict) -> dict:
    """Both periods together, for the selected variant."""
    name = dev['selected']
    d, t = dev['variants'][name], test['variants'][name]
    known = d['informative'] and t['informative']
    return dict(variant=name, informative=known, pays=known and d['pays'] and t['pays'])


def plain_summary(study: Study, res: dict, final: dict | None = None) -> str:
    """For the owner: what was tried and what it means, in plain Chinese. Never more than the registered conclusions."""
    dev, c = res['period'] == 'dev', res['coverage']
    lines = [f'{study.name} {study.title} · {"开发期" if dev else "锁定检验期"}：{c["usable"]} 期可用，每期 {c["fewest"]}–{c["most"]} 只股票合格。']
    for name, v in res['variants'].items():
        x, b, net = v['plain']['x'], v['plain']['b'], v['plain']['net']
        if not v['checks']['periods'] or b['t'] is None:
            lines.append(f'- {name}（{study.variants[name]}）：只有 {b["n"]} 期能算，没法检验，按没通过处理。')
            continue
        lines.append(f'- {name}（{study.variants[name]}）：排在前五分之一的股票，20 天里平均比全池多涨 {100 * x["mean"]:+.2f}%，'
                     f'扣掉买卖成本后 {100 * net["mean"]:+.2f}%；整条队伍的检验值 t = {b["t"]:.1f}；'
                     + ('过了这一期的门槛。' if v['informative'] else '没有过这一期的门槛，没有足够证据。'))
        if dev and not v['informative'] and v.get('x_upper') is not None and v['x_upper'] < WORTH:
            lines.append(f'  在这份样本里，每 20 天 {100 * WORTH:.1f}% 以上的优势不太可能。')
    if dev:
        lines.append(f'只过一期还不是结论：{res["selected"]} 可以进锁定检验期，要先问用户，而且只能跑一次。' if res['selected']
                     else '没有指标过门槛：没有足够证据，按规则不跑锁定检验期。')
    elif final:
        lines.append('两期都过了：过去排在前面的股票确实跑赢全池，' + ('也够付成本；但名单是今天的成分股，要用当时的成分股重做，才能考虑改手机版。' if final['pays']
                     else '但不够付成本，不能当买入提示。') if final['informative'] else '锁定检验期没有通过：没有足够证据。')
    return '\n'.join(lines)


X01 = Study('X01', '全部股票排队比较', {'V1': '接近一年新高', 'V2': '放量', 'V3': '强势里的回调'}, price_queues, dict(dev=140, half=60, test=30))


def short_queues(positions: dict, days: pd.DatetimeIndex, reported: pd.DatetimeIndex, known_after: int, too_old: int):
    """X02: the queue function for the SFC files. `positions`: {position date: HK$ by ticker}; `reported`: all reporting days."""
    at = {day: int(days.searchsorted(day)) for day in reported}

    def newest(t: int):
        """The latest usable file that had been public for some time at the close of t; None when it is too old."""
        for k in range(len(reported) - 1, -1, -1):
            if reported[k] in positions and at[reported[k]] + known_after <= t:
                return k if t - at[reported[k]] <= too_old else None
        return None

    def queue(p: Panel, t: int, ok: np.ndarray) -> dict:
        w1, w2 = np.full(len(ok), np.nan), np.full(len(ok), np.nan)
        k = newest(t)
        if k is not None:
            d, e = at[reported[k]], at[reported[k - 4]] if k >= 4 and reported[k - 4] in positions else None
            now = positions[reported[k]].reindex(p.tickers).to_numpy(float)
            before = None if e is None else positions[reported[k - 4]].reindex(p.tickers).to_numpy(float)
            window = slice(d - 59, d + 1)
            for i in np.flatnonzero(ok & p.valid[d] & (p.valid[window].sum(0) >= 54)):
                traded = p.valid[window, i]
                w1[i] = -now[i] / np.median(p.turnover[window, i][traded])
                if e is not None and p.valid[e, i]:
                    # Shares on today's split basis: value over that day's quoted close.
                    raw = lambda s: p.turnover[s, i] / p.volume[s, i]
                    w2[i] = -(now[i] / raw(d) - before[i] / raw(e)) / np.median(p.volume[window, i][traded])
        out = {}
        for name, value in (('W1', w1), ('W2', w2)):
            who = np.flatnonzero(np.isfinite(value))
            out[name] = who, percentile(value[who]) if len(who) > 1 else np.zeros(len(who))
        return out
    return queue


def x02(positions: dict, days: pd.DatetimeIndex, reported: pd.DatetimeIndex, known_after: int, too_old: int) -> Study:
    return Study('X02', '空头仓位', {'W1': '空头少', 'W2': '空头在撤'}, short_queues(positions, days, reported, known_after, too_old),
                 dict(dev=115, half=50, test=30), since='2012-11-01')
