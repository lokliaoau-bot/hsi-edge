"""Pooled exploratory backtest across the whole universe, with a random-timing control.

Run:  python research/pooled_backtest.py --mode live [--reps 20] [--out research/results/pooled.json]
Statistics live in edge/research.py (shared with build_site.py); see its docstring for limits.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from edge.research import CAVEATS, COSTS, pooled, verdict  # noqa: E402
from edge.scanner import scan_market  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['demo', 'live'], default='live')
    p.add_argument('--reps', type=int, default=20)
    p.add_argument('--out', default=None)
    a = p.parse_args()
    if a.mode == 'demo':
        print('合成数据流程测试。以下数值只用于核对程序。')
    scan = scan_market(a.mode)
    report = dict(mode=a.mode, data_date=str(scan.date.date()), covered=len(scan.features),
                  requested=len(scan.requested), excluded=scan.errors, costs=COSTS, caveats=CAVEATS,
                  ready_signals=int(sum((s.state == 'READY').sum() for s in scan.signals.values())),
                  results={})
    for horizon in (5, 10, 20):
        for reward in (3.0, 5.0):
            res = pooled(scan, horizon, reward, a.reps)
            res['verdict'] = verdict(res, mode=a.mode)
            key = f'h{horizon}_r{int(reward)}'
            report['results'][key] = res
            r, gap = res['all'], res.get('signal_minus_random', {})
            print(f"{key}: n={r.get('n')} meanR={r.get('mean')} t={r.get('t')} win={r.get('win_rate')} | "
                  f"random meanR={res.get('random_control', {}).get('mean')} | gap={gap.get('mean')} t={gap.get('t')}")
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
        print('saved', a.out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
