"""Shared, append-only record of real-data research runs (branch `research-ledger` on origin).

Why: a local CSV cannot stop a second look at the locked test period. Two processes can both read
an empty file, and a CI checkout never sees an artifact uploaded by an earlier run. Here every
real-data run is RESERVED on the remote branch before any price is read, and the reservation is a
plain `git push` of one new commit. Git refuses a non-fast-forward push, so of two concurrent
reservations only one lands; the other re-reads the ledger and re-checks the rules. A reservation
is never removed: a crashed or failed run still uses up its attempt. Results are written once
under results/<run_id>.json with their SHA-256 in trials.csv; an existing result is never replaced.

Rules enforced here (research/PREREGISTRATION.md):
- locked test period: at most one reservation per hypothesis, ever (any status);
- development period: a second or later run needs a written reason, recorded in the row.
Standard library + git only. Never force-pushes, never rewrites history.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

BRANCH = 'research-ledger'
PAUSE = 30                       # seconds before the ledger is read again when nobody knows whether the last push arrived
FIELDS = ['run_id', 'utc', 'hypothesis', 'period', 'status', 'code_sha', 'main_sha', 'prereg_sha256',
          'code_hash', 'reason', 'result_file', 'result_sha256', 'summary']
IDENT = ['-c', 'user.name=hsi-edge-research', '-c', 'user.email=research@users.noreply.github.com']


class LedgerError(RuntimeError):
    """The ledger refused the request or could not be reached: do not read any data."""


def _git(cwd, *args, check=True):
    # Results are checked by hash, so git must not rewrite line endings (the Windows default does).
    r = subprocess.run(['git', '-c', 'core.autocrlf=false', *args], cwd=cwd, capture_output=True, encoding='utf-8')
    if check and r.returncode:
        raise LedgerError(f"git {' '.join(args[:2])} 失败：{(r.stderr or r.stdout).strip()[:300]}")
    return r


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Ledger:
    def __init__(self, repo: Path, remote: str = 'origin', branch: str = BRANCH, attempts: int = 3):
        self.repo, self.remote, self.branch, self.attempts = Path(repo), remote, branch, attempts

    # ---- reading -------------------------------------------------------------------------
    def _checkout(self, tmp: Path) -> Path:
        """Fresh copy of the remote ledger in a temporary worktree; an empty one if the branch is new."""
        work = tmp / 'ledger'
        fetched = _git(self.repo, 'fetch', '--no-tags', self.remote, f'+refs/heads/{self.branch}:refs/ledger/{self.branch}',
                       check=False)
        exists = fetched.returncode == 0
        if not exists and "couldn't find remote ref" not in (fetched.stderr + fetched.stdout).lower():
            raise LedgerError(f'读不到远端研究记录：{(fetched.stderr or fetched.stdout).strip()[:300]}')
        self._orphan = None
        if exists:
            _git(self.repo, 'worktree', 'add', '--detach', str(work), f'refs/ledger/{self.branch}')
        else:                                   # first record: an empty history of its own
            self._orphan = f'ledger-new-{uuid.uuid4().hex[:8]}'
            _git(self.repo, 'worktree', 'add', '--detach', str(work), 'HEAD')
            _git(work, 'checkout', '-q', '--orphan', self._orphan)
            _git(work, 'rm', '-rfq', '--cached', '.')
            for p in work.iterdir():
                if p.name != '.git':
                    shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
        return work

    def _cleanup(self, work: Path):
        _git(self.repo, 'worktree', 'remove', '--force', str(work), check=False)
        _git(self.repo, 'worktree', 'prune', check=False)
        if getattr(self, '_orphan', None):
            _git(self.repo, 'branch', '-D', self._orphan, check=False)

    @staticmethod
    def _validate_rows(rows: list[dict], where: str):
        reserved, finished, attempted = {}, set(), set()
        identity = ('hypothesis', 'period', 'code_sha', 'main_sha', 'prereg_sha256', 'code_hash', 'reason')
        for row in rows:
            rid, hypothesis, period, status = (row[k] for k in ('run_id', 'hypothesis', 'period', 'status'))
            if (not hypothesis or hypothesis != hypothesis.strip() or period not in ('dev', 'test')
                    or not rid.startswith(f'{hypothesis}-{period}-') or '/' in rid or chr(92) in rid
                    or status not in ('reserved', 'completed', 'failed')):
                raise LedgerError(f'{where} 的运行身份或状态无效')
            if status == 'reserved':
                key = (hypothesis, period)
                if rid in reserved or (key in attempted and (period == 'test' or not row['reason'].strip())):
                    raise LedgerError(f'{where} 包含重复预约或没有理由的开发期重跑')
                reserved[rid] = row
                attempted.add(key)
            else:
                if (rid not in reserved or rid in finished
                        or any(row[k] != reserved[rid][k] for k in identity)):
                    raise LedgerError(f'{where} 的结束记录没有匹配的唯一预约')
                finished.add(rid)
            if status == 'completed':
                digest = row['result_sha256']
                if (row['result_file'] != f'results/{rid}.json' or len(digest) != 64
                        or any(ch not in '0123456789abcdef' for ch in digest)):
                    raise LedgerError(f'{where} 的结果路径或哈希无效')
            elif row['result_file'] or row['result_sha256']:
                raise LedgerError(f'{where} 的未完成记录不应含结果')

    @classmethod
    def _parse_rows(cls, data: bytes, where: str) -> list[dict]:
        if not data.endswith(b'\n'):
            raise LedgerError(f'{where} 缺少完整的末行，无法核对是否已经预约')
        try:
            # Parse each historical snapshot, not just the newest one: otherwise a later
            # append could close an unfinished quoted field around a hidden reservation.
            fh = io.StringIO(data.decode('utf-8'), newline='')
            reader = csv.DictReader(fh, strict=True)
            if reader.fieldnames != FIELDS:
                raise LedgerError(f'{where} 表头损坏，无法核对是否已经预约')
            rows = list(reader)
            if any(None in row or None in row.values() for row in rows):
                raise LedgerError(f'{where} 字段损坏，无法核对是否已经预约')
            cls._validate_rows(rows, where)
            return rows
        except (UnicodeError, csv.Error) as e:
            raise LedgerError(f'{where} 格式损坏，无法核对是否已经预约') from e

    def _rows(self, work: Path) -> list[dict]:
        # A non-force Git commit can still remove/edit earlier rows. Checking HEAD alone
        # would then allow a second locked test. Require a complete visible, linear
        # history in which every CSV blob is a byte-for-byte extension of its predecessor.
        # This cannot detect remote history wholesale replacement: protect the branch
        # against deletion/force-push on GitHub too.
        p = work / 'trials.csv'
        head = _git(work, 'rev-parse', '--verify', 'HEAD', check=False)
        if head.returncode:
            if not getattr(self, '_orphan', None) or p.exists() or p.is_symlink():
                raise LedgerError('研究记录历史无法核对')  # only a new, empty orphan is allowed
            return []
        history = [line.split() for line in _git(work, 'rev-list', '--reverse', '--parents',
                                                '--topo-order', 'HEAD').stdout.splitlines()]
        if not history or any(len(row) > 2 for row in history):
            raise LedgerError('研究记录历史不是完整的线性提交记录')
        shallow = Path(_git(work, 'rev-parse', '--git-path', 'shallow').stdout.strip())
        if not shallow.is_absolute():
            shallow = work / shallow
        if shallow.is_file() and set(shallow.read_text().split()) & {row[0] for row in history}:
            raise LedgerError('研究记录历史不完整，无法核对是否已经预约')
        before, rows = b'', []
        for commit, *_ in history:
            # subprocess as bytes: text-mode Git output would normalize CRLF in the CSV.
            blob = subprocess.run(['git', 'show', f'{commit}:trials.csv'], cwd=work, capture_output=True)
            where = f'研究记录历史 {commit[:7]}'
            if blob.returncode or not blob.stdout.startswith(before):
                raise LedgerError(f'{where} 改动或删除了旧记录')
            parsed = self._parse_rows(blob.stdout, where)
            if parsed[:len(rows)] != rows:
                raise LedgerError(f'{where} 改动了旧记录的解析结果')
            before, rows = blob.stdout, parsed
        if not p.is_file() or p.is_symlink() or p.read_bytes() != before:
            raise LedgerError('研究记录历史和当前 trials.csv 不一致')
        return rows

    def rows(self) -> list[dict]:
        with tempfile.TemporaryDirectory() as tmp:
            work = self._checkout(Path(tmp))
            try:
                return self._rows(work)
            finally:
                self._cleanup(work)

    # ---- writing -------------------------------------------------------------------------
    def _append_and_push(self, build, message: str):
        """build(work, rows) -> (new_rows, extra_files) or raises LedgerError. Retries on a lost race."""
        last = sent = None
        new_rows: list[dict] = []
        for _ in range(self.attempts):
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    work = self._checkout(Path(tmp))
                except LedgerError as e:
                    if not sent:
                        raise                           # nothing was written: the caller may simply start again
                    last = str(e)
                    time.sleep(PAUSE)
                    continue
                try:
                    if sent and _git(work, 'merge-base', '--is-ancestor', sent, 'HEAD', check=False).returncode == 0:
                        return new_rows                 # the last push did land; nothing could be read right after it
                    rows = self._rows(work)
                    new_rows, files = build(work, rows)
                    self._validate_rows(rows + new_rows, '拟追加的研究记录')
                    p = work / 'trials.csv'
                    write_header = not p.exists()
                    with p.open('a', encoding='utf-8', newline='') as fh:
                        w = csv.DictWriter(fh, fieldnames=FIELDS)
                        if write_header:
                            w.writeheader()
                        w.writerows(new_rows)
                    for rel, data in files.items():
                        target = work / rel
                        if target.exists():
                            raise LedgerError(f'{rel} 已存在：研究结果只写一次，不覆盖')
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(data)
                    _git(work, 'add', '-A')
                    _git(work, *IDENT, 'commit', '-q', '-m', message)
                    sent = _git(work, 'rev-parse', 'HEAD').stdout.strip()
                    pushed = _git(work, 'push', self.remote, f'HEAD:refs/heads/{self.branch}', check=False)
                    if pushed.returncode == 0:
                        return new_rows
                    last = (pushed.stderr or pushed.stdout).strip()[:300]
                    if self._landed(work):
                        return new_rows
                finally:
                    self._cleanup(work)
        raise LedgerError(f'研究记录推送失败（可能有人同时在跑，也可能已经写进去、只是没收到回复；先看 {self.branch} 分支再决定）：{last}')

    def _landed(self, work: Path) -> bool:
        """Whether a push that reported an error reached the remote anyway (connection lost after it was accepted).

        Trying again would then find our own row and refuse it: the only locked test run would be spent
        without reading a price, or a finished result would be reported as lost."""
        ref = f'refs/ledger/{self.branch}'
        _git(self.repo, 'fetch', '--no-tags', self.remote, f'+refs/heads/{self.branch}:{ref}', check=False)
        return _git(work, 'merge-base', '--is-ancestor', 'HEAD', ref, check=False).returncode == 0

    def reserve(self, hypothesis: str, period: str, meta: dict, reason: str = '') -> str:
        run_id = f"{hypothesis}-{period}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"

        def build(work, rows):
            mine = [r for r in rows if r['hypothesis'] == hypothesis and r['period'] == period]
            if period == 'test' and mine:
                raise LedgerError(f'{hypothesis} 的锁定检验期已经预约过（{mine[0]["run_id"]}，状态 {mine[0]["status"]}）：只能跑一次')
            if period == 'dev' and mine and not reason.strip():
                raise LedgerError(f'{hypothesis} 的开发期已有 {len({r["run_id"] for r in mine})} 次记录：重跑必须写理由')
            row = {k: '' for k in FIELDS}
            row.update(run_id=run_id, utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                       hypothesis=hypothesis, period=period, status='reserved', reason=reason.strip(),
                       **{k: meta.get(k, '') for k in ('code_sha', 'main_sha', 'prereg_sha256', 'code_hash')})
            return [row], {}

        self._append_and_push(build, f'reserve {run_id}')
        return run_id

    def _finish(self, run_id: str, status: str, summary: str, result: dict | None):
        def build(work, rows):
            mine = [r for r in rows if r['run_id'] == run_id]
            if not mine:
                raise LedgerError(f'没有找到预约 {run_id}')
            if any(r['status'] in ('completed', 'failed') for r in mine):
                raise LedgerError(f'{run_id} 已经结束，不能再写')
            row = dict(mine[0])
            row.update(utc=datetime.now(timezone.utc).isoformat(timespec='seconds'), status=status,
                       summary=summary.replace('\n', ' ')[:500])
            files = {}
            if result is not None:
                data = json.dumps(result, ensure_ascii=False, indent=2, default=str).encode('utf-8')
                rel = f'results/{run_id}.json'
                files[rel] = data
                row.update(result_file=rel, result_sha256=sha256(data))
            return [row], files

        self._append_and_push(build, f'{status} {run_id}')

    def complete(self, run_id: str, result: dict, summary: str):
        self._finish(run_id, 'completed', summary, result)

    def fail(self, run_id: str, error: str):
        self._finish(run_id, 'failed', error, None)

    def result(self, run_id: str) -> tuple[dict, dict]:
        """(completed row, result JSON) after checking the stored SHA-256."""
        with tempfile.TemporaryDirectory() as tmp:
            work = self._checkout(Path(tmp))
            try:
                done = [r for r in self._rows(work) if r['run_id'] == run_id and r['status'] == 'completed']
                if len(done) != 1:
                    raise LedgerError(f'{run_id} 不是一次已完成的记录')
                row = done[0]
                data = (work / row['result_file']).read_bytes()
                if sha256(data) != row['result_sha256']:
                    raise LedgerError(f'{run_id} 的结果文件和记录的哈希不一致')
                return row, json.loads(data.decode('utf-8'))
            finally:
                self._cleanup(work)


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS)
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()
