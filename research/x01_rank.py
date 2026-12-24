"""X01: rank all stocks every 20 sessions, exactly as registered in research/PREREGISTRATION.md, section X01.

Real data only from GitHub (Actions -> "研究实验（真实行情）"), from `main`:
    python research/x01_rank.py --period coverage                       # counts stocks, computes no return
    python research/x01_rank.py --period dev [--reason "为什么重跑"]
    python research/x01_rank.py --period test --dev-run-id X01-dev-...   # once, ever; needs the owner's yes
Invented prices, nothing checked or recorded:
    python research/x01_rank.py --mode demo --period dev

Admission is the same as for H07 (research/h07_exits.py): registration checked against the live main, the locked
test only after a completed development run whose conclusion is computed again here, and the run reserved on the
`research-ledger` branch before any price is read. The coverage check reserves nothing, because it cannot show a result.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from edge import x01  # noqa: E402
from edge.calendar import half_days, last_completed, sessions  # noqa: E402
from edge.ledger import Ledger, LedgerError  # noqa: E402

spec = importlib.util.spec_from_file_location('h07_exits', ROOT / 'research' / 'h07_exits.py')
common = importlib.util.module_from_spec(spec)
spec.loader.exec_module(common)
Refused = common.Refused

CODE_FILES = ['edge/x01.py', 'edge/strategy.py', 'edge/calendar.py', 'edge/data.py', 'edge/ledger.py', 'edge/h07.py',
              'data/hsi_constituents.csv', 'research/x01_rank.py', 'research/h07_exits.py', 'requirements-lock.txt', 'edge/__init__.py']
HEADING = '## X01 全部股票排队比较'
SECTIONS = ('## 通用设定', '## H07 趋势离场', '## S01-v1', HEADING)      # X01 refers to the admission rules and the valid bars there
ROUNDS, PAUSE = 5, 30                                                  # a dropped connection must not use up a run


def verify() -> dict:
    meta = common.verify_preregistration(ROOT, name='X01', marks=(HEADING,), sections=SECTIONS, files=CODE_FILES)
    return dict(meta, code_sha=(common.git(ROOT, 'rev-parse', 'HEAD') or 'unknown').strip(), code_hash=common.code_hash(ROOT, CODE_FILES))


def load(period: str, loader=None, pause: float = PAUSE) -> tuple[x01.Panel, dict]:
    """Prices of the frozen 95 stocks, cut at the end of the period before anything is computed, and what failed."""
    from edge.data import long_history, no_answer, universe
    from edge.strategy import repair_volume_defects
    end = last_completed(pd.Timestamp.now(tz='UTC')) if period == 'test' else pd.Timestamp(x01.DEV_END)
    loader = loader or (lambda t: long_history(t, end, x01.START))
    listed = universe()
    bars, failures, left = {}, {}, listed.ticker.tolist()
    for turn in range(ROUNDS):
        if turn:
            time.sleep(pause)
        again = []
        for t in left:
            try:
                bars[t] = repair_volume_defects(loader(t).loc[:end], half_days())
            except Exception as e:
                if no_answer(e):
                    again.append(t)
                else:
                    failures[t] = f'{type(e).__name__}: {e}'
        left = again
        if not left:
            break
    if left:
        raise RuntimeError(f'{len(left)} 只股票一直连不上数据源，不用残缺的名单做研究：' + '、'.join(left[:5]))
    behind = [t for t in bars if bars[t].index[-1] != end]
    if period == 'test' and len(behind) > 2:                            # same limit as the phone page
        raise RuntimeError(f'{len(behind)} 只股票还没有 {end.date()} 的行情，数据源没有更新完')
    order = [t for t in listed.ticker if t in bars]
    return x01.make_panel({t: bars[t] for t in order}, sessions(x01.START, end), dict(zip(listed.ticker, listed.sector))), failures


def demo_panel(period: str, edge: float = 0., stocks: int = 60, seed: int = 1) -> x01.Panel:
    """Invented prices. `edge`: extra return per 20 sessions of a stock at the front of the V1 queue over the average."""
    days = sessions(x01.START, x01.DEV_END if period == 'dev' else '2026-12-23')
    rng, n = np.random.default_rng(seed), len(days)
    steps = .012 * rng.standard_normal((n, 1)) + .018 * rng.standard_normal((n, stocks))
    price, close, top = np.zeros(stocks), np.empty((n, stocks)), None
    for i in range(n):
        if edge and i > 240:
            near = close[i - 1] / close[i - 240:i].max(0)
            steps[i] += edge / 20 * 2 * (x01.percentile(near) - .5) / .8
        price = price + steps[i]
        close[i] = 50 * np.exp(price)
    opening = np.vstack([close[:1], close[:-1]]) * np.exp(.002 * rng.standard_normal((n, stocks)))
    volume = 4e6 * np.exp(.5 * rng.standard_normal((n, stocks)))
    bars = {}
    for j in range(stocks):
        o, c = opening[:, j], close[:, j]
        bars[f'{j:04d}.DEMO'] = pd.DataFrame(dict(open=o, high=np.maximum(o, c) * 1.004, low=np.minimum(o, c) * .996, close=c,
                                                  volume=volume[:, j], close_raw=c), index=days)
    return x01.make_panel(bars, days)


def trusted_dev(ledger: Ledger, run_id: str, meta: dict) -> dict:
    """The development result behind a locked test run, from the ledger, with its conclusion computed again."""
    try:
        row, res = ledger.result(run_id)
    except LedgerError as e:
        raise Refused(f'未运行：{e}')
    if (row['hypothesis'], row['period'], res.get('mode'), res.get('period')) != (x01.HYPOTHESIS, 'dev', 'live', 'dev') or res.get('run_id') != run_id:
        raise Refused('未运行：这条记录不是真实数据的 X01 开发期结果')
    for key, what in (('prereg_sha256', '用的预注册'), ('code_hash', '用的程序')):
        if not row[key] or row[key] != meta[key] or res.get(key) != row[key]:
            raise Refused(f'未运行：开发期{what}和现在的不一样')
    try:
        again = x01.judge({v: res['variants'][v]['periods'] for v in x01.VARIANTS}, {v: res['variants'][v]['skipped'] for v in x01.VARIANTS}, 'dev')
        same = again['selected'] == res['selected'] and all(again['variants'][v]['checks'] == res['variants'][v]['checks'] for v in x01.VARIANTS)
    except (KeyError, TypeError, ValueError) as e:
        raise Refused('未运行：开发期结果缺少字段') from e
    if not same:
        raise Refused('未运行：记录里的开发期结论和按数据重算的不一致')
    if again['selected'] is None:
        raise Refused('未运行：开发期没有指标通过门槛，按预注册不跑锁定检验期')
    return again


def trial_rows(res: dict) -> list[dict]:
    rows = []
    for name, v in res['variants'].items():
        b, x, net = v['plain']['b'], v['plain']['x'], v['plain']['net']
        show = lambda value: '' if value is None else f'{value:.5f}'
        rows.append(dict.fromkeys(common.FIELDS, '') | dict(
            run_id=res['run_id'], run_utc=res['run_utc'], hypothesis=x01.HYPOTHESIS, variant=name, period=res['period'],
            commit=res['code_sha'][:7], data_date=res['data_date'], n=b['n'], t=show(b['t']), decision='pass' if v['informative'] else 'fail',
            notes=f"unit=20-session return, not R; b={show(b['mean'])}; t_nw3={show(b['t_robust'])}; x={show(x['mean'])}; net={show(net['mean'])}; "
                  f"net_t={show(net['t'])}; pays={v['pays']}; skipped={v['skipped']}"))
    return rows


def coverage_text(c: dict, failures: dict) -> str:
    enough = c['usable'] >= x01.MIN_PERIODS['dev'] and min(c['before_2018'], c['usable'] - c['before_2018']) >= x01.MIN_PERIODS['half']
    return (f'覆盖检查（只数股票，没有计算任何收益）：一共 {c["planned"]} 期，{c["usable"]} 期够 {x01.MIN_STOCKS} 只股票'
            f'（2011–2017 年 {c["before_2018"]} 期，2018–2023 年 {c["usable"] - c["before_2018"]} 期），每期 {c["fewest"]}–{c["most"]} 只。'
            + ('可以跑开发期。' if enough else '期数不够，按登记不能跑。')
            + (f'\n读不出来的股票 {len(failures)} 只：' + '；'.join(f'{t} {why}' for t, why in failures.items()) if failures else ''))


def main(argv=None, ledger: Ledger | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['live', 'demo'], default='live')
    p.add_argument('--period', choices=['coverage', 'dev', 'test'], required=True)
    p.add_argument('--reason', default='', help='开发期重跑的理由（会写进研究记录）')
    p.add_argument('--dev-run-id', default='', help='锁定检验期必填：研究记录里那次开发期的 run_id')
    a = p.parse_args(argv)
    if a.mode == 'demo':
        print('合成数据流程测试：没有读真实行情，没有写研究记录，不评价任何指标。')
        panel = demo_panel('test' if a.period == 'test' else 'dev')
        if a.period == 'coverage':
            print(coverage_text(x01.coverage(panel, half_days(), 'dev'), {}))
        else:
            res = x01.evaluate(panel, half_days(), a.period)
            print('完成：', '，'.join(f'{name} {v["plain"]["b"]["n"]} 期' for name, v in res['variants'].items()))
        return 0

    dev = None
    try:
        meta = verify()
        ledger = ledger or Ledger(ROOT)
        if a.period == 'test':
            if not a.dev_run_id:
                raise Refused('未运行：跑锁定检验期要给 --dev-run-id')
            dev = trusted_dev(ledger, a.dev_run_id, meta)
    except Refused as e:
        print(e.code, file=sys.stderr)
        return 2
    common.RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc)
    if a.period == 'coverage':
        panel, failures = load('dev')
        found = x01.coverage(panel, half_days(), 'dev')
        out = common.RESULTS / f'X01-coverage-{stamp:%Y%m%dT%H%M%SZ}.json'
        out.write_text(json.dumps(dict(meta, run_utc=stamp.isoformat(timespec='seconds'), failures=failures, **found), ensure_ascii=False, indent=2), encoding='utf-8')
        print(coverage_text(found, failures))
        return 0
    try:
        run_id = ledger.reserve(x01.HYPOTHESIS, a.period, meta, a.reason)
    except LedgerError as e:
        print(f'未运行：{e}', file=sys.stderr)
        return 3
    print('研究记录已预约：', run_id)
    draft = common.RESULTS / f'unregistered-{run_id}.json'            # a reserved run cannot be repeated: keep its result
    try:
        panel, failures = load(a.period)
        res = x01.evaluate(panel, half_days(), a.period, [dev['selected']] if dev else None)
        res.update(meta, mode='live', run_id=run_id, run_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                   data_date=str(panel.days[-1].date()), loaded=len(panel.tickers), failures=failures)
        if dev:
            res.update(final=x01.final_verdict(dev, res), dev_run_id=a.dev_run_id)
        res['summary_zh'] = x01.plain_summary(res, res.get('final'))
        with draft.open('x', encoding='utf-8') as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        ledger.complete(run_id, res, res['summary_zh'])
    except Exception as e:
        if draft.exists():
            print(f'结果已经算好，但没能写进研究记录；先存在 {draft.name}，请保留这个文件', file=sys.stderr)
        try:
            ledger.fail(run_id, f'{type(e).__name__}: {e}')
        finally:
            raise
    print(res['summary_zh'])
    out = draft.rename(common.RESULTS / f'{run_id}.json')
    common.append_trials(trial_rows(res), common.TRIALS)
    print('saved', out.relative_to(ROOT), '| research-ledger:', run_id)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
