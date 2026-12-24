"""Ranking experiments, exactly as registered in research/PREREGISTRATION.md: X01 (price and volume) and X02 (short positions).

Real data only from GitHub (Actions -> "研究实验（真实行情）"), from `main`:
    python research/x01_rank.py --study X01 --period coverage            # counts stocks, computes no return
    python research/x01_rank.py --study X01 --period dev [--reason "为什么重跑"]
    python research/x01_rank.py --study X01 --period test --dev-run-id X01-dev-...      # once, ever; needs the owner's yes
Invented prices, nothing checked or recorded:
    python research/x01_rank.py --mode demo --period dev

Order of a real run: the registration is checked against the live main; for the locked test, the development run on the
ledger is checked and its conclusion computed again; prices are read and stocks counted; the run is reserved on the
`research-ledger` branch; only then is any return computed. So a failed download uses up nothing, and once a result
can exist the attempt has been spent.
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

CODE_FILES = ['edge/x01.py', 'edge/sfc.py', 'edge/strategy.py', 'edge/calendar.py', 'edge/data.py', 'edge/ledger.py', 'edge/h07.py',
              'data/hsi_constituents.csv', 'research/x01_rank.py', 'research/h07_exits.py', 'requirements-lock.txt', 'edge/__init__.py']
HEADINGS = {'X01': '## X01 全部股票排队比较', 'X02': '## X02 空头仓位'}
BASIS = ('## 通用设定', '## H07 趋势离场', '## S01-v1')              # the admission rules and the definition of a valid bar
ROUNDS, PAUSE = 5, 30
MAX_BEHIND, MAX_REFUSED = 2, 5                                         # stocks; more means the source, not the stock, has a problem


def sections(study: str) -> tuple:
    return (*BASIS, *(HEADINGS[name] for name in HEADINGS if name <= study))        # X02 builds on the text of X01


def verify(study: str) -> dict:
    meta = common.verify_preregistration(ROOT, name=study, marks=(HEADINGS[study],), sections=sections(study), files=CODE_FILES)
    return dict(meta, code_sha=(common.git(ROOT, 'rev-parse', 'HEAD') or 'unknown').strip(), code_hash=common.code_hash(ROOT, CODE_FILES))


def load(period: str, loader=None, pause: float = PAUSE) -> tuple[x01.Panel, dict]:
    """Prices of the frozen 95 stocks, cut at the end of the period before anything is computed, and what was left out."""
    from edge.data import forget_answers, long_history, no_answer, not_listed_yet, universe
    from edge.strategy import repair_volume_defects
    end = last_completed(pd.Timestamp.now(tz='UTC')) if period == 'test' else pd.Timestamp(x01.DEV_END)
    loader = loader or (lambda t: long_history(t, end, x01.START))
    listed = universe()
    bars, refused, unlisted, left = {}, {}, [], listed.ticker.tolist()
    for turn in range(ROUNDS):
        if turn:
            time.sleep(pause)
            forget_answers()
        again = []
        for t in left:
            try:
                bars[t] = repair_volume_defects(loader(t).loc[:end], half_days())
            except Exception as e:
                if no_answer(e):
                    again.append(t)
                elif not_listed_yet(e):
                    unlisted.append(t)
                else:
                    refused[t] = f'{type(e).__name__}: {e}'
        left = again
        if not left:
            break
    behind = [t for t in bars if bars[t].index[-1] != end]
    for problem, stocks, most in (('一直连不上数据源', left, 0), (f'没有 {end.date()} 的行情', behind, MAX_BEHIND), ('数据有错、不能用', list(refused), MAX_REFUSED)):
        if len(stocks) > most:
            raise RuntimeError(f'{len(stocks)} 只股票{problem}，不用残缺的名单做研究：' + '、'.join(stocks[:8]))
    order = [t for t in listed.ticker if t in bars]
    panel = x01.make_panel({t: bars[t] for t in order}, sessions(x01.START, end), dict(zip(listed.ticker, listed.sector)))
    return panel, dict(loaded=len(order), refused=refused, not_listed_yet=unlisted, behind=behind,
                       dates={t: [str(bars[t].index[0].date()), str(bars[t].index[-1].date())] for t in order})


def load_positions(panel: x01.Panel, period: str, download=None) -> tuple[x01.Study, dict]:
    """The SFC files that the ranking days of this period use, and X02 built on them."""
    from edge import sfc
    download = download or sfc.download
    reported = sfc.reporting_days(panel.days[-1])
    at = panel.days.searchsorted(reported)
    positions, problems = {}, {}

    def usable(k):
        day = reported[k]
        if day not in positions and str(day.date()) not in problems:
            try:
                got = download(day)
                if got is None:
                    problems[str(day.date())] = '证监会没有这一份'
                else:
                    positions[day] = got
            except sfc.BadFile as e:
                problems[str(day.date())] = str(e)
        return day in positions

    blank = x01.x02({}, panel.days, reported, sfc.KNOWN_AFTER, sfc.TOO_OLD)
    for t, _ in x01.calendar_of(blank, panel, half_days(), period):
        k = next((k for k in range(int((at + sfc.KNOWN_AFTER <= t).sum()) - 1, -1, -1) if t - at[k] > sfc.TOO_OLD or usable(k)), None)
        if k is not None and k >= 4 and t - at[k] <= sfc.TOO_OLD:
            usable(k - 4)
    return x01.x02(positions, panel.days, reported, sfc.KNOWN_AFTER, sfc.TOO_OLD), dict(files=len(positions), missing_files=problems)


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


def demo_positions(panel: x01.Panel, seed: int = 1):
    """Invented SFC files: every stock a slowly changing number of days of its turnover."""
    rng, level = np.random.default_rng(seed), {}

    def download(day):
        i = panel.days.get_loc(day)
        level['x'] = level.get('x', rng.normal(0, .8, len(panel.tickers))) + .1 * rng.standard_normal(len(panel.tickers))
        return pd.Series(np.exp(level['x']) * np.nanmedian(panel.turnover[max(0, i - 59):i + 1], axis=0), index=panel.tickers)
    return download


def trusted_dev(study: x01.Study, ledger: Ledger, run_id: str, meta: dict) -> dict:
    """The development result behind a locked test run, from the ledger, with its conclusion computed again."""
    try:
        row, res = ledger.result(run_id)
    except LedgerError as e:
        raise Refused(f'未运行：{e}')
    if (row['hypothesis'], row['period'], res.get('mode'), res.get('period')) != (study.name, 'dev', 'live', 'dev') or res.get('run_id') != run_id:
        raise Refused(f'未运行：这条记录不是真实数据的 {study.name} 开发期结果')
    for key, what in (('prereg_sha256', '用的预注册'), ('code_hash', '用的程序')):
        if not row[key] or row[key] != meta[key] or res.get(key) != row[key]:
            raise Refused(f'未运行：开发期{what}和现在的不一样')
    try:
        kept = {v: res['variants'][v] for v in study.variants}
        again = x01.judge(study, {v: r['periods'] for v, r in kept.items()}, {v: r['skipped'] for v, r in kept.items()}, 'dev')
        same = again['selected'] == res['selected'] and all(again['variants'][v]['checks'] == r['checks'] for v, r in kept.items())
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
            run_id=res['run_id'], run_utc=res['run_utc'], hypothesis=res['hypothesis'], variant=name, period=res['period'],
            commit=res['code_sha'][:7], data_date=res['data_date'], n=b['n'], t=show(b['t']), decision='pass' if v['informative'] else 'fail',
            notes=f"unit=20-session return, not R; b={show(b['mean'])}; t_nw3={show(b['t_robust'])}; x={show(x['mean'])}; net={show(net['mean'])}; "
                  f"net_t={show(net['t'])}; pays={v['pays']}; skipped={v['skipped']}"))
    return rows


def coverage_text(study: x01.Study, c: dict, period: str, left_out: dict) -> str:
    said = [f'{study.name} 覆盖检查（只数股票，没有计算任何收益）：一共 {c["planned"]} 期，{c["usable"]} 期够 {x01.MIN_STOCKS} 只股票'
            + (f'（2017 年底以前 {c["before_2018"]} 期，2018–2023 年 {c["usable"] - c["before_2018"]} 期）' if period == 'dev' else '')
            + f'，每期 {c["fewest"]}–{c["most"]} 只。各指标够数的期：' + '，'.join(f'{v} {n}' for v, n in c['by_variant'].items()) + '。' + ('期数够。' if x01.enough(study, c, period) else '期数不够，按登记不计算收益，也不算用掉一次试验。')]
    if left_out.get('not_listed_yet'):
        said.append('那时还没有上市的：' + '、'.join(left_out['not_listed_yet']))
    if left_out.get('refused'):
        said.append('数据有错、没有用的：' + '；'.join(f'{t} {why}' for t, why in left_out['refused'].items()))
    if left_out.get('missing_files'):
        said.append(f'证监会文件缺 {len(left_out["missing_files"])} 份：' + '、'.join(list(left_out['missing_files'])[:10]))
    return '\n'.join(said)


def main(argv=None, ledger: Ledger | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--study', choices=list(HEADINGS), default='X01')
    p.add_argument('--mode', choices=['live', 'demo'], default='live')
    p.add_argument('--period', choices=['coverage', 'dev', 'test'], required=True)
    p.add_argument('--reason', default='', help='开发期重跑的理由（会写进研究记录）')
    p.add_argument('--dev-run-id', default='', help='锁定检验期必填：研究记录里那次开发期的 run_id')
    a = p.parse_args(argv)
    period = 'dev' if a.period == 'coverage' else a.period
    if a.mode == 'demo':
        print('合成数据流程测试：没有读真实行情，没有写研究记录，不评价任何指标。')
        panel = demo_panel(period)
        study = x01.X01 if a.study == 'X01' else load_positions(panel, period, demo_positions(panel))[0]
        print(coverage_text(study, x01.coverage(study, panel, half_days(), period), period, {}))
        if a.period != 'coverage':
            res = x01.evaluate(study, panel, half_days(), period)
            print('完成：', '，'.join(f'{name} {v["plain"]["b"]["n"]} 期' for name, v in res['variants'].items()))
        return 0

    dev = None
    try:
        meta = verify(a.study)
        ledger = ledger or Ledger(ROOT)
        if a.period == 'test':
            if not a.dev_run_id:
                raise Refused('未运行：跑锁定检验期要给 --dev-run-id')
            shape = x01.X01 if a.study == 'X01' else x01.x02({}, pd.DatetimeIndex([]), pd.DatetimeIndex([]), 0, 0)
            dev = trusted_dev(shape, ledger, a.dev_run_id, meta)
    except Refused as e:
        print(e.code, file=sys.stderr)
        return 2
    panel, left_out = load(period)
    study = x01.X01
    if a.study == 'X02':
        study, files = load_positions(panel, period)
        left_out.update(files)
    cover = x01.coverage(study, panel, half_days(), period)
    said = coverage_text(study, cover, period, left_out)
    print(said)
    common.RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc)
    if a.period == 'coverage' or not x01.enough(study, cover, period):
        out = common.RESULTS / f'{study.name}-coverage-{stamp:%Y%m%dT%H%M%SZ}.json'
        out.write_text(json.dumps(dict(meta, period=period, run_utc=stamp.isoformat(timespec='seconds'), summary_zh=said, **left_out, **cover),
                                  ensure_ascii=False, indent=2), encoding='utf-8')
        return 0 if a.period == 'coverage' else 4
    try:
        run_id = ledger.reserve(study.name, period, meta, a.reason)
    except LedgerError as e:
        print(f'未运行：{e}', file=sys.stderr)
        return 3
    print('研究记录已预约：', run_id)
    draft = common.RESULTS / f'unregistered-{run_id}.json'            # a reserved run cannot be repeated: keep its result
    try:
        res = x01.evaluate(study, panel, half_days(), period, [dev['selected']] if dev else None)
        res.update(meta, mode='live', run_id=run_id, run_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                   data_date=str(panel.days[-1].date()), **left_out)
        if dev:
            res.update(final=x01.final_verdict(dev, res), dev_run_id=a.dev_run_id)
        res['summary_zh'] = x01.plain_summary(study, res, res.get('final')) + '\n' + said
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
    print('saved', out.name, '| research-ledger:', run_id)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
