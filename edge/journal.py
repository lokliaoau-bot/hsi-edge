"""Forward journal: record each trading day's candidates before anyone knows how they turn out.

A backtest is always run after the fact; only signals written down on the day can test the rules
honestly (METHODOLOGY.md ch.21, G4). The daily live build writes build/journal_input.json and the
deploy workflow appends it to the `journal` branch:

    python -m edge.journal append build/journal_input.json journal/
    python -m edge.journal summary journal/
    python -m edge.journal verify journal/     # is the record consistent, and did every commit only add lines?

Append-only by construction: the first record of a trading day wins, later runs of the same day are
logged as duplicates, older days are logged as stale, and no existing line is ever rewritten.
Late first attempts are logged but never counted as prospective observations.
Synthetic (demo) data is refused. Standard library only, so the workflow step needs no pip install.
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

SIGNAL_COLS = ['data_date', 'recorded_utc', 'strategy_version', 'code_sha', 'ticker', 'code', 'side', 'state',
               'score', 'close', 'stop', 'target', 'stop_pct', 'anchor', 'break_date', 'gates']
RUN_COLS = ['run_utc', 'data_date', 'mode', 'strategy_version', 'code_sha', 'requested', 'covered',
            'n_ready', 'n_watch', 'status']
CANDIDATE_STATES = ('READY', 'WATCH')
RUN_STATUSES = ('recorded', 'duplicate', 'stale', 'late')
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
        return list(csv.DictReader(fh, strict=True))       # an unclosed quote would swallow every later line


def _append(path: Path, cols: list[str], rows: list[dict]) -> None:
    new = not path.exists() or path.stat().st_size == 0
    with path.open('a', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction='raise', lineterminator='\n')
        if new:
            w.writeheader()
        w.writerows({k: ('' if v is None else v) for k, v in r.items()} for r in rows)


def _is_day(text: str) -> bool:
    try:
        return datetime.fromisoformat(text).date().isoformat() == text
    except ValueError:
        return False


def problems(journal_dir) -> list[str]:
    """Why the two files cannot be trusted or safely extended; empty when they are consistent.

    signals.csv is written before runs.csv, so an interrupted append leaves signals without a run. Appending
    again would store that day twice, and appending under another header would shift every later column."""
    d, found = Path(journal_dir), []
    for name, cols in (('signals.csv', SIGNAL_COLS), ('runs.csv', RUN_COLS)):
        path = d / name
        data = path.read_bytes() if path.exists() else b''
        if not data:
            continue
        try:
            data.decode('utf-8')
        except UnicodeDecodeError:
            found.append(f'{name}：有无法识别的字符')
            continue
        if data.splitlines()[0] != ','.join(cols).encode():
            found.append(f'{name}：表头和程序的字段不一致')
        if not data.endswith(b'\n'):
            found.append(f'{name}：最后一行不完整')
        try:
            if any(None in r or None in r.values() for r in _read(path)):
                found.append(f'{name}：有的行字段数不对')
        except csv.Error:
            found.append(f'{name}：引号不成对，读不出来')
    if found:
        return found                                        # the columns cannot be read by name
    signals = _read(d / 'signals.csv')
    all_runs = _read(d / 'runs.csv')
    for name, rows in (('signals.csv', signals), ('runs.csv', all_runs)):
        if not all(_is_day(r['data_date']) for r in rows):
            found.append(f'{name}：有的日期不合法')              # the page build would stop at it
    if any(r['mode'] != 'live' for r in all_runs):
        found.append('runs.csv：有的运行不是使用真实行情')
    if any(r['status'] not in RUN_STATUSES for r in all_runs):
        found.append('runs.csv：有的运行状态无法识别')
    if any(s['state'] not in CANDIDATE_STATES for s in signals):
        found.append('signals.csv：有的信号状态不合法')
    if any(s['side'] not in ('LONG', 'SHORT') or not s['ticker'] for s in signals):
        found.append('signals.csv：有的信号方向或股票代码不合法')
    recorded = [r for r in all_runs if r['status'] == 'recorded']
    runs = {r['data_date']: r for r in recorded}
    if [r['data_date'] for r in recorded] != sorted(runs):
        found.append('runs.csv：同一交易日记了两次，或日期顺序不对')
    if len({(s['data_date'], s['ticker'], s['side']) for s in signals}) != len(signals):
        found.append('signals.csv：同一天同一只股票同一方向有重复')
    states = Counter((s['data_date'], s['state']) for s in signals)
    for day in sorted({s['data_date'] for s in signals} | set(runs)):
        run = runs.get(day)
        if run is None:
            found.append(f'{day}：有信号，但没有对应的运行记录')
        elif [str(states[day, 'READY']), str(states[day, 'WATCH'])] != [run['n_ready'], run['n_watch']]:
            found.append(f'{day}：信号条数和运行记录不一致')
        elif any((s['recorded_utc'], s['code_sha']) != (run['run_utc'], run['code_sha'])
                 for s in signals if s['data_date'] == day):
            found.append(f'{day}：信号的记录时间或程序版本和运行记录不一致')
        elif any(s['strategy_version'] != run['strategy_version']
                 for s in signals if s['data_date'] == day):
            found.append(f'{day}：信号的策略版本和运行记录不一致')
    return found


def history_problems(journal_dir) -> list[str]:
    """Commits of the checked-out branch, then the working files, that changed or removed an earlier line.

    Needs the whole history (fetch-depth: 0). A force-push that replaces the history cannot be seen from
    inside it; only a branch rule on GitHub prevents that."""
    def git(*args):
        return subprocess.run(['git', *args], cwd=journal_dir, capture_output=True)
    commits = git('rev-list', '--reverse', '--topo-order', 'HEAD').stdout.decode().split()
    shallow = Path(journal_dir) / git('rev-parse', '--git-path', 'shallow').stdout.decode().strip()
    if not commits or (shallow.is_file() and set(shallow.read_text().split()) & set(commits)):
        return ['没有完整的提交历史，无法核对']
    found = []
    for name in ('signals.csv', 'runs.csv'):
        before = b''
        for commit in [*commits, None]:
            path = Path(journal_dir) / name
            now = git('show', f'{commit}:{name}').stdout if commit else path.read_bytes() if path.exists() else b''
            now = now.replace(b'\r\n', b'\n')               # a Windows checkout may rewrite line endings
            if not now.startswith(before):
                found.append(f"{name}：{commit[:7] if commit else '还没提交的文件'} 改动或删除了旧记录")
            before = now
    return found


OVERDUE = timedelta(hours=12)   # after the close: later than Yahoo's gap after midnight, before the last daily run


def overdue(journal_dir, *, now=None) -> bool:
    """Whether a failed run is worth telling the owner: no live build has succeeded for the latest session, and
    either 12 hours have passed since its close or the session before is missing too. An early attempt that a
    later one normally repairs stays quiet. Needs exchange_calendars, unlike the rest of this module."""
    from .calendar import calendar, last_completed
    now = _now_utc() if now is None else now
    found = problems(journal_dir)
    if found:
        # The workflow alerts when it cannot determine overdue, rather than
        # silence a failed build using untrustworthy journal dates.
        raise ValueError('journal is inconsistent: ' + '；'.join(found))
    built = {r.get('data_date') for r in _read(Path(journal_dir) / 'runs.csv')}      # whatever its journal status
    latest = last_completed(now)
    if str(latest.date()) in built:
        return False
    return (now - calendar().session_close(latest) >= OVERDUE
            or str(calendar().previous_session(latest).date()) not in built)


def _now_utc():
    return datetime.now(timezone.utc)


def _timestamp(value, field):
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError('timezone required')
        return stamp.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f'invalid journal timestamp: {field}') from exc


def append(inp: dict, journal_dir, *, now=None) -> str:
    """Record first timely live build; audit duplicates, stale or late attempts.

    Cutoff and close are supplied by the exchange-calendar-based build step.
    Use the journal runner's own clock, not the build's self-reported time,
    for the recorded time. Never treat a late first attempt as a signal.
    """
    if inp.get('mode') != 'live':
        raise ValueError('only live data is journaled; synthetic data never mixes with real records')
    for k in ('data_date', 'built_utc', 'strategy_version', 'session_close_utc', 'cutoff_utc'):
        if not inp.get(k):
            raise ValueError(f'journal input missing {k}')
    if not isinstance(inp.get('candidates'), list):
        raise ValueError('journal input missing candidates list')
    built = _timestamp(inp['built_utc'], 'built_utc')
    close = _timestamp(inp['session_close_utc'], 'session_close_utc')
    cutoff = _timestamp(inp['cutoff_utc'], 'cutoff_utc')
    stamp = _now_utc() if now is None else now
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError('journal clock must be timezone-aware')
    stamp = stamp.astimezone(timezone.utc)
    date = inp['data_date']
    hk = ZoneInfo('Asia/Hong_Kong')
    if close.astimezone(hk).date().isoformat() != date or cutoff <= close:
        raise ValueError('invalid journal window')
    if not close <= built <= stamp:
        raise ValueError('journal build time outside valid chronology')
    candidates = inp['candidates']
    allowed = set(ROW_KEYS) | {'gates'}
    seen = set()
    for c in candidates:
        if not isinstance(c, dict) or set(c) != allowed or c['state'] not in CANDIDATE_STATES:
            raise ValueError('invalid journal candidate')
        if c['side'] not in ('LONG', 'SHORT') or not isinstance(c['ticker'], str) or not c['ticker']:
            raise ValueError('invalid journal candidate identity')
        key = (c['ticker'], c['side'])
        if key in seen:
            raise ValueError('duplicate journal candidate')
        seen.add(key)
    d = Path(journal_dir)
    d.mkdir(parents=True, exist_ok=True)
    found = problems(d)
    if found:                                               # before anything is written
        raise ValueError('journal is inconsistent, nothing appended: ' + '；'.join(found))
    done = {r['data_date'] for r in _read(d / 'runs.csv') if r.get('status') == 'recorded'}
    # Reserve five minutes for the subsequent git commit/push. The remote
    # receipt time still needs auditing; this is not cryptographic proof.
    status = ('duplicate' if date in done else 'stale' if done and date < max(done)
              else 'late' if stamp >= cutoff - timedelta(minutes=5) else 'recorded')
    recorded = stamp.isoformat(timespec='seconds')
    if status == 'recorded':
        _append(d / 'signals.csv', SIGNAL_COLS,
                [dict(data_date=date, recorded_utc=recorded, strategy_version=inp['strategy_version'],
                      code_sha=inp.get('code_sha'), **c) for c in candidates])
    states = [c['state'] for c in candidates]
    _append(d / 'runs.csv', RUN_COLS,
            [dict(run_utc=recorded, data_date=date, mode=inp['mode'], strategy_version=inp['strategy_version'],
                  code_sha=inp.get('code_sha'), requested=inp.get('requested'), covered=inp.get('covered'),
                  n_ready=states.count('READY'), n_watch=states.count('WATCH'), status=status)])
    return status


def announced(journal_dir, since: str) -> list[dict]:
    """The READY signals the page has shown for sessions from `since` on; nothing from files that fail their check."""
    if problems(journal_dir):
        return []
    return [r for r in _read(Path(journal_dir) / 'signals.csv') if r['state'] == 'READY' and r['data_date'] >= since]


def last_built(journal_dir, before: str) -> str | None:
    """The latest session before `before` whose page was built, whatever its journal status; None without a sound record."""
    if problems(journal_dir):
        return None
    return max((r['data_date'] for r in _read(Path(journal_dir) / 'runs.csv') if r['data_date'] < before), default=None)


def summary(journal_dir) -> dict | None:
    """Counts for the phone app; None when nothing has been recorded yet; `problem` when the files are inconsistent."""
    found = problems(journal_dir)
    if found:
        return dict(problem='；'.join(found))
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
        if status == 'late' and os.environ.get('GITHUB_ACTIONS') == 'true':
            print('::warning title=这一天的信号没有计入前瞻记录::开始得太晚，离下次开盘不到 35 分钟或已经开盘，按规则不能算事前记录')
        return 0
    if len(argv) == 2 and argv[0] == 'verify':
        found = problems(argv[1]) + history_problems(argv[1])
        print('\n'.join(found) or '前瞻记录前后一致，每次提交都只增加、没有改动旧记录')
        return 1 if found else 0
    if len(argv) == 2 and argv[0] == 'overdue':             # for the workflow's alert
        print(f'overdue={str(overdue(argv[1])).lower()}')
        return 0
    if len(argv) == 2 and argv[0] == 'summary':
        print(json.dumps(summary(argv[1]), ensure_ascii=False))
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
