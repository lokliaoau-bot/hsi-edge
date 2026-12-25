"""Forward journal: append-only, first record of a trading day wins, synthetic data refused."""
import pytest

from datetime import datetime, timedelta
from edge import journal
from edge.calendar import journal_window


def make_input(p):
    inp = journal.make_input(p)
    inp.update(journal_window(inp['data_date']))
    return inp


def append_at_build(inp, path):
    return journal.append(inp, path, now=datetime.fromisoformat(inp['built_utc']))


def payload(date='2026-12-11', mode='live', states=('READY', 'WATCH', 'NO_SETUP')):
    rank = [dict(ticker=f'{i:04d}.HK', code=f'{i:05d}', side='LONG', state=s, score=80, close=10.0 + i, stop=9.5,
                 target=11.5, stop_pct=0.05, anchor=9.8, break_date='2026-12-01', gates=['trigger', 'score'] if s == 'WATCH' else [])
            for i, s in enumerate(states, start=1)]
    return dict(meta=dict(data_date=date, built_utc=f'{date}T10:45:00+00:00', mode=mode, code='abc1234',
                          strategy=dict(id='B3', version='B3-v0.2-r3')),
                quality=dict(requested=95, covered=92), rank=rank)


def lines(path):
    return path.read_text(encoding='utf-8').splitlines()


def test_make_input_keeps_only_candidates():
    inp = make_input(payload())
    assert [c['state'] for c in inp['candidates']] == ['READY', 'WATCH']
    assert inp['candidates'][1]['gates'] == 'trigger;score'
    assert inp['strategy_version'] == 'B3-v0.2-r3' and inp['mode'] == 'live'


def test_first_record_wins_and_files_only_grow(tmp_path):
    assert append_at_build(make_input(payload()), tmp_path) == 'recorded'
    signals = (tmp_path / 'signals.csv').read_bytes()
    # second run on the same trading day (the 21:40 retry) with different candidates: not recorded
    assert append_at_build(make_input(payload(states=('READY', 'READY'))), tmp_path) == 'duplicate'
    assert (tmp_path / 'signals.csv').read_bytes() == signals
    assert append_at_build(make_input(payload('2026-12-14')), tmp_path) == 'recorded'
    after = (tmp_path / 'signals.csv').read_bytes()
    assert after.startswith(signals) and len(lines(tmp_path / 'signals.csv')) == 1 + 2 + 2
    runs = lines(tmp_path / 'runs.csv')
    assert len(runs) == 1 + 3 and runs[2].endswith(',duplicate')


def test_day_without_candidates_is_recorded_once(tmp_path):
    empty = make_input(payload(states=('NO_SETUP',)))
    assert append_at_build(empty, tmp_path) == 'recorded'
    assert append_at_build(empty, tmp_path) == 'duplicate'
    assert journal.summary(tmp_path) == dict(days=1, first='2026-12-11', last='2026-12-11', ready=0, watch=0)


def test_older_trading_day_is_stale(tmp_path):
    append_at_build(make_input(payload('2026-12-14')), tmp_path)
    assert append_at_build(make_input(payload('2026-12-11')), tmp_path) == 'stale'
    assert journal.summary(tmp_path)['days'] == 1


def test_demo_data_and_bad_input_refused(tmp_path):
    with pytest.raises(ValueError, match='only live'):
        append_at_build(make_input(payload(mode='demo')), tmp_path)
    bad = make_input(payload())
    bad['strategy_version'] = None
    with pytest.raises(ValueError, match='strategy_version'):
        append_at_build(bad, tmp_path)
    assert not (tmp_path / 'runs.csv').exists()


def test_summary_counts(tmp_path):
    assert journal.summary(tmp_path) is None
    append_at_build(make_input(payload()), tmp_path)
    append_at_build(make_input(payload('2026-12-14', states=('READY', 'READY', 'WATCH'))), tmp_path)
    assert journal.summary(tmp_path) == dict(days=2, first='2026-12-11', last='2026-12-14', ready=3, watch=2)


def test_cli_append_and_summary(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(journal, '_now_utc', lambda: datetime.fromisoformat('2026-12-11T11:00:00+00:00'))
    import json
    src = tmp_path / 'in.json'
    src.write_text(json.dumps(make_input(payload())), encoding='utf-8')
    assert journal.main(['append', str(src), str(tmp_path / 'j')]) == 0
    assert journal.main(['summary', str(tmp_path / 'j')]) == 0
    assert '"days": 1' in capsys.readouterr().out


def test_friday_cutoff_is_next_monday_before_auction():
    w = journal_window('2026-12-11')
    assert datetime.fromisoformat(w['cutoff_utc']) == datetime.fromisoformat('2026-12-14T01:00:00+00:00')


def test_late_first_attempt_never_becomes_prospective(tmp_path):
    inp = make_input(payload())
    cutoff = datetime.fromisoformat(inp['cutoff_utc'])
    assert journal.append(inp, tmp_path, now=cutoff + timedelta(minutes=1)) == 'late'
    assert journal.summary(tmp_path) is None
    assert not (tmp_path / 'signals.csv').exists()
    assert lines(tmp_path / 'runs.csv')[-1].endswith(',late')


def test_reserve_before_cutoff_and_record_actual_clock(tmp_path):
    inp = make_input(payload())
    cutoff = datetime.fromisoformat(inp['cutoff_utc'])
    stamp = cutoff - timedelta(minutes=6)
    assert journal.append(inp, tmp_path, now=stamp) == 'recorded'
    assert stamp.isoformat(timespec='seconds') in lines(tmp_path / 'signals.csv')[1]
    assert journal.append(inp, tmp_path, now=cutoff) == 'duplicate'
    assert journal.summary(tmp_path)['days'] == 1


def test_five_minute_push_reserve(tmp_path):
    inp = make_input(payload())
    cutoff = datetime.fromisoformat(inp['cutoff_utc'])
    assert journal.append(inp, tmp_path, now=cutoff - timedelta(minutes=5)) == 'late'
    assert journal.summary(tmp_path) is None


@pytest.mark.parametrize('bad_time', ['2026-12-11T01:00:00+00:00', '2026-12-11T10:45:00'])
def test_invalid_build_time_is_rejected_before_writing(tmp_path, bad_time):
    inp = make_input(payload())
    inp['built_utc'] = bad_time
    with pytest.raises(ValueError):
        journal.append(inp, tmp_path, now=datetime.fromisoformat('2026-12-11T11:00:00+00:00'))
    assert not (tmp_path / 'runs.csv').exists()


def test_future_build_time_is_rejected(tmp_path):
    inp = make_input(payload())
    with pytest.raises(ValueError, match='chronology'):
        journal.append(inp, tmp_path, now=datetime.fromisoformat('2026-12-11T10:00:00+00:00'))
    assert not (tmp_path / 'signals.csv').exists()


def test_invalid_candidate_fails_before_any_record(tmp_path):
    inp = make_input(payload())
    inp['candidates'][1]['state'] = 'NO_SETUP'
    with pytest.raises(ValueError, match='candidate'):
        append_at_build(inp, tmp_path)
    assert not (tmp_path / 'signals.csv').exists()
    assert not (tmp_path / 'runs.csv').exists()


def test_no_test_reads_the_real_journal():
    """In the deploy job ./journal holds the real record while the tests run."""
    import build_site
    assert build_site.JOURNAL_DIR != build_site.ROOT / 'journal' and not build_site.JOURNAL_DIR.exists()


def test_a_record_that_could_not_be_downloaded_is_not_an_empty_one(monkeypatch, tmp_path):
    """The workflow goes on without the journal branch when GitHub does not answer. The page then said that recording
    had not begun, and signals it had shown before disappeared without a word."""
    import build_site
    from edge import data
    from edge.scanner import scan_market
    monkeypatch.setattr(build_site, 'scan_market', lambda mode, refresh=False: scan_market(mode, ['0700.HK'], loader=lambda t, m, r: data.demo(t)))
    (tmp_path / 'journal').mkdir()
    monkeypatch.setattr(build_site, 'JOURNAL_DIR', tmp_path / 'journal')
    assert build_site.build('live', False, 0)['meta']['journal'] == dict(unread=True)
