"""Forward journal: record each trading day's candidates before anyone knows how they turn out.

A backtest is always run after the fact; only signals written down on the day can test the rules
honestly (METHODOLOGY.md ch.21, G4). The daily live build writes build/journal_input.json and the
deploy workflow appends it to the `journal` branch:

    python -m edge.journal append build/journal_input.json journal/
    python -m edge.journal summary journal/

Append-only by construction: the first record of a trading day wins, later runs of the same day are
logged as duplicates, older days are logged as stale, and no existing line is ever rewritten.
Synthetic (demo) data is refused. Standard library only, so the workflow step needs no pip install.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

SIGNAL_COLS = ['data_date', 'recorded_utc', 'strategy_version', 'code_sha', 'ticker', 'code', 'side', 'state',
               'score', 'close', 'stop', 'target', 'stop_pct', 'anchor', 'break_date', 'gates']
RUN_COLS = ['run_utc', 'data_date', 'mode', 'strategy_version', 'code_sha', 'requested', 'covered',
            'n_ready', 'n_watch', 'status']
CANDIDATE_STATES = ('READY', 'WATCH')
ROW_KEYS = ('ticker', 'code', 'side', 'state', 'score', 'close', 'stop', 'target', 'stop_pct', 'anchor', 'break_date')


def make_input(payload: dict) -> dict:
    """The small part of a build payload the journal needs: run facts + today's candidates."""
    m, q = payload['meta'], payload['quality']
    rows = []
    for r in payload['rank']:
        if r.get('state') in CANDIDATE_STATES:
            row = {k: r.get(k) for k in ROW_KEYS}
            row['gates'] = ';'.join(r.get('gates') or [])
            rows.append(row)
    return dict(data_date=m['data_date'], built_utc=m['built_utc'], mode=m['mode'],
                strategy_version=(m.get('strategy') or {}).get('version'), code_sha=m.get('code'),
                requested=q['requested'], covered=q['covered'], candidates=rows)


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline='', encoding='utf-8') as fh:
        return list(csv.DictReader(fh))


def _append(path: Path, cols: list[str], rows: list[dict]) -> None:
    new = not path.exists() or path.stat().st_size == 0
    with path.open('a', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction='raise', lineterminator='\n')
        if new:
            w.writeheader()
        w.writerows({k: ('' if v is None else v) for k, v in r.items()} for r in rows)


def append(inp: dict, journal_dir) -> str:
    """Append one build to the journal. Returns 'recorded', 'duplicate' or 'stale'."""
    if inp.get('mode') != 'live':
        raise ValueError('only live data is journaled; synthetic data never mixes with real records')
    for k in ('data_date', 'built_utc', 'strategy_version'):
        if not inp.get(k):
            raise ValueError(f'journal input missing {k}')
    if not isinstance(inp.get('candidates'), list):
        raise ValueError('journal input missing candidates list')
    d = Path(journal_dir)
    d.mkdir(parents=True, exist_ok=True)
    done = {r['data_date'] for r in _read(d / 'runs.csv') if r.get('status') == 'recorded'}
    date = inp['data_date']
    status = 'duplicate' if date in done else 'stale' if done and date < max(done) else 'recorded'
    if status == 'recorded':
        _append(d / 'signals.csv', SIGNAL_COLS,
                [dict(data_date=date, recorded_utc=inp['built_utc'], strategy_version=inp['strategy_version'],
                      code_sha=inp.get('code_sha'), **c) for c in inp['candidates']])
    states = [c.get('state') for c in inp['candidates']]
    _append(d / 'runs.csv', RUN_COLS,
            [dict(run_utc=inp['built_utc'], data_date=date, mode=inp['mode'], strategy_version=inp['strategy_version'],
                  code_sha=inp.get('code_sha'), requested=inp.get('requested'), covered=inp.get('covered'),
                  n_ready=states.count('READY'), n_watch=states.count('WATCH'), status=status)])
    return status


def summary(journal_dir) -> dict | None:
    """Counts for the phone app; None when nothing has been recorded yet."""
    d = Path(journal_dir)
    days = sorted(r['data_date'] for r in _read(d / 'runs.csv') if r.get('status') == 'recorded')
    if not days:
        return None
    states = [r.get('state') for r in _read(d / 'signals.csv')]
    return dict(days=len(days), first=days[0], last=days[-1], ready=states.count('READY'), watch=states.count('WATCH'))


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == 'append':
        status = append(json.loads(Path(argv[1]).read_text(encoding='utf-8')), argv[2])
        print(f'journal: {status}')
        return 0
    if len(argv) == 2 and argv[0] == 'summary':
        print(json.dumps(summary(argv[1]), ensure_ascii=False))
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
