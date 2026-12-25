"""Audit of the real price history: is the data the signals are computed from right?

Run:  python qa/data_audit.py [--recent 20] [--layout]
Needs the internet (GitHub Actions: .github/workflows/data-audit.yml). Read-only: it prints counts, never
returns, and changes no rule. Yahoo's rows are compared with HKEX's official daily report, which is an
independent source for close, high, low and volume (on a half-day Yahoo later keeps only the close).
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from edge import data, strategy  # noqa: E402
from edge.calendar import half_days, last_completed, sessions  # noqa: E402
from edge.hkex import ReportUnavailable, _parse_close, _read, hsi_close, stock_quotes  # noqa: E402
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
    head('E. 和港交所官方日报逐只核对')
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


def previous_closes(days, codes):
    """Does the previous close printed in HKEX's report equal Yahoo's close of the session before? A split that Yahoo
    applies late shows here first. Read apart from the cache: a completed newest row is never stored there."""
    import yfinance as yf
    head('E2. 官方日报的前收盘价，和 Yahoo 前一个交易日的收盘价')
    rows, start = [], days[0] - pd.Timedelta(days=14)
    frames = {t: strategy.by_session(yf.Ticker(t).history(start=start.date().isoformat(), end=(days[-1] + pd.Timedelta(days=1)).date().isoformat(),
                                                          interval='1d', auto_adjust=False, actions=False, raise_errors=True, timeout=15)) for t in codes.values()}
    before = dict(zip(days, sessions(start, days[-1])[-len(days) - 1:-1]))
    for day in days:
        try:
            quotes = stock_quotes(day, list(codes))
        except ReportUnavailable:
            continue
        finally:
            time.sleep(PAUSE)
        for code, ticker in codes.items():
            f, q = frames[ticker], quotes.get(code)
            if not q or not q['previous'] or before[day] not in f.index or not f.close.get(before[day], 0) > 0:
                continue
            factor = f['adj close'] / f.close
            step = factor[day] / factor[before[day]] - 1 if day in f.index and factor[day] > 0 else float('nan')
            rows.append((day, ticker, q['previous'] / f.close[before[day]] - 1, step))
    t = pd.DataFrame(rows, columns=['day', 'ticker', 'gap', 'dividend'])
    for name, part in (('除息日', t[t.dividend > 1e-5]), ('其他日子', t[~(t.dividend > 1e-5)])):
        off = part[part.gap.abs() > 1e-4]
        print(f'{name}：核对 {len(part)}，不同 {len(off)}')
        for r in off.sort_values('gap', key=abs, ascending=False).head(25).itertuples():
            print(f'   {r.day.date()} {r.ticker} 官方前收比 Yahoo 前收 {r.gap:+.3%}（当天除息约 {r.dividend:.3%}）')


def dropped_rows(end):
    """Rows whose opening price the scan calls unknown (outside the day's range), or that it refuses."""
    import yfinance as yf
    head('C. 开盘价不可信、或整行没有采用的日线')
    counts, lines = Counter(), []
    for ticker in data.universe().ticker:
        raw = strategy.by_session(yf.Ticker(ticker).history(start='2020-01-01', end=(end + pd.Timedelta(days=1)).date().isoformat(),
                              interval='1d', auto_adjust=False, actions=False, raise_errors=True, timeout=15))
        used = data._validated(raw).index
        for day in raw.index[data.unknown_opens(raw)]:
            counts['开盘价不可信'] += 1
            lines.append(f'{ticker} {day.date()} 开盘 {raw.open[day]:.4g}（最高 {raw.high[day]:.4g} 最低 {raw.low[day]:.4g}）')
        for day in raw.index.difference(used):
            counts['没有采用'] += 1
            lines.append(f'{ticker} {day.date()} 没有采用 ' + str({k: float(raw.loc[day, k]) for k in data.DAILY_FIELDS}))
    print(dict(counts))
    print('\n'.join(lines))


def suspicious_dividends(raw):
    """On an ex-date the quoted price falls by about the dividend. A step in the factor without a fall is suspect."""
    head('D. 分红调整和当天跌幅对不对得上')
    for ticker, f in raw.items():
        factor = f['adj_close'] / f.close
        step, move = factor / factor.shift() - 1, f.close.pct_change(fill_method=None)
        opened = f.open / f.close.shift() - 1
        for day in f.index[step.abs() > .05]:
            print(f'{ticker} {day.date()} 分红约 {step[day]:.1%} 开盘 {opened[day]:+.1%} 收盘 {move[day]:+.1%} 复权后 {(1 + move[day]) * (1 + step[day]) - 1:+.1%}')
        back = f.index[(step < -1e-4)]
        if len(back):
            print(f'{ticker} 复权因子倒退：', '、'.join(str(d.date()) for d in back[:5]))


def signal_days(raw, features, signals):
    head('F. 信号日的数据问题')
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


def half_day_later(scan):
    """Yahoo has real prices on the evening of a half-day and one flat price later. Which signals will that take away?"""
    if scan.date not in half_days():
        return
    head(f'G. {scan.date.date()} 只开半天：以后行情变成一个价格，今天的信号还在不在')
    bench, gone, real = data.get_prices(data.BENCHMARK, 'live').close, [], 0
    # A repaired row is not stored, so those stocks are read again and completed the same way.
    quotes = stock_quotes(scan.date, [int(t[:-3]) for t in scan.requested]) if scan.bar_repairs else {}
    for t, s in scan.signals.items():
        f = data.get_prices(t, 'live', official=lambda day, before=False: {} if before else quotes)
        real += f.volume.iloc[-1] > 0
        today = s[s.date.eq(scan.date) & s.state.eq('READY')]
        f.loc[f.index[-1], ['open', 'high', 'low']] = f.close.iloc[-1]
        f.loc[f.index[-1], 'volume'] = 0
        later = strategy.signals(strategy.features_from_closes(f, bench))
        later = later[later.date.eq(scan.date) & later.state.eq('READY')]
        gone += [f'{t} {r.side}' for r in today.itertuples() if r.side not in set(later.side)]
    print(f'现在有成交量的 {real} 只；以后会消失的信号：', '、'.join(gone) or '没有')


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


def index_lines(day):
    """The index part of the newest report as printed, and what the reader makes of it. First, because nothing else runs without it."""
    head(f'官方日报 {day.date()} 的恒指栏')
    try:
        text = _read(day, lambda body: len(body) >= 16384)[:16384]
    except ReportUnavailable as e:
        return print('读不到：', e)
    lines = text.splitlines()
    for i in sorted({j for k, line in enumerate(lines) if re.search(r'DATE:|closing|HANG SENG INDEX', line, re.I) for j in (k - 1, k, k + 1) if 0 <= j < len(lines)}):
        print(i, repr(lines[i][:160]))
    try:
        print('读出收盘', hsi_close(day))
    except ValueError as e:
        print('认不出：', type(e).__name__, e)


def index_rows(days):
    """Every index row still online: the shapes the numbers come in, and the rows the reader refuses."""
    head(f'最近 {len(days)} 份日报的恒指栏')
    shapes, bad = Counter(), []
    for day in days:
        time.sleep(PAUSE)
        try:
            text = _read(day, lambda body: len(body) >= 16384)[:16384]
        except ReportUnavailable as e:
            bad.append((str(day.date()), str(e)))
            continue
        row = next((line.strip() for line in text.splitlines() if line.strip().startswith('HANG SENG INDEX')), '没有这一行')
        shapes[' '.join(re.sub(r'\d', '9', re.sub(r'\d+(?=\.)', '9', row)).split())] += 1
        try:
            _parse_close(text, day)
        except ValueError as e:
            bad.append((str(day.date()), row, str(e)))
    for shape, n in shapes.most_common():
        print(n, shape)
    print('读不出的：', *(bad or ['没有']), sep='\n  ')


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--recent', type=int, default=20, help='latest sessions to compare; HKEX keeps about two months online')
    p.add_argument('--layout', action='store_true', help="also print a piece of the report's raw text")
    a = p.parse_args()
    newest = last_completed(pd.Timestamp.now(tz='UTC'))
    index_lines(newest)
    index_rows(sessions(newest - pd.Timedelta(days=70), newest)[-a.recent:])
    previous_closes(sessions(newest - pd.Timedelta(days=70), newest)[-a.recent:], {int(c): t for c, t in zip(data.universe().code, data.universe().ticker)})
    scan = scan_market('live')
    print('行情日期', scan.date.date(), '可扫描', len(scan.features), '排除', scan.errors, '指数补数', scan.index_repairs)
    raw = raw_rows()
    raw.pop(data.BENCHMARK, None)
    if a.layout:
        layout(scan.date)
    print('和官方核对', scan.official)
    for t in scan.stale:
        print('  最新行情不能用：', scan.errors[t])
    if scan.bar_repairs:
        print(f'{len(scan.bar_repairs)} 只的最新一天是官方日报补的，日线没有存下来，下面 A 到 F 跳过它们：', '、'.join(scan.bar_repairs))
    if not raw:
        half_day_later(scan)
        return 0
    coverage(raw, scan.date)
    oddities(raw)
    codes = {int(c): t for c, t in zip(data.universe().code, data.universe().ticker)}
    suspicious_dividends(raw)
    dropped_rows(scan.date)
    compare(raw, sessions(scan.date - pd.Timedelta(days=70), scan.date)[-a.recent:], codes)
    signal_days(raw, scan.features, {t: s for t, s in scan.signals.items() if t in raw})
    half_day_later(scan)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
