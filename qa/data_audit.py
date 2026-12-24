"""Audit of the real price history: is the data the signals are computed from right?

Run:  python qa/data_audit.py [--days 30] [--recent 8] [--layout]
Needs the internet (GitHub Actions: .github/workflows/data-audit.yml). Read-only: it prints counts, never
returns, and changes no rule. Yahoo's rows are compared with HKEX's official daily report, which is an
independent source for close, high, low and volume.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from edge import data, scanner, strategy  # noqa: E402
from edge.calendar import half_days, sessions  # noqa: E402
from edge.hkex import ReportUnavailable, _read, stock_quotes  # noqa: E402
from edge.research import all_trades  # noqa: E402
from edge.scanner import scan_market  # noqa: E402

PAUSE = 1.0  # seconds between two reports: one reader, not a crawler


def head(title):
    print(f'\n===== {title}')


def raw_rows():
    """Unadjusted Yahoo rows exactly as stored by the scan: {ticker: frame}."""
    with closing(sqlite3.connect(data.DB)) as conn:
        rows = pd.read_sql_query('SELECT * FROM bars', conn, parse_dates=['date'])
    return {t: g.drop(columns='ticker').set_index('date').sort_index() for t, g in rows.groupby('ticker')}


def coverage(raw, end):
    head('A. 每只股票的日线是否齐全')
    halves, by_day, table = half_days(), Counter(), []
    for ticker, f in raw.items():
        planned = sessions(f.index[0], end)
        missing = planned.difference(f.index)
        zero = f.index[f.volume.le(0)]
        full_zero = zero.difference(halves)
        moved = f.close.ne(f.close.shift())
        by_day.update(missing)
        by_day.update(full_zero)
        table.append(dict(ticker=ticker, first=f.index[0].date(), bars=len(f), missing=len(missing),
                          zero_full=len(full_zero), zero_full_moved=int(moved[full_zero].sum()),
                          zero_half=len(zero.intersection(halves)),
                          half_with_volume=int(f.volume[f.index.isin(halves)].gt(0).sum())))
    t = pd.DataFrame(table)
    print(t[['bars', 'missing', 'zero_full', 'zero_full_moved', 'zero_half', 'half_with_volume']].sum().to_dict(),
          'stocks', len(t))
    print('有缺漏或零成交的股票：')
    print(t[(t.missing > 0) | (t.zero_full > 0)].sort_values('zero_full', ascending=False).to_string(index=False))
    shared = sorted(d for d, n in by_day.items() if n >= 5)
    print('同一天 5 只以上缺数据或零成交（像数据源故障，不像停牌）：',
          '、'.join(f'{d.date()}({by_day[d]})' for d in shared) or '没有')
    return shared


def oddities(raw):
    head('B. 不寻常的价格')
    big, wide, steps = [], [], []
    for ticker, f in raw.items():
        factor = f['adj_close'] / f.close
        step = factor / factor.shift()
        adjusted = f['adj_close'].pct_change(fill_method=None)
        for day in f.index[adjusted.abs() > .25]:
            big.append(f'{ticker} {day.date()} {adjusted[day]:+.1%}')
        for day in f.index[(f.high / f.low - 1) > .30]:
            wide.append(f'{ticker} {day.date()} 高/低 {f.high[day] / f.low[day] - 1:.0%}')
        for day in f.index[(step - 1).abs() > .10]:
            steps.append(f'{ticker} {day.date()} {step[day] - 1:+.1%}')
    for name, found in (('复权后单日涨跌超过 25%', big), ('单日高低差超过 30%', wide), ('单次分红调整超过 10%', steps)):
        print(f'{name}：{len(found)} 处', '；'.join(found[:40]))


def split_factor(official, yahoo):
    """HKEX prints the price of the day; Yahoo restates it after later share splits. 1 when they agree."""
    ratio = official / yahoo
    for n in (2, 3, 4, 5, 8, 10, 20, .5, .2, .1):
        if abs(ratio / n - 1) < .002:
            return n
    return 1


def compare(raw, days, codes):
    head('C. 和港交所官方日报逐只核对')
    total, wrong, volumes, unread = Counter(), [], [], []
    for day in days:
        try:
            quotes = stock_quotes(day, list(codes))
        except ReportUnavailable as exc:
            unread.append(f'{day.date()}（{exc}）')
            continue
        finally:
            time.sleep(PAUSE)
        line = Counter()
        for code, ticker in codes.items():
            f = raw.get(ticker)
            row = None if f is None or day not in f.index else f.loc[day]
            if code not in quotes:
                line['日报没有'] += 1
                if row is not None:
                    wrong.append(f'{day.date()} {ticker} Yahoo 有、日报没有')
                continue
            q = quotes[code]
            if q is None or not q['volume']:
                line['官方无成交'] += 1
                if row is not None and row.volume > 0:
                    wrong.append(f'{day.date()} {ticker} 官方无成交，Yahoo 成交 {row.volume:,.0f}')
                continue
            if row is None:
                line['Yahoo 缺'] += 1
                if f is not None and f.index[0] <= day:
                    wrong.append(f'{day.date()} {ticker} 官方有成交，Yahoo 缺')
                continue
            line['核对'] += 1
            n = split_factor(q['close'], row.close)
            if n != 1:
                line['拆股换算'] += 1
            for field in ('close', 'high', 'low'):
                gap = q[field] / n / row[field] - 1
                if abs(gap) <= 1e-4:
                    line[f'{field} 一致'] += 1
                elif row.volume > 0 or field == 'close':
                    wrong.append(f'{day.date()} {ticker} {field}: 官方 {q[field] / n:.4f} Yahoo {row[field]:.4f} ({gap:+.2%})')
            if row.volume > 0:
                volumes.append((day, ticker, row.volume / (q['volume'] * n)))
            else:
                line['Yahoo 成交量为 0'] += 1
        total.update(line)
        print(day.date(), '半日市' if day in half_days() else '', dict(line))
    print('合计：', dict(total))
    print('读不到的日报：', '；'.join(unread) or '没有')
    fields = Counter(w.split()[2].rstrip(':') for w in wrong)
    print(f'不一致 {len(wrong)} 处', dict(fields))
    for w in wrong[:120]:
        print('  ', w)
    if volumes:
        ratio = pd.Series([v for *_, v in volumes])
        print('成交量 Yahoo/官方 的分位数：', ratio.quantile([0, .01, .05, .25, .5, .75, .95, .99, 1]).round(4).to_dict())
        print('相差超过 5% 的比例：', f'{(ratio.sub(1).abs() > .05).mean():.2%}')
        by_day = pd.DataFrame(volumes, columns=['day', 'ticker', 'ratio']).groupby('day').ratio.median()
        print('当天中位数偏离 5% 以上的日子：', {str(d.date()): round(v, 3) for d, v in by_day.items() if abs(v - 1) > .05} or '没有')


def dropped_rows(end):
    """Rows Yahoo has but the scan changes (opening price outside the day's range) or refuses."""
    import yfinance as yf
    head('F. 开盘价被改过、或整行没有采用的日线')
    counts, lines = Counter(), []
    for ticker in data.universe().ticker:
        raw = data._normalize(yf.Ticker(ticker).history(start='2020-01-01', end=(end + pd.Timedelta(days=1)).date().isoformat(),
                              interval='1d', auto_adjust=False, actions=False, raise_errors=True, timeout=15))
        used, opened = data._validated(raw).index, data.repair_opens(raw).open
        for day in raw.index[(raw.open != opened) & raw.open.notna()]:
            counts['改开盘价'] += 1
            lines.append(f'{ticker} {day.date()} 开盘 {raw.open[day]:.4g} → {opened[day]:.4g}（最高 {raw.high[day]:.4g} 最低 {raw.low[day]:.4g}）')
        for day in raw.index.difference(used):
            counts['没有采用'] += 1
            lines.append(f'{ticker} {day.date()} 没有采用 ' + str({k: float(raw.loc[day, k]) for k in data.DAILY_FIELDS}))
    print(dict(counts))
    print('\n'.join(lines))


def suspicious_dividends(raw):
    """On an ex-date the quoted price falls by about the dividend. A step in the factor without a fall is suspect."""
    head('G. 分红调整和当天跌幅对不对得上')
    for ticker, f in raw.items():
        factor = f['adj_close'] / f.close
        step, move = factor / factor.shift() - 1, f.close.pct_change(fill_method=None)
        opened = f.open / f.close.shift() - 1
        for day in f.index[step.abs() > .05]:
            print(f'{ticker} {day.date()} 分红约 {step[day]:.1%} 开盘 {opened[day]:+.1%} 收盘 {move[day]:+.1%} 复权后 {(1 + move[day]) * (1 + step[day]) - 1:+.1%}')
        back = f.index[(step < -1e-4)]
        if len(back):
            print(f'{ticker} 复权因子倒退：', '、'.join(str(d.date()) for d in back[:5]))


def rule_versions(scan):
    """What r6 (opens moved into range, rows before the listing dropped) does to the real sample. Counts only."""
    head('D. r5 与 r6 在真实数据上差多少')
    bench, now = data.get_prices(data.BENCHMARK, 'live').close, {}
    fresh = {}
    import yfinance as yf
    for t in data.universe().ticker:
        fresh[t] = data._normalize(yf.Ticker(t).history(start='2020-01-01', end=(scan.date + pd.Timedelta(days=1)).date().isoformat(),
                                   interval='1d', auto_adjust=False, actions=False, raise_errors=True, timeout=15))
    for name, read in (('r5', lambda r: strategy.clean(data.adjust_dividends(r))), ('r6', lambda r: data._since_listing(data._validated(r)))):
        fs = {t: strategy.features_from_closes(read(r), bench) for t, r in fresh.items()}
        for kind, keep in (('全部 95 只', set(fs)), ('当天可扫描', {t for t in fs if scanner.exclusion_reason(fs[t], scan.date, bench.index) is None})):
            part = {t: f for t, f in fs.items() if t in keep}
            ss = {t: strategy.signals(f) for t, f in part.items()}
            copy = type(scan)(**{**scan.__dict__, 'features': part, 'signals': ss})
            trades, unresolved, skipped = all_trades(copy, 20, strategy.Config())
            print(name, kind, len(part), 'READY', sum(int(s.state.eq('READY').sum()) for s in ss.values()), '完成交易', len(trades), '未了结', unresolved, '跳过', sum(skipped.values()))
            now[name, kind] = ss
            if (name, kind) in (('r5', '当天可扫描'), ('r6', '当天可扫描')):
                from edge.research import pooled
                res = pooled(copy, 20, 3., 5)
                for k in ('all', 'long', 'short', 'random_control', 'signal_minus_random'):
                    print('   ', name, k, {x: res[k].get(x) for x in ('n', 'mean', 'se', 't', 'win_rate')})
    a, b = ({(t, r.date, r.side) for t, s in now[k, '全部 95 只'].items() for r in s[s.state.eq('READY')].itertuples()} for k in ('r5', 'r6'))
    print('r6 多出', len(b - a), '少了', len(a - b), [f'{t} {d.date()} {x}' for t, d, x in sorted(a - b)])
    return {t: f for t, f in fs.items() if t in keep}, ss


def signal_days(raw, features, signals):
    head('E. 信号日的数据问题')
    estimated = Counter()
    before_ex, ready, ties, half = [], 0, 0, half_days()
    cfg = strategy.Config()
    for t, s in signals.items():
        f = features[t]
        factor = (raw[t]['adj_close'] / raw[t].close).reindex(f.index)
        nxt = (factor.shift(-1) / factor - 1)
        for r in s[s.state.eq('READY')].itertuples():
            ready += 1
            at = f.index.get_loc(r.date)
            if abs(nxt.iloc[at]) > 5e-5:
                before_ex.append(f'{t} {r.date.date()} {r.side} 除息约 {nxt.iloc[at]:.2%}')
            window = f.iloc[max(0, at - 60):at + 1]
            estimated['信号前 61 天含估算日'] += bool(window.est_bar.any())
            estimated['突破日就是半日市或估算日'] += bool(f.est_bar.loc[r.break_date]) or r.break_date in half
        row = f.loc[f.index.isin(s.date)]
        near = lambda a, b: np.isclose(a, b, rtol=1e-10, atol=0)
        ties += int(near(f.rvol, cfg.volume_multiple).sum())
        for ma in ('ma10', 'ma20', 'ema20'):
            ties += int(near((row.close - row[ma]).abs(), cfg.zone_atr * row.atr).sum())
    print('READY 共', ready, dict(estimated))
    print('刚好落在界线上（误差 1e-10 以内）的次数：', ties)
    print(f'信号第二天就除息：{len(before_ex)} 次', '；'.join(before_ex[:40]))


def layout(day):
    """Raw text around a few stocks, to see the report's columns when parsing fails."""
    head(f'日报原文 {day.date()}')
    text = _read(day, lambda body: len(body) > 400_000).replace('\r', '')
    at = text.find('PRV.CLO./')
    print(repr(text[at - 300:at + 700]))
    for code in (5, 33, 700, 1299):
        found = [i for i in range(at, len(text)) if text.startswith(f'\n{code:>5} ', i) or text.startswith(f'\n*{code:>5} ', i)
                 or text.startswith(f'\n *{code:>5} ', i) or text.startswith(f'\n  {code:>4} ', i)]
        for i in found[:2]:
            print(code, repr(text[i:i + 220]))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--days', type=int, default=30, help='sampled sessions over the whole history')
    p.add_argument('--recent', type=int, default=8, help='latest sessions, all checked')
    p.add_argument('--layout', action='store_true')
    a = p.parse_args()
    scan = scan_market('live')
    print('行情日期', scan.date.date(), '可扫描', len(scan.features), '排除', scan.errors, '指数补数', scan.index_repairs)
    raw = raw_rows()
    raw.pop(data.BENCHMARK, None)
    if a.layout:
        layout(scan.date)
    print('和官方核对', scan.official)
    shared = coverage(raw, scan.date)
    oddities(raw)
    planned = sessions('2020-01-02', scan.date)
    picks = {planned[int(i)] for i in np.linspace(0, len(planned) - 1, a.days)} | set(planned[-a.recent:])
    picks |= set(shared[:12]) | {d for d in half_days() if planned[0] <= d <= scan.date}
    codes = {int(c): t for c, t in zip(data.universe().code, data.universe().ticker)}
    suspicious_dividends(raw)
    dropped_rows(scan.date)
    compare(raw, sorted(d for d in picks if d > scan.date - pd.Timedelta(days=60)), codes)
    features, signals = rule_versions(scan)
    signal_days(raw, features, signals)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
