"""Local synthetic-only prototype of a one-attempt experiment ledger.

A reservation consumes the locked attempt even if the process crashes. This is
not a shared remote ledger or permission to run real experiments.
"""
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

VARIANTS = ('E02a','E02b','E02c')


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _db(path):
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("""CREATE TABLE IF NOT EXISTS attempts (
        hypothesis TEXT PRIMARY KEY, variant TEXT NOT NULL,
        manifest TEXT NOT NULL, started_utc TEXT NOT NULL,
        status TEXT NOT NULL, finished_utc TEXT,
        CHECK(status IN ('RESERVED','COMPLETED','FAILED'))
    )""")
    return conn


def reserve_demo(path, *, variant, manifest_hash, development_passed, mode):
    if mode != 'synthetic' or development_passed is not True:
        raise ValueError('only passed synthetic development may reserve a demo attempt')
    if variant not in VARIANTS or not isinstance(manifest_hash,str) or not re.fullmatch('[0-9a-f]{64}',manifest_hash):
        raise ValueError('invalid variant or manifest hash')
    with closing(_db(path)) as conn, conn:
        try:
            conn.execute('INSERT INTO attempts VALUES (?,?,?,?,?,NULL)',
                         ('H07',variant,manifest_hash,_utc(),'RESERVED'))
        except sqlite3.IntegrityError as exc:
            raise ValueError('H07 locked demo attempt already consumed') from exc


def finish_demo(path, *, manifest_hash, success):
    if type(success) is not bool:
        raise ValueError('invalid terminal status')
    with closing(_db(path)) as conn, conn:
        result=conn.execute("""UPDATE attempts SET status=?, finished_utc=?
            WHERE hypothesis='H07' AND manifest=? AND status='RESERVED'""",
            ('COMPLETED' if success else 'FAILED',_utc(),manifest_hash))
        if result.rowcount!=1:
            raise ValueError('no matching unfinished attempt')


def read_demo(path):
    with closing(_db(path)) as conn:
        conn.row_factory=sqlite3.Row
        row=conn.execute('SELECT * FROM attempts WHERE hypothesis=?',('H07',)).fetchone()
        return dict(row) if row else None
