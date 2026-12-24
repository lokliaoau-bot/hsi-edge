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
from edge import data, strategy  # noqa: E402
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
                if abs(gap) <= .0006:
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


def refetch(raw, end):
    """Do missing or zero-volume rows come back when Yahoo is asked for a short range around them?"""
    import yfinance as yf
    head('F. 缺的日线，换个短区间能不能取回')
    asks, latest = [], sessions('2020-01-02', end)[-61:]
    for ticker, f in raw.items():
        gone = [(d, '缺') for d in sessions(f.index[0], end).difference(f.index)]
        flat = [(d, '零成交') for d in f.index[f.volume.le(0)].difference(half_days())]
        half = [(d, '半日市') for d in f.index[f.volume.le(0)].intersection(half_days())[-1:]]
        asks += [(ticker, d, why) for d, why in gone + flat + half
                 if d in latest or (why != '半日市' and int(d.strftime('%j')) % 6 == 0) or (why == '半日市' and ticker < '0100')]
    counts = Counter()
    for ticker, day, why in asks:
        f, out = raw[ticker], []
        for before, after in ((6, 4), (20, 15), (0, 1)):
            try:
                h = data._normalize(yf.Ticker(ticker).history(
                    start=(day - pd.Timedelta(days=before)).date().isoformat(),
                    end=(day + pd.Timedelta(days=after)).date().isoformat(),
                    interval='1d', auto_adjust=False, actions=False, raise_errors=True, timeout=15))
                row = h.loc[day] if day in h.index else None
                both = h.index.intersection(f.index).difference([day])
                same = np.allclose(h.loc[both, 'close'], f.loc[both, 'close'], rtol=1e-6) if len(both) else None
                out.append(None if row is None else (*(round(float(row[c]), 4) for c in ('open', 'high', 'low', 'close', 'adj close', 'volume')), same))
            except Exception as exc:
                out.append(type(exc).__name__)
        good = [isinstance(o, tuple) and np.isfinite(o[:6]).all() and o[5] > 0 for o in out]
        counts[why, any(good)] += 1
        print(ticker, day.date(), why, '取回' if any(good) else '取不回', out)
    print({f'{k[0]} {"取回" if k[1] else "取不回"}': v for k, v in counts.items()})
    probe = {}
    for back in (9, 12, 15, 20, 25, 30, 40, 60, 90, 120, 250):
        day = sessions('2020-01-02', end)[-back]
        try:
            probe[str(day.date())] = len(stock_quotes(day, [5, 700, 9999]))
        except ReportUnavailable as exc:
            probe[str(day.date())] = str(exc)
        time.sleep(PAUSE)
    print('旧日报还读得到吗：', probe)


def dropped_rows(end):
    """Rows Yahoo does have but clean() refuses. The scan then reports them as missing."""
    import yfinance as yf
    head('H. Yahoo 有、但被校验丢掉的日线')
    why, rows = Counter(), []
    for ticker in data.universe().ticker:
        raw = data._normalize(yf.Ticker(ticker).history(start='2020-01-01', end=(end + pd.Timedelta(days=1)).date().isoformat(),
                              interval='1d', auto_adjust=False, actions=False, raise_errors=True, timeout=15))
        kept = strategy.clean(data.adjust_dividends(raw)).index
        for day in raw.index.difference(kept):
            r = raw.loc[day]
            if not np.isfinite(r[['open', 'high', 'low', 'close', 'adj close', 'volume']].astype(float)).all():
                why['空值'] += 1; print(ticker, day.date(), '空值', r.to_dict()); continue
            low, high = min(r.low, r.close), max(r.high, r.close)
            kind = '开盘低于最低' if r.open < low else '开盘高于最高' if r.open > high else '其他'
            if r.close > r.high or r.close < r.low: kind += '+收盘出界'
            why[kind] += 1
            at = raw.index.get_loc(day)
            rows.append((ticker, day, r, raw.close.iloc[at - 1], kind, max(low / r.open, r.open / high) - 1))
        time.sleep(.2)
    print(dict(why))
    for ticker, day, r, before, kind, gap in rows:
        first = ''
        if day > end - pd.Timedelta(days=720):
            try:
                h = yf.Ticker(ticker).history(start=day.date().isoformat(), end=(day + pd.Timedelta(days=1)).date().isoformat(),
                                              interval='1h', auto_adjust=False, actions=False, raise_errors=True, timeout=15)
                first = '小时线首根 开%.4f 高%.4f 低%.4f；全日 高%.4f 低%.4f' % (*h.iloc[0][['Open', 'High', 'Low']], h.High.max(), h.Low.min())
            except Exception as exc:
                first = type(exc).__name__
        official = ''
        if day > end - pd.Timedelta(days=58):
            try:
                official = stock_quotes(day, [int(ticker[:4])])
                body = _read(day, lambda b: False).replace('\r', '')
                at = body.find('SALES RECORDS FOR ALL STOCKS', 20000)
                code = int(ticker[:4])
                import re
                for m in list(re.finditer(rf'\n *{code} [A-Z]', body[at:]))[:1]:
                    print('   成交记录原文', repr(body[at + m.start():at + m.start() + 900]))
                m = re.search('SALES RECORDS FOR ALL STOCKS', body[at:]); print(repr(body[at:at + 900]))
            except ReportUnavailable as exc:
                official = str(exc)
        print(f'{ticker} {day.date()} {kind} 超出 {gap:.2%} 开{r.open:.4f} 高{r.high:.4f} 低{r.low:.4f} 收{r.close:.4f} 前收{before:.4f} 量{r.volume:,.0f}', first, official)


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
    f = raw['0300.HK']
    print(f.loc['2024-07-01':'2024-10-15', ['open', 'high', 'low', 'close', 'volume', 'adj_close']].to_string())


def rule_versions(scan):
    """What the r5 change (repairs compare the quoted close) did to the real sample. Counts only."""
    head('D. r4 与 r5 在真实数据上差多少')
    now, repair = {}, strategy.repair_volume_defects

    def before_r5(f, half_days=()):
        fixed = repair(f.drop(columns='close_raw', errors='ignore'), half_days)
        return fixed.assign(close_raw=f.close_raw) if 'close_raw' in f else fixed
    bench = data.get_prices(data.BENCHMARK, 'live').close
    frames = {t: data.get_prices(t, 'live') for t in scan.features}
    for name, rule in (('r5', repair), ('r4', before_r5)):
        strategy.repair_volume_defects = rule
        try:
            fs = {t: strategy.features_from_closes(f, bench) for t, f in frames.items()}
        finally:
            strategy.repair_volume_defects = repair
        ss = {t: strategy.signals(f) for t, f in fs.items()}
        now[name] = (fs, ss)
        ready = sum(int(s.state.eq('READY').sum()) for s in ss.values())
        copy = type(scan)(**{**scan.__dict__, 'features': fs, 'signals': ss})
        print(name, 'READY', ready, '完成交易', len(all_trades(copy, 20, strategy.Config())[0]),
              'est_bar', sum(int(f.est_bar.sum()) for f in fs.values()),
              'est_uncertain', sum(int(f.est_uncertain.sum()) for f in fs.values()))
    changed = []
    for t in frames:
        a, b = (now[k][0][t] for k in ('r5', 'r4'))
        for day in a.index[a.est_bar.ne(b.est_bar)]:
            changed.append(f'{t} {day.date()}')
    print('补数不同的日子：', '；'.join(changed) or '没有')
    return now['r5']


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
    dropped_rows(scan.date)
    return 0
    shared = coverage(raw, scan.date)
    oddities(raw)
    planned = sessions('2020-01-02', scan.date)
    picks = {planned[int(i)] for i in np.linspace(0, len(planned) - 1, a.days)} | set(planned[-a.recent:])
    picks |= set(shared[:12]) | {d for d in half_days() if planned[0] <= d <= scan.date}
    codes = {int(c): t for c, t in zip(data.universe().code, data.universe().ticker)}
    suspicious_dividends(raw)
    refetch(raw, scan.date)
    compare(raw, sorted(d for d in picks if d > scan.date - pd.Timedelta(days=60)), codes)
    features, signals = rule_versions(scan)
    signal_days(raw, features, signals)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
