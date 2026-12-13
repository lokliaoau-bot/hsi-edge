"""Explicitly bounded HSI membership snapshots for research, never forward/back-filled.

Historical coverage is certified only for dates actually checked against source notices.
This module does not change the live scanner or authorize any historical experiment.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from .calendar import calendar, sessions

DEFAULT = Path(__file__).resolve().parents[1] / 'data' / 'hsi_history.json'


class CoverageError(ValueError):
    """Historical membership is unknown, not an empty universe."""


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('expected ISO calendar date')
    return date.fromisoformat(value)


@dataclass(frozen=True)
class Member:
    code: str
    sector: str

    @property
    def ticker(self):
        # Code-based Yahoo symbol is a lookup hint, not a permanent security ID.
        return self.code.lstrip('0').zfill(4) + '.HK'


@dataclass(frozen=True)
class Snapshot:
    effective: date
    through: date
    published: date
    source_url: str
    source_pages: tuple[int, ...]
    coverage_note: str
    members: tuple[Member, ...]


class MembershipHistory:
    def __init__(self, snapshots):
        self.snapshots = tuple(sorted(snapshots, key=lambda s:s.effective))
        for left, right in zip(self.snapshots, self.snapshots[1:]):
            if right.effective <= left.through:
                raise ValueError('overlapping membership coverage')

    @classmethod
    def load(cls, path=DEFAULT):
        doc = json.loads(Path(path).read_text(encoding='utf-8'))
        if doc.get('schema') != 1 or doc.get('index') != 'HSI':
            raise ValueError('unknown membership schema/index')
        out=[]
        for row in doc['snapshots']:
            start,end,pub = (_day(row[k]) for k in ('effective_date','verified_through','published_date'))
            # Source provides publication date only; never assume intraday availability.
            if not pub < start <= end or not calendar().is_session(start.isoformat()) or not calendar().is_session(end.isoformat()):
                raise ValueError('invalid effective/coverage/publication dates')
            source = urlparse(row['source_url'])
            pages = row['source_pages']
            if source.scheme!='https' or source.hostname not in ('hsi.com.hk','www.hsi.com.hk') or not pages or not all(type(p) is int and p>0 for p in pages) or not row['coverage_note'].strip():
                raise ValueError('missing official source provenance')
            members=[]
            for m in row['members']:
                code,sector=m['code'],m['sector']
                if not isinstance(code,str) or not re.fullmatch(r'\d{5}',code) or int(code)==0 or not isinstance(sector,str) or not sector.strip():
                    raise ValueError('invalid member identity')
                members.append(Member(code,sector))
            if not members or type(row['expected_count']) is not int or len(members)!=row['expected_count'] or len({m.code for m in members})!=len(members):
                raise ValueError('constituent count/uniqueness mismatch')
            out.append(Snapshot(start,end,pub,row['source_url'],tuple(pages),row['coverage_note'],tuple(members)))
        return cls(out)

    def at(self, day):
        d=_day(day)
        if not calendar().is_session(day):
            raise CoverageError(f'{day}: not a scheduled session')
        for snapshot in self.snapshots:
            if snapshot.effective <= d <= snapshot.through and snapshot.published < d:
                return snapshot
        raise CoverageError(f'{day}: verified HSI membership unavailable')

    def coverage(self, start, end):
        if _day(start)>_day(end):
            raise ValueError('reversed coverage range')
        missing=[]; covered=0
        for d in sessions(start,end):
            key=d.date().isoformat()
            try:
                self.at(key)
                covered+=1
            except CoverageError:
                missing.append(key)
        return dict(covered=covered,missing=missing,complete=covered>0 and not missing)

    def require_complete(self,start,end):
        report=self.coverage(start,end)
        if not report['complete']:
            raise CoverageError(f'verified membership incomplete: {len(report["missing"])} missing sessions')
        return report
