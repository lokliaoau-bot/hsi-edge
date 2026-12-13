"""H07 trend-exit experiment, exactly as pre-registered in research/PREREGISTRATION.md.

Run (real data, development period first):
    python research/h07_exits.py --period dev
Then, only if the development result says a variant passed, once:
    python research/h07_exits.py --period test --dev-result research/results/h07_dev_<date>.json
Smoke test on synthetic prices (writes nothing to TRIALS.csv or research/results/):
    python research/h07_exits.py --mode demo --period dev

Guards: refuses real data until the H07 isolation section is on origin/main (exit 2); refuses to
re-run the development period without --rerun-reason (exit 3); refuses the test period unless the
development file passed and TRIALS.csv has no earlier H07 test-period row.
Real Yahoo data is blocked in the Claude cloud sandbox, so the tests workflow runs this on GitHub
(job h07, PR branches claude/h07*) and uploads the JSON and TRIALS.csv as an artifact.
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from edge import h07  # noqa: E402

TRIALS = ROOT / 'research' / 'TRIALS.csv'
RESULTS = ROOT / 'research' / 'results'
FIELDS = ['run_id', 'run_utc', 'hypothesis', 'variant', 'period', 'commit', 'data_date', 'n', 'mean_r', 't',
          'delta_r', 'delta_t', 'decision', 'notes']


def git(*args: str) -> str | None:
    try:
        return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None


def preregistered_on_main() -> bool:
    text = git('show', 'origin/main:research/PREREGISTRATION.md')
    return bool(text) and '## H07 趋势离场' in text and h07.ISOLATION_MARK in text


def already_run(period: str, path: Path) -> bool:
    if not path.exists():
        return False
    with path.open(encoding='utf-8') as fh:
        return any(r.get('hypothesis') == h07.HYPOTHESIS and r.get('period') == period for r in csv.DictReader(fh))


def check_test_allowed(dev_result: dict, trials: Path) -> str:
    """Return the variant to test, or raise SystemExit with the reason."""
    if dev_result.get('hypothesis') != h07.HYPOTHESIS or dev_result.get('period') != 'dev' or dev_result.get('mode') != 'live':
        raise SystemExit('开发期结果文件不对（必须是真实数据的 H07 开发期结果）')
    selected = (dev_result.get('decision') or {}).get('selected')
    if not selected:
        raise SystemExit('开发期没有变体通过门槛：按预注册不跑锁定检验期')
    if already_run('test', trials):
        raise SystemExit('TRIALS.csv 已有 H07 锁定检验期记录：检验期只能跑一次')
    return selected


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


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['live', 'demo'], default='live')
    p.add_argument('--period', choices=['dev', 'test'], required=True)
    p.add_argument('--dev-result', help='开发期结果 JSON（跑检验期时必填）')
    p.add_argument('--refresh', action='store_true')
    p.add_argument('--rerun-reason', default='', help='开发期已有记录时重跑的理由（例如修了 bug），会写进 TRIALS.csv')
    a = p.parse_args(argv)
    live = a.mode == 'live'
    if live and not preregistered_on_main():
        print('未运行：origin/main 上的 research/PREREGISTRATION.md 还没有 H07 及其数据隔离补充。'
              '预注册合并以后才能跑真实数据。', file=sys.stderr)
        return 2
    if live and a.period == 'dev' and already_run('dev', TRIALS) and not a.rerun_reason:
        print('未运行：TRIALS.csv 已有 H07 开发期记录。重跑要写 --rerun-reason（会记进 TRIALS.csv，算一次新试验）。',
              file=sys.stderr)
        return 3
    only = list(h07.VARIANTS)
    if a.period == 'test':
        if not a.dev_result:
            raise SystemExit('跑锁定检验期要给 --dev-result')
        selected = check_test_allowed(json.loads(Path(a.dev_result).read_text(encoding='utf-8')), TRIALS) if live else 'E02c'
        only = [h07.CONTROL, selected]

    from edge.scanner import scan_market
    scan = scan_market(a.mode, refresh=a.refresh)
    res = h07.evaluate(scan.features, scan.signals, a.period, scan.date, names=only)
    run_utc = datetime.now(timezone.utc).isoformat(timespec='seconds')
    data_date = str(scan.date.date())
    commit = (git('rev-parse', '--short', 'HEAD') or 'unknown').strip()
    res.update(mode=a.mode, data_date=data_date, run_utc=run_utc, commit=commit, covered=len(scan.features),
               requested=len(scan.requested), excluded=scan.errors, summary_zh=h07.plain_summary(res))
    print(res['summary_zh'])
    if not live:
        print('（合成数据冒烟测试：不写 TRIALS.csv，不存结果）')
        return 0
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f'h07_{a.period}_{data_date}.json'
    out.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    run_id = f"H07-{a.period}-{run_utc.replace(':', '').replace('-', '')[:15]}"
    rows = trial_rows(res, run_id, run_utc, commit, data_date, only)
    if a.rerun_reason:
        for r in rows:
            r['notes'] += f'; rerun: {a.rerun_reason}'
    append_trials(rows, TRIALS)
    print('saved', out.relative_to(ROOT), '| TRIALS.csv +', len(only), 'rows')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
