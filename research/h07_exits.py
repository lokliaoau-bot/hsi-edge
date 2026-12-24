"""H07 trend-exit experiment, exactly as pre-registered in research/PREREGISTRATION.md.

Real data runs only from GitHub (Actions -> "研究实验（真实行情）" -> Run workflow), from `main`,
because the Claude cloud sandbox cannot reach Yahoo. Locally the same command works when the
machine can push to origin:
    python research/h07_exits.py --period dev [--reason "为什么重跑"]
    python research/h07_exits.py --period test --dev-run-id H07-dev-...      # once, ever
Smoke test on synthetic prices (no checks, writes nothing):
    python research/h07_exits.py --mode demo --period test   (synthetic data starts in 2024)

Before any price is read, a real run must pass, in this order (each refusal exits 2 or 3):
1. the pre-registration is verified against the live remote `main` (ls-remote SHA = origin/main,
   H07 and its isolation section present there, working-tree file byte-identical to main's);
2. test period only: the development result is read from the shared ledger, its hash checked, its
   decision recomputed here, and the code and pre-registration must be the ones it ran with;
3. the run is reserved on the shared ledger branch `research-ledger` (edge/ledger.py): the locked
   test period once per hypothesis ever, development re-runs only with a written reason.
Data isolation: every stock of the frozen 95-name snapshot and the benchmark are cut at the period's
last usable session BEFORE features and signals are computed; no current-scan eligibility is used.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from edge import h07  # noqa: E402
from edge.ledger import Ledger, LedgerError  # noqa: E402

TRIALS = ROOT / 'research' / 'TRIALS.csv'
RESULTS = ROOT / 'research' / 'results'
PREREG = 'research/PREREGISTRATION.md'
REMOTE_REPO = 'github.com/lokliaoau-bot/hsi-edge'
# Everything that can change a result: rules, execution, costs/statistics, data loading, the frozen
# stock list, the ledger and this runner. Any change between the development and the locked test run
# refuses the locked test run.
CODE_FILES = ['edge/h07.py', 'edge/h07_protocol.py', 'edge/backtest.py', 'edge/strategy.py', 'edge/calendar.py',
              'edge/research.py', 'edge/data.py', 'edge/ledger.py', 'data/hsi_constituents.csv',
              'research/h07_exits.py', 'requirements-lock.txt', 'RULE_REGISTRY.yaml', 'edge/__init__.py']
FIELDS = ['run_id', 'run_utc', 'hypothesis', 'variant', 'period', 'commit', 'data_date', 'n', 'mean_r', 't',
          'delta_r', 'delta_t', 'decision', 'notes']


class Refused(SystemExit):
    """A guard failed: nothing was reserved and no price was read."""


def git(root: Path, *args: str) -> str | None:
    try:
        return subprocess.run(['git', *args], cwd=root, capture_output=True, encoding='utf-8', check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None


def code_hash(root: Path = ROOT, files: list[str] | None = None) -> str:
    h = hashlib.sha256()
    for rel in files or CODE_FILES:
        h.update(rel.encode() + b'\0' + (root / rel).read_bytes() + b'\0')
    return h.hexdigest()


def verify_preregistration(root: Path = ROOT, remote: str = 'origin', expect_repo: str | None = REMOTE_REPO, *,
                           name: str = 'H07', marks: tuple = ('## H07 趋势离场', h07.ISOLATION_MARK),
                           sections: tuple | None = None, files: list[str] | None = None) -> dict:
    """Fail closed unless the live remote main carries the pre-registration of this experiment and this checkout
    uses it verbatim. research/x01_rank.py passes its own name, headings, sections and code files."""
    url = (git(root, 'remote', 'get-url', remote) or '').strip()
    if expect_repo:
        host, path = expect_repo.split('/', 1)
        allowed = {base + suffix for base in (f'https://{host}/{path}', f'git@{host}:{path}',
                   f'ssh://git@{host}/{path}') for suffix in ('', '.git')}
        push_url = (git(root, 'remote', 'get-url', '--push', '--all', remote) or '').strip()
        if url not in allowed or push_url not in allowed:
            raise Refused(f'未运行：读写远端不是 {expect_repo}')
    live = git(root, 'ls-remote', remote, 'refs/heads/main')
    if not live or not live.split():
        raise Refused('未运行：连不上远端 main，无法核对预注册')
    sha = live.split()[0]
    tracked = (git(root, 'rev-parse', f'{remote}/main') or '').strip()
    if tracked != sha:
        raise Refused(f'未运行：本地的 {remote}/main（{tracked[:7] or "没有"}）不是远端最新的 main（{sha[:7]}），先 git fetch')
    text = git(root, 'show', f'{sha}:{PREREG}')
    if not text or any(mark not in text for mark in marks):
        raise Refused(f'未运行：远端 main 上的 research/PREREGISTRATION.md 还没有完整的 {name} 登记。预注册合并以后才能跑真实数据。')
    main_bytes = subprocess.run(['git', 'show', f'{sha}:{PREREG}'], cwd=root, capture_output=True, check=True).stdout
    if (root / PREREG).read_bytes() != main_bytes:
        raise Refused('未运行：本地的 research/PREREGISTRATION.md 和远端 main 不一致（门槛可能被改过）')
    if expect_repo:
        if (git(root, 'rev-parse', 'HEAD') or '').strip() != sha:
            raise Refused('未运行：执行版本不是远端 main')
        for rel in files or CODE_FILES:
            version = subprocess.run(['git', 'show', f'{sha}:{rel}'], cwd=root, capture_output=True)
            path = root / rel
            if version.returncode or not path.is_file() or path.read_bytes() != version.stdout:
                raise Refused(f'未运行：{rel} 与远端版本不符')
    rules = h07_rules(main_bytes.decode('utf-8'), sections)
    return dict(main_sha=sha, prereg_sha256=hashlib.sha256(rules.encode('utf-8')).hexdigest(),
                prereg_file_sha256=hashlib.sha256(main_bytes).hexdigest())


RULE_SECTIONS = ('## 通用设定', '## H07 趋势离场')


def h07_rules(text: str, sections: tuple | None = None) -> str:
    """The parts of the pre-registration that govern H07: the general settings and the H07 section with
    its sub-sections (each from its '## ' heading to the next '## ' heading). The locked test run is bound
    to the hash of these parts only, so later pre-registrations (S01, step 3, ...) appended to the same
    file do not lock H07 out, while any change to H07's own rules or the general gates does."""
    sections = sections or RULE_SECTIONS
    parts, current = {}, None
    for line in text.splitlines(keepends=True):
        if line.startswith('## '):
            current = next((h for h in sections if line.startswith(h)), None)
            if current in parts:
                raise Refused(f'未运行：预注册里有两个“{current}”小节')
            if current:
                parts[current] = []
        if current:
            parts[current].append(line)
    missing = [h for h in sections if h not in parts]
    if missing:
        raise Refused('未运行：预注册缺少 ' + '、'.join(missing))
    # Trailing blank lines depend on what follows a section, so they are not part of the rules.
    return '\n\n'.join(''.join(parts[h]).rstrip() for h in sections) + '\n'


def trusted_dev(ledger: Ledger, run_id: str, meta: dict) -> tuple[str, dict]:
    """Selected variant and development decision, only from a completed ledger record that this code re-derives."""
    try:
        row, res = ledger.result(run_id)
    except LedgerError as e:
        raise Refused(f'未运行：{e}')
    if row['hypothesis'] != h07.HYPOTHESIS or row['period'] != 'dev' or res.get('mode') != 'live' \
            or res.get('hypothesis') != h07.HYPOTHESIS or res.get('period') != 'dev':
        raise Refused('未运行：这条记录不是真实数据的 H07 开发期结果')
    if row['prereg_sha256'] != meta['prereg_sha256']:
        raise Refused('未运行：开发期跑的时候用的预注册和现在的不一样')
    if row['code_hash'] != meta['code_hash']:
        raise Refused('未运行：开发期之后实验代码改过；锁定检验期必须用同一份代码')
    if (res.get('run_id') != run_id or any(not row.get(k) or res.get(k) != row[k]
            for k in ('prereg_sha256','code_hash','code_sha','main_sha'))
            or row['code_sha'] != row['main_sha']):
        raise Refused('未运行：开发期结果与登记的身份不一致')
    try:
        recomputed = h07.decide(res)
    except (TypeError, ValueError, KeyError, OverflowError, AttributeError) as e:
        raise Refused('未运行：开发期统计字段缺失或无效') from e
    if recomputed['selected'] != (res.get('decision') or {}).get('selected') or \
            recomputed['per_variant'] != (res.get('decision') or {}).get('per_variant'):
        raise Refused('未运行：记录里的开发期结论和按数据重算的不一致')
    selected = recomputed['selected']
    if selected not in h07.SIMPLER_FIRST:
        raise Refused('未运行：开发期没有变体通过门槛，按预注册不跑锁定检验期')
    return selected, recomputed


def load_prefix(mode: str, period: str, refresh: bool = False, loader=None, tickers=None, cfg=None, db_path=None):
    """Features and signals of every stock computed on prices cut at the period's last usable session.

    The period end is fixed from the calendar first (development: the last session of 2023; test: the
    latest completed session), and the default loader (`edge.data.get_history`) asks Yahoo only for
    rows up to it and cuts before adjusting, cleaning or validating, so no later row can reject a
    stock. The benchmark is cut the same way; the data date is its last bar. Rows are cut again here
    before features() (defence in depth for custom loaders). Failures are recorded per stock; nothing
    is filtered by today's scan."""
    from edge.calendar import last_completed
    from edge.data import BENCHMARK, get_history, universe
    from edge.strategy import Config, features, signals, clean
    cfg = cfg or Config()
    _, end = h07.period_bounds(period, last_completed(pd.Timestamp.now(tz='UTC')))
    if loader is None:
        def loader(t, m, r):
            return get_history(t, end, m, r, db_path=db_path)
    from edge.calendar import sessions
    bench = loader(BENCHMARK, mode, refresh).loc[:end]
    if bench.empty:
        raise ValueError('恒指没有行情')
    if mode == 'live' and bench.index[-1] != end:      # same rule as the scanner: no stale benchmark
        raise ValueError(f'恒指没有 {end.date()} 的行情（数据截至 {bench.index[-1].date()}），不运行')
    # Same check as edge/scanner.py: a gap in the benchmark would hide the same gap in a stock and let
    # its 61-session completeness gate pass, and would distort relative strength. Refuse the whole run.
    if not sessions(bench.index[0], bench.index[-1]).equals(bench.index):
        raise ValueError('恒指历史缺少交易日或含非交易日 K 线，不运行')
    if not clean(bench).index.equals(bench.index):
        raise ValueError('恒指存在无效行情，不运行')
    data_date = bench.index[-1]
    _, end = h07.period_bounds(period, data_date)
    bench = bench.loc[:end]
    feats, sigs, failures = {}, {}, {}
    for t in (tickers if tickers is not None else universe().ticker.tolist()):
        try:
            raw = loader(t, mode, refresh).loc[:end]          # cut BEFORE any feature is computed
            if (not raw.index.is_unique or not raw.index.is_monotonic_increasing or
                    (len(raw) and not raw.index.isin(sessions(raw.index[0], end)).all())):
                raise ValueError('无效股票交易日序列')
            raw = clean(raw)
            if len(raw) < 65:
                failures[t] = f'截止 {end.date()} 只有 {len(raw)} 根日线'
                continue
            f = features(raw, bench, cfg)
            feats[t], sigs[t] = f, signals(f, cfg)
        except Exception as e:                                # recorded, never silently dropped
            failures[t] = f'{type(e).__name__}: {e}'
    return feats, sigs, failures, data_date


def fmt(x):
    return '' if x is None else f'{x:.6f}'


def trial_rows(res: dict, run_id: str, run_utc: str, commit: str, data_date: str, only: list[str]) -> list[dict]:
    rows = []
    for name in only:
        rec = res['variants'][name]
        o, d = rec['own'], rec.get('delta') or {}
        if name == h07.CONTROL:
            decision = 'control'
        else:
            decision = 'pass' if res['decision']['per_variant'][name]['hypothesis'] else 'fail'
        notes = f"unresolved={rec['unresolved']}"
        if name != h07.CONTROL:
            notes += f"; delta_n={d.get('n', 0)}; delta_cost15={fmt(rec['delta_cost15'].get('mean'))}"
            if rec.get('delta_halves'):
                notes += '; ' + '; '.join(f"{h}={fmt(v.get('mean'))}" for h, v in rec['delta_halves'].items())
        rows.append(dict(run_id=run_id, run_utc=run_utc, hypothesis=h07.HYPOTHESIS, variant=name, period=res['period'],
                         commit=commit, data_date=data_date, n=o.get('n', 0), mean_r=fmt(o.get('mean')), t=fmt(o.get('t')),
                         delta_r=fmt(d.get('mean')), delta_t=fmt(d.get('t')), decision=decision, notes=notes))
    return rows


def append_trials(rows: list[dict], path: Path) -> None:
    new = not path.exists() or path.stat().st_size == 0
    with path.open('a', encoding='utf-8', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)


def main(argv=None, ledger: Ledger | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['live', 'demo'], default='live')
    p.add_argument('--period', choices=['dev', 'test'], required=True)
    p.add_argument('--reason', default='', help='开发期重跑的理由（会写进研究记录）')
    p.add_argument('--dev-run-id', default='', help='锁定检验期必填：研究记录里那次开发期的 run_id')
    p.add_argument('--refresh', action='store_true')
    a = p.parse_args(argv)
    if a.mode == 'demo':                                        # smoke test only: no checks, no writes
        names = [h07.CONTROL, 'E02c'] if a.period == 'test' else None
        feats, sigs, failures, data_date = load_prefix('demo', a.period)
        res = h07.evaluate(feats, sigs, a.period, data_date, names=names)
        print('合成数据流程测试。未读取真实行情，未预约或写入研究记录，不评价策略。')
        for name, step in res['variants'].items():
            print(f"{name} 完成 {step['own']['n']} 笔模拟交易")
        return 0

    try:
        meta = verify_preregistration()
        meta.update(code_sha=(git(ROOT, 'rev-parse', 'HEAD') or 'unknown').strip(), code_hash=code_hash())
        ledger = ledger or Ledger(ROOT)
        names, dev_decision, selected = None, None, None
        if a.period == 'test':
            if not a.dev_run_id:
                raise Refused('未运行：跑锁定检验期要给 --dev-run-id')
            selected, dev_decision = trusted_dev(ledger, a.dev_run_id, meta)
            names = [h07.CONTROL, selected]
    except Refused as e:
        print(e.code, file=sys.stderr)
        return 2
    try:
        run_id = ledger.reserve(h07.HYPOTHESIS, a.period, meta, a.reason)
    except LedgerError as e:
        print(f'未运行：{e}', file=sys.stderr)
        return 3
    print('研究记录已预约：', run_id)
    RESULTS.mkdir(parents=True, exist_ok=True)
    draft = RESULTS / f'unregistered-{run_id}.json'            # a reserved run cannot be repeated: keep its result
    try:
        feats, sigs, failures, data_date = load_prefix('live', a.period, a.refresh)
        if not feats:
            raise ValueError('无可用股票，不能记为已完成的真实研究')
        res = h07.evaluate(feats, sigs, a.period, data_date, names=names)
        if a.period == 'test':
            res['final'] = h07.final_verdict(dev_decision, res['decision'], selected)
            res['dev_run_id'] = a.dev_run_id
        run_utc = datetime.now(timezone.utc).isoformat(timespec='seconds')
        res.update(mode='live', run_id=run_id, run_utc=run_utc, data_date=str(data_date.date()), loaded=len(feats),
                   failures=failures, **meta)
        res['summary_zh'] = h07.plain_summary(res)
        with draft.open('x', encoding='utf-8') as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2, default=str)
        ledger.complete(run_id, res, res['summary_zh'])
    except Exception as e:
        if draft.exists():
            print(f'结果已经算好，但没能写进研究记录；先存在 {draft.name}，请保留这个文件', file=sys.stderr)
        try:
            ledger.fail(run_id, f'{type(e).__name__}: {e}')
        finally:
            raise
    print(res['summary_zh'])
    out = draft.rename(RESULTS / f'{run_id}.json')             # one file per run: run_id is unique
    append_trials(trial_rows(res, run_id, run_utc, meta['code_sha'][:7], res['data_date'], names or list(h07.VARIANTS)),
                  TRIALS)
    print('saved', out.relative_to(ROOT), '| research-ledger:', run_id)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
