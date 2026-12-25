"""How the published baseline B3 did in different markets. A description of trades already counted on the page:
it tests nothing, changes nothing, and must not be used to choose when to trade (that is H06, which needs its own
pre-registration and other data).

The definitions were written before any result was seen (25 Dec 2026). Everything is known at the close of the signal day:
  up       the index closes above its 200-session average, and that average is higher than 20 sessions earlier
  down     below it, and lower
  sideways anything else
  extreme  the last 20 daily log returns of the index have an annualised standard deviation of 35% or more (any of the three)
    python qa/baseline_by_market.py --mode live|demo
"""
import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from edge.data import BENCHMARK, get_prices  # noqa: E402
from edge.research import all_trades, cluster_stats, friction_breakdown  # noqa: E402
from edge.scanner import scan_market  # noqa: E402
from edge.strategy import Config  # noqa: E402

LONG_AVERAGE, SLOPE, VOL_WINDOW, EXTREME = 200, 20, 20, .35
STATES = {'up': '上升市', 'down': '下跌市', 'sideways': '震荡市', 'unknown': '指数历史不足'}


def market_states(close: pd.Series) -> pd.DataFrame:
    """One row per session, from closes up to that session only."""
    average = close.rolling(LONG_AVERAGE).mean()
    slope = average - average.shift(SLOPE)
    state = pd.Series('sideways', index=close.index)
    state[(close > average) & (slope > 0)] = 'up'
    state[(close < average) & (slope < 0)] = 'down'
    state[slope.isna()] = 'unknown'
    vol = np.log(close).diff().rolling(VOL_WINDOW).std() * np.sqrt(252)
    return pd.DataFrame(dict(state=state, extreme=vol >= EXTREME, vol=vol))


def drawdown(trades: pd.DataFrame) -> float:
    """Deepest fall of the running sum of R, one unit of risk per trade, in the order the trades were closed."""
    total = trades.sort_values(['exit_date', 'ticker']).net_r.cumsum()
    return float((total - total.cummax().clip(lower=0)).min()) if len(total) else 0.


def line(name: str, trades: pd.DataFrame) -> str:
    if trades.empty:
        return f'{name:<14} 0 笔'
    s = cluster_stats(trades.net_r, trades.entry_date.dt.to_period('M').astype(str))
    f = friction_breakdown(trades)
    t = '—' if s['t'] is None else f'{s["t"]:+.1f}'
    return (f'{name:<14}{len(trades):>5} 笔  平均 {s["mean"]:+.3f}R  t {t:>5}  赚钱比例 {trades.net_r.gt(0).mean():.0%}  '
            f'不算成本 {f["quote_move_r"]:+.3f}R  成本 {f["quote_move_r"] - f["net_r"]:.3f}R  最深回撤 {drawdown(trades):.1f}R')


def report(scan, index_close: pd.Series) -> pd.DataFrame:
    trades, _, _ = all_trades(scan, 20, Config())
    if trades.empty:                                            # a table without columns
        print('没有做完的交易，没有东西可以分段。')
        return trades
    states = market_states(index_close)
    trades = trades.join(states, on='signal_date')
    print('分段在看结果之前写定；只是描述已经公布的交易，不能用来挑时机。')
    print(line('全部', trades))
    for side, zh in (('LONG', '做多'), ('SHORT', '做空')):
        print(line(zh, trades[trades.side.eq(side)]))
    for key, zh in STATES.items():
        days = int(states.state.eq(key).sum())
        print(f'\n[{zh}] {days} 个交易日')
        for side, name in ((None, '合计'), ('LONG', '做多'), ('SHORT', '做空')):
            print(line(name, trades[trades.state.eq(key) & (trades.side.eq(side) if side else True)]))
    print(f'\n[波动极大] {int(states.extreme.sum())} 个交易日（20 天年化波动 ≥ {EXTREME:.0%}）')
    print(line('合计', trades[trades.extreme]))
    print(line('其余日子', trades[~trades.extreme]))
    print()
    for year, part in trades.groupby(trades.entry_date.dt.year):
        print(line(str(year), part))
    best = trades.net_r.sort_values(ascending=False)
    print(f'\n最好的 5 笔合计 {best.head(5).sum():+.1f}R，最差的 5 笔 {best.tail(5).sum():+.1f}R，全部合计 {best.sum():+.1f}R')
    return trades


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['demo', 'live'], default='demo')
    a = p.parse_args(argv)
    if a.mode == 'demo':
        print('合成数据：只检查程序，不代表任何表现')
    scan = scan_market(a.mode)
    report(scan, get_prices(BENCHMARK, a.mode).close)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
