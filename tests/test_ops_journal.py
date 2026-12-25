"""The journal must refuse to grow on top of a damaged file, and any edit of an old line must be detectable."""
import json
import subprocess
from datetime import datetime, timedelta

import pandas as pd
import pytest

from edge import journal
from edge.calendar import journal_window, last_completed

CANDIDATE = dict(ticker='0700.HK', code='00700', side='LONG', state='READY', score=80, close=10.0, stop=9.5,
                 target=11.5, stop_pct=.05, anchor=9.8, break_date='2026-12-01', gates='')


def inp(date='2026-12-15', built=None, n=1):
    window = journal_window(date)
    return dict(data_date=date, built_utc=built or window['session_close_utc'], mode='live', strategy_version='B3',
                code_sha='abc1234', requested=95, covered=92, **window,
                candidates=[dict(CANDIDATE, ticker=f'{i:04d}.HK', code=f'{i:05d}') for i in range(1, n + 1)])


def add(folder, date='2026-12-15', **kw):
    data = inp(date, **kw)
    return journal.append(data, folder, now=datetime.fromisoformat(data['built_utc']) + timedelta(minutes=2))


def test_interrupted_append_is_not_repeated(tmp_path, monkeypatch):
    real = journal._append
    monkeypatch.setattr(journal, '_append', lambda path, *a: real(path, *a) if path.name == 'signals.csv' else 1 / 0)
    with pytest.raises(ZeroDivisionError):                       # stopped between the two files
        add(tmp_path)
    monkeypatch.setattr(journal, '_append', real)
    before = (tmp_path / 'signals.csv').read_bytes()
    with pytest.raises(ValueError, match='没有对应的运行记录'):
        add(tmp_path)
    assert (tmp_path / 'signals.csv').read_bytes() == before     # the day is not stored twice


@pytest.mark.parametrize('name', ['signals.csv', 'runs.csv'])
@pytest.mark.parametrize('damage, message', [
    (lambda b: b.replace(b'data_date', b'day', 1), '表头'),       # columns renamed or added in the program
    (lambda b: b[:-1], '最后一行不完整'),                           # the next row would join the last one
    (lambda b: b + b'2026-12-15\n', '字段数'),
])
def test_append_refuses_damaged_files_and_writes_nothing(tmp_path, name, damage, message):
    add(tmp_path)
    (tmp_path / name).write_bytes(damage((tmp_path / name).read_bytes()))
    before = [(tmp_path / f).read_bytes() for f in ('signals.csv', 'runs.csv')]
    with pytest.raises(ValueError, match=message):
        add(tmp_path, '2026-12-16')
    assert [(tmp_path / f).read_bytes() for f in ('signals.csv', 'runs.csv')] == before


@pytest.mark.parametrize('name, damage, message', [
    ('signals.csv', lambda b: b[:-1] + b'"trigger\n', '引号'),                       # one stray quote swallows every later line
    ('signals.csv', lambda b: b[:-1] + b'"' + b'x' * 140_000 + b'\n', '引号'),       # longer than the csv module reads
    ('runs.csv', lambda b: b.replace(b',2026-12-15,', b',0,'), '日期'),
    ('runs.csv', lambda b: b + b'2026-12-15T00:00:00+00:00,2026-13-45,live,B3,abc1234,95,92,0,0,late\n', '日期')])
def test_damage_is_reported_and_does_not_stop_the_page(tmp_path, name, damage, message):
    """The page says what is wrong with the record (journalText). An exception here would stop every update instead."""
    add(tmp_path)
    path = tmp_path / name
    path.write_bytes(damage(path.read_bytes()))
    assert message in '；'.join(journal.problems(tmp_path)) and message in journal.summary(tmp_path)['problem']
    assert journal.last_built(tmp_path, '2027-01-01') is None and journal.announced(tmp_path, '2026-01-01') == []


def test_problems_compare_signals_with_their_run(tmp_path):
    assert journal.problems(tmp_path) == []
    add(tmp_path, n=3)
    add(tmp_path, '2026-12-16', n=2)
    assert journal.problems(tmp_path) == []
    path = tmp_path / 'signals.csv'
    good = path.read_text(encoding='utf-8')
    rows = good.splitlines(keepends=True)
    path.write_text(''.join(rows[:-1]), encoding='utf-8')
    assert journal.problems(tmp_path) == ['2026-12-16：信号条数和运行记录不一致']
    path.write_text(''.join(rows[:-1] + rows[-2:-1]), encoding='utf-8')
    assert 'signals.csv：同一天同一只股票同一方向有重复' in journal.problems(tmp_path)
    path.write_text(good.replace('abc1234', 'fffffff'), encoding='utf-8')
    assert len(journal.problems(tmp_path)) == 2


def git(folder, *args):
    subprocess.run(['git', '-c', 'core.autocrlf=false', '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
                   cwd=folder, check=True, capture_output=True)


def commit(folder):
    git(folder, 'add', '-A')
    git(folder, 'commit', '-qm', 'journal')


def test_verify_finds_an_edited_old_line_even_when_the_files_look_consistent(tmp_path, capsys):
    book = tmp_path / 'journal'
    book.mkdir()
    git(book, 'init', '-q')
    add(book)
    commit(book)
    add(book, '2026-12-16')
    commit(book)
    assert journal.main(['verify', str(book)]) == 0
    path = book / 'signals.csv'
    original = path.read_bytes()
    path.write_bytes(original.replace(b',10.0,', b',11.0,', 1))
    assert journal.problems(book) == []                          # one file alone cannot show it
    assert journal.history_problems(book) == ['signals.csv：还没提交的文件 改动或删除了旧记录']
    commit(book)
    path.write_bytes(original)                                   # putting it back does not hide the edit
    commit(book)
    assert journal.main(['verify', str(book)]) == 1
    assert '改动或删除了旧记录' in capsys.readouterr().out
    clone = tmp_path / 'clone'
    subprocess.run(['git', 'clone', '-q', '--depth', '1', book.as_uri(), str(clone)], check=True, capture_output=True)
    assert journal.history_problems(clone) == ['没有完整的提交历史，无法核对']


def test_late_day_is_announced_on_github(tmp_path, monkeypatch, capsys):
    data = inp()
    (tmp_path / 'in.json').write_text(json.dumps(data), encoding='utf-8')
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    monkeypatch.setattr(journal, '_now_utc', lambda: datetime.fromisoformat(data['cutoff_utc']))
    assert journal.main(['append', str(tmp_path / 'in.json'), str(tmp_path / 'j')]) == 0
    assert '::warning title=这一天的信号没有计入前瞻记录::' in capsys.readouterr().out


@pytest.mark.parametrize('start, date, status', [
    ('2026-12-24T03:00', '2026-12-23', 'late'),                  # half-day still trading: not today's date
    ('2026-12-24T04:29', '2026-12-23', 'late'),                  # closed at 12:00, price not final until 12:30
    ('2026-12-24T04:30', '2026-12-24', 'recorded'),
    ('2026-12-24T19:20', '2026-12-24', 'recorded'),
    ('2026-12-25T09:17', '2026-12-24', 'recorded'),              # holiday and weekend: still before Monday's open
    ('2026-12-27T12:00', '2026-12-24', 'recorded'),
    ('2026-12-28T00:52', '2026-12-24', 'recorded'),
    ('2026-12-28T00:53', '2026-12-24', 'late'),                  # journal step two minutes later: 08:55 cutoff
    ('2026-12-28T08:29', '2026-12-24', 'late'),
    ('2026-12-28T08:30', '2026-12-28', 'recorded'),
    ('2026-12-31T04:30', '2026-12-31', 'recorded'),
    ('2027-01-01T21:00', '2026-12-31', 'recorded'),
    ('2027-01-04T05:00', '2026-12-31', 'late'),
    ('2027-01-04T09:17', '2027-01-04', 'recorded'),
])
def test_christmas_and_new_year_dates(tmp_path, start, date, status):
    start = pd.Timestamp(start, tz='UTC')
    assert str(last_completed(start).date()) == date
    assert add(tmp_path, date, built=start.isoformat()) == status


@pytest.mark.parametrize('built, now, expected', [
    (['2026-12-14', '2026-12-15'], '2026-12-16T04:51', False),   # already online: a later failure changes nothing
    (['2026-12-14'], '2026-12-15T17:30', False),                 # 9.5 h after the close, later runs still to come
    (['2026-12-14'], '2026-12-16T04:51', True),                  # the first failure of the December outage
    (['2026-12-14', '2026-12-15'], '2026-12-17T16:54', True),    # two sessions missing: no need to wait
    (['2026-12-23', '2026-12-24'], '2026-12-26T20:00', False),   # weekend after the half-day
    ([], '2026-12-15T09:17', True),
])
def test_overdue_tells_the_owner_once_a_session_is_really_missing(tmp_path, monkeypatch, capsys, built, now, expected):
    monkeypatch.setattr(journal, '_now_utc', lambda: datetime.fromisoformat(now + ':00+00:00'))
    for date in built:
        add(tmp_path, date)
    assert journal.main(['overdue', str(tmp_path)]) == 0
    assert capsys.readouterr().out == f'overdue={str(expected).lower()}\n'


@pytest.mark.parametrize('filename, change, message', [
    ('signals.csv', lambda b: b.replace(b',B3,', b',OTHER,', 1), '策略版本'),
    ('signals.csv', lambda b: b + b.splitlines(keepends=True)[1].replace(
        b',0001.HK,00001,LONG,READY,', b',9999.HK,09999,LONG,NO_SETUP,'), '信号状态'),
    ('signals.csv', lambda b: b.replace(b',LONG,', b',UNKNOWN,', 1), '方向'),
    ('signals.csv', lambda b: b.replace(b',0001.HK,', b',,', 1), '股票代码'),
    ('runs.csv', lambda b: b.replace(b',live,', b',demo,', 1), '真实行情'),
    ('runs.csv', lambda b: b + b.splitlines(keepends=True)[1].replace(
        b',recorded\n', b',unknown\n'), '运行状态'),
])
def test_semantically_invalid_records_are_rejected(tmp_path, filename, change, message):
    add(tmp_path)
    path = tmp_path / filename
    original = path.read_bytes()
    path.write_bytes(change(original))
    assert path.read_bytes() != original
    before = [(tmp_path / f).read_bytes() for f in ('signals.csv', 'runs.csv')]
    assert any(message in p for p in journal.problems(tmp_path))
    with pytest.raises(ValueError, match=message):
        add(tmp_path, '2026-12-16')
    assert [(tmp_path / f).read_bytes() for f in ('signals.csv', 'runs.csv')] == before


def test_corrupt_journal_cannot_report_valid_counts_or_suppress_alert(tmp_path):
    add(tmp_path)
    path = tmp_path / 'signals.csv'
    path.write_bytes(path.read_bytes().replace(b',B3,', b',OTHER,', 1))
    assert journal.summary(tmp_path) == dict(problem='2026-12-15：信号的策略版本和运行记录不一致')
    with pytest.raises(ValueError, match='策略版本'):
        journal.overdue(tmp_path, now=pd.Timestamp('2026-12-15T22:00:00Z'))
