"""Preflight evidence for a future real H07 runner. Does not run any experiment.

This check proves the exact preregistration bytes exist at the remote main tip
reported by Git. It does not prove the data is unseen, the origin is trusted, or
a locked-period attempt has never occurred. The runner remains disabled until
those separate requirements are implemented.
"""
import hashlib
import re
import subprocess
from pathlib import Path

REGISTRATION = 'research/PREREGISTRATION.md'
REQUIRED = (
    '## H07 趋势离场',
    '### H07 数据隔离与口径补充',
    '2023-12-29',
    '60 个港交所交易日',
    '锁定检验期',
    'research/TRIALS.csv',
)


def _git(root, *args):
    try:
        proc = subprocess.run(['git', *args], cwd=root, capture_output=True,
                              check=True, timeout=30)
        return proc.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('cannot verify remote main registration; real experiment blocked') from exc


def verify_main_registration(root):
    """Require exact local/remote preregistration match; fail closed on any error.

    The repository must already have the advertised remote main commit object
    (fetch it separately if needed). Do not trust a potentially stale
    remote-tracking ref or uncommitted local Markdown.
    """
    root = Path(root)
    advertised = _git(root,'ls-remote','--exit-code','origin','refs/heads/main')
    match = re.fullmatch(rb'([0-9a-f]{40}|[0-9a-f]{64})\trefs/heads/main\r?\n?',advertised)
    if not match:
        raise ValueError('ambiguous remote main reference')
    sha = match.group(1).decode('ascii')
    remote = _git(root,'show',f'{sha}:{REGISTRATION}')
    try:
        local = (root/REGISTRATION).read_bytes()
        text = remote.decode('utf-8')
    except (OSError,UnicodeError) as exc:
        raise ValueError('registration unavailable or invalid') from exc
    if any(marker not in text for marker in REQUIRED):
        raise ValueError('H07 isolation supplement not registered on remote main')
    if local != remote:
        raise ValueError('local preregistration differs from remote main')
    return dict(main_sha=sha, registration_sha256=hashlib.sha256(remote).hexdigest(),
                registration_verified=True, real_experiment_authorized=False)
